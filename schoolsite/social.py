"""Shared social helpers: the signed-in member across portals, privacy preferences and
who may see whom. Presence itself lives in presence.py."""
import datetime
import json
import time

from flask import abort, flash, jsonify, redirect, render_template, request, url_for

from . import db, presence, security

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


def can_message(viewer, target_kind, target):
    """Whether the signed-in pupil may start a conversation with this person."""
    if viewer["role"] != "student":
        return True
    if target_kind == "staff":
        return True
    if not target or target["role"] != "student" or target["id"] == viewer["id"]:
        return False
    mine = prefs("account", viewer["id"])
    theirs = prefs("account", target["id"])
    if (mine["chat"] == "class" or theirs["chat"] == "class") and viewer["class_id"] != target["class_id"]:
        return False
    return True


def alert_count(member):
    row = db.one("""SELECT COUNT(*) AS n FROM social_notifications
                    WHERE member_kind=? AND member_id=? AND seen=0""",
                 (member["kind"], member["id"]))
    return row["n"] if row else 0


def notify(member_kind, member_id, kind, text, url=""):
    db.execute("""INSERT INTO social_notifications(member_kind,member_id,kind,text,url)
                  VALUES(?,?,?,?,?)""", (member_kind, member_id, kind, text[:240], url[:240]))


def _back():
    from urllib.parse import urlparse
    ref = request.referrer or ""
    parsed = urlparse(ref)
    root = request.url_root.rstrip("/")
    if parsed.scheme in ("http", "https") and f"{parsed.scheme}://{parsed.netloc}" == root:
        return redirect(ref)
    return redirect(url_for("home"))


def register(app):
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
        return jsonify({"online": online_for(member), "alerts": alert_count(member),
                        "unread": comm.unread_total(member["kind"], member["id"])})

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
