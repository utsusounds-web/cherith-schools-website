"""Shared social helpers: the signed-in member across portals, privacy preferences and
who may see whom. Presence itself lives in presence.py."""
import datetime
import json
import re
import time

from flask import abort, flash, jsonify, redirect, render_template, request, url_for
from markupsafe import Markup, escape

from . import db, media, presence, security, settings

DEFAULTS = {"online": 1, "last_seen": 1, "receipts": 1, "typing": 1, "chat": "school", "call": "school"}
ALLOWED = {
    "student": ("online", "last_seen", "receipts", "typing", "chat", "call"),
    "alumni": ("online", "last_seen", "receipts", "typing", "chat", "call"),
    "parent": ("receipts", "typing"),
    "staff": ("online", "receipts", "typing"),
}
_seen_written = {}


def _table(kind):
    return "admins" if kind == "staff" else "comm_accounts"


def prefs(kind, ident):
    row = db.one(f"SELECT prefs FROM {_table(kind)} WHERE id=?", (ident,))
    saved = {}
    if row and row["prefs"]:
        try:
            saved = json.loads(row["prefs"])
        except ValueError:
            saved = {}
    data = dict(DEFAULTS)
    for key in DEFAULTS:
        if key in saved:
            data[key] = saved[key]
    for key in ("online", "last_seen", "receipts", "typing"):
        data[key] = 1 if data[key] in (1, "1", True, "on") else 0
    if data["chat"] not in ("school", "class"):
        data["chat"] = "school"
    if data["call"] not in ("school", "class", "none"):
        data["call"] = "school"
    return data


def save_prefs(kind, ident, form, role):
    current = prefs(kind, ident)
    allowed = ALLOWED.get(role, ())
    for name in allowed:
        if name in ("chat", "call"):
            value = form.get(name)
            if value in ("school", "class") or (name == "call" and value == "none"):
                current[name] = value
        else:
            current[name] = 1 if form.get(name) else 0
    db.execute(f"UPDATE {_table(kind)} SET prefs=? WHERE id=?", (json.dumps(current), ident))
    return current


def member_now():
    """The signed-in person from whichever portal session is active, or None."""
    admin = security.current_admin()
    if admin:
        return {"kind": "staff", "id": admin["id"], "name": admin["username"],
                "role": admin["role"], "class_id": None, "row": admin}
    from . import comm, student
    pupil = student.student_portal(required=False)
    if pupil:
        return {"kind": "account", "id": pupil["id"], "name": pupil["display_name"],
                "role": pupil["role"], "class_id": pupil["class_id"], "row": pupil}
    family = comm.portal_account(required=False)
    if family:
        return {"kind": "account", "id": family["id"], "name": family["display_name"],
                "role": family["role"], "class_id": family["class_id"], "row": family}
    return None


def key(member):
    return f"{member['kind']}:{member['id']}"


def touch_last_seen(member):
    if member["kind"] == "staff":
        return
    stamp = datetime.datetime.now().isoformat(" ", "seconds")
    moment = time.time()
    marker = key(member)
    if moment - _seen_written.get(marker, 0) < 60:
        return
    _seen_written[marker] = moment
    db.execute(f"UPDATE {_table(member['kind'])} SET last_seen=? WHERE id=?", (stamp, member["id"]))


def online_for(member):
    """Presence keys this member is allowed to see."""
    online = presence.online_keys()
    if member["kind"] == "staff":
        return sorted(k for k in online if k.startswith("staff:"))
    if member["role"] != "student":
        return []
    mine = f"account:{member['id']}"
    visible = [mine] if mine in online else []
    rows = db.query("""SELECT ca.id FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                       WHERE ca.role='student' AND ca.active=1 AND ca.approved=1 AND s.active=1
                       AND s.class_id=? AND ca.id<>?""", (member["class_id"], member["id"]))
    for row in rows:
        candidate = f"account:{row['id']}"
        if candidate in online and prefs("account", row["id"])["online"]:
            visible.append(candidate)
    return sorted(visible)


def person_online(viewer, target):
    """Whether this viewer may see the target pupil's live presence dot."""
    if viewer.get("role") != "student" or viewer.get("class_id") != target["class_id"]:
        return False
    if not prefs("account", target["id"])["online"]:
        return False
    return presence.is_online(f"account:{target['id']}")


def is_blocked(kind_a, id_a, kind_b, id_b):
    """True if either side has blocked the other (account-to-account)."""
    if kind_a != "account" or kind_b != "account" or id_a == id_b:
        return False
    return bool(db.one("""SELECT 1 FROM social_blocks WHERE
        (blocker_kind=? AND blocker_id=? AND blocked_kind=? AND blocked_id=?)
        OR (blocker_kind=? AND blocker_id=? AND blocked_kind=? AND blocked_id=?)""",
        (kind_a, id_a, kind_b, id_b, kind_b, id_b, kind_a, id_a)))


def can_message(viewer, target_kind, target):
    """Whether the signed-in pupil, alumnus or parent may start a conversation with this person."""
    if viewer.get("kind") == "account" and target_kind == "account" and target and \
            is_blocked("account", viewer["id"], "account", target["id"]):
        return False
    if viewer["role"] == "parent":
        if target_kind == "staff":
            return True
        return bool(target and target["role"] in ("parent", "alumni", "student")
                    and target["id"] != viewer["id"])
    if viewer["role"] not in ("student", "alumni"):
        return True
    if target_kind == "staff":
        return True
    if not target or target["role"] not in ("student", "alumni") or target["id"] == viewer["id"]:
        return False
    # Open chat for approved school community (Facebook-like): any approved student/alumnus can message any other
    return True


def online_staff():
    """Usernames of staff whose privacy setting lets colleagues see them online."""
    ids = []
    for key in presence.online_keys():
        if key.startswith("staff:"):
            rest = key.split(":", 1)[1]
            if rest.isdigit():
                ids.append(int(rest))
    if not ids:
        return []
    rows = db.query(f"SELECT id, username FROM admins WHERE id IN ({','.join('?' * len(ids))})",
                    tuple(ids))
    return [row["username"] for row in rows if prefs("staff", row["id"])["online"]]


def alert_count(member):
    row = db.one("""SELECT COUNT(*) AS n FROM social_notifications
                    WHERE member_kind=? AND member_id=? AND seen=0""",
                 (member["kind"], member["id"]))
    return row["n"] if row else 0


def notify(member_kind, member_id, kind, text, url=""):
    db.execute("""INSERT INTO social_notifications(member_kind,member_id,kind,text,url)
                  VALUES(?,?,?,?,?)""", (member_kind, member_id, kind, text[:240], url[:240]))


def notifications(member, limit=50):
    return db.query("""SELECT * FROM social_notifications
                       WHERE member_kind=? AND member_id=?
                       ORDER BY seen, id DESC LIMIT ?""",
                    (member["kind"], member["id"], limit))


def mark_seen(member):
    db.execute("""UPDATE social_notifications SET seen=1
                  WHERE member_kind=? AND member_id=? AND seen=0""",
               (member["kind"], member["id"]))


def prune_notifications(days=30):
    db.execute("DELETE FROM social_notifications WHERE created < datetime('now', ?)",
               (f"-{int(days)} days",))


# ---------------------------------------------------------------- feed
FEED_PAGE = 12
GROUP_CAP = 250
_POST_SELECT = """SELECT p.*,
    CASE p.author_kind WHEN 'staff' THEN a.username ELSE ca.display_name END AS author_name,
    (SELECT COUNT(*) FROM social_comments c WHERE c.post_id=p.id AND c.hidden=0) AS comment_count
    FROM social_posts p
    LEFT JOIN admins a ON p.author_kind='staff' AND a.id=p.author_id
    LEFT JOIN comm_accounts ca ON p.author_kind='account' AND ca.id=p.author_id"""


_STORY_SELECT = """SELECT st.id, st.caption, st.created, m.filename,
    CASE st.author_kind WHEN 'staff' THEN a.username ELSE ca.display_name END AS author_name
    FROM social_stories st
    JOIN comm_media m ON m.id=st.media_id AND m.archived=0
    LEFT JOIN admins a ON st.author_kind='staff' AND a.id=st.author_id
    LEFT JOIN comm_accounts ca ON st.author_kind='account' AND ca.id=st.author_id"""


def active_stories(limit=20):
    return db.query(_STORY_SELECT + " WHERE st.expires > datetime('now') "
                    "ORDER BY st.created DESC, st.id DESC LIMIT ?", (limit,))


def prune_stories():
    rows = db.query("""SELECT st.id, m.id AS media_id, m.filename FROM social_stories st
                       JOIN comm_media m ON m.id=st.media_id
                       WHERE st.expires <= datetime('now') LIMIT 50""")
    for row in rows:
        db.execute("DELETE FROM social_stories WHERE id=?", (row["id"],))
        db.execute("DELETE FROM comm_media WHERE id=?", (row["media_id"],))
        media.delete(row["filename"])


def reaction_summary(post_id, viewer):
    counts = {r["reaction"]: r["n"] for r in db.query(
        "SELECT reaction, COUNT(*) AS n FROM social_post_reactions WHERE post_id=? GROUP BY reaction",
        (post_id,))}
    mine = db.one("""SELECT reaction FROM social_post_reactions
                     WHERE post_id=? AND member_kind=? AND member_id=?""",
                  (post_id, viewer["kind"], viewer["id"]))
    return {"counts": counts, "mine": mine["reaction"] if mine else ""}


def toggle_post_reaction(post_id, viewer, reaction):
    row = db.one("""SELECT reaction FROM social_post_reactions
                    WHERE post_id=? AND member_kind=? AND member_id=?""",
                 (post_id, viewer["kind"], viewer["id"]))
    if row and row["reaction"] == reaction:
        db.execute("""DELETE FROM social_post_reactions
                      WHERE post_id=? AND member_kind=? AND member_id=?""",
                   (post_id, viewer["kind"], viewer["id"]))
    elif row:
        db.execute("""UPDATE social_post_reactions SET reaction=?
                      WHERE post_id=? AND member_kind=? AND member_id=?""",
                   (reaction, post_id, viewer["kind"], viewer["id"]))
    else:
        db.execute("""INSERT INTO social_post_reactions(post_id,member_kind,member_id,reaction)
                      VALUES(?,?,?,?)""", (post_id, viewer["kind"], viewer["id"], reaction))
    summary = reaction_summary(post_id, viewer)
    return summary["counts"], summary["mine"]


def _linkify(text):
    """Escape HTML, then turn #hashtags into tag-feed links (Facebook style)."""
    html = str(escape(text or ""))
    return Markup(re.sub(r"#([A-Za-z0-9_]+)",
                         lambda m: f'<a href="{url_for("student_tag", tag=m.group(1))}">#{m.group(1)}</a>', html))


def _decorate_post(row, viewer):
    post = dict(row)
    post["body_html"] = _linkify(row["body"])
    post["shares"] = db.one("SELECT COUNT(*) AS n FROM social_posts WHERE shared_post=?", (row["id"],))["n"]
    post["saved"] = bool(viewer.get("kind") == "account" and db.one(
        "SELECT 1 FROM social_saves WHERE saver_kind='account' AND saver_id=? AND post_id=?",
        (viewer["id"], row["id"])))
    post["reactions"] = reaction_summary(row["id"], viewer)
    post["shared"] = None
    if row["shared_post"]:
        shared = db.one(_POST_SELECT + " WHERE p.id=?", (row["shared_post"],))
        if shared:
            post["shared"] = {"author_name": shared["author_name"],
                              "body": (shared["body"] or "")[:280]}
    return post


def feed_posts(viewer, offset=0, group=None, author=None, limit=FEED_PAGE):
    where = ["p.hidden=0"]
    args = []
    if group is not None:
        where.append("p.group_id=?")
        args.append(group)
    else:
        where.append("p.group_id IS NULL")
        if viewer.get("role") == "student" and viewer.get("class_id"):
            where.append("(p.audience='school' OR p.audience=?)")
            args.append(f"class:{viewer['class_id']}")
        else:
            where.append("p.audience='school'")
    if author:
        where.append("p.author_kind=? AND p.author_id=?")
        args.extend([author["kind"], author["id"]])
    if viewer.get("kind") == "account":
        where.append("""NOT EXISTS (SELECT 1 FROM social_blocks b WHERE
            (b.blocker_kind='account' AND b.blocker_id=? AND b.blocked_kind=p.author_kind AND b.blocked_id=p.author_id)
            OR (b.blocker_kind=p.author_kind AND b.blocker_id=p.author_id AND b.blocked_kind='account' AND b.blocked_id=?))""")
        args.extend([viewer["id"], viewer["id"]])
    rows = db.query(_POST_SELECT + " WHERE " + " AND ".join(where) +
                    " ORDER BY p.pinned DESC, p.created DESC, p.id DESC LIMIT ? OFFSET ?",
                    tuple(args) + (limit, offset))
    return [_decorate_post(row, viewer) for row in rows]


def post_card(viewer, post_id):
    row = db.one(_POST_SELECT + " WHERE p.id=? AND p.hidden=0", (post_id,))
    return _decorate_post(row, viewer) if row else None


def comment_rows(post_id):
    rows = db.query("""SELECT c.*,
        CASE c.author_kind WHEN 'staff' THEN a.username ELSE ca.display_name END AS author_name
        FROM social_comments c
        LEFT JOIN admins a ON c.author_kind='staff' AND a.id=c.author_id
        LEFT JOIN comm_accounts ca ON c.author_kind='account' AND ca.id=c.author_id
        WHERE c.post_id=? AND c.hidden=0 ORDER BY c.id""", (post_id,))
    out = []
    for r in rows:
        d = dict(r)
        d["body_html"] = _linkify(r["body"])
        out.append(d)
    return out


def group_row(gid):
    return db.one("SELECT * FROM social_groups WHERE id=?", (gid,))


def group_members(gid):
    return db.query("""SELECT gm.*, ca.display_name FROM social_group_members gm
                       LEFT JOIN comm_accounts ca ON gm.member_kind='account' AND ca.id=gm.member_id
                       WHERE gm.group_id=? ORDER BY (gm.role='owner') DESC, ca.display_name""", (gid,))


def group_member(gid, kind, mid):
    return db.one("""SELECT * FROM social_group_members
                     WHERE group_id=? AND member_kind=? AND member_id=?""", (gid, kind, mid))


def sync_group_thread(gid):
    """Keep the linked group chat in step with the group's pupils."""
    group = group_row(gid)
    if not group or not group["thread_id"]:
        return
    tid = group["thread_id"]
    active = {r["member_id"] for r in db.query(
        "SELECT member_id FROM social_group_members WHERE group_id=? AND member_kind='account'", (gid,))}
    present = {r["member_id"] for r in db.query(
        "SELECT member_id FROM comm_members WHERE thread_id=? AND member_kind='account'", (tid,))}
    for mid in active - present:
        db.execute("""INSERT OR IGNORE INTO comm_members(thread_id,member_kind,member_id,can_post)
                      VALUES(?,?,?,1)""", (tid, "account", mid))
    for mid in present - active:
        db.execute("DELETE FROM comm_members WHERE thread_id=? AND member_kind='account' AND member_id=?",
                   (tid, mid))


def _back():
    from urllib.parse import urlparse
    ref = request.referrer or ""
    parsed = urlparse(ref)
    root = request.url_root.rstrip("/")
    if parsed.scheme in ("http", "https") and f"{parsed.scheme}://{parsed.netloc}" == root:
        return redirect(ref)
    return redirect(url_for("student_home"))


def register(app):
    def _my_alert_count():
        member = member_now()
        return alert_count(member) if member else 0
    app.jinja_env.globals["my_alert_count"] = _my_alert_count

    def thread_member(tid):
        member = member_now()
        if not member:
            abort(401)
        from . import comm
        thread = comm.thread_access(tid, member["kind"], member["id"])
        if not thread:
            abort(403)
        return member, thread, comm

    @app.route("/chat/<int:tid>/react", methods=["POST"])
    def chat_react(tid):
        member, _thread, comm = thread_member(tid)
        message_id = request.form.get("message_id", type=int)
        reaction = (request.form.get("reaction") or "").strip()
        if reaction not in comm.REACTIONS:
            abort(400)
        row = db.one("SELECT * FROM comm_messages WHERE id=? AND thread_id=? AND deleted=0",
                     (message_id, tid))
        if not row:
            abort(404)
        counts, mine = comm.toggle_reaction(message_id, member["kind"], member["id"], reaction)
        if mine and not (row["sender_kind"] == member["kind"] and row["sender_id"] == member["id"]):
            notify(row["sender_kind"], row["sender_id"], "reaction",
                   f"{member['name']} reacted to your message")
        return jsonify({"counts": counts, "mine": mine})

    @app.route("/chat/<int:tid>/edit", methods=["POST"])
    def chat_edit(tid):
        member, _thread, comm = thread_member(tid)
        message_id = request.form.get("message_id", type=int)
        row = db.one("SELECT * FROM comm_messages WHERE id=? AND thread_id=? AND deleted=0",
                     (message_id, tid))
        if not row or row["sender_kind"] != member["kind"] or row["sender_id"] != member["id"]:
            abort(403)
        body = request.form.get("body", "").replace("\r", "").strip()[:4000]
        if not body:
            abort(400)
        db.execute("UPDATE comm_messages SET body=?, edited=? WHERE id=?",
                   (body, datetime.datetime.now().isoformat(" ", "seconds"), message_id))
        return _back()

    @app.route("/chat/<int:tid>/unsend", methods=["POST"])
    def chat_unsend(tid):
        member, thread, comm = thread_member(tid)
        message_id = request.form.get("message_id", type=int)
        row = db.one("SELECT * FROM comm_messages WHERE id=? AND thread_id=?", (message_id, tid))
        if not row:
            abort(404)
        if member["kind"] != "staff" and not (
                row["sender_kind"] == member["kind"] and row["sender_id"] == member["id"]):
            abort(403)
        db.execute("UPDATE comm_messages SET deleted=1, body='' WHERE id=?", (message_id,))
        if thread["pinned_msg"] == message_id:
            db.execute("UPDATE comm_threads SET pinned_msg=NULL WHERE id=?", (tid,))
        return _back()

    @app.route("/chat/<int:tid>/pin", methods=["POST"])
    def chat_pin(tid):
        member, thread, comm = thread_member(tid)
        if member["kind"] != "staff" and thread["kind"] != "direct":
            abort(403)
        message_id = request.form.get("message_id", type=int)
        row = db.one("SELECT id FROM comm_messages WHERE id=? AND thread_id=? AND deleted=0",
                     (message_id, tid))
        if not row:
            abort(404)
        db.execute("UPDATE comm_threads SET pinned_msg=? WHERE id=?",
                   (None if thread["pinned_msg"] == message_id else message_id, tid))
        return _back()

    @app.route("/chat/<int:tid>/mute", methods=["POST"])
    def chat_mute(tid):
        member, _thread, comm = thread_member(tid)
        on = 1 if request.form.get("on") == "1" else 0
        db.execute("UPDATE comm_members SET muted=? WHERE thread_id=? AND member_kind=? AND member_id=?",
                   (on, tid, member["kind"], member["id"]))
        return _back()

    @app.route("/chat/<int:tid>/search")
    def chat_search(tid):
        member, _thread, comm = thread_member(tid)
        q = (request.args.get("q") or "").strip()[:80]
        if len(q) < 2:
            return jsonify({"results": []})
        rows = db.query("""SELECT id, sender_name, body, created FROM comm_messages
                           WHERE thread_id=? AND deleted=0 AND body LIKE ? ORDER BY id DESC LIMIT 40""",
                        (tid, f"%{q}%"))
        return jsonify({"results": [dict(r) for r in rows]})

    # ------------------------------------------------------------ hub feed
    def hub_pupil():
        from . import student
        acc = student.student_portal(required=False)
        if not acc:
            abort(401)
        return acc

    def viewer_of(acc):
        return {"kind": "account", "id": acc["id"], "role": acc["role"],
                "class_id": acc["class_id"], "name": acc["display_name"]}

    def require_approved(acc):
        if not acc["approved"]:
            flash("Your form teacher has not approved your account yet, so that is locked.", "error")
            return False
        return True

    def visible_post(pid):
        post = db.one("SELECT * FROM social_posts WHERE id=? AND hidden=0", (pid,))
        if not post:
            abort(404)
        return post

    @app.route("/social/post", methods=["POST"])
    def social_post_create():
        acc = hub_pupil()
        if not require_approved(acc):
            return redirect(url_for("student_home"))
        body = request.form.get("body", "").replace("\r", "").strip()[:4000]
        photo = ""
        up = request.files.get("photo")
        if up and up.filename and settings.all().get("social_photos") == "1":
            try:
                photo = media.save_image(up, "social", 1280)
            except ValueError as e:
                flash(str(e), "error")
                return _back()
        audience = request.form.get("audience", "school")
        group_id = request.form.get("group_id", type=int)
        if audience == "group":
            if not group_id or not group_member(group_id, "account", acc["id"]):
                abort(403)
        elif audience == "class" and acc["class_id"]:
            audience = f"class:{acc['class_id']}"
            group_id = None
        else:
            audience = "school"
            group_id = None
        if not body and not photo:
            flash("Write something first.", "error")
            return _back()
        db.execute("""INSERT INTO social_posts(author_kind,author_id,body,audience,group_id,photo)
                      VALUES(?,?,?,?,?,?)""", ("account", acc["id"], body, audience, group_id, photo or None))
        return _back()

    @app.route("/social/post/<int:pid>/react", methods=["POST"])
    def social_post_react(pid):
        acc = hub_pupil()
        if not require_approved(acc):
            abort(403)
        from . import comm
        reaction = (request.form.get("reaction") or "").strip()
        if reaction not in comm.REACTIONS:
            abort(400)
        post = visible_post(pid)
        counts, mine = toggle_post_reaction(pid, viewer_of(acc), reaction)
        if mine and not (post["author_kind"] == "account" and post["author_id"] == acc["id"]):
            notify(post["author_kind"], post["author_id"], "post_reaction",
                   f"{acc['display_name']} reacted to your post", f"/student/post/{pid}")
        return jsonify({"counts": counts, "mine": mine})

    @app.route("/social/post/<int:pid>/comment", methods=["POST"])
    def social_post_comment(pid):
        acc = hub_pupil()
        if not require_approved(acc):
            return redirect(url_for("student_home"))
        body = request.form.get("body", "").replace("\r", "").strip()[:2000]
        post = visible_post(pid)
        if body:
            db.execute("""INSERT INTO social_comments(post_id,author_kind,author_id,body)
                          VALUES(?,?,?,?)""", (pid, "account", acc["id"], body))
            if not (post["author_kind"] == "account" and post["author_id"] == acc["id"]):
                notify(post["author_kind"], post["author_id"], "comment",
                       f"{acc['display_name']} commented on your post", f"/student/post/{pid}")
        return redirect(url_for("student_post_page", pid=pid))

    @app.route("/social/post/<int:pid>/share", methods=["POST"])
    def social_post_share(pid):
        acc = hub_pupil()
        if not require_approved(acc):
            return redirect(url_for("student_home"))
        body = request.form.get("body", "").replace("\r", "").strip()[:1000]
        post = visible_post(pid)
        db.execute("""INSERT INTO social_posts(author_kind,author_id,body,audience,shared_post)
                      VALUES(?,?,?,?,?)""", ("account", acc["id"], body, "school", pid))
        if not (post["author_kind"] == "account" and post["author_id"] == acc["id"]):
            notify(post["author_kind"], post["author_id"], "share",
                   f"{acc['display_name']} shared your post", f"/student/post/{pid}")
        return _back()

    @app.route("/social/post/<int:pid>/report", methods=["POST"])
    def social_post_report(pid):
        acc = hub_pupil()
        visible_post(pid)
        reason = request.form.get("reason", "").replace("\r", "").strip()[:300]
        db.execute("""INSERT INTO social_reports(kind,target_id,reporter_kind,reporter_id,reason)
                      VALUES('post',?,?,?,?)""", (pid, "account", acc["id"], reason))
        flash("Thank you. The staff will look at this post.", "success")
        return _back()

    @app.route("/student/block/<int:aid>", methods=["POST"])
    def student_block_toggle(aid):
        acc = hub_pupil()
        if not require_approved(acc):
            return redirect(url_for("student_home"))
        if aid == acc["id"]:
            abort(404)
        target = db.one("""SELECT * FROM comm_accounts WHERE id=? AND active=1 AND approved=1
                           AND role IN ('student','alumni','parent')""", (aid,))
        if not target:
            abort(404)
        existing = db.one("""SELECT 1 FROM social_blocks WHERE blocker_kind='account' AND blocker_id=?
                             AND blocked_kind='account' AND blocked_id=?""", (acc["id"], aid))
        if existing:
            db.execute("""DELETE FROM social_blocks WHERE blocker_kind='account' AND blocker_id=?
                          AND blocked_kind='account' AND blocked_id=?""", (acc["id"], aid))
            flash(f"You unblocked {target['display_name']}.", "success")
        else:
            db.execute("""INSERT INTO social_blocks(blocker_kind,blocker_id,blocked_kind,blocked_id)
                          VALUES('account',?,'account',?)""", (acc["id"], aid))
            flash(f"You blocked {target['display_name']}. Their posts are hidden from your feed and they cannot message you.", "success")
        return redirect(url_for("student_person", aid=aid))

    @app.route("/social/post/<int:pid>/save", methods=["POST"])
    def social_post_save(pid):
        acc = hub_pupil()
        if not require_approved(acc):
            return redirect(url_for("student_home"))
        visible_post(pid)
        existing = db.one("SELECT 1 FROM social_saves WHERE saver_kind='account' AND saver_id=? AND post_id=?",
                          (acc["id"], pid))
        if existing:
            db.execute("DELETE FROM social_saves WHERE saver_kind='account' AND saver_id=? AND post_id=?",
                       (acc["id"], pid))
            flash("Removed from your saved posts.", "success")
        else:
            db.execute("INSERT INTO social_saves(saver_kind,saver_id,post_id) VALUES('account',?,?)",
                       (acc["id"], pid))
            flash("Saved. Find it any time under Saved posts in the left menu.", "success")
        return _back()

    @app.route("/student/saved")
    def student_saved():
        acc = hub_pupil()
        viewer = viewer_of(acc)
        rows = db.query("""SELECT p.id FROM social_saves s JOIN social_posts p ON p.id=s.post_id
                           WHERE s.saver_kind='account' AND s.saver_id=? AND p.hidden=0
                           ORDER BY s.created DESC""", (acc["id"],))
        posts = [post_card(viewer, r["id"]) for r in rows]
        posts = [p for p in posts if p]
        return render_template("student/feed.html", posts=posts, viewer=viewer, offset=0,
                               news=[], online=[], stories=[], more=False, saved_page=True, acc=acc,
                               label=settings.all()["student_portal_label"])

    @app.route("/student/tag/<tag>")
    def student_tag(tag):
        acc = hub_pupil()
        require_approved(acc)
        tag = (tag or "").lstrip("#").strip()[:60]
        viewer = viewer_of(acc)
        pattern = re.compile("#" + re.escape(tag) + r"\b", re.IGNORECASE)
        posts = [p for p in feed_posts(viewer, limit=200) if pattern.search(p["body"] or "")]
        return render_template("student/feed.html", posts=posts[:12], viewer=viewer, offset=0,
                               news=[], online=[], stories=[], more=False, tag=tag, acc=acc,
                               label=settings.all()["student_portal_label"])

    @app.route("/student/post/<int:pid>")
    def student_post_page(pid):
        acc = hub_pupil()
        viewer = viewer_of(acc)
        post = post_card(viewer, pid)
        if not post:
            abort(404)
        return render_template("student/post.html", post=post, comments=comment_rows(pid),
                               viewer=viewer, acc=acc,
                               label=settings.all()["student_portal_label"])

    @app.route("/student/stories", methods=["POST"])
    def student_story_create():
        acc = hub_pupil()
        if not require_approved(acc):
            return redirect(url_for("student_home"))
        if settings.all().get("social_stories") != "1":
            abort(404)
        up = request.files.get("photo")
        if not up or not up.filename:
            flash("Choose a photo for your story.", "error")
            return redirect(url_for("student_home"))
        try:
            filename = media.save_image(up, "stories", 1080)
        except ValueError as e:
            flash(str(e), "error")
            return redirect(url_for("student_home"))
        caption = request.form.get("caption", "").replace("\r", "").strip()[:200]
        mid = db.execute("""INSERT INTO comm_media(title,filename,mime,kind,visibility,
                                                   uploaded_by_kind,uploaded_by_id)
                            VALUES(?,?,?,?,?,?,?)""",
                         ("Story", filename, "image/jpeg", "image", "school", "account", acc["id"]))
        expires = (datetime.datetime.now() + datetime.timedelta(days=1)).isoformat(" ", "seconds")
        db.execute("""INSERT INTO social_stories(author_kind,author_id,media_id,caption,expires)
                      VALUES(?,?,?,?,?)""", ("account", acc["id"], mid, caption, expires))
        flash("Your story is up for a day.", "success")
        return redirect(url_for("student_home"))

    @app.route("/student/story/<int:sid>")
    def student_story(sid):
        acc = hub_pupil()
        if not require_approved(acc):
            return redirect(url_for("student_home"))
        if settings.all().get("social_stories") != "1":
            abort(404)
        story = db.one(_STORY_SELECT + " WHERE st.id=? AND st.expires > datetime('now')", (sid,))
        if not story:
            abort(404)
        return render_template("student/story.html", story=story, acc=acc,
                               label=settings.all()["student_portal_label"],
                               alert_count=alert_count({"kind": "account", "id": acc["id"]}))

    @app.route("/student/groups")
    def student_groups():
        acc = hub_pupil()
        if not require_approved(acc):
            return redirect(url_for("student_home"))
        label = settings.all()["student_portal_label"]
        mine = db.query("""SELECT g.*,
            (SELECT COUNT(*) FROM social_group_members m WHERE m.group_id=g.id) AS members
            FROM social_groups g JOIN social_group_members gm
              ON gm.group_id=g.id AND gm.member_kind='account' AND gm.member_id=?
            WHERE g.closed=0 ORDER BY g.created DESC""", (acc["id"],))
        discover = db.query("""SELECT g.*,
            (SELECT COUNT(*) FROM social_group_members m WHERE m.group_id=g.id) AS members
            FROM social_groups g WHERE g.closed=0
            AND NOT EXISTS (SELECT 1 FROM social_group_members m
                            WHERE m.group_id=g.id AND m.member_kind='account' AND m.member_id=?)
            ORDER BY g.created DESC LIMIT 30""", (acc["id"],))
        return render_template("student/groups.html", mine=mine, discover=discover,
                               acc=acc, label=label,
                               alert_count=alert_count({"kind": "account", "id": acc["id"]}))

    @app.route("/student/groups/new", methods=["GET", "POST"])
    def student_group_new():
        acc = hub_pupil()
        if not require_approved(acc):
            return redirect(url_for("student_home"))
        error = None
        if request.method == "POST":
            name = " ".join((request.form.get("name") or "").split())[:60]
            description = (request.form.get("description") or "").strip()[:300]
            if len(name) < 3:
                error = "Give the group a name of at least 3 letters."
            else:
                gid = db.execute("""INSERT INTO social_groups(name,description,created_by_kind,created_by_id)
                                    VALUES(?,?,?,?)""", (name, description, "account", acc["id"]))
                db.execute("""INSERT INTO social_group_members(group_id,member_kind,member_id,role)
                              VALUES(?,?,?,'owner')""", (gid, "account", acc["id"]))
                flash(f"{name} is ready. Invite classmates from the groups page.", "success")
                return redirect(url_for("student_group_page", gid=gid))
        return render_template("student/group_new.html", acc=acc, error=error,
                               label=settings.all()["student_portal_label"],
                               alert_count=alert_count({"kind": "account", "id": acc["id"]}))

    @app.route("/student/group/<int:gid>/join", methods=["POST"])
    def student_group_join(gid):
        acc = hub_pupil()
        if not require_approved(acc):
            return redirect(url_for("student_home"))
        group = group_row(gid)
        if not group or group["closed"]:
            abort(404)
        if group_member(gid, "account", acc["id"]):
            return redirect(url_for("student_group_page", gid=gid))
        count = db.one("SELECT COUNT(*) AS n FROM social_group_members WHERE group_id=?", (gid,))["n"]
        if count >= GROUP_CAP:
            flash("This group is full. Ask the owner to start another.", "error")
            return _back()
        db.execute("""INSERT INTO social_group_members(group_id,member_kind,member_id)
                      VALUES(?,?,?)""", (gid, "account", acc["id"]))
        sync_group_thread(gid)
        flash(f"You joined {group['name']}.", "success")
        return redirect(url_for("student_group_page", gid=gid))

    @app.route("/student/group/<int:gid>/leave", methods=["POST"])
    def student_group_leave(gid):
        acc = hub_pupil()
        if not require_approved(acc):
            return redirect(url_for("student_home"))
        membership = group_member(gid, "account", acc["id"])
        if not membership:
            return redirect(url_for("student_groups"))
        if membership["role"] == "owner":
            flash("You own this group, so it cannot be left. Ask a staff member to close it.", "error")
            return redirect(url_for("student_group_page", gid=gid))
        db.execute("""DELETE FROM social_group_members
                      WHERE group_id=? AND member_kind='account' AND member_id=?""", (gid, acc["id"]))
        sync_group_thread(gid)
        flash("You left the group.", "success")
        return redirect(url_for("student_groups"))

    @app.route("/student/group/<int:gid>/rename", methods=["POST"])
    def student_group_rename(gid):
        acc = hub_pupil()
        if not require_approved(acc):
            abort(403)
        membership = group_member(gid, "account", acc["id"])
        if not membership or membership["role"] != "owner":
            abort(403)
        name = " ".join((request.form.get("name") or "").split())[:60]
        if len(name) < 3:
            flash("Group names need at least 3 letters.", "error")
            return _back()
        db.execute("UPDATE social_groups SET name=? WHERE id=?", (name, gid))
        group = group_row(gid)
        if group["thread_id"]:
            db.execute("UPDATE comm_threads SET title=? WHERE id=?", (name, group["thread_id"]))
        flash("Group renamed.", "success")
        return _back()

    @app.route("/student/group/<int:gid>/chat", methods=["POST"])
    def student_group_chat(gid):
        acc = hub_pupil()
        if not require_approved(acc):
            return redirect(url_for("student_home"))
        group = group_row(gid)
        if not group or group["closed"] or not group_member(gid, "account", acc["id"]):
            abort(404)
        from . import comm
        tid = group["thread_id"]
        if not tid:
            members = [("account", m["member_id"], 1) for m in group_members(gid)]
            tid = comm.create_thread("group", group["name"], None, members, "account", acc["id"])
            db.execute("UPDATE social_groups SET thread_id=? WHERE id=?", (tid, gid))
        else:
            sync_group_thread(gid)
        return redirect(url_for("student_thread", tid=tid))

    @app.route("/student/group/<int:gid>")
    def student_group_page(gid):
        acc = hub_pupil()
        if not require_approved(acc):
            return redirect(url_for("student_home"))
        group = group_row(gid)
        membership = group_member(gid, "account", acc["id"]) if group else None
        if not group or group["closed"] or not membership:
            abort(404)
        members = group_members(gid)
        viewer = viewer_of(acc)
        return render_template("student/group.html", group=group,
                               posts=feed_posts(viewer, group=gid), viewer=viewer, acc=acc,
                               membership=membership, members=members,
                               label=settings.all()["student_portal_label"],
                               alert_count=alert_count({"kind": "account", "id": acc["id"]}))

    @app.route("/admin/social")
    @security.admin_required
    def social_admin():
        reports = db.query("""SELECT r.*, p.body AS post_body, p.hidden AS post_hidden,
            CASE p.author_kind WHEN 'staff' THEN a.username ELSE ca.display_name END AS author_name
            FROM social_reports r LEFT JOIN social_posts p ON p.id=r.target_id
            LEFT JOIN admins a ON p.author_kind='staff' AND a.id=p.author_id
            LEFT JOIN comm_accounts ca ON p.author_kind='account' AND ca.id=p.author_id
            WHERE r.handled=0 ORDER BY r.id DESC LIMIT 100""")
        return render_template("admin/social.html", reports=reports)

    @app.route("/admin/social/report/<int:rid>/<action>", methods=["POST"])
    @security.admin_required
    def social_report_action(rid, action):
        report = db.one("SELECT * FROM social_reports WHERE id=?", (rid,))
        if not report:
            abort(404)
        if action == "hide":
            db.execute("UPDATE social_posts SET hidden=1 WHERE id=?", (report["target_id"],))
            db.execute("""UPDATE social_reports SET handled=1
                          WHERE kind='post' AND target_id=?""", (report["target_id"],))
            security.audit("social_hide_post", report["target_id"])
            flash("The post is hidden from every feed.", "success")
        elif action == "delete":
            db.execute("DELETE FROM social_posts WHERE id=?", (report["target_id"],))
            db.execute("""UPDATE social_reports SET handled=1
                          WHERE kind='post' AND target_id=?""", (report["target_id"],))
            security.audit("social_delete_post", report["target_id"])
            flash("The post was deleted.", "success")
        elif action == "dismiss":
            db.execute("UPDATE social_reports SET handled=1 WHERE id=?", (rid,))
            security.audit("social_dismiss_report", rid)
            flash("Report dismissed. The post stays visible.", "success")
        else:
            abort(404)
        return redirect(url_for("social_admin"))

    @app.route("/admin/alerts")
    @security.admin_required
    def staff_alerts():
        me = security.current_admin()
        member = {"kind": "staff", "id": me["id"]}
        prune_notifications()
        rows = notifications(member)
        mark_seen(member)
        return render_template("admin/alerts.html", rows=rows)

    @app.route("/admin/privacy", methods=["GET", "POST"])
    @security.admin_required
    def admin_privacy():
        me = security.current_admin()
        if request.method == "POST":
            save_prefs("staff", me["id"], request.form, "staff")
            flash("Your privacy choices are saved.", "success")
            return redirect(url_for("admin_privacy"))
        return render_template("admin/privacy.html", me=me, prefs=prefs("staff", me["id"]))

    @app.route("/social/status")
    def social_status():
        member = member_now()
        if not member:
            abort(401)
        presence.touch(key(member))
        touch_last_seen(member)
        from . import comm
        # Latest unread incoming chat message, for the WhatsApp-style toast:
        # sender + a short snippet + where to open it.
        latest = None
        row = db.one("""SELECT m.id, m.sender_name, m.body, m.thread_id, m.created, t.kind AS thread_kind
                      FROM comm_messages m JOIN comm_threads t ON t.id=m.thread_id
                      JOIN comm_members mm ON mm.thread_id=m.thread_id AND mm.member_kind=? AND mm.member_id=?
                      LEFT JOIN comm_reads r ON r.thread_id=m.thread_id AND r.member_kind=? AND r.member_id=?
                      WHERE m.deleted=0 AND mm.muted=0 AND mm.accepted=1
                      AND NOT (m.sender_kind=? AND m.sender_id=?) AND m.id>COALESCE(r.last_id,0)
                      ORDER BY m.id DESC LIMIT 1""",
                     (member["kind"], member["id"], member["kind"], member["id"],
                      member["kind"], member["id"]))
        if row:
            if member["kind"] == "staff":
                url = url_for("comm_thread", tid=row["thread_id"])
            elif member.get("role") == "parent":
                url = url_for("family_thread", tid=row["thread_id"])
            else:
                url = url_for("student_thread", tid=row["thread_id"])
            snippet = (row["body"] or "").replace("\r", " ").strip()
            latest = {"id": row["id"], "sender": row["sender_name"] or "Someone",
                      "body": (snippet[:110] + "…") if len(snippet) > 110 else (snippet or "Sent an attachment"),
                      "thread_id": row["thread_id"], "kind": row["thread_kind"],
                      "created": row["created"], "url": url}
        return jsonify({"online": online_for(member), "alerts": alert_count(member),
                        "unread": comm.unread_total(member["kind"], member["id"]), "latest": latest})

    @app.route("/social/typing", methods=["POST"])
    def social_typing():
        member = member_now()
        if not member:
            abort(403)
        thread_id = request.form.get("thread_id", type=int)
        from . import comm
        if not thread_id or not comm.thread_access(thread_id, member["kind"], member["id"]):
            abort(403)
        choices = prefs(member["kind"], member["id"])
        if not (choices["typing"] and choices["online"]):
            return jsonify({"ok": False})
        presence.touch(key(member))
        presence.typing(thread_id, key(member), member["name"].split()[0])
        return jsonify({"ok": True})
