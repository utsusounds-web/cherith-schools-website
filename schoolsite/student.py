"""Pupil self-service portal: sign-up, form-teacher approval and a pupil-only social space."""
import datetime
import re
import time
from pathlib import Path

from flask import (abort, flash, jsonify, redirect, render_template, request, send_file,
                   session, url_for)

from . import comm, comm_media, db, security, settings, social

SESSION_HOURS = comm.FAMILY_HOURS
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")


class StudentAuthRequired(Exception):
    pass


def norm_name(text):
    text = re.sub(r"[^a-z0-9 ]+", "", (text or "").casefold())
    return re.sub(r"\s+", " ", text).strip()


def student_portal(required=True):
    p = session.get("student_portal") or {}
    if not p.get("id") or time.time() - p.get("at", 0) > SESSION_HOURS * 3600:
        session.pop("student_portal", None)
        if required:
            raise StudentAuthRequired()
        return None
    row = db.one("""SELECT ca.*, s.name AS student_name, s.admission_no, s.class_id, s.date_of_birth,
                           s.active AS student_active, s.alumni_year,
                           CASE WHEN ca.role='alumni'
                                THEN 'Alumni' || COALESCE(' · class of ' || s.alumni_year, '')
                                ELSE c.name END AS class_name
                    FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                    LEFT JOIN classes c ON c.id=s.class_id
                    WHERE ca.id=? AND ca.role IN ('student','alumni')""", (p["id"],))
    if not row or not row["active"] or (row["role"] == "student" and not row["student_active"]):
        session.pop("student_portal", None)
        if required:
            raise StudentAuthRequired()
        return None
    return row


def login_rows(name):
    key = norm_name(name)
    sql = """SELECT ca.*, s.name AS student_name, s.admission_no, s.class_id, s.active AS student_active,
                    s.alumni_year, c.name AS class_name
             FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
             LEFT JOIN classes c ON c.id=s.class_id
             WHERE ca.role IN ('student','alumni') AND ca.active=1 AND (ca.role='alumni' OR s.active=1) AND """
    rows = db.query(sql + "ca.login_name=?", (key,))
    if not rows:
        rows = [r for r in db.query(sql + "1=1") if norm_name(r["student_name"]) == key]
    return rows


def general_thread():
    return db.one("SELECT * FROM comm_threads WHERE kind='general' ORDER BY id LIMIT 1")


def join_general(account_id):
    thread = general_thread()
    if thread:
        db.execute("INSERT OR IGNORE INTO comm_members(thread_id,member_kind,member_id,can_post) "
                   "VALUES(?,?,?,1)", (thread["id"], "account", account_id))
    return thread


def create_signup(values, password, confirm):
    name = re.sub(r"\s+", " ", (values.get("name") or "").strip())[:120]
    try:
        class_id = int(values.get("class_id") or "")
    except (TypeError, ValueError):
        return None, "Choose your class."
    try:
        born = datetime.date.fromisoformat(values.get("date_of_birth") or "").isoformat()
    except ValueError:
        return None, "Enter your date of birth."
    if not name:
        return None, "Type your full name as it is written in school."
    if len(password) < 8 or len(password) > 128:
        return None, "Use a password of at least 8 characters."
    if password != confirm:
        return None, "The two passwords do not match."
    cls = db.one("SELECT id FROM classes WHERE id=?", (class_id,))
    if not cls:
        return None, "Choose your class."
    candidates = db.query("SELECT * FROM students WHERE active=1 AND class_id=? AND date_of_birth=?",
                          (class_id, born))
    matches = [row for row in candidates if norm_name(row["name"]) == norm_name(name)]
    if not matches:
        return None, ("We could not find your record. Check your full name, class and date of birth, "
                      "or ask the school office.")
    student = matches[0]
    if db.one("SELECT 1 FROM comm_accounts WHERE student_id=? AND role='student'", (student["id"],)):
        return None, "You already have an account. Sign in, or ask the school office to reset your password."
    username = comm.slug_username("s", student["admission_no"])
    account_id = db.execute(
        """INSERT INTO comm_accounts(username,password_hash,role,student_id,display_name,
                                     login_name,active,approved,must_change)
           VALUES(?,?,?,?,?,?,1,0,0)""",
        (username, security.hash_pw(password), "student", student["id"], name, norm_name(name)))
    thread_id = comm.ensure_class_thread(student["class_id"])
    if thread_id:
        db.execute("INSERT OR IGNORE INTO comm_members(thread_id,member_kind,member_id,can_post) "
                   "VALUES(?,?,?,1)", (thread_id, "account", account_id))
    security.audit("Pupil created an account", name)
    return account_id, ""


def create_alumni_signup(values, password, confirm):
    name = re.sub(r"\s+", " ", (values.get("name") or "").strip())[:120]
    try:
        born = datetime.date.fromisoformat(values.get("date_of_birth") or "").isoformat()
    except ValueError:
        return None, "Enter your date of birth."
    if not name:
        return None, "Type your full name as it is written in school."
    if len(password) < 8 or len(password) > 128:
        return None, "Use a password of at least 8 characters."
    if password != confirm:
        return None, "The two passwords do not match."
    candidates = db.query("""SELECT * FROM students
                             WHERE alumni_year IS NOT NULL AND alumni_year<>'' AND date_of_birth=?""", (born,))
    matches = [row for row in candidates if norm_name(row["name"]) == norm_name(name)]
    if not matches:
        return None, ("We could not find your record among former pupils. Check your full name and date of birth "
                      "as they were in school, or ask the school office.")
    student = matches[0]
    if db.one("SELECT 1 FROM comm_accounts WHERE student_id=? AND role IN ('student','alumni')",
              (student["id"],)):
        return None, "You already have an account. Sign in, or ask the school office to reset your password."
    username = comm.slug_username("a", student["admission_no"])
    account_id = db.execute(
        """INSERT INTO comm_accounts(username,password_hash,role,student_id,display_name,
                                     login_name,active,approved,must_change)
           VALUES(?,?,?,?,?,?,1,0,0)""",
        (username, security.hash_pw(password), "alumni", student["id"], student["name"], norm_name(name)))
    security.audit("Former pupil joined as an alumnus", student["name"])
    return account_id, ""


def signup_scope(me):
    if me["role"] == "owner":
        return "1=1", ()
    return "c.form_teacher_id=?", (me["id"],)


def signup_rows(me):
    where, args = signup_scope(me)
    return db.query("""SELECT ca.id, ca.display_name, ca.created, s.name AS student_name,
                              s.admission_no, s.class_id, c.name AS class_name
                       FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                       JOIN classes c ON c.id=s.class_id
                       WHERE ca.role='student' AND ca.active=1 AND ca.approved=0 AND """ + where +
                    " ORDER BY ca.created, ca.id", args)


def signup_count():
    me = security.current_admin()
    if not me or not security.can("records"):
        return 0
    where, args = signup_scope(me)
    return db.one("""SELECT COUNT(*) FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                     JOIN classes c ON c.id=s.class_id
                     WHERE ca.role='student' AND ca.active=1 AND ca.approved=0 AND """ + where, args)[0]


def register(app):
    app.jinja_env.globals["student_signup_count"] = signup_count

    @app.errorhandler(StudentAuthRequired)
    def _student_login(_):
        return redirect(url_for("student_login", next=request.path))

    @app.route("/alumni/join", methods=["GET", "POST"])
    def alumni_join():
        if settings.all().get("social_alumni") != "1":
            abort(404)
        label = settings.all()["student_portal_label"]
        if student_portal(required=False):
            return redirect(url_for("student_home"))
        error = ""
        values = {"name": "", "date_of_birth": ""}
        sent = False
        if request.method == "POST":
            key = "alumni-join:" + (request.remote_addr or "")
            if security.throttled(key, 10, 900):
                error = "Too many sign-ups from this device. Try again later, or ask the school office."
            else:
                values = {n: (request.form.get(n) or "").strip() for n in values}
                account_id, error = create_alumni_signup(values, request.form.get("password", ""),
                                                         request.form.get("confirm", ""))
                security.record(key)
                if account_id:
                    sent = True
                    security.audit("Alumni sign-up waiting for approval", values["name"])
        return render_template("student/alumni_join.html", error=error, values=values,
                               label=label, sent=sent)

    @app.route("/student/signup", methods=["GET", "POST"])
    def student_signup():
        label = settings.all()["student_portal_label"]
        if student_portal(required=False):
            return redirect(url_for("student_home"))
        error = ""
        values = {"name": "", "class_id": "", "date_of_birth": ""}
        classes = db.query("SELECT id, name FROM classes ORDER BY sort, name")
        if request.method == "POST":
            key = "student-signup:" + (request.remote_addr or "")
            if security.throttled(key, 10, 900):
                error = "Too many sign-ups from this device. Try again later, or ask the school office."
            else:
                values = {name: (request.form.get(name) or "").strip() for name in values}
                account_id, error = create_signup(values, request.form.get("password", ""),
                                                  request.form.get("confirm", ""))
                security.record(key)
                if account_id:
                    session["student_portal"] = {"id": account_id, "at": time.time()}
                    session.permanent = True
                    flash("Your account is created. Your form teacher will check it soon.", "success")
                    return redirect(url_for("student_home"))
        return render_template("student/signup.html", error=error, values=values, classes=classes,
                               label=label, alumni_open=settings.all().get("social_alumni") == "1")

    @app.route("/student/login", methods=["GET", "POST"])
    def student_login():
        label = settings.all()["student_portal_label"]
        nxt = (request.values.get("next") or "").strip()
        if not (nxt.startswith("/") and not nxt.startswith("//")):
            nxt = ""
        if student_portal(required=False):
            return redirect(nxt or url_for("student_home"))
        error, name, choices = "", "", []
        if request.method == "POST":
            name = request.form.get("name", "").strip()[:120]
            chosen = request.form.get("class_id", "")
            key, ip_key = "student:" + norm_name(name), "student-ip:" + (request.remote_addr or "")
            if security.throttled(key, 6, 300) or security.throttled(ip_key, 20, 300):
                error = "Too many attempts. Please wait five minutes."
            else:
                rows = login_rows(name)
                if len(rows) > 1 and not chosen:
                    choices = rows
                    error = "Two pupils share this name. Choose your class and sign in again."
                else:
                    if chosen:
                        rows = [r for r in rows if str(r["class_id"]) == chosen]
                    hit = None
                    for row in rows:
                        if security.check_pw(row["password_hash"], request.form.get("password", "")):
                            hit = row
                            break
                    if hit:
                        session.clear()
                        session["student_portal"] = {"id": hit["id"], "at": time.time()}
                        session.permanent = True
                        db.execute("UPDATE comm_accounts SET last_login=? WHERE id=?",
                                   (comm.now_iso(), hit["id"]))
                        if hit["approved"]:
                            join_general(hit["id"])
                        if hit["must_change"]:
                            session["student_next"] = nxt
                            return redirect(url_for("student_password"))
                        return redirect(nxt or url_for("student_home"))
                    security.record(key)
                    security.record(ip_key)
                    error = "That name and password do not match an account."
        return render_template("student/login.html", error=error, name=name, choices=choices,
                               label=label, alumni_open=settings.all().get("social_alumni") == "1")

    @app.route("/student/password", methods=["GET", "POST"])
    def student_password():
        acc = student_portal()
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
                nxt = session.pop("student_next", "")
                return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//")
                                else url_for("student_home"))
        return render_template("student/password.html", acc=acc, error=error,
                               label=settings.all()["student_portal_label"])

    @app.route("/student")
    def student_home():
        acc = student_portal()
        if acc["must_change"]:
            return redirect(url_for("student_password"))
        if not acc["approved"]:
            return portal_page(
                "student/home.html",
                news=latest_news(3), lessons=today_lessons(acc["class_id"]),
                unread=chat_unread(acc["id"]), peers=peer_count(acc["id"]))
        viewer = {"kind": "account", "id": acc["id"], "role": acc["role"], "class_id": acc["class_id"]}
        offset = max(request.args.get("offset", type=int) or 0, 0)
        posts = social.feed_posts(viewer, offset=offset)
        stories = []
        if settings.all().get("social_stories") == "1":
            social.prune_stories()
            stories = social.active_stories()
        return portal_page("student/feed.html", posts=posts, viewer=viewer, offset=offset,
                           news=latest_news(3), online=social.online_for(viewer),
                           stories=stories, more=len(posts) == social.FEED_PAGE,
                           unread=chat_unread(acc["id"]))

    def approved(acc):
        if not acc["approved"]:
            flash("Your form teacher has not approved your account yet, so that page is locked.", "error")
            return False
        return True

    def latest_news(limit):
        return db.query("""SELECT id, title, summary, body, image, is_event, event_date, created
                           FROM news WHERE published=1 ORDER BY created DESC, id DESC LIMIT ?""", (limit,))

    def today_lessons(class_id):
        weekday = datetime.date.today().weekday()
        if weekday > 4:
            return []
        return db.query("""SELECT t.period, s.name AS subject, s.code
                           FROM timetable t JOIN subjects s ON s.id=t.subject_id
                           WHERE t.class_id=? AND t.day=? ORDER BY t.period""",
                        (class_id, DAYS[weekday]))

    def peer_count(account_id):
        return db.one("""SELECT COUNT(*) AS n FROM comm_accounts ca
                         JOIN students s ON s.id=ca.student_id
                         WHERE ca.role IN ('student','alumni') AND ca.approved=1 AND ca.active=1
                         AND (ca.role='alumni' OR s.active=1) AND ca.id<>?""", (account_id,))["n"]

    def chat_unread(account_id):
        total = 0
        for t in comm.thread_rows_for("account", account_id):
            if t["kind"] in ("general", "direct"):
                total += comm.unread_for_thread(t["id"], "account", account_id)
        return total

    def portal_page(name, **extra):
        acc = student_portal()
        if acc["must_change"] and request.endpoint != "student_password":
            return redirect(url_for("student_password"))
        values = {"acc": acc, "label": settings.all()["student_portal_label"]}
        values.setdefault("alert_count", social.alert_count({"kind": "account", "id": acc["id"]}))
        values.update(extra)
        return render_template(name, **values)

    @app.route("/student/announcements")
    def student_announcements():
        return portal_page("student/announcements.html", news=latest_news(30))

    @app.route("/student/timetable")
    def student_timetable():
        acc = student_portal()
        rows = db.query("""SELECT t.day, t.period, s.name AS subject, s.code
                           FROM timetable t JOIN subjects s ON s.id=t.subject_id
                           WHERE t.class_id=? ORDER BY t.period""", (acc["class_id"],))
        by_day = {day: [] for day in DAYS}
        for row in rows:
            by_day.setdefault(row["day"], []).append(row)
        return portal_page("student/timetable.html", by_day=by_day, days=DAYS)

    @app.route("/student/profile")
    def student_profile():
        return portal_page("student/profile.html")

    @app.route("/student/settings", methods=["GET", "POST"])
    def student_settings():
        acc = student_portal()
        if request.method == "POST":
            social.save_prefs("account", acc["id"], request.form, "student")
            flash("Your privacy choices are saved.", "success")
            return redirect(url_for("student_settings"))
        return portal_page("student/settings.html", prefs=social.prefs("account", acc["id"]))

    @app.route("/student/resources")
    def student_resources():
        acc = student_portal()
        if not approved(acc):
            return redirect(url_for("student_home"))
        return portal_page("student/resources.html", media=comm.visible_media("account", acc["id"], limit=80))

    @app.route("/student/media/<int:mid>")
    def student_media_file(mid):
        acc = student_portal()
        if not approved(acc):
            flash("Your form teacher has not approved your account yet, so that page is locked.", "error")
            return redirect(url_for("student_home"))
        row = db.one("SELECT * FROM comm_media WHERE id=?", (mid,))
        if not comm.media_visible(row, "account", acc["id"]):
            abort(404)
        target = comm_media.path(row["filename"])
        if not target:
            abort(404)
        return send_file(target, mimetype=row["mime"] or None,
                         as_attachment=request.args.get("download") == "1",
                         download_name=row["title"] + Path(row["filename"]).suffix)

    def chat_thread(acc, tid):
        thread = comm.thread_access(tid, "account", acc["id"])
        if not thread or thread["kind"] not in ("general", "direct", "group") or not thread["accepted"]:
            return None
        members = comm.thread_members(tid)
        if any(m["member_kind"] != "account" for m in members):
            return None
        if thread["kind"] == "direct" and len(members) != 2:
            return None
        return thread

    def approved_peer(account_id):
        return db.one("""SELECT ca.*, s.class_id, s.active AS student_active
                         FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                         WHERE ca.id=? AND ca.role IN ('student','alumni') AND ca.active=1 AND ca.approved=1
                         AND (ca.role='alumni' OR s.active=1)""", (account_id,))

    def direct_cards(acc):
        rows = [r for r in comm.thread_rows_for("account", acc["id"]) if r["kind"] == "direct"]
        return comm.thread_cards(rows, "account", acc["id"])

    def group_cards(acc):
        rows = [r for r in comm.thread_rows_for("account", acc["id"]) if r["kind"] == "group"]
        return comm.thread_cards(rows, "account", acc["id"])

    def peers(acc, q=""):
        sql = """SELECT ca.id, ca.display_name, s.alumni_year,
                        CASE WHEN ca.role='alumni'
                             THEN 'Alumni' || COALESCE(' · class of ' || s.alumni_year, '')
                             ELSE c.name END AS class_name
                 FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                 LEFT JOIN classes c ON c.id=s.class_id
                 WHERE ca.role IN ('student','alumni') AND ca.approved=1 AND ca.active=1
                 AND (ca.role='alumni' OR s.active=1) AND ca.id<>?"""
        args = [acc["id"]]
        if q:
            esc = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            sql += " AND ca.display_name LIKE ? ESCAPE '\\'"
            args.append(f"%{esc}%")
        sql += " ORDER BY CASE WHEN s.class_id=? THEN 0 ELSE 1 END, c.sort, c.name, ca.display_name"
        args.append(acc["class_id"])
        return db.query(sql, tuple(args))

    @app.route("/student/chat")
    def student_chat():
        acc = student_portal()
        if not approved(acc):
            return redirect(url_for("student_home"))
        return portal_page("student/chat.html", general=general_thread(), cards=direct_cards(acc),
                           groups=group_cards(acc), people=peers(acc)[:20],
                           requests=comm.thread_cards(comm.pending_rows_for("account", acc["id"]),
                                                      "account", acc["id"]))

    @app.route("/student/people")
    def student_people():
        acc = student_portal()
        if not approved(acc):
            return redirect(url_for("student_home"))
        q = (request.args.get("q") or "").strip()[:60]
        return portal_page("student/people.html", people=peers(acc, q), q=q)

    @app.route("/student/u/<int:aid>")
    def student_person(aid):
        acc = student_portal()
        if not approved(acc):
            return redirect(url_for("student_home"))
        if aid == acc["id"]:
            return redirect(url_for("student_profile"))
        person = db.one("""SELECT ca.id, ca.display_name, ca.last_seen, ca.role, s.class_id, s.alumni_year,
                                  CASE WHEN ca.role='alumni'
                                       THEN 'Alumni' || COALESCE(' · class of ' || s.alumni_year, '')
                                       ELSE c.name END AS class_name
                           FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                           LEFT JOIN classes c ON c.id=s.class_id
                           WHERE ca.id=? AND ca.role IN ('student','alumni') AND ca.active=1
                           AND ca.approved=1 AND (ca.role='alumni' OR s.active=1)""", (aid,))
        if not person:
            abort(404)
        viewer = social.member_now()
        target = {"id": person["id"], "role": person["role"], "class_id": person["class_id"]}
        return portal_page("student/person.html", person=person,
                           online=social.person_online(viewer, person),
                           show_last_seen=bool(social.prefs("account", person["id"])["last_seen"]),
                           messageable=social.can_message(viewer, "account", target))

    @app.route("/student/alerts")
    def student_alerts():
        acc = student_portal()
        if not approved(acc):
            return redirect(url_for("student_home"))
        member = {"kind": "account", "id": acc["id"]}
        social.prune_notifications()
        rows = social.notifications(member)
        social.mark_seen(member)
        return portal_page("student/alerts.html", rows=rows, unread=chat_unread(acc["id"]))

    @app.route("/student/chat/start", methods=["POST"])
    def student_chat_start():
        acc = student_portal()
        if not approved(acc):
            flash("Your form teacher has not approved your account yet, so that page is locked.", "error")
            return redirect(url_for("student_home"))
        target = request.form.get("to", type=int)
        target_row = approved_peer(target) if target else None
        if not target or target == acc["id"] or not target_row:
            flash("Choose an approved pupil or alumnus from the list.", "error")
            return redirect(url_for("student_chat"))
        member = social.member_now()
        if not social.can_message(member, "account", target_row):
            flash("This pupil chats with classmates only, so you cannot start a private chat.", "error")
            return redirect(url_for("student_chat"))
        found = comm.find_direct("account", acc["id"], "account", target)
        if found:
            return redirect(url_for("student_thread", tid=found["id"]))
        tid = comm.create_thread(
            "direct", None, None, [("account", acc["id"], 1), ("account", target, 1)],
            "account", acc["id"])
        if acc["role"] == "alumni" and target_row["role"] != "alumni":
            db.execute("""UPDATE comm_members SET accepted=0 WHERE thread_id=? AND member_kind='account'
                          AND member_id=?""", (tid, target))
            social.notify("account", target, "chat", f"{acc['display_name']} sent you a chat request.",
                          url_for("student_chat"))
            flash("Chat request sent. The pupil can reply once they accept.", "success")
            return redirect(url_for("student_chat"))
        return redirect(url_for("student_thread", tid=tid))

    def pending_request(acc, tid):
        return db.one("""SELECT t.*, m.accepted FROM comm_threads t
                         JOIN comm_members m ON m.thread_id=t.id
                         WHERE t.id=? AND t.kind='direct' AND t.archived=0
                         AND m.member_kind='account' AND m.member_id=? AND m.accepted=0""", (tid, acc["id"]))

    @app.route("/student/chat/<int:tid>/accept", methods=["POST"])
    def student_chat_accept(tid):
        acc = student_portal()
        if not approved(acc):
            return redirect(url_for("student_home"))
        thread = pending_request(acc, tid)
        if not thread:
            abort(404)
        db.execute("""UPDATE comm_members SET accepted=1 WHERE thread_id=? AND member_kind='account'
                      AND member_id=?""", (tid, acc["id"]))
        other = db.one("""SELECT member_id FROM comm_members
                          WHERE thread_id=? AND member_kind='account' AND member_id<>?""", (tid, acc["id"]))
        if other:
            social.notify("account", other["member_id"], "chat", f"{acc['display_name']} accepted your chat request.",
                          url_for("student_thread", tid=tid))
        comm.mark_read(tid, "account", acc["id"])
        flash("Chat request accepted.", "success")
        return redirect(url_for("student_thread", tid=tid))

    @app.route("/student/chat/<int:tid>/decline", methods=["POST"])
    def student_chat_decline(tid):
        acc = student_portal()
        if not approved(acc):
            return redirect(url_for("student_home"))
        thread = pending_request(acc, tid)
        if not thread:
            abort(404)
        db.execute("DELETE FROM comm_threads WHERE id=?", (tid,))
        security.audit("Pupil declined a chat request", acc["display_name"])
        flash("Chat request declined.", "success")
        return redirect(url_for("student_chat"))

    @app.route("/student/chat/<int:tid>", methods=["GET", "POST"])
    def student_thread(tid):
        acc = student_portal()
        if not approved(acc):
            flash("Your form teacher has not approved your account yet, so that page is locked.", "error")
            return redirect(url_for("student_home"))
        thread = comm.thread_access(tid, "account", acc["id"])
        if thread and not thread["accepted"]:
            flash("Accept the chat request before opening this conversation.", "error")
            return redirect(url_for("student_chat"))
        thread = chat_thread(acc, tid)
        if not thread:
            abort(404)
        if request.method == "POST":
            body = request.form.get("body", "").replace("\r", "").strip()[:4000]
            if body:
                reply_to = comm.valid_reply(tid, request.form.get("reply_to", type=int))
                comm.insert_message(tid, "account", acc["id"], acc["display_name"], body, reply_to=reply_to)
            return redirect(url_for("student_thread", tid=tid))
        msgs = comm.message_cards(tid, "account", acc["id"])
        comm.mark_read(tid, "account", acc["id"])
        title = "School common room" if thread["kind"] == "general" else comm.thread_label(
            thread, comm.thread_members(tid), "account", acc["id"])
        return portal_page("student/thread.html", thread=thread, msgs=msgs, title=title,
                           kind="account", mid=acc["id"], can_pin=thread["kind"] == "direct",
                           pinned=next((m for m in msgs if m["pinned"]), None))

    @app.route("/student/chat/<int:tid>/poll")
    def student_thread_poll(tid):
        acc = student_portal()
        if not acc["approved"] or not chat_thread(acc, tid):
            return jsonify({"error": "forbidden"}), 403
        after = request.args.get("after", type=int) or 0
        rows = db.query("""SELECT m.id, m.sender_name, m.sender_kind, m.sender_id, m.body, m.created,
                           m.edited, rm.sender_name AS reply_name, rm.body AS reply_body
                           FROM comm_messages m LEFT JOIN comm_messages rm ON rm.id=m.reply_to
                           WHERE m.thread_id=? AND m.id>? AND m.deleted=0 ORDER BY m.id""",
                        (tid, after))
        comm.mark_read(tid, "account", acc["id"])
        return jsonify({"messages": [dict(r) for r in rows],
                        "seen": comm.seen_max(tid, "account", acc["id"]),
                        "version": comm.thread_version(tid),
                        "typing": comm.typing_names_for(tid, "account", acc["id"]),
                        "unread": comm.unread_total("account", acc["id"]),
                        "cards": {str(c["id"]): {"reactions": c["reactions"], "mine": c["mine"],
                                                 "seen": c["seen"]}
                                  for c in comm.message_cards(tid, "account", acc["id"])[-60:]}})

    @app.route("/admin/records/signups")
    @security.admin_required
    def records_signups():
        me = security.current_admin()
        return render_template("admin/student_signups.html", rows=signup_rows(me), me=me)

    @app.route("/admin/records/signups/<int:account_id>/<action>", methods=["POST"])
    @security.admin_required
    def records_signup_action(account_id, action):
        if action not in ("approve", "reject"):
            abort(404)
        me = security.current_admin()
        row = db.one("""SELECT ca.*, s.name AS student_name, s.class_id, c.form_teacher_id
                        FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                        JOIN classes c ON c.id=s.class_id
                        WHERE ca.id=? AND ca.role='student'""", (account_id,))
        if not row:
            abort(404)
        if me["role"] != "owner" and row["form_teacher_id"] != me["id"]:
            abort(403)
        if not row["approved"] and row["active"]:
            if action == "approve":
                db.execute("UPDATE comm_accounts SET approved=1 WHERE id=?", (account_id,))
                join_general(account_id)
                thread_id = comm.ensure_class_thread(row["class_id"])
                if thread_id:
                    db.execute("INSERT OR IGNORE INTO comm_members(thread_id,member_kind,member_id,can_post) "
                               "VALUES(?,?,?,1)", (thread_id, "account", account_id))
                security.audit("Approved a pupil account", row["student_name"])
                flash(f"{row['student_name']} can now use the student portal.", "success")
            else:
                db.execute("UPDATE comm_accounts SET approved=0, active=0 WHERE id=?", (account_id,))
                security.audit("Refused a pupil account", row["student_name"])
                flash(f"The sign-up for {row['student_name']} was refused.", "success")
        return redirect(url_for("records_signups"))

    @app.route("/student/logout", methods=["POST"])
    def student_logout():
        session.pop("student_portal", None)
        session.pop("student_next", None)
        return redirect(url_for("student_login"))