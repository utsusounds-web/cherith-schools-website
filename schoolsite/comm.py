"""Communication & Media Centre.

One module for messages, calls, meetings, virtual classrooms, live events,
the media library and communication history. Staff use /admin/comm; families
use /family. Every action checks who the member is and which class or thread
they belong to.
"""
import datetime
import json
import re
import secrets
import time
from pathlib import Path

from flask import (abort, current_app, flash, jsonify, redirect, render_template, request,
                   send_file, session, url_for)

from . import comm_media, db, forms, providers, security, settings, social, workflow

STAFF_ROLES = ("owner", "admissions", "teacher")
CALL_RING_SECONDS = 120
FAMILY_HOURS = 8
PASSWORD_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
THREAD_KINDS = {"direct": "Direct message", "group": "Group conversation", "class": "Class group"}


# ---------------------------------------------------------------- small helpers
def now():
    return datetime.datetime.now().replace(microsecond=0)


def now_iso():
    return now().isoformat(" ")


def parse_dt(value):
    value = (value or "").strip()
    if not value:
        return None
    try:
        return datetime.datetime.fromisoformat(value.replace("Z", "+00:00").replace("T", " "))
    except ValueError:
        return None


def fmt_dt(value, short=False):
    dt = parse_dt(value) if isinstance(value, str) else value
    if not dt:
        return "—"
    if dt.tzinfo:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt.strftime("%d %b, %H:%M" if short else "%d %b %Y, %H:%M")


def fmt_day(value):
    dt = parse_dt(value) if isinstance(value, str) else value
    return dt.strftime("%A %d %B %Y") if dt else "—"


def duration_text(start, end=None):
    a = parse_dt(start) if isinstance(start, str) else start
    b = parse_dt(end) if isinstance(end, str) else (end or now())
    if not a or not b:
        return "—"
    seconds = max(0, int((b - a).total_seconds()))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return (f"{hours}h {minutes}m" if hours else f"{minutes}m {secs}s" if minutes else f"{secs}s")


def human_size(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return "0 B"


def staff():
    return security.current_admin()


def member(kind, mid):
    return {"kind": kind, "id": int(mid)}


def staff_key(me=None):
    me = me or staff()
    return "staff", me["id"]


def account_key(acc):
    return "account", acc["id"]


def member_name(kind, mid):
    if kind == "staff":
        row = db.one("SELECT username FROM admins WHERE id=?", (mid,))
        return row["username"] if row else "Staff"
    if kind == "account":
        row = db.one("SELECT display_name FROM comm_accounts WHERE id=?", (mid,))
        return row["display_name"] if row else "Family"
    return "Guest"


def class_ids_for_staff(me):
    if me["role"] in ("owner", "admissions"):
        return None
    return {r["class_id"] for r in db.query(
        "SELECT DISTINCT class_id FROM class_subjects WHERE teacher_id=?", (me["id"],))}


def class_names():
    return {r["id"]: r["name"] for r in db.query("SELECT id, name FROM classes ORDER BY sort, name")}


def class_name(class_id):
    row = db.one("SELECT name FROM classes WHERE id=?", (class_id,)) if class_id else None
    return row["name"] if row else ""


def me_staff_id():
    me = security.current_admin()
    return me["id"] if me else None


def family_unread():
    acc = portal_account(required=False)
    return unread_total("account", acc["id"]) if acc else 0


def teacher_class_ids(admin_id):
    return {r["class_id"] for r in db.query(
        "SELECT DISTINCT class_id FROM class_subjects WHERE teacher_id=?", (admin_id,))}


def can_manage_class(me, class_id):
    if me["role"] in ("owner", "admissions"):
        return True
    return int(class_id or 0) in teacher_class_ids(me["id"])


def staff_options(me):
    """People this staff member may message in the Communication Centre."""
    staff_rows = db.query("SELECT id, username, role FROM admins WHERE id<>? ORDER BY username", (me["id"],))
    allowed = class_ids_for_staff(me)
    sql = """SELECT ca.id, ca.role, ca.display_name, ca.student_id, s.name AS child, s.admission_no,
                    s.class_id, c.name AS class_name
             FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
             JOIN classes c ON c.id=s.class_id WHERE ca.active=1 AND s.active=1"""
    args = []
    if allowed is not None:
        if not allowed:
            accounts = []
        else:
            sql += " AND s.class_id IN (" + ",".join("?" for _ in allowed) + ")"
            accounts = db.query(sql + " ORDER BY c.sort, c.name, ca.role, ca.display_name", tuple(allowed))
    else:
        accounts = db.query(sql + " ORDER BY c.sort, c.name, ca.role, ca.display_name")
    return {"staff": staff_rows, "accounts": accounts}


def parse_member(value):
    try:
        kind, raw = value.split(":", 1)
        if kind in ("staff", "account"):
            return kind, int(raw)
    except (ValueError, AttributeError):
        pass
    return None


def display_options(options):
    rows = [("staff:" + str(r["id"]), f"{r['username']} — staff") for r in options["staff"]]
    rows += [("account:" + str(r["id"]),
              f"{r['display_name']} — {'parent' if r['role'] == 'parent' else 'student'} of {r['child']} ({r['class_name']})")
             for r in options["accounts"]]
    return rows


def thread_rows_for(kind, mid):
    return db.query("""SELECT t.*, m.can_post, m.muted FROM comm_threads t JOIN comm_members m ON m.thread_id=t.id
                       WHERE m.member_kind=? AND m.member_id=? AND t.archived=0 AND m.accepted=1
                       ORDER BY t.last_at DESC, t.id DESC LIMIT 100""", (kind, mid))



def thread_members(tid):
    rows = db.query("""SELECT m.*,
        CASE m.member_kind WHEN 'staff' THEN a.username ELSE ca.display_name END AS name,
        ca.role AS account_role, ca.student_id, s.name AS child, s.class_id, c.name AS class_name
        FROM comm_members m
        LEFT JOIN admins a ON m.member_kind='staff' AND a.id=m.member_id
        LEFT JOIN comm_accounts ca ON m.member_kind='account' AND ca.id=m.member_id
        LEFT JOIN students s ON s.id=ca.student_id LEFT JOIN classes c ON c.id=s.class_id
        WHERE m.thread_id=? ORDER BY m.member_kind, name""", (tid,))
    return rows


def thread_label(thread, members=None, me_kind=None, me_id=None):
    if thread["kind"] == "class":
        row = db.one("SELECT name FROM classes WHERE id=?", (thread["class_id"],)) if thread["class_id"] else None
        return (row["name"] + " class group") if row else (thread["title"] or "Class group")
    if thread["kind"] == "group":
        return thread["title"] or "Group conversation"
    members = members if members is not None else thread_members(thread["id"])
    others = [m["name"] for m in members if not (m["member_kind"] == me_kind and m["member_id"] == me_id)]
    return ", ".join(others[:3]) + (" and others" if len(others) > 3 else "") if others else "Private conversation"


def thread_access(tid, kind, mid):
    row = db.one("""SELECT t.*, m.can_post, m.muted, m.accepted FROM comm_threads t JOIN comm_members m ON m.thread_id=t.id
                    WHERE t.id=? AND m.member_kind=? AND m.member_id=?""", (tid, kind, mid))
    return row


def last_read(tid, kind, mid):
    row = db.one("SELECT last_id FROM comm_reads WHERE thread_id=? AND member_kind=? AND member_id=?",
                 (tid, kind, mid))
    return row["last_id"] if row else 0


def mark_read(tid, kind, mid):
    last = db.one("SELECT COALESCE(MAX(id),0) AS n FROM comm_messages WHERE thread_id=? AND deleted=0", (tid,))["n"]
    db.execute("""INSERT INTO comm_reads(thread_id,member_kind,member_id,last_id) VALUES(?,?,?,?)
                  ON CONFLICT(thread_id,member_kind,member_id) DO UPDATE SET last_id=excluded.last_id""",
               (tid, kind, mid, last))


def unread_for_thread(tid, kind, mid):
    row = db.one("""SELECT COUNT(*) AS n FROM comm_messages m
                    LEFT JOIN comm_reads r ON r.thread_id=m.thread_id AND r.member_kind=? AND r.member_id=?
                    WHERE m.thread_id=? AND m.deleted=0 AND m.id>COALESCE(r.last_id,0)
                    AND NOT (m.sender_kind=? AND m.sender_id=?)""", (kind, mid, tid, kind, mid))
    return row["n"] if row else 0


def unread_total(kind, mid):
    row = db.one("""SELECT COUNT(*) AS n FROM comm_messages m
                    JOIN comm_members mm ON mm.thread_id=m.thread_id AND mm.member_kind=? AND mm.member_id=?
                    LEFT JOIN comm_reads r ON r.thread_id=m.thread_id AND r.member_kind=? AND r.member_id=?
                    WHERE m.deleted=0 AND m.id>COALESCE(r.last_id,0) AND mm.muted=0 AND mm.accepted=1
                    AND NOT (m.sender_kind=? AND m.sender_id=?)""", (kind, mid, kind, mid, kind, mid))
    return row["n"] if row else 0


def message_preview(tid, limit=1):
    row = db.one("SELECT body, sender_name, created FROM comm_messages WHERE thread_id=? AND deleted=0 ORDER BY id DESC LIMIT 1", (tid,))
    if not row:
        return {"text": "No messages yet", "at": "", "sender": ""}
    text = row["body"].replace("\n", " ").strip()
    return {"text": (text[:90] + "…") if len(text) > 90 else (text or "Attachment"),
            "at": row["created"], "sender": row["sender_name"]}


def thread_cards(rows, kind, mid):
    out = []
    for t in rows:
        members = thread_members(t["id"])
        out.append({"row": t, "label": thread_label(t, members, kind, mid),
                    "members": members, "unread": unread_for_thread(t["id"], kind, mid),
                    "last": message_preview(t["id"])})
    return out


def find_direct(kind1, id1, kind2, id2):
    return db.one("""SELECT t.id FROM comm_threads t
        WHERE t.kind='direct' AND (SELECT COUNT(*) FROM comm_members WHERE thread_id=t.id)=2
        AND EXISTS(SELECT 1 FROM comm_members WHERE thread_id=t.id AND member_kind=? AND member_id=?)
        AND EXISTS(SELECT 1 FROM comm_members WHERE thread_id=t.id AND member_kind=? AND member_id=?)
        LIMIT 1""", (kind1, id1, kind2, id2))


def create_thread(kind, title, class_id, members, creator_kind, creator_id):
    tid = db.execute("""INSERT INTO comm_threads(kind,title,class_id,created_by_kind,created_by_id,last_at)
                        VALUES(?,?,?,?,?,?)""", (kind, title or None, class_id, creator_kind, creator_id, now_iso()))
    seen = set()
    for mk, mi, can_post in members:
        if (mk, mi) in seen:
            continue
        seen.add((mk, mi))
        db.execute("INSERT OR IGNORE INTO comm_members(thread_id,member_kind,member_id,can_post) VALUES(?,?,?,?)",
                   (tid, mk, mi, 1 if can_post else 0))
    return tid


def class_accounts(class_id):
    return db.query("""SELECT ca.* FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                       WHERE s.class_id=? AND s.active=1 AND ca.active=1""", (class_id,))


def class_teachers(class_id):
    return db.query("""SELECT DISTINCT a.id, a.username FROM class_subjects cs JOIN admins a ON a.id=cs.teacher_id
                       WHERE cs.class_id=?""", (class_id,))


def ensure_class_thread(class_id, creator_kind="staff", creator_id=0):
    existing = db.one("SELECT * FROM comm_threads WHERE kind='class' AND class_id=? LIMIT 1", (class_id,))
    cls = db.one("SELECT name FROM classes WHERE id=?", (class_id,))
    if not cls:
        return None
    if existing:
        tid = existing["id"]
    else:
        tid = create_thread("class", (cls["name"] + " class group"), class_id,
                            [(creator_kind, creator_id, 1)] if creator_id else [], creator_kind, creator_id)
    for row in class_teachers(class_id):
        db.execute("INSERT OR IGNORE INTO comm_members(thread_id,member_kind,member_id,can_post) VALUES(?,?,?,1)",
                   (tid, "staff", row["id"]))
    for row in class_accounts(class_id):
        db.execute("INSERT OR IGNORE INTO comm_members(thread_id,member_kind,member_id,can_post) VALUES(?,?,?,1)",
                   (tid, "account", row["id"]))
    db.execute("UPDATE comm_threads SET archived=0 WHERE id=?", (tid,))
    return tid


def save_attachment(file, *, title, class_id, visibility, uploader_kind, uploader_id):
    meta = comm_media.save(file)
    mid = db.execute("""INSERT INTO comm_media(title,description,filename,thumb,mime,size,kind,folder_id,
                        class_id,event_date,visibility,uploaded_by_kind,uploaded_by_id,created)
                        VALUES(?,?,?,?,?,?,?,NULL,?,NULL,?,?,?,?)""",
                     (title[:160], "", meta["filename"], meta["thumb"], meta["mime"], meta["size"], meta["kind"],
                      class_id, visibility, uploader_kind, uploader_id, now_iso()))
    return mid


def insert_message(tid, sender_kind, sender_id, sender_name, body, media_id=None, reply_to=None):
    mid = db.execute("""INSERT INTO comm_messages(thread_id,sender_kind,sender_id,sender_name,body,media_id,reply_to,created)
                        VALUES(?,?,?,?,?,?,?,?)""",
                     (tid, sender_kind, sender_id, sender_name, body, media_id, reply_to, now_iso()))
    db.execute("UPDATE comm_threads SET last_at=? WHERE id=?", (now_iso(), tid))
    mark_read(tid, sender_kind, sender_id)
    notify_mentions(tid, mid, sender_kind, sender_id, sender_name, body)
    return mid


REACTIONS = ("like", "love", "haha", "wow", "sad", "angry")


def valid_reply(tid, message_id):
    if not message_id:
        return None
    row = db.one("SELECT id FROM comm_messages WHERE id=? AND thread_id=? AND deleted=0", (message_id, tid))
    return message_id if row else None


def seen_max(tid, kind, mid):
    """Highest message id that every other member who shares read receipts has seen."""
    ids = []
    for m in thread_members(tid):
        if m["member_kind"] == kind and m["member_id"] == mid:
            continue
        if not social.prefs(m["member_kind"], m["member_id"])["receipts"]:
            continue
        ids.append(last_read(tid, m["member_kind"], m["member_id"]))
    return min(ids) if ids else 0


def thread_version(tid):
    row = db.one("""SELECT
        (SELECT COALESCE(MAX(id),0) FROM comm_messages WHERE thread_id=?) AS m,
        (SELECT COUNT(*) FROM comm_reactions r JOIN comm_messages x ON x.id=r.message_id
         WHERE x.thread_id=?) AS r,
        (SELECT COUNT(*) FROM comm_messages WHERE thread_id=? AND (edited IS NOT NULL OR deleted=1)) AS e""",
                 (tid, tid, tid))
    return f"{row['m']}:{row['r']}:{row['e']}"


def message_cards(tid, kind, mid):
    rows = db.query("""SELECT m.*, md.kind AS media_kind, md.title AS media_title, md.size AS media_size,
                       rm.sender_name AS reply_name, rm.body AS reply_body
                       FROM comm_messages m LEFT JOIN comm_media md ON md.id=m.media_id
                       LEFT JOIN comm_messages rm ON rm.id=m.reply_to
                       WHERE m.thread_id=? AND m.deleted=0 ORDER BY m.id""", (tid,))
    counts, mine = {}, {}
    for r in db.query("""SELECT r.message_id, r.reaction, r.member_kind, r.member_id
                         FROM comm_reactions r JOIN comm_messages m ON m.id=r.message_id
                         WHERE m.thread_id=?""", (tid,)):
        bucket = counts.setdefault(r["message_id"], {})
        bucket[r["reaction"]] = bucket.get(r["reaction"], 0) + 1
        if r["member_kind"] == kind and r["member_id"] == mid:
            mine[r["message_id"]] = r["reaction"]
    seen_at = seen_max(tid, kind, mid)
    thread = thread_access(tid, kind, mid)
    out = []
    for row in rows:
        d = dict(row)
        d["reactions"] = [{"reaction": k, "count": v} for k, v in (counts.get(row["id"]) or {}).items()]
        d["mine"] = mine.get(row["id"], "")
        d["seen"] = seen_at >= row["id"]
        d["pinned"] = bool(thread and thread["pinned_msg"] == row["id"])
        d["reply"] = ({"name": row["reply_name"], "body": (row["reply_body"] or "")[:120]}
                      if row["reply_to"] else None)
        out.append(d)
    return out


def toggle_reaction(message_id, kind, mid, reaction):
    row = db.one("SELECT reaction FROM comm_reactions WHERE message_id=? AND member_kind=? AND member_id=?",
                 (message_id, kind, mid))
    if row and row["reaction"] == reaction:
        db.execute("DELETE FROM comm_reactions WHERE message_id=? AND member_kind=? AND member_id=?",
                   (message_id, kind, mid))
        mine = ""
    elif row:
        db.execute("UPDATE comm_reactions SET reaction=? WHERE message_id=? AND member_kind=? AND member_id=?",
                   (reaction, message_id, kind, mid))
        mine = reaction
    else:
        db.execute("INSERT INTO comm_reactions(message_id,member_kind,member_id,reaction) VALUES(?,?,?,?)",
                   (message_id, kind, mid, reaction))
        mine = reaction
    counts = {r["reaction"]: r["n"] for r in db.query(
        "SELECT reaction, COUNT(*) AS n FROM comm_reactions WHERE message_id=? GROUP BY reaction",
        (message_id,))}
    return counts, mine


def typing_names_for(tid, kind, mid):
    from . import presence
    keys = {f"{m['member_kind']}:{m['member_id']}" for m in thread_members(tid)
            if not (m["member_kind"] == kind and m["member_id"] == mid)}
    return presence.typing_names(tid, keys)


def notify_mentions(tid, message_id, sender_kind, sender_id, sender_name, body):
    if not body or "@" not in body:
        return
    lowered = body.lower()
    for m in thread_members(tid):
        if m["member_kind"] == sender_kind and m["member_id"] == sender_id:
            continue
        name = (m["name"] or "").strip()
        if not name or ("@" + name.lower()) not in lowered:
            continue
        db.execute("INSERT OR IGNORE INTO comm_mentions(message_id,member_kind,member_id) VALUES(?,?,?)",
                   (message_id, m["member_kind"], m["member_id"]))
        social.notify(m["member_kind"], m["member_id"], "mention",
                      f"{sender_name} mentioned you in a chat")


def thread_visibility(thread, members):
    if thread["class_id"]:
        return "class"
    if any(m["member_kind"] == "account" for m in members):
        return "family"
    return "staff"


# ---------------------------------------------------------------- sessions
def new_guest_token():
    token = secrets.token_urlsafe(24)
    return token, hashlib_sha256(token)


def hashlib_sha256(value):
    import hashlib
    return hashlib.sha256(value.encode()).hexdigest()


def cleanup_ringing():
    cutoff = (now() - datetime.timedelta(seconds=CALL_RING_SECONDS)).isoformat(" ")
    rows = db.query("""SELECT c.id, c.session_id FROM comm_calls c JOIN comm_sessions s ON s.id=c.session_id
                       WHERE c.status='ringing' AND c.created<?""", (cutoff,))
    for row in rows:
        db.execute("UPDATE comm_calls SET status='missed', ended=? WHERE id=?", (now_iso(), row["id"]))
        db.execute("UPDATE comm_sessions SET status='ended', ended_at=COALESCE(ended_at,?) WHERE id=?",
                   (now_iso(), row["session_id"]))
        db.execute("UPDATE comm_attendance SET status='left', left=COALESCE(left,?) WHERE session_id=? AND status='joined'",
                   (now_iso(), row["session_id"]))


def retire_old_history():
    try:
        days = int(settings.all().get("comm_history_days") or 0)
    except (TypeError, ValueError):
        days = 0
    if days > 0:
        cutoff = (now() - datetime.timedelta(days=days)).isoformat(" ")
        db.execute("UPDATE comm_threads SET archived=1 WHERE archived=0 AND last_at<?", (cutoff,))


def incoming_calls(kind, mid):
    cleanup_ringing()
    rows = db.query("""SELECT c.*, s.room FROM comm_calls c JOIN comm_sessions s ON s.id=c.session_id
                       WHERE c.callee_kind=? AND c.callee_id=? AND c.status='ringing' AND s.status='ringing'
                       ORDER BY c.id DESC""", (kind, mid))
    prefix = "comm" if kind == "staff" else "family"
    return [{"session_id": r["session_id"], "caller": r["caller_name"], "created": fmt_dt(r["created"], True),
             "accept": url_for(f"{prefix}_call_answer", sid=r["session_id"]),
             "decline": url_for(f"{prefix}_call_decline", sid=r["session_id"])} for r in rows]


def create_session(kind, title, description, host_kind, host_id, host_name, starts, minutes, *,
                   class_id=None, access="invite", waiting=False, allow_chat=True, allow_screen=True):
    sid = db.execute("""INSERT INTO comm_sessions(kind,title,description,host_kind,host_id,host_name,room,
                        class_id,starts_at,duration_min,status,access,waiting_room,allow_chat,allow_screen,created)
                        VALUES(?,?,?,?,?,?,?,?,?,?,'scheduled',?,?,?,?,?)""",
                     (kind, title, description, host_kind, host_id, host_name, providers.new_room(),
                      class_id, starts.isoformat(" ") if isinstance(starts, datetime.datetime) else starts,
                      minutes, access, 1 if waiting else 0, 1 if allow_chat else 0, 1 if allow_screen else 0,
                      now_iso()))
    attendance_join(sid, host_kind, host_id, host_name, "host", status="invited", joined=False)
    return sid


def start_call(caller_kind, caller_id, caller_name, callee_kind, callee_id, callee_name):
    sid = db.execute("""INSERT INTO comm_sessions(kind,title,description,host_kind,host_id,host_name,room,
                        starts_at,duration_min,status,access,waiting_room,allow_chat,allow_screen,created)
                        VALUES('call',?,?,?,?,?,?,?,60,'ringing','invite',0,1,1,?)""",
                     ("Call with " + callee_name, "", caller_kind, caller_id, caller_name, providers.new_room(),
                      now_iso(), now_iso()))
    db.execute("""INSERT INTO comm_calls(session_id,caller_kind,caller_id,caller_name,callee_kind,callee_id,
                  callee_name,status,created) VALUES(?,?,?,?,?,?,?,'ringing',?)""",
               (sid, caller_kind, caller_id, caller_name, callee_kind, callee_id, callee_name, now_iso()))
    attendance_join(sid, caller_kind, caller_id, caller_name, "host", status="invited", joined=False)
    attendance_invite(sid, callee_kind, callee_id, callee_name, "participant", f"{caller_kind}:{caller_id}")
    return sid


def call_own(sid, kind, mid):
    row = db.one("""SELECT s.*, c.id AS call_id, c.status AS call_status, c.caller_kind, c.caller_id,
                    c.caller_name, c.callee_kind, c.callee_id, c.callee_name, c.created AS call_created,
                    c.answered FROM comm_sessions s JOIN comm_calls c ON c.session_id=s.id
                    WHERE s.id=? AND s.kind='call'""", (sid,))
    if not row or not (is_host(row, kind, mid) or
                       (row["callee_kind"] == kind and row["callee_id"] == mid) or
                       db.one("SELECT 1 FROM comm_attendance WHERE session_id=? AND member_kind=? AND member_id=?",
                              (sid, kind, mid))):
        abort(404)
    return row


def call_access(row, kind, mid):
    return (is_host(row, kind, mid) or (row["callee_kind"] == kind and row["callee_id"] == mid) or
            bool(db.one("SELECT 1 FROM comm_attendance WHERE session_id=? AND member_kind=? AND member_id=?",
                        (row["id"], kind, mid))))


def answer_call(row, kind, mid, name):
    db.execute("UPDATE comm_calls SET status='answered', answered=? WHERE session_id=? AND status='ringing'",
               (now_iso(), row["id"]))
    db.execute("UPDATE comm_sessions SET status='live', started_at=COALESCE(started_at,?) WHERE id=?",
               (now_iso(), row["id"]))
    attendance_join(row["id"], kind, mid, name, "participant")
    security.audit("Answered a call", f"session/{row['id']}")


def decline_call(row, kind, mid):
    db.execute("UPDATE comm_calls SET status='declined', ended=? WHERE session_id=? AND status='ringing'",
               (now_iso(), row["id"]))
    db.execute("UPDATE comm_sessions SET status='ended', ended_at=? WHERE id=?", (now_iso(), row["id"]))
    db.execute("UPDATE comm_attendance SET status='declined' WHERE session_id=? AND member_kind=? AND member_id=?",
               (row["id"], kind, mid))
    security.audit("Declined a call", f"session/{row['id']}")


def end_call(row, kind, mid):
    if row["call_status"] == "ringing":
        db.execute("UPDATE comm_calls SET status='missed', ended=? WHERE session_id=?", (now_iso(), row["id"]))
    else:
        db.execute("UPDATE comm_calls SET status='completed', ended=? WHERE session_id=? AND status<>'declined'",
                   (now_iso(), row["id"]))
    db.execute("UPDATE comm_sessions SET status='ended', ended_at=? WHERE id=?", (now_iso(), row["id"]))
    db.execute("UPDATE comm_attendance SET status='left', left=COALESCE(left,?) WHERE session_id=? AND status='joined'",
               (now_iso(), row["id"]))
    security.audit("Ended a call", f"session/{row['id']}")


def session_own(sid):
    row = db.one("SELECT * FROM comm_sessions WHERE id=? AND kind<>'call'", (sid,))
    if not row:
        abort(404)
    return row


def is_host(row, kind, mid):
    return row["host_kind"] == kind and int(row["host_id"]) == int(mid)


def manage_session(row, kind, mid):
    if is_host(row, kind, mid):
        return True
    if kind == "staff":
        me = db.one("SELECT role FROM admins WHERE id=?", (mid,))
        if me and me["role"] == "owner":
            return True
        if me and me["role"] == "admissions" and row["kind"] == "live":
            return True
    return False


def session_access(row, kind, mid):
    if row["kind"] == "call":
        return False
    if is_host(row, kind, mid):
        return True
    if kind == "staff":
        me = db.one("SELECT role FROM admins WHERE id=?", (mid,))
        if me and me["role"] == "owner":
            return True
        if db.one("SELECT 1 FROM comm_attendance WHERE session_id=? AND member_kind='staff' AND member_id=?",
                  (row["id"], mid)):
            return True
        if row["kind"] == "live" and row["access"] == "school":
            return bool(me)
        if row["kind"] == "class" and row["class_id"]:
            return bool(db.one("""SELECT 1 FROM class_subjects WHERE class_id=? AND teacher_id=? LIMIT 1""",
                               (row["class_id"], mid)))
        return False
    acc = db.one("""SELECT ca.*, s.class_id, s.active AS student_active, s.alumni_year FROM comm_accounts ca
                    LEFT JOIN students s ON s.id=ca.student_id WHERE ca.id=? AND ca.active=1""", (mid,))
    # Pupils must be current (or alumni); parents are judged by their linked
    # child, teachers by invitation. Unlinked accounts can still join a
    # session they were personally invited to, but get no whole-class access.
    linked_ok = bool(acc and (acc["student_active"] or acc["alumni_year"] or acc["role"] in ("parent", "teacher")))
    if not acc:
        return False
    if not linked_ok:
        return db.one("SELECT 1 FROM comm_attendance WHERE session_id=? AND member_kind='account' AND member_id=?",
                      (row["id"], mid)) is not None
    if db.one("SELECT 1 FROM comm_attendance WHERE session_id=? AND member_kind='account' AND member_id=?",
              (row["id"], mid)):
        return True
    if row["kind"] == "live" and row["access"] == "school":
        return True
    if row["kind"] == "class" and row["class_id"] == acc["class_id"]:
        return True
    return False


def _notify_session_invite(sid, account_id):
    """Tell an invited pupil/parent about a scheduled session straight away:
    an in-portal alert plus an email with the title, date/time and join link.
    Never raises — inviting must not fail because notification did."""
    try:
        sess = db.one("SELECT * FROM comm_sessions WHERE id=?", (sid,))
        if not sess or sess["kind"] not in ("meeting", "class", "live"):
            return
        acc = db.one("SELECT * FROM comm_accounts WHERE id=? AND active=1", (account_id,))
        if not acc:
            return
        endpoint = "family_session" if acc["role"] == "parent" else "student_session"
        path = url_for(endpoint, sid=sid)
        when = fmt_dt(sess["starts_at"]) if sess["starts_at"] else "the scheduled time"
        label = session_label(sess)
        social.notify("account", account_id, "session",
                      f"Invitation: {sess['title']} ({label}) at {when}. Open Classes & meetings to join.", path)
        if acc["email"]:
            try:
                link = url_for(endpoint, sid=sid, _external=True)
            except Exception:
                link = path
            c = db.conn()
            with c:
                workflow.enqueue(c, acc["email"], f"{sess['title']} — {label} invitation",
                                 f"You are invited to: {sess['title']}\n"
                                 f"Type: {label}\n"
                                 f"When: {when} ({sess['duration_min']} minutes)\n"
                                 f"Hosted by: {sess['host_name']}\n\n"
                                 f"At that time, sign in to the school portal and open "
                                 f"Classes & meetings to join:\n{link}\n\n"
                                 f"If you did not expect this, you can ignore this email.")
    except Exception:
        pass


def attendance_invite(sid, kind, mid, name, role="participant", invited_by="", status="invited"):
    row = db.one("""SELECT * FROM comm_attendance WHERE session_id=? AND member_kind=? AND member_id=?
                    ORDER BY id LIMIT 1""", (sid, kind, mid))
    if row:
        db.execute("UPDATE comm_attendance SET role=?, display_name=?, status=?, invited_by=? WHERE id=?",
                   (role, name, status, invited_by, row["id"]))
        return row["id"]
    new_id = db.execute("""INSERT INTO comm_attendance(session_id,role,member_kind,member_id,display_name,status,
                         invited_by) VALUES(?,?,?,?,?,?,?)""", (sid, role, kind, mid, name, status, invited_by))
    if kind == "account":
        _notify_session_invite(sid, mid)
    return new_id


def attendance_join(sid, kind, mid, name, role=None, status="joined", joined=True):
    row = db.one("""SELECT * FROM comm_attendance WHERE session_id=? AND member_kind=? AND member_id=?
                    ORDER BY id LIMIT 1""", (sid, kind, mid))
    if row:
        db.execute("""UPDATE comm_attendance SET status=?, joined=COALESCE(joined,?), last_seen=?,
                      display_name=?, role=? WHERE id=?""",
                   (status, now_iso() if joined else None, now_iso(), name, role or row["role"], row["id"]))
        return row["id"]
    return db.execute("""INSERT INTO comm_attendance(session_id,role,member_kind,member_id,display_name,status,
                         joined,last_seen) VALUES(?,?,?,?,?,?,?,?)""",
                      (sid, role or "participant", kind, mid, name, status,
                       now_iso() if joined else None, now_iso()))


def attendance_role(sid, kind, mid):
    row = db.one("""SELECT role FROM comm_attendance WHERE session_id=? AND member_kind=? AND member_id=?
                    ORDER BY id DESC LIMIT 1""", (sid, kind, mid))
    return row["role"] if row else None


def invite_staff(sid, kind, mid, role="host"):
    name = member_name(kind, mid)
    attendance_invite(sid, kind, mid, name, role, "system")


def session_participants(sid):
    rows = db.query("SELECT * FROM comm_attendance WHERE session_id=? ORDER BY CASE role WHEN 'host' THEN 0 "
                    "WHEN 'presenter' THEN 1 ELSE 2 END, display_name", (sid,))
    out = []
    for r in rows:
        d = dict(r)
        if r["joined"]:
            end = r["left"] or r["last_seen"] or now_iso()
            d["time_text"] = duration_text(r["joined"], end)
        else:
            d["time_text"] = "—"
        out.append(d)
    return out


def live_viewers(sid):
    return db.one("SELECT COUNT(*) AS n FROM comm_attendance WHERE session_id=? AND status='joined'", (sid,))["n"]


def start_session(row):
    db.execute("UPDATE comm_sessions SET status='live', started_at=COALESCE(started_at,?) WHERE id=?",
               (now_iso(), row["id"]))
    db.execute("""UPDATE comm_attendance SET status='joined', joined=COALESCE(joined,?), last_seen=?
                  WHERE session_id=? AND role='host'""", (now_iso(), now_iso(), row["id"]))


def end_session(row):
    db.execute("UPDATE comm_sessions SET status='ended', ended_at=? WHERE id=?", (now_iso(), row["id"]))
    db.execute("""UPDATE comm_attendance SET status='left', left=COALESCE(left,?)
                  WHERE session_id=? AND status='joined'""", (now_iso(), row["id"]))


def session_label(row):
    return {"call": "Call", "meeting": "Meeting", "class": "Virtual class", "live": "Live event"}.get(row["kind"], "Session")


def render_session_page(row, kind, mid, layout):
    host = is_host(row, kind, mid)
    can_manage = manage_session(row, kind, mid)
    participants = session_participants(row["id"])
    materials = []
    if row["kind"] == "class" and row["class_id"]:
        materials = db.query("""SELECT * FROM comm_media WHERE class_id=? AND archived=0
                                ORDER BY created DESC LIMIT 30""", (row["class_id"],))
    guest_link = session.pop("comm_guest_link", "") if layout == "admin" else ""
    me = staff()
    return render_template("admin/comm_session.html", session=row, host=host, can_manage=can_manage,
                           participants=participants, materials=materials, guest_link=guest_link,
                           options=display_options(staff_options(me)) if can_manage else [],
                           label=session_label(row), live_count=live_viewers(row["id"]),
                           server=providers.config())


# ---------------------------------------------------------------- media visibility
def media_scope(kind, mid):
    if kind == "staff":
        return None, None
    acc = db.one("""SELECT ca.*, s.class_id FROM comm_accounts ca LEFT JOIN students s ON s.id=ca.student_id
                    WHERE ca.id=? AND ca.active=1""", (mid,))
    return (acc["class_id"] if acc else -1), acc


def media_visible(row, kind, mid):
    if not row:
        return False
    if kind == "staff":
        return True
    if row["archived"]:
        return False
    class_id, acc = media_scope(kind, mid)
    if not acc:
        return False
    return row["visibility"] == "family" or (row["visibility"] == "class" and row["class_id"] == class_id)


def visible_media(kind, mid, limit=60):
    if kind == "staff":
        return db.query("""SELECT md.*, f.name AS folder_name, c.name AS class_name, sub.name AS subject_name FROM comm_media md
                           LEFT JOIN comm_folders f ON f.id=md.folder_id LEFT JOIN classes c ON c.id=md.class_id
                           LEFT JOIN subjects sub ON sub.id=md.subject_id
                           WHERE md.archived=0 ORDER BY md.created DESC LIMIT ?""", (limit,))
    class_id, acc = media_scope(kind, mid)
    if not acc:
        return []
    return db.query("""SELECT md.*, f.name AS folder_name, c.name AS class_name, sub.name AS subject_name FROM comm_media md
                       LEFT JOIN comm_folders f ON f.id=md.folder_id LEFT JOIN classes c ON c.id=md.class_id
                       LEFT JOIN subjects sub ON sub.id=md.subject_id
                       WHERE md.archived=0 AND (md.visibility='family' OR (md.visibility='class' AND md.class_id=?))
                       ORDER BY md.created DESC LIMIT ?""", (class_id, limit))


# ---------------------------------------------------------------- staff pages
def register(app):
    def counts():
        me = security.current_admin()
        if not me or me["role"] not in STAFF_ROLES:
            return 0, 0
        unread = unread_total("staff", me["id"])
        missed = db.one("""SELECT COUNT(*) AS n FROM comm_calls c JOIN comm_sessions s ON s.id=c.session_id
                           WHERE c.callee_kind='staff' AND c.callee_id=? AND c.status='missed'
                           AND c.created>=?""", (me["id"], (now() - datetime.timedelta(days=30)).isoformat(" "))) ["n"]
        return unread, missed

    app.jinja_env.globals["comm_counts"] = counts
    app.jinja_env.filters["comm_dt"] = fmt_dt
    app.jinja_env.filters["comm_size"] = human_size
    app.jinja_env.filters["comm_duration"] = duration_text
    app.jinja_env.globals["session_label"] = session_label
    app.jinja_env.globals["comm_class_name"] = class_name
    app.jinja_env.globals["comm_me_id"] = me_staff_id
    app.jinja_env.globals["family_unread"] = family_unread

    def _my_unread():
        member = social.member_now()
        return unread_total(member["kind"], member["id"]) if member else 0
    app.jinja_env.globals["my_unread"] = _my_unread

    @app.errorhandler(PortalAuthRequired)
    def _portal_login(_):
        return redirect(url_for("family_login", next=request.path))

    @app.route("/admin/comm")
    @security.admin_required
    def comm_home():
        me = staff()
        kind, mid = "staff", me["id"]
        cleanup_ringing()
        retire_old_history()
        threads = thread_rows_for(kind, mid)[:5]
        upcoming = db.query("""SELECT s.*, a.status AS my_status, a.role AS my_role FROM comm_sessions s
            JOIN comm_attendance a ON a.session_id=s.id AND a.member_kind=? AND a.member_id=?
            WHERE s.status IN ('scheduled','live') AND s.kind IN ('meeting','class')
            ORDER BY CASE s.status WHEN 'live' THEN 0 ELSE 1 END, s.starts_at LIMIT 6""", (kind, mid))
        live = db.query("""SELECT s.* FROM comm_sessions s WHERE s.kind='live'
                           AND s.status IN ('scheduled','live') ORDER BY s.starts_at LIMIT 4""")
        missed = db.query("""SELECT c.*, s.title, s.started_at, s.ended_at FROM comm_calls c
                             JOIN comm_sessions s ON s.id=c.session_id
                             WHERE c.callee_kind=? AND c.callee_id=? AND c.status='missed'
                             ORDER BY c.created DESC LIMIT 4""", (kind, mid))
        media = visible_media(kind, mid, limit=4)
        incoming = incoming_calls(kind, mid)
        missed_n = db.one("""SELECT COUNT(*) AS n FROM comm_calls WHERE callee_kind=? AND callee_id=?
                             AND status='missed'""", (kind, mid))["n"]
        return render_template("admin/comm_home.html", threads=thread_cards(threads, kind, mid),
                               upcoming=upcoming, live=live, missed=missed, media=media, incoming=incoming,
                               missed_n=missed_n, unread=unread_total(kind, mid),
                               options=display_options(staff_options(me)), server=providers.config())

    # ---------------- messages ----------------
    @app.route("/admin/comm/messages")
    @security.admin_required
    def comm_messages():
        me = staff()
        kind, mid = "staff", me["id"]
        q = request.args.get("q", "").strip()[:120]
        rows = thread_rows_for(kind, mid)
        if q:
            rows = [r for r in rows if q.lower() in (r["title"] or "").lower()
                    or db.one("""SELECT 1 FROM comm_messages WHERE thread_id=? AND deleted=0 AND body LIKE ?
                                 LIMIT 1""", (r["id"], f"%{q}%"))]
        results = []
        if q:
            for m in db.query("""SELECT m.*, t.title, t.kind AS thread_kind, t.class_id FROM comm_messages m
                 JOIN comm_threads t ON t.id=m.thread_id
                 JOIN comm_members mm ON mm.thread_id=t.id AND mm.member_kind=? AND mm.member_id=?
                 WHERE m.deleted=0 AND m.body LIKE ? ORDER BY m.id DESC LIMIT 40""", (kind, mid, f"%{q}%")):
                results.append(m)
        return render_template("admin/comm_messages.html", cards=thread_cards(rows, kind, mid), q=q,
                               results=results, options=display_options(staff_options(me)),
                               online_staff=social.online_staff())

    @app.route("/admin/comm/messages/new", methods=["GET", "POST"])
    @security.admin_required
    def comm_compose():
        me = staff()
        opts = staff_options(me)
        choices = display_options(opts)
        errors = {}
        values = {"kind": "direct", "title": "", "body": request.args.get("to", "")}
        class_rows = db.query("SELECT * FROM classes ORDER BY sort, name")
        if request.method == "POST":
            values.update(kind=request.form.get("kind", "direct"), title=request.form.get("title", "").strip()[:120],
                          body=request.form.get("body", "").replace("\r", "").strip()[:4000],
                          person=request.form.get("person", ""), class_id=request.form.get("class_id", ""),
                          members=request.form.getlist("members"))
            kind = values["kind"] if values["kind"] in THREAD_KINDS else "direct"
            members = []
            if kind == "direct":
                chosen = parse_member(request.form.get("person", ""))
                if not chosen:
                    errors["person"] = "Choose who you are writing to."
                else:
                    members.append((chosen[0], chosen[1], 1))
            elif kind == "group":
                if not values["title"]:
                    errors["title"] = "Give the group a short name."
                for raw in request.form.getlist("members"):
                    chosen = parse_member(raw)
                    if chosen and chosen not in [(m[0], m[1]) for m in members]:
                        members.append((chosen[0], chosen[1], 1))
                if not members:
                    errors["members"] = "Choose at least one person."
            else:
                try:
                    cid = int(request.form.get("class_id", ""))
                except ValueError:
                    cid = 0
                if not db.one("SELECT 1 FROM classes WHERE id=?", (cid,)):
                    errors["class_id"] = "Choose a class."
                elif not can_manage_class(me, cid):
                    errors["class_id"] = "You can only open groups for your own classes."
                elif not values["body"]:
                    errors["body"] = "Write the first message."
            allowed = {(k, i) for k, i in (parse_member(v) for v, _ in choices) if k}
            members = [(k, i, cp) for k, i, cp in members if (k, i) in allowed]
            if kind in ("direct", "group") and not members:
                errors.setdefault("person" if kind == "direct" else "members",
                                  "Choose someone from the approved list.")
            if not errors:
                if kind == "class":
                    tid = ensure_class_thread(cid, "staff", me["id"])
                    class_name = db.one("SELECT name FROM classes WHERE id=?", (cid,))["name"]
                    if not values["title"]:
                        values["title"] = class_name + " class group"
                elif kind == "direct":
                    k, i, _ = members[0]
                    found = find_direct("staff", me["id"], k, i)
                    if found:
                        tid = found["id"]
                    else:
                        tid = create_thread("direct", None, None,
                                            [("staff", me["id"], 1)] + members, "staff", me["id"])
                else:
                    tid = create_thread("group", values["title"], None,
                                        [("staff", me["id"], 1)] + members, "staff", me["id"])
                if values["body"]:
                    insert_message(tid, "staff", me["id"], me["username"], values["body"])
                # Tell account members straight away (parents: family portal;
                # pupils/alumni: pupil portal) so a new conversation is seen.
                for mk, mi, _cp in members:
                    if mk == "account":
                        try:
                            acc = db.one("SELECT role FROM comm_accounts WHERE id=?", (mi,))
                            url = url_for("family_thread", tid=tid) if acc and acc["role"] == "parent" \
                                else url_for("student_thread", tid=tid)
                            social.notify("account", mi, "chat", "The school sent you a message.", url)
                        except Exception:
                            pass
                security.audit("Started a conversation", f"thread/{tid}")
                return redirect(url_for("comm_thread", tid=tid))
        return render_template("admin/comm_compose.html", choices=choices, grouped=opts, errors=errors,
                               values=values, classes=class_rows)

    @app.route("/admin/comm/messages/<int:tid>", methods=["GET", "POST"])
    @security.admin_required
    def comm_thread(tid):
        me = staff()
        kind, mid = "staff", me["id"]
        thread = thread_access(tid, kind, mid)
        if not thread:
            abort(404)
        members = thread_members(tid)
        if request.method == "POST":
            body = request.form.get("body", "").replace("\r", "").strip()[:4000]
            upload = request.files.get("attachment")
            media_id = None
            if upload and upload.filename:
                try:
                    media_id = save_attachment(upload, title=upload.filename, class_id=thread["class_id"],
                                               visibility=thread_visibility(thread, members),
                                               uploader_kind=kind, uploader_id=mid)
                except ValueError as e:
                    flash(str(e), "error")
                    return redirect(url_for("comm_thread", tid=tid))
            if body or media_id:
                insert_message(tid, kind, mid, me["username"], body, media_id,
                               reply_to=valid_reply(tid, request.form.get("reply_to", type=int)))
                security.audit("Sent a message", f"thread/{tid}")
            return redirect(url_for("comm_thread", tid=tid))
        mark_read(tid, kind, mid)
        msgs = message_cards(tid, kind, mid)
        return render_template("admin/comm_thread.html", thread=thread, members=members,
                               label=thread_label(thread, members, kind, mid), msgs=msgs, kind=kind, mid=mid,
                               can_pin=True, pinned=next((m for m in msgs if m["pinned"]), None))

    @app.route("/admin/comm/messages/<int:tid>/archive", methods=["POST"])
    @security.admin_required
    def comm_thread_archive(tid):
        me = staff()
        if not thread_access(tid, "staff", me["id"]):
            abort(404)
        db.execute("UPDATE comm_threads SET archived=1 WHERE id=?", (tid,))
        security.audit("Archived a conversation", f"thread/{tid}")
        flash("Conversation archived. Its history is kept.", "success")
        return redirect(url_for("comm_messages"))

    @app.route("/admin/comm/messages/<int:tid>/poll")
    @security.admin_required
    def comm_thread_poll(tid):
        me = staff()
        if not thread_access(tid, "staff", me["id"]):
            return jsonify({"error": "forbidden"}), 403
        after = request.args.get("after", type=int) or 0
        rows = db.query("""SELECT m.id, m.sender_name, m.sender_kind, m.sender_id, m.body, m.created,
                           m.edited, md.kind AS media_kind, md.title AS media_title,
                           rm.sender_name AS reply_name, rm.body AS reply_body
                           FROM comm_messages m LEFT JOIN comm_media md ON md.id=m.media_id
                           LEFT JOIN comm_messages rm ON rm.id=m.reply_to
                           WHERE m.thread_id=? AND m.id>? AND m.deleted=0 ORDER BY m.id""", (tid, after))
        mark_read(tid, "staff", me["id"])
        return jsonify({"messages": [dict(r) for r in rows], "unread": unread_total("staff", me["id"]),
                        "seen": seen_max(tid, "staff", me["id"]), "version": thread_version(tid),
                        "typing": typing_names_for(tid, "staff", me["id"]),
                        "cards": {str(c["id"]): {"reactions": c["reactions"], "mine": c["mine"],
                                                 "seen": c["seen"]}
                                  for c in message_cards(tid, "staff", me["id"])[-60:]}})

    @app.route("/admin/comm/ping")
    @security.admin_required
    def comm_ping():
        me = staff()
        cleanup_ringing()
        incoming = incoming_calls("staff", me["id"])
        return jsonify({"unread": unread_total("staff", me["id"]),
                        "missed": db.one("""SELECT COUNT(*) AS n FROM comm_calls WHERE callee_kind='staff'
                                             AND callee_id=? AND status='missed'""", (me["id"],))["n"],
                        "incoming": incoming})

    # ---------------- calls and meetings ----------------
    @app.route("/admin/comm/calls", methods=["GET", "POST"])
    @security.admin_required
    def comm_calls():
        me = staff()
        if request.method == "POST":
            action = request.form.get("action", "call")
            if action == "call":
                chosen = parse_member(request.form.get("person", ""))
                allowed = {(k, i) for k, i in (parse_member(v) for v, _ in display_options(staff_options(me))) if k}
                if not chosen or chosen not in allowed:
                    flash("Choose an approved staff member or family account to call.", "error")
                else:
                    sid = start_call("staff", me["id"], me["username"], chosen[0], chosen[1], member_name(*chosen))
                    security.audit("Started a call", f"session/{sid}")
                    return redirect(url_for("comm_call", sid=sid))
            elif action == "meeting":
                title = request.form.get("title", "").strip()[:120]
                starts = request.form.get("starts_at", "").strip()
                try:
                    minutes = max(15, min(240, int(request.form.get("duration", "45") or 45)))
                except ValueError:
                    minutes = 45
                when = parse_dt(starts) or now()
                if not title:
                    flash("Give the meeting a short name.", "error")
                else:
                    sid = create_session("meeting", title, request.form.get("description", "").strip()[:2000],
                                         "staff", me["id"], me["username"], when, minutes,
                                         access="invite", waiting=request.form.get("waiting") == "1")
                    invite_staff(sid, "staff", me["id"])
                    security.audit("Scheduled a meeting", f"session/{sid}")
                    flash("Meeting scheduled. Invite the people who should attend.", "success")
                    return redirect(url_for("comm_session", sid=sid))
        cleanup_ringing()
        kind, mid = "staff", me["id"]
        active = db.query("""SELECT s.*, c.status AS call_status, c.callee_name, c.caller_name, c.caller_kind,
                             c.caller_id, c.callee_kind, c.callee_id
                             FROM comm_sessions s JOIN comm_calls c ON c.session_id=s.id
                             JOIN comm_attendance a ON a.session_id=s.id AND a.member_kind=? AND a.member_id=?
                             WHERE s.kind='call' AND s.status='live' ORDER BY s.started_at DESC LIMIT 6""", (kind, mid))
        ringing = db.query("""SELECT s.*, c.status AS call_status, c.callee_name, c.caller_name, c.callee_kind,
                              c.callee_id, c.caller_kind, c.caller_id
                              FROM comm_sessions s JOIN comm_calls c ON c.session_id=s.id
                              JOIN comm_attendance a ON a.session_id=s.id AND a.member_kind=? AND a.member_id=?
                              WHERE s.kind='call' AND s.status='ringing' ORDER BY s.created DESC""", (kind, mid))
        recent = db.query("""SELECT s.*, c.status AS call_status, c.caller_name, c.callee_name, c.answered
                             FROM comm_sessions s JOIN comm_calls c ON c.session_id=s.id
                             JOIN comm_attendance a ON a.session_id=s.id AND a.member_kind=? AND a.member_id=?
                             WHERE s.kind='call' AND s.status IN ('ended','cancelled') ORDER BY s.created DESC LIMIT 20""", (kind, mid))
        meetings = db.query("""SELECT s.*, a.status AS my_status, a.role AS my_role FROM comm_sessions s
                               JOIN comm_attendance a ON a.session_id=s.id AND a.member_kind=? AND a.member_id=?
                               WHERE s.kind='meeting' AND s.status IN ('scheduled','live')
                               ORDER BY s.starts_at LIMIT 20""", (kind, mid))
        return render_template("admin/comm_calls.html", options=display_options(staff_options(me)),
                               active=active, ringing=ringing, recent=recent, meetings=meetings,
                               incoming=incoming_calls(kind, mid), server=providers.config())

    @app.route("/admin/comm/calls/<int:sid>")
    @security.admin_required
    def comm_call(sid):
        me = staff()
        row = db.one("SELECT s.*, c.status AS call_status, c.caller_kind, c.caller_id, c.caller_name, "
                     "c.callee_kind, c.callee_id, c.callee_name, c.created AS call_created, c.answered "
                     "FROM comm_sessions s JOIN comm_calls c ON c.session_id=s.id WHERE s.id=? AND s.kind='call'", (sid,))
        if not row or not call_access(row, "staff", me["id"]):
            abort(404)
        cleanup_ringing()
        row = db.one("SELECT s.*, c.status AS call_status, c.caller_kind, c.caller_id, c.caller_name, "
                     "c.callee_kind, c.callee_id, c.callee_name, c.created AS call_created, c.answered "
                     "FROM comm_sessions s JOIN comm_calls c ON c.session_id=s.id WHERE s.id=?", (sid,))
        participants = session_participants(sid)
        room = None
        if row["status"] == "live":
            role = "host" if (row["caller_kind"] == "staff" and row["caller_id"] == me["id"]) else "participant"
            room = providers.room_details(providers.config(), row, presenter=True, allow_chat=True,
                                          allow_screen=True, broadcast=False,
                                          identity=f"staff-{me['id']}", name=me["username"])
            attendance_join(sid, "staff", me["id"], me["username"], role)
        return render_template("admin/comm_call.html", session=row, participants=participants, room=room,
                               is_caller=(row["caller_kind"] == "staff" and row["caller_id"] == me["id"]),
                               me_key=("staff", me["id"]))

    @app.route("/admin/comm/calls/<int:sid>/answer", methods=["POST"])
    @security.admin_required
    def comm_call_answer(sid):
        me = staff()
        row = call_own(sid, "staff", me["id"])
        if row["callee_kind"] == "staff" and row["callee_id"] == me["id"] and row["call_status"] == "ringing":
            answer_call(row, "staff", me["id"], me["username"])
        elif row["status"] == "ringing":
            abort(403)
        return redirect(url_for("comm_call", sid=sid))

    @app.route("/admin/comm/calls/<int:sid>/decline", methods=["POST"])
    @security.admin_required
    def comm_call_decline(sid):
        me = staff()
        row = call_own(sid, "staff", me["id"])
        if row["callee_kind"] == "staff" and row["callee_id"] == me["id"] and row["call_status"] == "ringing":
            decline_call(row, "staff", me["id"])
        return redirect(url_for("comm_calls"))

    @app.route("/admin/comm/calls/<int:sid>/end", methods=["POST"])
    @security.admin_required
    def comm_call_end(sid):
        me = staff()
        row = call_own(sid, "staff", me["id"])
        end_call(row, "staff", me["id"])
        flash("Call ended.", "success")
        return redirect(url_for("comm_calls"))

    @app.route("/admin/comm/calls/<int:sid>/status")
    @security.admin_required
    def comm_call_status(sid):
        me = staff()
        row = call_own(sid, "staff", me["id"])
        cleanup_ringing()
        row = call_own(sid, "staff", me["id"])
        return jsonify({"state": row["call_status"], "session": row["status"],
                        "answered": bool(row["answered"]), "caller": row["caller_name"],
                        "callee": row["callee_name"]})

    @app.route("/admin/comm/meetings/new", methods=["GET", "POST"])
    @security.admin_required
    def comm_meeting_new():
        me = staff()
        if request.method == "POST":
            title = request.form.get("title", "").strip()[:120]
            when = parse_dt(request.form.get("starts_at", "")) or now()
            try:
                minutes = max(15, min(240, int(request.form.get("duration", "45") or 45)))
            except ValueError:
                minutes = 45
            if not title:
                flash("Give the meeting a short name.", "error")
            else:
                sid = create_session("meeting", title, request.form.get("description", "").strip()[:2000],
                                     "staff", me["id"], me["username"], when, minutes, access="invite",
                                     waiting=request.form.get("waiting", "1") == "1")
                invite_staff(sid, "staff", me["id"])
                security.audit("Scheduled a meeting", f"session/{sid}")
                return redirect(url_for("comm_session", sid=sid))
        return render_template("admin/comm_meeting_new.html", default_start=(now() + datetime.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M"))

    @app.route("/admin/comm/sessions/<int:sid>")
    @security.admin_required
    def comm_session(sid):
        me = staff()
        row = db.one("SELECT * FROM comm_sessions WHERE id=? AND kind<>'call'", (sid,))
        if not row or not session_access(row, "staff", me["id"]):
            abort(404)
        return render_session_page(row, "staff", me["id"], "admin")

    @app.route("/admin/comm/sessions/<int:sid>/start", methods=["POST"])
    @security.admin_required
    def comm_session_start(sid):
        me = staff()
        row = session_own(sid)
        if not manage_session(row, "staff", me["id"]):
            abort(403)
        start_session(row)
        security.audit("Started a session", f"session/{sid}")
        return redirect(url_for("comm_session", sid=sid))

    @app.route("/admin/comm/sessions/<int:sid>/end", methods=["POST"])
    @security.admin_required
    def comm_session_end(sid):
        me = staff()
        row = session_own(sid)
        if not manage_session(row, "staff", me["id"]):
            abort(403)
        end_session(row)
        security.audit("Ended a session", f"session/{sid}")
        flash("Session ended. Attendance is in the communication history.", "success")
        return redirect(url_for("comm_session", sid=sid))

    @app.route("/admin/comm/sessions/<int:sid>/cancel", methods=["POST"])
    @security.admin_required
    def comm_session_cancel(sid):
        me = staff()
        row = session_own(sid)
        if not manage_session(row, "staff", me["id"]):
            abort(403)
        db.execute("UPDATE comm_sessions SET status='cancelled', ended_at=? WHERE id=?", (now_iso(), sid))
        security.audit("Cancelled a session", f"session/{sid}")
        flash("Session cancelled.", "success")
        return redirect(url_for("comm_session", sid=sid))

    @app.route("/admin/comm/sessions/<int:sid>/invite", methods=["POST"])
    @security.admin_required
    def comm_session_invite(sid):
        me = staff()
        row = session_own(sid)
        if not manage_session(row, "staff", me["id"]):
            abort(403)
        kind = request.form.get("invite_kind", "staff")
        role = request.form.get("role", "participant")
        role = role if role in ("participant", "presenter") else "participant"
        if kind == "link":
            token, digest = new_guest_token()
            db.execute("UPDATE comm_sessions SET invite_hash=? WHERE id=?", (digest, sid))
            session["comm_guest_link"] = url_for("guest_join", token=token, _external=True)
            security.audit("Created a guest link", f"session/{sid}")
            flash("Private link created. It is shown once below.", "success")
        else:
            chosen = parse_member(request.form.get("person", ""))
            allowed = {(k, i) for k, i in (parse_member(v) for v, _ in display_options(staff_options(me))) if k}
            if not chosen or chosen not in allowed:
                flash("Choose a staff member or family account from the list.", "error")
            else:
                attendance_invite(sid, chosen[0], chosen[1], member_name(*chosen), role,
                                  "staff:" + str(me["id"]))
                security.audit("Invited someone to a session", f"session/{sid}")
                flash("Invitation added.", "success")
        return redirect(url_for("comm_session", sid=sid))

    @app.route("/admin/comm/sessions/<int:sid>/room")
    @security.admin_required
    def comm_session_join(sid):
        me = staff()
        row = session_own(sid)
        if not session_access(row, "staff", me["id"]):
            abort(404)
        host = is_host(row, "staff", me["id"]) or me["role"] == "owner"
        if row["status"] != "live":
            return render_template("admin/comm_waiting.html", session=row, host=host,
                                   label=session_label(row), can_start=manage_session(row, "staff", me["id"]))
        attendance_join(sid, "staff", me["id"], me["username"], "host" if host else "participant")
        role = attendance_role(sid, "staff", me["id"]) or ("host" if host else "participant")
        presenter = role in ("host", "presenter") or (row["kind"] == "class" and host)
        room = providers.room_details(providers.config(), row, presenter=presenter,
                                      allow_chat=bool(row["allow_chat"]), allow_screen=bool(row["allow_screen"]),
                                      broadcast=row["kind"] == "live" and not presenter,
                                      identity=f"staff-{me['id']}", name=me["username"])
        return render_template("admin/comm_room.html", session=row, room=room, role=role,
                               participants=session_participants(sid), back=url_for("comm_session", sid=sid),
                               live_count=live_viewers(sid), is_host=host)

    # ---------------- virtual classrooms ----------------
    @app.route("/admin/comm/classes")
    @security.admin_required
    def comm_classes():
        me = staff()
        allowed = class_ids_for_staff(me)
        rows = db.query("SELECT * FROM classes ORDER BY sort, name")
        if allowed is not None:
            rows = [r for r in rows if r["id"] in allowed]
        sessions = db.query("""SELECT s.*, c.name AS class_name, a.status AS my_status FROM comm_sessions s
            JOIN classes c ON c.id=s.class_id
            LEFT JOIN comm_attendance a ON a.session_id=s.id AND a.member_kind='staff' AND a.member_id=?
            WHERE s.kind='class' AND s.status IN ('scheduled','live') ORDER BY s.starts_at""", (me["id"],))
        if allowed is not None:
            sessions = [r for r in sessions if r["class_id"] in allowed]
        return render_template("admin/comm_classes.html", classes=rows, sessions=sessions,
                               allowed_all=allowed is None)

    @app.route("/admin/comm/classes/new", methods=["GET", "POST"])
    @security.admin_required
    def comm_class_new():
        me = staff()
        allowed = class_ids_for_staff(me)
        rows = db.query("SELECT * FROM classes ORDER BY sort, name")
        if allowed is not None:
            rows = [r for r in rows if r["id"] in allowed]
        if request.method == "POST":
            try:
                cid = int(request.form.get("class_id", ""))
            except ValueError:
                cid = 0
            cls = db.one("SELECT * FROM classes WHERE id=?", (cid,))
            if not cls or not can_manage_class(me, cid):
                flash("Choose one of your classes.", "error")
            else:
                title = request.form.get("title", "").strip()[:120] or (cls["name"] + " virtual class")
                when = parse_dt(request.form.get("starts_at", "")) or now()
                try:
                    minutes = max(15, min(240, int(request.form.get("duration", "60") or 60)))
                except ValueError:
                    minutes = 60
                sid = create_session("class", title, request.form.get("description", "").strip()[:2000],
                                     "staff", me["id"], me["username"], when, minutes, class_id=cid,
                                     access="class", waiting=settings.all()["comm_waiting_room"] == "1")
                invite_staff(sid, "staff", me["id"])
                for row in class_teachers(cid):
                    if row["id"] != me["id"]:
                        attendance_invite(sid, "staff", row["id"], row["username"], "participant", "system")
                for row in class_accounts(cid):
                    attendance_invite(sid, "account", row["id"], row["display_name"], "participant", "system")
                ensure_class_thread(cid, "staff", me["id"])
                security.audit("Scheduled a virtual class", f"session/{sid}")
                flash("Virtual class scheduled. The class and their families can see it in their portals.", "success")
                return redirect(url_for("comm_session", sid=sid))
        return render_template("admin/comm_class_new.html", classes=rows,
                               selected=request.args.get("class_id", type=int),
                               default_start=(now() + datetime.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M"))

    # ---------------- live events ----------------
    @app.route("/admin/comm/live")
    @security.admin_required
    def comm_live():
        me = staff()
        rows = db.query("""SELECT s.*, (SELECT COUNT(*) FROM comm_attendance a WHERE a.session_id=s.id
                           AND a.status='joined') AS viewers FROM comm_sessions s WHERE s.kind='live'
                           ORDER BY CASE s.status WHEN 'live' THEN 0 WHEN 'scheduled' THEN 1 ELSE 2 END, s.starts_at DESC
                           LIMIT 60""")
        can_host = me["role"] in ("owner", "admissions")
        return render_template("admin/comm_live.html", sessions=rows, can_host=can_host)

    @app.route("/admin/comm/live/new", methods=["GET", "POST"])
    @security.admin_required
    def comm_live_new():
        me = staff()
        if me["role"] not in ("owner", "admissions"):
            abort(403)
        if request.method == "POST":
            title = request.form.get("title", "").strip()[:140]
            when = parse_dt(request.form.get("starts_at", "")) or now()
            try:
                minutes = max(15, min(480, int(request.form.get("duration", "60") or 60)))
            except ValueError:
                minutes = 60
            if not title:
                flash("Give the broadcast a title.", "error")
            else:
                sid = create_session("live", title, request.form.get("description", "").strip()[:3000],
                                     "staff", me["id"], me["username"], when, minutes, access="school",
                                     waiting=0)
                invite_staff(sid, "staff", me["id"], "host")
                security.audit("Scheduled a live event", f"session/{sid}")
                return redirect(url_for("comm_session", sid=sid))
        return render_template("admin/comm_live_new.html",
                               default_start=(now() + datetime.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"))

    # ---------------- media library ----------------
    @app.route("/admin/comm/media")
    @security.admin_required
    def comm_media_page():
        me = staff()
        q = request.args.get("q", "").strip()[:120]
        kind = request.args.get("kind", "")
        class_id = request.args.get("class_id", type=int)
        folder_id = request.args.get("folder", type=int)
        archived = request.args.get("archived") == "1"
        where, args = ["md.archived=?"], [1 if archived else 0]
        if q:
            where.append("(md.title LIKE ? OR md.description LIKE ?)")
            args += [f"%{q}%"] * 2
        if kind in ("photo", "video", "audio", "document"):
            where.append("md.kind=?")
            args.append(kind)
        if class_id:
            where.append("md.class_id=?")
            args.append(class_id)
        if folder_id:
            where.append("md.folder_id=?")
            args.append(folder_id)
        rows = db.query("""SELECT md.*, f.name AS folder_name, c.name AS class_name,
                           (SELECT COUNT(*) FROM comm_messages m WHERE m.media_id=md.id) AS uses
                           FROM comm_media md LEFT JOIN comm_folders f ON f.id=md.folder_id
                           LEFT JOIN classes c ON c.id=md.class_id WHERE """ + " AND ".join(where) +
                       " ORDER BY md.created DESC LIMIT 120", tuple(args))
        folders = db.query("""SELECT f.*, (SELECT COUNT(*) FROM comm_media m WHERE m.folder_id=f.id
                              AND m.archived=0) AS files FROM comm_folders f ORDER BY f.name""")
        return render_template("admin/comm_media.html", rows=rows, q=q, kind=kind, class_id=class_id,
                               folder_id=folder_id, archived=archived, folders=folders,
                               classes=db.query("SELECT * FROM classes ORDER BY sort, name"),
                               usage=human_size(comm_media.usage()), limit=settings.all()["comm_max_upload_mb"])

    @app.route("/admin/comm/media/new", methods=["GET", "POST"])
    @security.admin_required
    def comm_media_upload():
        me = staff()
        allowed_classes = class_ids_for_staff(me)
        classes = db.query("SELECT * FROM classes ORDER BY sort, name")
        if allowed_classes is not None:
            classes = [c for c in classes if c["id"] in allowed_classes]
        folders = db.query("SELECT * FROM comm_folders ORDER BY name")
        values = {"visibility": "staff", "class_id": "", "folder_id": "", "event_date": ""}
        if request.method == "POST":
            values.update(title=request.form.get("title", "").strip()[:160],
                          description=request.form.get("description", "").replace("\r", "").strip()[:1000],
                          visibility=request.form.get("visibility", "staff"),
                          class_id=request.form.get("class_id", ""), folder_id=request.form.get("folder_id", ""),
                          event_date=request.form.get("event_date", ""))
            upload = request.files.get("file")
            class_id = int(values["class_id"]) if values["class_id"].isdigit() else None
            folder_id = int(values["folder_id"]) if values["folder_id"].isdigit() else None
            if not values["title"]:
                flash("Give the file a title so people can find it.", "error")
            elif not upload or not upload.filename:
                flash("Choose a file to upload.", "error")
            elif class_id and not can_manage_class(me, class_id):
                flash("You can only add files to your own classes.", "error")
            elif values["visibility"] not in ("staff", "family", "class"):
                flash("Choose who should see this file.", "error")
            elif values["visibility"] == "class" and not class_id:
                flash("Choose the class that can see this file.", "error")
            else:
                try:
                    meta = comm_media.save(upload)
                    db.execute("""INSERT INTO comm_media(title,description,filename,thumb,mime,size,kind,folder_id,
                                  class_id,event_date,visibility,uploaded_by_kind,uploaded_by_id,created)
                                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                               (values["title"], values["description"], meta["filename"], meta["thumb"],
                                meta["mime"], meta["size"], meta["kind"], folder_id, class_id,
                                values["event_date"] or None, values["visibility"], "staff", me["id"], now_iso()))
                    security.audit("Uploaded media", values["title"])
                    flash("File uploaded to the Media Library.", "success")
                    return redirect(url_for("comm_media_page"))
                except ValueError as e:
                    flash(str(e), "error")
        return render_template("admin/comm_media_new.html", classes=classes, folders=folders, values=values,
                               usage=human_size(comm_media.usage()), limit=settings.all()["comm_max_upload_mb"])

    @app.route("/admin/comm/media/<int:mid>")
    @security.admin_required
    def comm_media_detail(mid):
        row = db.one("""SELECT md.*, f.name AS folder_name, c.name AS class_name FROM comm_media md
                        LEFT JOIN comm_folders f ON f.id=md.folder_id LEFT JOIN classes c ON c.id=md.class_id
                        WHERE md.id=?""", (mid,))
        if not row:
            abort(404)
        return render_template("admin/comm_media_detail.html", row=row)

    @app.route("/admin/comm/media/<int:mid>/archive", methods=["POST"])
    @security.admin_required
    def comm_media_archive(mid):
        me = staff()
        row = db.one("SELECT * FROM comm_media WHERE id=?", (mid,))
        if not row:
            abort(404)
        if me["role"] != "owner" and row["uploaded_by_id"] != me["id"]:
            abort(403)
        db.execute("UPDATE comm_media SET archived=? WHERE id=?", (0 if row["archived"] else 1, mid))
        security.audit("Archived or restored media", f"media/{mid}")
        flash("File archived. It is hidden from the library but kept for the record." if not row["archived"]
              else "File restored to the library.", "success")
        return redirect(request.form.get("back") or url_for("comm_media_page"))

    @app.route("/admin/comm/media/<int:mid>/delete", methods=["POST"])
    @security.admin_required
    def comm_media_delete(mid):
        me = staff()
        row = db.one("SELECT * FROM comm_media WHERE id=?", (mid,))
        if not row:
            abort(404)
        if me["role"] != "owner" and row["uploaded_by_id"] != me["id"]:
            abort(403)
        comm_media.remove(row["filename"], row["thumb"])
        db.execute("DELETE FROM comm_media WHERE id=?", (mid,))
        security.audit("Deleted media", f"media/{mid}")
        flash("File deleted.", "success")
        return redirect(url_for("comm_media_page"))

    @app.route("/admin/comm/folders", methods=["POST"])
    @security.admin_required
    def comm_folder_new():
        name = request.form.get("name", "").strip()[:80]
        if not name:
            flash("Give the folder a name.", "error")
        elif db.one("SELECT 1 FROM comm_folders WHERE name=?", (name,)):
            flash("A folder with that name already exists.", "error")
        else:
            db.execute("INSERT INTO comm_folders(name,kind,created_by) VALUES(?, 'album', ?)",
                       (name, staff()["username"]))
            flash("Folder created.", "success")
        return redirect(url_for("comm_media_page"))

    @app.route("/media/<int:mid>/file")
    def media_file(mid):
        me = security.current_admin()
        kind, ident = ("staff", me["id"]) if me else (None, None)
        if not me:
            acc = portal_account(required=False)
            if acc:
                kind, ident = "account", acc["id"]
        if not kind:
            # The one media endpoint for every portal: staff, family and pupil.
            from . import student as _student
            acc = _student.student_portal(required=False)
            if acc and acc["approved"]:
                kind, ident = "account", acc["id"]
        row = db.one("SELECT * FROM comm_media WHERE id=?", (mid,))
        if not kind or not media_visible(row, kind, ident):
            abort(404)
        thumb = request.args.get("thumb") == "1"
        rel = row["thumb"] if thumb and row["thumb"] else row["filename"]
        target = comm_media.path(rel)
        if not target:
            abort(404)
        download = request.args.get("download") == "1"
        name = re.sub(r"[^A-Za-z0-9._ -]+", "-", row["title"]).strip() or "file"
        suffix = Path(row["filename"]).suffix
        if not name.lower().endswith(suffix.lower()):
            name += suffix
        return send_file(target, mimetype=row["mime"] or None, as_attachment=download,
                         download_name=name, conditional=True, max_age=0)

    # ---------------- communication history ----------------
    @app.route("/admin/comm/history")
    @security.admin_required
    def comm_history():
        me = staff()
        rows = db.query("""SELECT s.*, a.role AS my_role, a.status AS my_status, a.joined, a.left,
                           c.status AS call_status, c.caller_name, c.callee_name, c.callee_kind, c.callee_id
                           FROM comm_sessions s
                           JOIN comm_attendance a ON a.session_id=s.id AND a.member_kind='staff' AND a.member_id=?
                           LEFT JOIN comm_calls c ON c.session_id=s.id
                           ORDER BY COALESCE(s.started_at, s.starts_at, s.created) DESC LIMIT 150""", (me["id"],))
        items = []
        for r in rows:
            d = dict(r)
            d["label"] = session_label(r)
            d["when"] = fmt_dt(r["started_at"] or r["starts_at"] or r["created"])
            d["length"] = duration_text(r["started_at"], r["ended_at"]) if r["started_at"] else "—"
            d["outcome"] = call_outcome(r) if r["kind"] == "call" else (
                {"scheduled": "Scheduled", "live": "In progress", "ended": "Completed", "cancelled": "Cancelled"}
                .get(r["status"], r["status"]))
            items.append(d)
        threads = db.query("""SELECT t.*, (SELECT COUNT(*) FROM comm_messages m WHERE m.thread_id=t.id AND m.deleted=0) AS messages,
                              (SELECT MAX(id) FROM comm_messages m WHERE m.thread_id=t.id) AS last_id
                              FROM comm_threads t JOIN comm_members mm ON mm.thread_id=t.id
                              AND mm.member_kind='staff' AND mm.member_id=? ORDER BY t.last_at DESC LIMIT 80""", (me["id"],))
        msgs = []
        for t in threads:
            members = thread_members(t["id"])
            msgs.append({"row": t, "label": thread_label(t, members, "staff", me["id"]),
                         "last": message_preview(t["id"]), "count": t["messages"]})
        return render_template("admin/comm_history.html", items=items, threads=msgs)

    # ---------------- media settings (owner) ----------------
    @app.route("/admin/comm/settings", methods=["GET", "POST"])
    @security.admin_required
    def comm_settings():
        if not security.can("owner"):
            abort(403)
        fields = forms.resolve([x for x in settings.DEFS if x["group"] == "comm"])
        values, errors = dict(settings.all()), {}
        if request.method == "POST":
            new, errors = settings.save_group("comm", request.form, request.files)
            if not errors:
                security.audit("Communication settings updated")
                flash("Communication settings saved.", "success")
                return redirect(url_for("comm_settings"))
            values.update(new)
        return render_template("admin/comm_settings.html", fields=fields, values=values, errors=errors,
                               server=providers.config(), usage=human_size(comm_media.usage()),
                               accounts=db.one("SELECT COUNT(*) AS n FROM comm_accounts")["n"])

    @app.route("/admin/comm/settings/accounts")
    @security.admin_required
    def comm_accounts():
        if not security.can("owner"):
            abort(403)
        rows = db.query("""SELECT ca.*, s.name AS child, s.admission_no, c.name AS class_name,
                                  (SELECT COUNT(*) FROM comm_accounts d
                                   WHERE d.student_id=ca.student_id AND d.role=ca.role) AS same_role
                           FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                           JOIN classes c ON c.id=s.class_id ORDER BY c.sort, c.name, ca.role, ca.display_name""")
        students = db.query("""SELECT s.*, c.name AS class_name FROM students s JOIN classes c ON c.id=s.class_id
                               WHERE s.active=1 ORDER BY c.sort, c.name, s.name""")
        passwords = session.pop("comm_passwords", [])
        return render_template("admin/comm_accounts.html", rows=rows, students=students,
                               passwords=passwords, rows_count=len(rows))

    @app.route("/admin/comm/settings/accounts/create", methods=["POST"])
    @security.admin_required
    def comm_account_create():
        if not security.can("owner"):
            abort(403)
        student_id = request.form.get("student_id", type=int)
        role = request.form.get("role", "parent")
        student = db.one("SELECT * FROM students WHERE id=? AND active=1", (student_id,))
        if not student or role not in ("parent", "student"):
            flash("Choose a pupil and the type of account.", "error")
        else:
            existing = existing_account(student, role)
            if existing:
                label = "parent" if role == "parent" else "pupil"
                flash(f"{student['name']} already has a {label} account ({existing['username']}). "
                      "Reset the password below if the family cannot sign in.", "error")
            else:
                made = provision_account(student, role)
                session["comm_passwords"] = made
                flash("Account created. Give the temporary password to the family now; it is shown only once.", "success")
        return redirect(url_for("comm_accounts"))

    @app.route("/admin/comm/settings/accounts/create-all", methods=["POST"])
    @security.admin_required
    def comm_account_create_all():
        if not security.can("owner"):
            abort(403)
        made = []
        for student in db.query("SELECT * FROM students WHERE active=1 ORDER BY name"):
            for role in ("parent", "student"):
                if not db.one("SELECT 1 FROM comm_accounts WHERE student_id=? AND role=?", (student["id"], role)):
                    made += provision_account(student, role)
        session["comm_passwords"] = made
        flash(f"{len(made)} family account(s) created. Passwords are shown once below.", "success")
        return redirect(url_for("comm_accounts"))

    @app.route("/admin/comm/settings/accounts/<int:aid>/reset", methods=["POST"])
    @security.admin_required
    def comm_account_reset(aid):
        if not security.can("owner"):
            abort(403)
        row = db.one("""SELECT ca.*, s.name AS child FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                        WHERE ca.id=?""", (aid,))
        if not row:
            abort(404)
        password = new_password()
        db.execute("UPDATE comm_accounts SET password_hash=?, must_change=1 WHERE id=?",
                   (security.hash_pw(password), aid))
        session["comm_passwords"] = [{"username": row["username"], "password": password,
                                      "name": row["display_name"], "child": row["child"], "role": row["role"]}]
        security.audit("Reset a family portal password", f"account/{aid}")
        flash("Password reset. Give the new temporary password to the family now.", "success")
        return redirect(url_for("comm_accounts"))

    @app.route("/admin/comm/settings/accounts/<int:aid>/toggle", methods=["POST"])
    @security.admin_required
    def comm_account_toggle(aid):
        if not security.can("owner"):
            abort(403)
        row = db.one("SELECT * FROM comm_accounts WHERE id=?", (aid,))
        if not row:
            abort(404)
        db.execute("UPDATE comm_accounts SET active=? WHERE id=?", (0 if row["active"] else 1, aid))
        security.audit("Changed a family portal account", f"account/{aid}")
        flash("Account switched " + ("off." if row["active"] else "on."), "success")
        return redirect(url_for("comm_accounts"))

    # ---------------- private guest links ----------------
    @app.route("/join/<token>", methods=["GET", "POST"])
    def guest_join(token):
        digest = hashlib_sha256(token)
        row = db.one("SELECT * FROM comm_sessions WHERE invite_hash=? AND kind<>'call'", (digest,))
        if not row or row["status"] in ("ended", "cancelled"):
            return render_template("guest_error.html", message="This invitation link has ended."), 410
        cookie = f"comm_guest_{row['id']}"
        name = session.get(cookie)
        if request.method == "POST" and not name:
            name = request.form.get("name", "").strip()[:60]
            if not name:
                flash("Enter your name so the host knows who is waiting.", "error")
            else:
                session[cookie] = name
        if not name:
            return render_template("guest_name.html", session=row, label=session_label(row), token=token)
        att = db.one("""SELECT * FROM comm_attendance WHERE session_id=? AND member_kind='guest'
                        AND display_name=? ORDER BY id DESC LIMIT 1""", (row["id"], name))
        if att:
            db.execute("UPDATE comm_attendance SET last_seen=? WHERE id=?", (now_iso(), att["id"]))
            aid = att["id"]
        else:
            aid = db.execute("""INSERT INTO comm_attendance(session_id,role,member_kind,member_id,display_name,
                                status,joined,last_seen) VALUES(?,'participant','guest',0,?,'waiting',NULL,?)""",
                             (row["id"], name, now_iso()))
        if request.method == "POST" and request.form.get("leave"):
            db.execute("UPDATE comm_attendance SET status='left', left=? WHERE id=?", (now_iso(), aid))
            session.pop(cookie, None)
            return redirect(url_for("home"))
        if row["status"] != "live":
            return render_template("guest_waiting.html", session=row, label=session_label(row), name=name, token=token)
        db.execute("UPDATE comm_attendance SET status='joined', joined=COALESCE(joined,?), last_seen=? WHERE id=?",
                   (now_iso(), now_iso(), aid))
        presenter = False
        room = providers.room_details(providers.config(), row, presenter=False,
                                      allow_chat=bool(row["allow_chat"]), allow_screen=False,
                                      broadcast=True, identity=f"guest-{aid}", name=name)
        return render_template("guest_room.html", session=row, room=room, name=name,
                               token=token, live_count=live_viewers(row["id"]))

    # ---------------- family portal ----------------
    @app.route("/family/join", methods=["GET", "POST"])
    def family_join():
        if settings.all().get("comm_family_join") != "1":
            abort(404)
        if portal_account(required=False):
            return redirect(url_for("family_home"))
        error = ""
        username = ""
        values = {"name": "", "email": "", "phone": "", "admission_no": "", "date_of_birth": ""}
        sent = False
        if request.method == "POST":
            key = "family-join:" + (request.remote_addr or "")
            if security.throttled(key, 10, 900):
                error = "Too many requests from this device. Try again later, or contact the school office."
            else:
                values = {n: (request.form.get(n) or "").strip() for n in values}
                account_id, error = create_parent_signup(values, request.form.get("password", ""),
                                                         request.form.get("confirm", ""))
                security.record(key)
                if account_id:
                    sent = True
                    row = db.one("SELECT username FROM comm_accounts WHERE id=?", (account_id,))
                    username = row["username"] if row else ""
                    security.audit("Family sign-up waiting for approval", values["name"])
        return render_template("family/join.html", error=error, values=values, sent=sent,
                               username=username)

    @app.route("/family/login", methods=["GET", "POST"])
    def family_login():
        nxt = (request.values.get("next") or "").strip()
        if not (nxt.startswith("/") and not nxt.startswith("//")):
            nxt = ""
        if portal_account(required=False):
            return redirect(nxt or url_for("family_home"))
        error = ""
        username = ""
        if request.method == "POST":
            username = request.form.get("username", "").strip()[:80]
            password = request.form.get("password", "")
            key, ip_key = f"family:{username.lower()}", f"family-ip:{request.remote_addr}"
            fields = """SELECT ca.*, s.active AS student_active, s.alumni_year
                        FROM comm_accounts ca JOIN students s ON s.id=ca.student_id"""
            rows = db.query(fields + " WHERE ca.username=? COLLATE NOCASE", (username,))
            if not rows and username:
                # a parent may type the child's admission number instead of the username
                rows = db.query(fields + """ WHERE ca.role='parent'
                                            AND s.admission_no=? COLLATE NOCASE ORDER BY ca.id""", (username,))
            hit = None
            for row in rows:
                if security.check_pw(row["password_hash"], password):
                    hit = row
                    break
            if not rows:
                security.check_pw(TIMING_HASH, password)
            if security.throttled(key, 6, 300) or security.throttled(ip_key, 20, 300):
                error = "Too many attempts. Please wait five minutes."
            elif hit and not hit["active"]:
                error = ("This family account has been switched off by the school office. "
                         "Contact the school office for help." if hit["approved"] else
                         "This family account is waiting for the school office to approve it. "
                         "Try again once it is approved.")
            elif hit and not (hit["student_active"] or hit["alumni_year"]):
                error = ("Your child’s record is no longer on the school roll. "
                         "Contact the school office for help.")
            elif hit:
                session.clear()
                try:
                    _v = hit["session_version"] or 0
                except (IndexError, KeyError):
                    _v = 0
                session["comm_portal"] = {"id": hit["id"], "at": time.time(), "v": _v}
                session.permanent = True
                db.execute("UPDATE comm_accounts SET last_login=? WHERE id=?", (now_iso(), hit["id"]))
                if hit["must_change"]:
                    session["family_next"] = nxt
                    return redirect(url_for("family_password"))
                return redirect(nxt or url_for("family_home"))
            else:
                security.record(key)
                security.record(ip_key)
                error = "That username and password do not match an active family account."
        return render_template("family/login.html", error=error, username=username, next=nxt,
                               join_open=settings.all().get("comm_family_join") == "1")

    @app.route("/family/logout", methods=["POST"])
    def family_logout():
        session.clear()
        return redirect(url_for("family_login"))

    @app.route("/family/password", methods=["GET", "POST"])
    def family_password():
        acc = portal_account()
        error = ""
        if request.method == "POST":
            new = request.form.get("password", "")
            confirm = request.form.get("confirm", "")
            if len(new) < 8 or len(new) > 128:
                error = "Use at least 8 characters."
            elif new != confirm:
                error = "The two passwords do not match."
            else:
                db.execute("UPDATE comm_accounts SET password_hash=?, must_change=0 WHERE id=?",
                           (security.hash_pw(new), acc["id"]))
                flash("Your password has been changed.", "success")
                nxt = session.pop("family_next", "")
                return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("family_home"))
        return render_template("family/password.html", acc=acc, error=error)

    @app.route("/family/alerts")
    def family_alerts_page():
        acc = portal_account()
        member = {"kind": "account", "id": acc["id"]}
        social.prune_notifications()
        rows = social.notifications(member)
        social.mark_seen(member)
        return render_template("family/alerts.html", acc=acc, rows=rows)

    @app.route("/family/settings", methods=["GET", "POST"])
    def family_settings():
        acc = portal_account()
        if request.method == "POST":
            social.save_prefs("account", acc["id"], request.form, "parent")
            flash("Your choices are saved.", "success")
            return redirect(url_for("family_settings"))
        return render_template("family/settings.html", acc=acc, prefs=social.prefs("account", acc["id"]))

    @app.route("/family")
    def family_home():
        acc = portal_account()
        cleanup_ringing()
        kind, mid = "account", acc["id"]
        threads = thread_rows_for(kind, mid)[:5]
        sessions = family_sessions(acc)
        media = visible_media(kind, mid, limit=4)
        return render_template("family/home.html", acc=acc, cards=thread_cards(threads, kind, mid),
                               sessions=sessions, media=media, incoming=incoming_calls(kind, mid),
                               unread=unread_total(kind, mid), allowed=family_teachers(acc),
                               rules=settings.all()["comm_access_note"])

    @app.route("/family/messages")
    def family_messages():
        acc = portal_account()
        kind, mid = "account", acc["id"]
        return render_template("family/messages.html", acc=acc, cards=thread_cards(thread_rows_for(kind, mid), kind, mid),
                               unread=unread_total(kind, mid))

    @app.route("/family/messages/new", methods=["GET", "POST"])
    def family_compose():
        acc = portal_account()
        if acc["role"] == "student" and settings.all()["comm_student_messages"] == "0":
            abort(403)
        if request.method == "POST":
            kind, _, ident = (request.form.get("person", "") or "").partition(":")
            chosen = int(ident) if ident.isdigit() else 0
            target = chat_target(kind, chosen) if kind in ("staff", "account") and chosen else None
            allowed = bool(target) and chosen != acc["id"] and not (
                kind == "account" and acc["role"] == "student") and not (
                kind == "account" and (not target["active"] or not target["approved"]
                                       or (target["role"] == "student" and not target["student_active"])))
            if not allowed:
                flash("Choose someone from the list.", "error")
                return redirect(url_for("family_compose"))
            body = request.form.get("body", "").replace("\r", "").strip()[:4000]
            found = find_direct("account", acc["id"], kind, chosen)
            if found:
                tid = found["id"]
            else:
                tid = create_thread("direct", None, None,
                                    [("account", acc["id"], 1), (kind, chosen, 1)],
                                    "account", acc["id"])
            if body:
                insert_message(tid, "account", acc["id"], acc["display_name"], body)
            return redirect(url_for("family_thread", tid=tid))
        q = (request.args.get("q") or "").strip()[:60]
        return render_template("family/compose.html", acc=acc, q=q,
                               groups=family_people(acc, q))

    @app.route("/family/messages/<int:tid>", methods=["GET", "POST"])
    def family_thread(tid):
        acc = portal_account()
        thread = thread_access(tid, "account", acc["id"])
        if not thread:
            abort(404)
        pending = False
        members = thread_members(tid)
        if request.method == "POST":
            body = request.form.get("body", "").replace("\r", "").strip()[:4000]
            upload = request.files.get("attachment")
            media_id = None
            if upload and upload.filename:
                try:
                    media_id = save_attachment(upload, title=upload.filename, class_id=thread["class_id"],
                                               visibility=thread_visibility(thread, members),
                                               uploader_kind="account", uploader_id=acc["id"])
                except ValueError as e:
                    flash(str(e), "error")
                    return redirect(url_for("family_thread", tid=tid))
            if body or media_id:
                insert_message(tid, "account", acc["id"], acc["display_name"], body, media_id,
                               reply_to=valid_reply(tid, request.form.get("reply_to", type=int)))
            return redirect(url_for("family_thread", tid=tid))
        mark_read(tid, "account", acc["id"])
        msgs = message_cards(tid, "account", acc["id"])
        return render_template("family/thread.html", acc=acc, thread=thread, members=members, msgs=msgs,
                               label=thread_label(thread, members, "account", acc["id"]),
                               kind="account", mid=acc["id"], can_pin=False, pending=pending,
                               pinned=next((m for m in msgs if m["pinned"]), None))

    @app.route("/family/messages/<int:tid>/poll")
    def family_thread_poll(tid):
        acc = portal_account()
        if not thread_access(tid, "account", acc["id"]):
            return jsonify({"error": "forbidden"}), 403
        after = request.args.get("after", type=int) or 0
        rows = db.query("""SELECT m.id, m.sender_name, m.sender_kind, m.sender_id, m.body, m.created,
                           m.edited, md.kind AS media_kind, md.title AS media_title,
                           rm.sender_name AS reply_name, rm.body AS reply_body
                           FROM comm_messages m LEFT JOIN comm_media md ON md.id=m.media_id
                           LEFT JOIN comm_messages rm ON rm.id=m.reply_to
                           WHERE m.thread_id=? AND m.id>? AND m.deleted=0 ORDER BY m.id""", (tid, after))
        mark_read(tid, "account", acc["id"])
        return jsonify({"messages": [dict(r) for r in rows],
                        "seen": seen_max(tid, "account", acc["id"]),
                        "version": thread_version(tid),
                        "typing": typing_names_for(tid, "account", acc["id"]),
                        "unread": unread_total("account", acc["id"]),
                        "cards": {str(c["id"]): {"reactions": c["reactions"], "mine": c["mine"],
                                                 "seen": c["seen"]}
                                  for c in message_cards(tid, "account", acc["id"])[-60:]}})

    @app.route("/family/sessions")
    def family_sessions_page():
        acc = portal_account()
        return render_template("family/sessions.html", acc=acc, sessions=family_sessions(acc))

    @app.route("/family/assignments")
    def family_assignments_page():
        acc = portal_account()
        pupil_acc = db.one("""SELECT id FROM comm_accounts
                              WHERE student_id=? AND role='student' AND active=1 ORDER BY id LIMIT 1""",
                           (acc["student_id"],))
        pupil_id = pupil_acc["id"] if pupil_acc else -1
        rows = db.query("""SELECT a.*, sub.name AS subject_name, am.title AS attachment_title,
            (SELECT grade FROM assignment_submissions s WHERE s.assignment_id=a.id AND s.student_account_id=?) AS child_grade,
            (SELECT submitted FROM assignment_submissions s WHERE s.assignment_id=a.id AND s.student_account_id=?) AS child_submitted,
            (SELECT feedback FROM assignment_submissions s WHERE s.assignment_id=a.id AND s.student_account_id=?) AS child_feedback
            FROM assignments a LEFT JOIN subjects sub ON sub.id=a.subject_id
            LEFT JOIN comm_media am ON am.id=a.attachment_id
            WHERE a.class_id=? ORDER BY a.created DESC LIMIT 80""",
            (pupil_id, pupil_id, pupil_id, acc["class_id"]))
        return render_template("family/assignments.html", acc=acc, rows=rows)

    @app.route("/family/sessions/<int:sid>")
    def family_session(sid):
        acc = portal_account()
        row = db.one("SELECT * FROM comm_sessions WHERE id=? AND kind IN ('meeting','class','live')", (sid,))
        if not row or not session_access(row, "account", acc["id"]):
            abort(404)
        if row["status"] != "live":
            return render_template("family/waiting.html", acc=acc, session=row, label=session_label(row),
                                   mine=db.one("""SELECT * FROM comm_attendance WHERE session_id=? AND
                                                  member_kind='account' AND member_id=?""", (sid, acc["id"])))
        attendance_join(sid, "account", acc["id"], acc["display_name"], "participant")
        presenter = False
        room = providers.room_details(providers.config(), row, presenter=False,
                                      allow_chat=bool(row["allow_chat"]), allow_screen=False,
                                      broadcast=row["kind"] == "live",
                                      identity=f"account-{acc['id']}", name=acc["display_name"])
        return render_template("family/room.html", acc=acc, session=row, room=room,
                               label=session_label(row), participants=session_participants(sid),
                               live_count=live_viewers(sid))

    @app.route("/family/sessions/<int:sid>/leave", methods=["POST"])
    def family_leave(sid):
        acc = portal_account()
        db.execute("""UPDATE comm_attendance SET status='left', left=?
                      WHERE session_id=? AND member_kind='account' AND member_id=?""",
                   (now_iso(), sid, acc["id"]))
        return redirect(url_for("family_sessions_page"))

    # --- Student portal (pupil/alumni) sessions: reuse family session view logic ---
    def _student_portal_acc():
        from . import student
        try:
            acc = student.student_portal(required=True)
        except Exception:
            abort(404)
        if not acc["approved"]:
            abort(404)
        return acc

    @app.route("/student/sessions")
    def student_sessions():
        acc = _student_portal_acc()
        try:
            sessions = family_sessions(acc)
        except Exception:
            sessions = db.query("""SELECT s.*, a.status AS my_status, a.role AS my_role
                FROM comm_sessions s JOIN comm_attendance a ON a.session_id=s.id AND a.member_kind='account' AND a.member_id=?
                WHERE s.kind IN ('class','live','meeting') AND s.status IN ('scheduled','live') ORDER BY s.starts_at""", (acc["id"],))
        return render_template("student/sessions.html", acc=acc, sessions=sessions)

    @app.route("/student/sessions/<int:sid>")
    def student_session(sid):
        acc = _student_portal_acc()
        row = db.one("SELECT * FROM comm_sessions WHERE id=? AND kind IN ('meeting','class','live')", (sid,))
        if not row or not session_access(row, "account", acc["id"]):
            abort(404)
        if row["status"] != "live":
            return render_template("student/waiting.html", acc=acc, session=row, label=session_label(row),
                                   mine=db.one("""SELECT * FROM comm_attendance WHERE session_id=? AND
                                                  member_kind='account' AND member_id=?""", (sid, acc["id"])))
        attendance_join(sid, "account", acc["id"], acc["display_name"], "participant")
        room = providers.room_details(providers.config(), row, presenter=False,
                                      allow_chat=bool(row["allow_chat"]), allow_screen=False,
                                      broadcast=row["kind"] == "live",
                                      identity=f"account-{acc['id']}", name=acc["display_name"])
        return render_template("student/room.html", acc=acc, session=row, room=room,
                               label=session_label(row), participants=session_participants(sid),
                               live_count=live_viewers(sid))

    @app.route("/student/sessions/<int:sid>/leave", methods=["POST"])
    def student_session_leave(sid):
        acc = _student_portal_acc()
        db.execute("""UPDATE comm_attendance SET status='left', left=?
                      WHERE session_id=? AND member_kind='account' AND member_id=?""",
                   (now_iso(), sid, acc["id"]))
        return redirect(url_for("student_sessions"))

    @app.route("/student/calls")
    def student_calls():
        acc = _student_portal_acc()
        # Students can view calls they are part of but cannot start calls (keeps it clean/safe)
        cleanup_ringing()
        recent = db.query("""SELECT s.*, c.status AS call_status, c.caller_name, c.callee_name
                             FROM comm_sessions s JOIN comm_calls c ON c.session_id=s.id
                             JOIN comm_attendance a ON a.session_id=s.id AND a.member_kind='account' AND a.member_id=?
                             WHERE s.kind='call' ORDER BY s.created DESC LIMIT 20""", (acc["id"],))
        # incoming_calls() builds family-portal URLs for account members; rebuild
        # them for the student portal so Answer/Decline work while signed in here.
        incoming = [{"session_id": c["session_id"], "caller": c["caller"], "created": c["created"],
                     "accept": url_for("student_call_answer", sid=c["session_id"]),
                     "decline": url_for("student_call_decline", sid=c["session_id"])}
                    for c in incoming_calls("account", acc["id"])]
        return render_template("student/calls.html", acc=acc, recent=recent, incoming=incoming,
                               can_call=False)

    @app.route("/student/calls/<int:sid>")
    def student_call(sid):
        acc = _student_portal_acc()
        row = db.one("""SELECT s.*, c.status AS call_status, c.caller_kind, c.caller_id, c.caller_name,
                        c.callee_kind, c.callee_id, c.callee_name, c.created AS call_created, c.answered
                        FROM comm_sessions s JOIN comm_calls c ON c.session_id=s.id
                        WHERE s.id=? AND s.kind='call'""", (sid,))
        if not row or not call_access(row, "account", acc["id"]):
            abort(404)
        cleanup_ringing()
        row = db.one("""SELECT s.*, c.status AS call_status, c.caller_kind, c.caller_id, c.caller_name,
                        c.callee_kind, c.callee_id, c.callee_name, c.created AS call_created, c.answered
                        FROM comm_sessions s JOIN comm_calls c ON c.session_id=s.id WHERE s.id=?""", (sid,))
        room = None
        if row["status"] == "live":
            room = providers.room_details(providers.config(), row, presenter=True, allow_chat=True,
                                          allow_screen=True, broadcast=False,
                                          identity=f"account-{acc['id']}", name=acc["display_name"])
            attendance_join(sid, "account", acc["id"], acc["display_name"], "participant")
        return render_template("student/call.html", acc=acc, session=row, room=room,
                               is_caller=(row["caller_kind"] == "account" and row["caller_id"] == acc["id"]),
                               participants=session_participants(sid))

    @app.route("/student/calls/<int:sid>/answer", methods=["POST"])
    def student_call_answer(sid):
        acc = _student_portal_acc()
        row = call_own(sid, "account", acc["id"])
        if row["callee_kind"] == "account" and row["callee_id"] == acc["id"] and row["call_status"] == "ringing":
            answer_call(row, "account", acc["id"], acc["display_name"])
        return redirect(url_for("student_call", sid=sid))

    @app.route("/student/calls/<int:sid>/decline", methods=["POST"])
    def student_call_decline(sid):
        acc = _student_portal_acc()
        row = call_own(sid, "account", acc["id"])
        if row["callee_kind"] == "account" and row["callee_id"] == acc["id"] and row["call_status"] == "ringing":
            decline_call(row, "account", acc["id"])
        return redirect(url_for("student_calls"))

    @app.route("/student/calls/<int:sid>/end", methods=["POST"])
    def student_call_end(sid):
        acc = _student_portal_acc()
        row = call_own(sid, "account", acc["id"])
        end_call(row, "account", acc["id"])
        return redirect(url_for("student_calls"))

    @app.route("/student/calls/<int:sid>/status")
    def student_call_status(sid):
        acc = _student_portal_acc()
        call_own(sid, "account", acc["id"])
        cleanup_ringing()
        row = call_own(sid, "account", acc["id"])
        return jsonify({"state": row["call_status"], "session": row["status"], "answered": bool(row["answered"])})

    def family_sessions(acc):
        # Everything this account may open: personal invites, their whole-class
        # lessons, and school-wide live events (matching session_access()).
        return db.query("""SELECT s.*, a.status AS my_status, a.role AS my_role,
            (SELECT COUNT(*) FROM comm_attendance WHERE session_id=s.id AND status='joined') AS viewers
            FROM comm_sessions s LEFT JOIN comm_attendance a ON a.session_id=s.id
            AND a.member_kind='account' AND a.member_id=?
            WHERE s.kind IN ('class','live','meeting') AND s.status IN ('scheduled','live')
            AND (a.id IS NOT NULL OR (s.kind='class' AND s.class_id=?) OR (s.kind='live' AND s.access='school'))
            ORDER BY CASE s.status WHEN 'live' THEN 0 ELSE 1 END, s.starts_at""",
            (acc["id"], acc["class_id"] if acc["class_id"] is not None else -1))

    @app.route("/family/calls", methods=["GET", "POST"])
    def family_calls():
        acc = portal_account()
        cleanup_ringing()
        kind, mid = "account", acc["id"]
        if request.method == "POST":
            if acc["role"] != "parent" or settings.all()["comm_parent_calls"] == "0":
                abort(403)
            chosen = request.form.get("person", "")
            allowed = {str(t["id"]) for t in family_teachers(acc)}
            if chosen not in allowed:
                flash("Choose one of your child's teachers or the school office.", "error")
            else:
                teacher = db.one("SELECT * FROM admins WHERE id=?", (int(chosen),))
                sid = start_call("account", acc["id"], acc["display_name"], "staff", teacher["id"], teacher["username"])
                return redirect(url_for("family_call", sid=sid))
        recent = db.query("""SELECT s.*, c.status AS call_status, c.caller_name, c.callee_name
                             FROM comm_sessions s JOIN comm_calls c ON c.session_id=s.id
                             JOIN comm_attendance a ON a.session_id=s.id AND a.member_kind='account' AND a.member_id=?
                             WHERE s.kind='call' ORDER BY s.created DESC LIMIT 20""", (mid,))
        return render_template("family/calls.html", acc=acc, teachers=family_teachers(acc), recent=recent,
                               incoming=incoming_calls(kind, mid))

    @app.route("/family/calls/<int:sid>")
    def family_call(sid):
        acc = portal_account()
        row = db.one("""SELECT s.*, c.status AS call_status, c.caller_kind, c.caller_id, c.caller_name,
                        c.callee_kind, c.callee_id, c.callee_name, c.created AS call_created, c.answered
                        FROM comm_sessions s JOIN comm_calls c ON c.session_id=s.id
                        WHERE s.id=? AND s.kind='call'""", (sid,))
        if not row or not call_access(row, "account", acc["id"]):
            abort(404)
        cleanup_ringing()
        row = db.one("""SELECT s.*, c.status AS call_status, c.caller_kind, c.caller_id, c.caller_name,
                        c.callee_kind, c.callee_id, c.callee_name, c.created AS call_created, c.answered
                        FROM comm_sessions s JOIN comm_calls c ON c.session_id=s.id WHERE s.id=?""", (sid,))
        room = None
        if row["status"] == "live":
            room = providers.room_details(providers.config(), row, presenter=True, allow_chat=True,
                                          allow_screen=True, broadcast=False,
                                          identity=f"account-{acc['id']}", name=acc["display_name"])
            attendance_join(sid, "account", acc["id"], acc["display_name"], "participant")
        return render_template("family/call.html", acc=acc, session=row, room=room,
                               is_caller=(row["caller_kind"] == "account" and row["caller_id"] == acc["id"]),
                               participants=session_participants(sid))

    @app.route("/family/calls/<int:sid>/answer", methods=["POST"])
    def family_call_answer(sid):
        acc = portal_account()
        row = call_own(sid, "account", acc["id"])
        if row["callee_kind"] == "account" and row["callee_id"] == acc["id"] and row["call_status"] == "ringing":
            answer_call(row, "account", acc["id"], acc["display_name"])
        return redirect(url_for("family_call", sid=sid))

    @app.route("/family/calls/<int:sid>/decline", methods=["POST"])
    def family_call_decline(sid):
        acc = portal_account()
        row = call_own(sid, "account", acc["id"])
        if row["callee_kind"] == "account" and row["callee_id"] == acc["id"] and row["call_status"] == "ringing":
            decline_call(row, "account", acc["id"])
        return redirect(url_for("family_calls"))

    @app.route("/family/calls/<int:sid>/end", methods=["POST"])
    def family_call_end(sid):
        acc = portal_account()
        row = call_own(sid, "account", acc["id"])
        end_call(row, "account", acc["id"])
        return redirect(url_for("family_calls"))

    @app.route("/family/calls/<int:sid>/status")
    def family_call_status(sid):
        acc = portal_account()
        call_own(sid, "account", acc["id"])
        cleanup_ringing()
        row = call_own(sid, "account", acc["id"])
        return jsonify({"state": row["call_status"], "session": row["status"], "answered": bool(row["answered"])})

    @app.route("/family/media")
    def family_media():
        acc = portal_account()
        rows = visible_media("account", acc["id"], limit=120)
        kind = request.args.get("kind", "")
        if kind in ("photo", "video", "audio", "document"):
            rows = [r for r in rows if r["kind"] == kind]
        return render_template("family/media.html", acc=acc, rows=rows, kind=kind)

    @app.route("/family/history")
    def family_history():
        acc = portal_account()
        rows = db.query("""SELECT s.*, a.role AS my_role, a.status AS my_status, a.joined, a.left,
                           c.status AS call_status, c.caller_name, c.callee_name
                           FROM comm_sessions s JOIN comm_attendance a ON a.session_id=s.id
                           AND a.member_kind='account' AND a.member_id=?
                           LEFT JOIN comm_calls c ON c.session_id=s.id
                           ORDER BY COALESCE(s.started_at, s.starts_at, s.created) DESC LIMIT 150""", (acc["id"],))
        items = []
        for r in rows:
            d = dict(r)
            d["label"] = session_label(r)
            d["when"] = fmt_dt(r["started_at"] or r["starts_at"] or r["created"])
            d["length"] = duration_text(r["started_at"], r["ended_at"]) if r["started_at"] else "—"
            d["outcome"] = call_outcome(r) if r["kind"] == "call" else (
                {"scheduled": "Scheduled", "live": "In progress", "ended": "Completed", "cancelled": "Cancelled"}
                .get(r["status"], r["status"]))
            items.append(d)
        threads = db.query("""SELECT t.*, (SELECT COUNT(*) FROM comm_messages m WHERE m.thread_id=t.id AND m.deleted=0)
                              AS messages FROM comm_threads t JOIN comm_members mm ON mm.thread_id=t.id
                              AND mm.member_kind='account' AND mm.member_id=? ORDER BY t.last_at DESC LIMIT 60""",
                           (acc["id"],))
        msgs = [{"row": t, "label": thread_label(t, thread_members(t["id"]), "account", acc["id"]),
                 "last": message_preview(t["id"]), "count": t["messages"]} for t in threads]
        return render_template("family/history.html", acc=acc, items=items, threads=msgs)

    @app.route("/family/ping")
    def family_ping():
        acc = portal_account()
        cleanup_ringing()
        return jsonify({"unread": unread_total("account", acc["id"]),
                        "incoming": incoming_calls("account", acc["id"])})


# ---------------------------------------------------------------- portal helpers
TIMING_HASH = security.hash_pw("not-a-real-family-password")


class PortalAuthRequired(Exception):
    pass


def portal_account(required=True):
    p = session.get("comm_portal") or {}
    if not p.get("id") or time.time() - p.get("at", 0) > FAMILY_HOURS * 3600:
        session.pop("comm_portal", None)
        if required:
            raise PortalAuthRequired()
        return None
    row = db.one("""SELECT ca.*, s.name AS child, s.admission_no, s.class_id, s.date_of_birth,
                    s.guardian_name, s.guardian_phone, s.guardian_email, s.alumni_year,
                    s.active AS student_active,
                    CASE WHEN s.alumni_year IS NOT NULL AND s.alumni_year<>''
                         THEN 'Alumni' || COALESCE(' · class of ' || s.alumni_year, '')
                         ELSE c.name END AS class_name
                    FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                    LEFT JOIN classes c ON c.id=s.class_id WHERE ca.id=? AND ca.active=1""", (p["id"],))
    # a family whose child has left can stay in touch once the child is marked alumni
    if not row or not (row["student_active"] or row["alumni_year"]):
        session.pop("comm_portal", None)
        if required:
            raise PortalAuthRequired()
        return None
    try:
        current_version = row["session_version"] or 0
    except (IndexError, KeyError):
        current_version = 0
    if p.get("v") is not None and p["v"] != current_version:
        session.pop("comm_portal", None)
        if required:
            raise PortalAuthRequired()
        return None
    return row


def family_teachers(acc):
    return db.query("""SELECT DISTINCT a.id, a.username, a.role FROM admins a
                       LEFT JOIN class_subjects cs ON cs.teacher_id=a.id
                       WHERE a.role IN ('owner','admissions') OR cs.class_id=?
                       ORDER BY CASE a.role WHEN 'owner' THEN 0 WHEN 'admissions' THEN 1 ELSE 2 END, a.username""",
                    (acc["class_id"],))


def _family_like(q):
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def family_people(acc, q=""):
    """Everyone this family account may start a chat with, grouped for the page."""
    q = (q or "").strip()[:60]
    like = _family_like(q)
    staff = db.query("""SELECT id, username AS name, role FROM admins
                        WHERE ?='' OR username LIKE ? ESCAPE '\\'
                        ORDER BY CASE role WHEN 'owner' THEN 0 WHEN 'admissions' THEN 1
                                 WHEN 'teacher' THEN 2 ELSE 3 END, username""", (q, like))
    groups = [{"title": "The school",
               "people": [{"key": f"staff:{r['id']}", "name": r["name"],
                           "note": "School office" if r["role"] in ("owner", "admissions") else r["role"].capitalize()}
                          for r in staff]}]
    if acc["role"] == "student":
        return groups
    rows = db.query("""SELECT ca.id, ca.display_name AS name, ca.role, s.name AS child,
                              s.alumni_year, c.name AS class_name
                       FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                       LEFT JOIN classes c ON c.id=s.class_id
                       WHERE ca.id<>? AND ca.active=1 AND ca.role IN ('parent','alumni','student')
                       AND (ca.role<>'student' OR (ca.approved=1 AND s.active=1))
                       AND (?='' OR ca.display_name LIKE ? ESCAPE '\\' OR s.name LIKE ? ESCAPE '\\')
                       ORDER BY CASE ca.role WHEN 'parent' THEN 0 WHEN 'alumni' THEN 1 ELSE 2 END,
                                c.sort, c.name, ca.display_name""", (acc["id"], q, like, like))

    def person(row):
        if row["role"] == "parent":
            note = "Parent · " + (row["class_name"] or "family")
        elif row["role"] == "alumni":
            note = "Alumni" + (f" · class of {row['alumni_year']}" if row["alumni_year"] else "")
        else:
            note = row["class_name"] or "Pupil"
        return {"key": f"account:{row['id']}", "name": row["name"], "note": note}

    for role, title in (("parent", "Parents"), ("alumni", "Alumni"), ("student", "Pupils")):
        people = [person(r) for r in rows if r["role"] == role]
        if people:
            groups.append({"title": title, "people": people})
    return groups


def chat_target(allowed_kind, ident):
    if allowed_kind == "staff":
        return db.one("SELECT id, username AS name FROM admins WHERE id=?", (ident,))
    return db.one("""SELECT ca.id, ca.display_name AS name, ca.role, ca.active, ca.approved,
                            s.class_id, s.alumni_year, s.active AS student_active
                     FROM comm_accounts ca JOIN students s ON s.id=ca.student_id WHERE ca.id=?""", (ident,))


def family_sessions(acc):
    rows = db.query("""SELECT s.*, a.status AS my_status, a.role AS my_role,
                       (SELECT COUNT(*) FROM comm_attendance x WHERE x.session_id=s.id AND x.status='joined') AS viewers
                       FROM comm_sessions s
                       LEFT JOIN comm_attendance a ON a.session_id=s.id AND a.member_kind='account' AND a.member_id=?
                       WHERE s.kind IN ('meeting','class','live') AND s.status IN ('scheduled','live')
                       AND (a.id IS NOT NULL OR (s.kind='class' AND s.class_id=?) OR (s.kind='live' AND s.access='school'))
                       ORDER BY CASE s.status WHEN 'live' THEN 0 ELSE 1 END, s.starts_at LIMIT 40""",
                    (acc["id"], acc["class_id"]))
    return rows


def call_outcome(row):
    status = row["call_status"]
    if status == "ringing":
        return "Ringing"
    if status == "answered":
        return "Answered"
    if status == "declined":
        return "Declined"
    if status == "missed":
        return "Missed"
    return "Completed"


def new_password(length=10):
    return "".join(secrets.choice(PASSWORD_ALPHABET) for _ in range(length))


def slug_username(prefix, admission):
    base = re.sub(r"[^a-z0-9]+", "-", (admission or "").lower()).strip("-") or "pupil"
    name = f"{prefix}.{base}"[:70]
    candidate, n = name, 2
    while db.one("SELECT 1 FROM comm_accounts WHERE username=?", (candidate,)):
        candidate = f"{name}-{n}"
        n += 1
    return candidate


def norm_name(text):
    text = re.sub(r"[^a-z0-9 ]+", "", (text or "").casefold())
    return re.sub(r"\s+", " ", text).strip()


def existing_account(student, role):
    """The account this pupil already has for that side of the family, if any."""
    roles = ("student", "alumni") if role == "student" else ("parent",)
    marks = ",".join("?" for _ in roles)
    return db.one(f"""SELECT ca.* FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                      WHERE ca.role IN ({marks}) AND (ca.student_id=? OR s.admission_no=? COLLATE NOCASE)
                      ORDER BY ca.id LIMIT 1""",
                  (*roles, student["id"], student["admission_no"]))


def provision_account(student, role):
    if existing_account(student, role):
        return []
    password = new_password()
    prefix = "p" if role == "parent" else "s"
    username = slug_username(prefix, student["admission_no"])
    name = (student["guardian_name"] or ("Parent of " + student["name"])) if role == "parent" else student["name"]
    pupil = role == "student"
    aid = db.execute("""INSERT INTO comm_accounts(username,password_hash,role,student_id,display_name,active,must_change,
                        login_name,approved) VALUES(?,?,?,?,?,1,1,?,1)""",
                     (username, security.hash_pw(password), role, student["id"], name,
                      norm_name(student["name"]) if pupil else None))
    for thread in db.query("SELECT id FROM comm_threads WHERE kind='class' AND class_id=?", (student["class_id"],)):
        db.execute("INSERT OR IGNORE INTO comm_members(thread_id,member_kind,member_id,can_post) VALUES(?,?,?,1)",
                   (thread["id"], "account", aid))
    security.audit("Created a family portal account", f"account/{aid}")
    return [{"username": username, "password": password, "name": name, "child": student["name"], "role": role}]


def create_parent_signup(values, password, confirm):
    name = re.sub(r"\s+", " ", (values.get("name") or "").strip())[:120]
    admission = (values.get("admission_no") or "").strip()[:40]
    email = (values.get("email") or "").strip().lower()[:190]
    phone = (values.get("phone") or "").strip()[:40]
    try:
        born = datetime.date.fromisoformat(values.get("date_of_birth") or "").isoformat()
    except ValueError:
        return None, "Enter your child's date of birth."
    if not name:
        return None, "Type your full name."
    if not admission:
        return None, "Type your child's admission number."
    if len(password) < 8 or len(password) > 128:
        return None, "Use a password of at least 8 characters."
    if password != confirm:
        return None, "The two passwords do not match."
    child = db.one("SELECT * FROM students WHERE admission_no=? COLLATE NOCASE", (admission,))
    if not child or child["date_of_birth"] != born:
        return None, ("We could not match a pupil with that admission number and date of birth. "
                      "Check with the school office.")
    if not child["active"] and not child["alumni_year"]:
        return None, "That pupil is no longer on the school roll. The school office can help you."
    if existing_account(child, "parent"):
        return None, ("A family account already exists for this child. Sign in with the username the "
                      "school gave you, or ask the school office to reset the password.")
    username = slug_username("p", child["admission_no"])
    account_id = db.execute(
        """INSERT INTO comm_accounts(username,password_hash,role,student_id,display_name,
                                     active,approved,must_change,email,phone) VALUES(?,?,?,?,?,0,0,0,?,?)""",
        (username, security.hash_pw(password), "parent", child["id"], name, email, phone))
    thread_id = ensure_class_thread(child["class_id"])
    if thread_id:
        db.execute("INSERT OR IGNORE INTO comm_members(thread_id,member_kind,member_id,can_post) "
                   "VALUES(?,?,?,1)", (thread_id, "account", account_id))
    security.audit("Parent requested a family account", name)
    return account_id, ""
