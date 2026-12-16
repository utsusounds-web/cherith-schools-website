"""Pupil self-service portal: sign-up, form-teacher approval and a pupil-only social space."""
import datetime
import re
import time
from pathlib import Path

from flask import (abort, flash, jsonify, redirect, render_template, request, send_file,
                   session, url_for)

from . import comm, comm_media, db, pwreset, security, settings, social

SESSION_HOURS = comm.FAMILY_HOURS
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")


class StudentAuthRequired(Exception):
    pass


def norm_name(text):
    text = re.sub(r"[^a-z0-9 ]+", "", (text or "").casefold())
    return re.sub(r"\s+", " ", text).strip()


def ca_display_name(row):
    # ``row`` is usually a sqlite3.Row (no .get method); be defensive about
    # which columns the calling query selected.
    def _val(key):
        try:
            return row[key]
        except (IndexError, KeyError, TypeError):
            return None
    return (_val("display_name") or _val("student_name") or "")


def student_portal(required=True):
    p = session.get("student_portal") or {}
    if not p.get("id") or time.time() - p.get("at", 0) > SESSION_HOURS * 3600:
        session.pop("student_portal", None)
        if required:
            raise StudentAuthRequired()
        return None
    row = db.one("""SELECT ca.*, s.name AS student_name, s.admission_no, s.class_id, s.date_of_birth AS student_dob,
                           s.active AS student_active, s.alumni_year,
                           CASE WHEN ca.role='alumni'
                                THEN 'Alumni' || COALESCE(' · class of ' || s.alumni_year, '')
                                WHEN ca.role='parent' THEN 'Parent/Guardian'
                                WHEN ca.role='teacher' THEN 'Teacher'
                                WHEN s.class_id IS NOT NULL THEN c.name
                                ELSE 'Member' END AS class_name
                    FROM comm_accounts ca LEFT JOIN students s ON s.id=ca.student_id
                    LEFT JOIN classes c ON c.id=s.class_id
                    WHERE ca.id=? AND ca.role IN ('student','alumni','parent','teacher')""", (p["id"],))
    if not row or not row["active"]:
        session.pop("student_portal", None)
        if required:
            raise StudentAuthRequired()
        return None
    if row["role"] == "student" and row["student_id"] and not row["student_active"]:
        session.pop("student_portal", None)
        if required:
            raise StudentAuthRequired()
        return None
    # A password reset bumps session_version: older signed-in sessions (those
    # carrying a version) are ended. Legacy sessions without one are left be.
    try:
        current_version = row["session_version"] or 0
    except (IndexError, KeyError):
        current_version = 0
    if p.get("v") is not None and p["v"] != current_version:
        session.pop("student_portal", None)
        if required:
            raise StudentAuthRequired()
        return None
    return row


def login_rows(name):
    key = norm_name(name)
    sql = """SELECT ca.*, s.name AS student_name, s.admission_no, s.class_id, s.active AS student_active,
                    s.alumni_year, c.name AS class_name
             FROM comm_accounts ca LEFT JOIN students s ON s.id=ca.student_id
             LEFT JOIN classes c ON c.id=s.class_id
             WHERE ca.role IN ('student','alumni','parent','teacher') AND ca.active=1 AND ca.approved=1 AND """
    rows = db.query(sql + "ca.login_name=?", (key,))
    if not rows:
        rows = [r for r in db.query(sql + "1=1") if norm_name(ca_display_name(r)) == key]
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
    email = (values.get("email") or "").strip().lower()[:190]
    phone = (values.get("phone") or "").strip()[:40]
    gender = (values.get("gender") or "").strip()[:20]
    role = (values.get("role") or "student").strip().lower()
    if role == "teacher":
        return None, "Teachers have their own portal — please create your account on the Teacher Portal signup page instead."
    if role not in ("student", "parent"):
        role = "student"
    born = (values.get("date_of_birth") or "").strip()
    if born:
        try:
            born = datetime.date.fromisoformat(born).isoformat()
        except ValueError:
            return None, "Enter a valid date of birth."
    else:
        born = None
    if not name:
        return None, "Type your full name."
    if len(password) < 8 or len(password) > 128:
        return None, "Use a password of at least 8 characters."
    if password != confirm:
        return None, "The two passwords do not match."
    login_name = norm_name(name)
    if not login_name:
        return None, "Type your full name."
    existing = db.query("SELECT id FROM comm_accounts WHERE role=? AND active=1 AND login_name=?", (role, login_name))
    if existing:
        return None, "An account with this name already exists. Sign in instead."
    prefix = "s" if role == "student" else ("p" if role == "parent" else "t")
    username = comm.slug_username(prefix, login_name.replace(" ", "")[:20] or "user")
    account_id = db.execute(
        """INSERT INTO comm_accounts(username,password_hash,role,student_id,display_name,
                                     login_name,active,approved,must_change,date_of_birth,phone,gender,email)
           VALUES(?,?,?,?,?,?,1,0,0,?,?,?,?)""",
        (username, security.hash_pw(password), role, None, name, login_name, born, phone, gender, email))
    security.audit(f"{role.capitalize()} created an account (pending approval)", name)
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
    if comm.existing_account(student, "student"):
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
    # owner sees all; others see none for now (self-signup not class-bound)
    if me["role"] == "owner":
        return "1=1", ()
    return "1=0", ()


def signup_rows(me):
    where, args = signup_scope(me)
    return db.query("""SELECT ca.id, ca.display_name, ca.created, ca.date_of_birth, ca.phone, ca.gender, ca.email, ca.role
                       FROM comm_accounts ca
                       WHERE ca.role IN ('student','parent','teacher') AND ca.active=1 AND ca.approved=0 AND """ + where +
                    " ORDER BY ca.created, ca.id", args)


def signup_count():
    me = security.current_admin()
    if not me or not security.can("records"):
        return 0
    where, args = signup_scope(me)
    return db.one("""SELECT COUNT(*) FROM comm_accounts ca
                     WHERE ca.role IN ('student','parent','teacher') AND ca.active=1 AND ca.approved=0 AND """ + where, args)[0]


def pupil_choices():
    """Pupils an owner can link to a self sign-up (student = themselves, parent = their child)."""
    return db.query("""SELECT s.id, s.name, s.admission_no, s.alumni_year, c.name AS class_name
                       FROM students s LEFT JOIN classes c ON c.id=s.class_id
                       WHERE s.active=1 OR (s.alumni_year IS NOT NULL AND s.alumni_year<>'')
                       ORDER BY s.name""")


def unlinked_rows(me):
    """Approved student/parent accounts with no pupil record linked yet."""
    where, args = signup_scope(me)
    return db.query("""SELECT ca.id, ca.display_name, ca.role, ca.created
                       FROM comm_accounts ca
                       WHERE ca.role IN ('student','parent') AND ca.active=1 AND ca.approved=1
                       AND ca.student_id IS NULL AND """ + where + " ORDER BY ca.created, ca.id", args)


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
        values = {"name": "", "email": "", "date_of_birth": "", "gender": "", "phone": "", "role": "student"}
        if request.method == "POST":
            key = "student-signup:" + (request.remote_addr or "")
            if security.throttled(key, 10, 900):
                error = "Too many sign-ups from this device. Try again later, or ask the school office."
            else:
                values = {k: (request.form.get(k) or "").strip() for k in values}
                account_id, error = create_signup(values, request.form.get("password", ""),
                                                  request.form.get("confirm", ""))
                security.record(key)
                if account_id:
                    session["student_portal"] = {"id": account_id, "at": time.time()}
                    session.permanent = True
                    flash("Account created. An admin will approve you before you can access the portal.", "success")
                    return redirect(url_for("student_home"))
        return render_template("student/signup.html", error=error, values=values,
                               label=label, alumni_open=settings.all().get("social_alumni") == "1")

    @app.route("/student/login", methods=["GET", "POST"])
    def student_login():
        label = settings.all()["student_portal_label"]
        nxt = (request.values.get("next") or "").strip()
        if not (nxt.startswith("/") and not nxt.startswith("//")):
            nxt = ""
        current = student_portal(required=False)
        if current:
            bridge = _parent_bridge(current, nxt)
            if bridge:
                return bridge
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
                        try:
                            _v = hit["session_version"] or 0
                        except (IndexError, KeyError):
                            _v = 0
                        session["student_portal"] = {"id": hit["id"], "at": time.time(), "v": _v}
                        session.permanent = True
                        db.execute("UPDATE comm_accounts SET last_login=? WHERE id=?",
                                   (comm.now_iso(), hit["id"]))
                        if hit["approved"]:
                            join_general(hit["id"])
                        if hit["must_change"]:
                            session["student_next"] = nxt
                            return redirect(url_for("student_password"))
                        bridge = _parent_bridge(hit, nxt)
                        if bridge:
                            return bridge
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

    def _parent_bridge(acc, nxt=""):
        """Parents have one home: the family portal. A linked, approved parent
        arriving through the pupil login is simply taken there (the family
        session is started from the login they just completed)."""
        if acc["role"] != "parent" or not acc["approved"] or not acc["student_id"]:
            return None
        pupil = db.one("SELECT active, alumni_year FROM students WHERE id=?", (acc["student_id"],))
        if not pupil or not (pupil["active"] or pupil["alumni_year"]):
            return None
        session["comm_portal"] = {"id": acc["id"], "at": time.time()}
        session.permanent = True
        if nxt.startswith("/family") and not nxt.startswith("//"):
            return redirect(nxt)
        return redirect(url_for("family_home"))

    def _reset_lookup(who):
        """Community account for a reset request: by email, username or full
        login name. Only approved accounts with an email on file can reset."""
        who = (who or "").strip()
        if not who:
            return None
        if "@" in who:
            row = db.one("""SELECT * FROM comm_accounts WHERE email=? COLLATE NOCASE
                          AND active=1 AND approved=1 ORDER BY id LIMIT 1""", (who,))
        else:
            row = db.one("""SELECT * FROM comm_accounts WHERE (login_name=? OR username=?)
                          AND active=1 AND approved=1 ORDER BY id LIMIT 1""",
                         (norm_name(who), who))
        return row if row and row["email"] else None

    @app.route("/forgot-password")
    @app.route("/student/forgot", methods=["GET", "POST"])
    def student_forgot():
        sent = False
        if request.method == "POST":
            who = (request.form.get("who") or "").strip()[:190]
            key, ip_key = "pwreset:" + who.casefold(), "pwreset-ip:" + (request.remote_addr or "")
            if not security.throttled(key, 3, 900) and not security.throttled(ip_key, 20, 900):
                security.record(key)
                security.record(ip_key)
                row = _reset_lookup(who)
                if row:
                    pwreset.issue("account", row["id"], row["email"])
            # Same answer whether or not the account exists (no enumeration).
            sent = True
        return render_template("student/forgot.html", sent=sent, error="", done=False)

    @app.route("/student/reset", methods=["POST"])
    def student_reset():
        who = (request.form.get("who") or "").strip()[:190]
        code = (request.form.get("code") or "").strip()
        password = request.form.get("password", "")
        verify_key = "pwreset-verify:" + (request.remote_addr or "")
        error = ""
        if password != request.form.get("confirm", ""):
            error = "The two passwords do not match."
        elif len(password) < 8 or len(password) > 128:
            error = "Use a password of at least 8 characters."
        elif security.throttled(verify_key, 10, 900):
            error = "Too many attempts. Please request a new code and try again later."
        else:
            row = _reset_lookup(who)
            ok = False
            if row:
                ok, _why = pwreset.consume("account", row["id"], code, password)
            if not ok:
                security.record(verify_key)
                error = "That code is not correct or has expired. Request a new code and try again."
            if ok:
                security.audit("Password reset by emailed code", row["display_name"])
                return render_template("student/forgot.html", sent=False, error="", done=True)
        return render_template("student/forgot.html", sent=False, error=error, done=False)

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
        if acc["role"] == "parent":
            bridge = _parent_bridge(acc)
            if bridge:
                return bridge
            return portal_page("student/parent_waiting.html", news=latest_news(3))
        if acc["role"] == "teacher":
            # Community/staff teacher accounts do not belong in the pupil feed.
            # Staff teachers use the Teacher Workspace with their staff login;
            # this account is for chat/announcements and clearly says so.
            return portal_page("student/teacher_home.html", news=latest_news(5),
                               unread=chat_unread(acc["id"]))
        viewer = {"kind": "account", "id": acc["id"], "role": acc["role"], "class_id": acc["class_id"]}
        offset = max(request.args.get("offset", type=int) or 0, 0)
        posts = social.feed_posts(viewer, offset=offset)
        stories = []
        if settings.all().get("social_stories") == "1":
            social.prune_stories()
            stories = social.active_stories()
        online_ids = [int(k.split(":", 1)[1]) for k in social.online_for(viewer)
                      if k.startswith("account:") and k.split(":", 1)[1].isdigit()]
        online_people = []
        if online_ids:
            marks = ",".join("?" for _ in online_ids)
            online_people = [{"id": r["id"], "name": r["display_name"]} for r in db.query(
                f"SELECT id, display_name FROM comm_accounts WHERE id IN ({marks}) AND id<>? ORDER BY display_name",
                tuple(online_ids) + (acc["id"],))][:12]
        return portal_page("student/feed.html", posts=posts, viewer=viewer, offset=offset,
                           news=latest_news(3), online=social.online_for(viewer), online_people=online_people,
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
        if not class_id:
            return []
        weekday = datetime.date.today().weekday()
        if weekday > 4:
            return []
        return db.query("""SELECT t.period, s.name AS subject, s.code
                           FROM timetable t JOIN subjects s ON s.id=t.subject_id
                           WHERE t.class_id=? AND t.day=? ORDER BY t.period""",
                        (class_id, DAYS[weekday]))

    def peer_count(account_id):
        return db.one("""SELECT COUNT(*) AS n FROM comm_accounts ca
                         LEFT JOIN students s ON s.id=ca.student_id
                         WHERE ca.role IN ('student','alumni') AND ca.approved=1 AND ca.active=1
                         AND ca.id<>?""", (account_id,))["n"]

    def chat_unread(account_id):
        total = 0
        for t in comm.thread_rows_for("account", account_id):
            if t["kind"] in ("general", "direct", "group", "class"):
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
        media = comm.visible_media("account", acc["id"], limit=80)
        assignments = []
        if acc["class_id"]:
            assignments = db.query("""SELECT a.*, sub.name AS subject_name,
                am.title AS attachment_title, am.filename AS attachment_filename,
                (SELECT grade FROM assignment_submissions s WHERE s.assignment_id=a.id AND s.student_account_id=?) AS my_grade,
                (SELECT submitted FROM assignment_submissions s WHERE s.assignment_id=a.id AND s.student_account_id=?) AS my_submitted,
                (SELECT feedback FROM assignment_submissions s WHERE s.assignment_id=a.id AND s.student_account_id=?) AS my_feedback,
                (SELECT body FROM assignment_submissions s WHERE s.assignment_id=a.id AND s.student_account_id=?) AS my_body,
                (SELECT attachment_id FROM assignment_submissions s WHERE s.assignment_id=a.id AND s.student_account_id=?) AS my_attachment_id,
                mm.title AS my_attachment_title, mm.filename AS my_attachment_filename
                FROM assignments a LEFT JOIN subjects sub ON sub.id=a.subject_id
                LEFT JOIN comm_media am ON am.id=a.attachment_id
                LEFT JOIN comm_media mm ON mm.id=(SELECT attachment_id FROM assignment_submissions s2
                    WHERE s2.assignment_id=a.id AND s2.student_account_id=?)
                WHERE a.class_id=? ORDER BY a.created DESC LIMIT 80""",
                (acc["id"], acc["id"], acc["id"], acc["id"], acc["id"], acc["id"], acc["class_id"]))
        return portal_page("student/resources.html", media=media, assignments=assignments)

    @app.route("/student/media/<int:mid>")
    def student_media_file(mid):
        # One canonical media endpoint for all portals (comm.media_file);
        # this old pupil URL simply redirects there.
        extra = {"download": "1"} if request.args.get("download") == "1" else {}
        return redirect(url_for("media_file", mid=mid, **extra))

    def chat_thread(acc, tid):
        thread = comm.thread_access(tid, "account", acc["id"])
        if not thread or thread["kind"] not in ("general", "direct", "group", "class"):
            return None
        members = comm.thread_members(tid)
        # Direct chats are two people: pupil↔pupil, or pupil↔one staff member
        # (a teacher messaging a pupil directly). Class groups and the common
        # room may include staff; membership itself is already checked above.
        if thread["kind"] == "direct":
            others = [m for m in members if not (m["member_kind"] == "account" and m["member_id"] == acc["id"])]
            if len(members) != 2 or len(others) != 1 or others[0]["member_kind"] not in ("account", "staff"):
                return None
        if thread["kind"] == "class" and acc["class_id"] and thread["class_id"] \
                and thread["class_id"] != acc["class_id"]:
            return None
        return thread

    def approved_peer(account_id):
        return db.one("""SELECT ca.*, s.class_id, s.active AS student_active
                         FROM comm_accounts ca LEFT JOIN students s ON s.id=ca.student_id
                         WHERE ca.id=? AND ca.role IN ('student','alumni') AND ca.active=1 AND ca.approved=1""", (account_id,))

    def direct_cards(acc):
        rows = [r for r in comm.thread_rows_for("account", acc["id"]) if r["kind"] == "direct"]
        return comm.thread_cards(rows, "account", acc["id"])

    def group_cards(acc):
        rows = [r for r in comm.thread_rows_for("account", acc["id"]) if r["kind"] in ("group", "class")]
        return comm.thread_cards(rows, "account", acc["id"])

    def peers(acc, q=""):
        sql = """SELECT ca.id, ca.display_name, s.alumni_year,
                        CASE WHEN ca.role='alumni'
                             THEN 'Alumni' || COALESCE(' · class of ' || s.alumni_year, '')
                             ELSE c.name END AS class_name
                 FROM comm_accounts ca LEFT JOIN students s ON s.id=ca.student_id
                 LEFT JOIN classes c ON c.id=s.class_id
                 WHERE ca.role IN ('student','alumni') AND ca.approved=1 AND ca.active=1
                 AND (ca.role='alumni' OR s.id IS NULL OR s.active=1) AND ca.id<>?"""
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
        try:
            # Posting in the common room must just work for every approved
            # account, however it was created (login, office, approval).
            join_general(acc["id"])
            if acc["class_id"] and acc["role"] in ("student", "alumni"):
                comm.ensure_class_thread(acc["class_id"], "staff", 0)
        except Exception:
            pass
        return portal_page("student/chat.html", general=general_thread(), cards=direct_cards(acc),
                           groups=group_cards(acc), people=peers(acc)[:20])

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
                           FROM comm_accounts ca LEFT JOIN students s ON s.id=ca.student_id
                           LEFT JOIN classes c ON c.id=s.class_id
                           WHERE ca.id=? AND ca.role IN ('student','alumni') AND ca.active=1
                           AND ca.approved=1 AND (ca.role='alumni' OR s.id IS NULL OR s.active=1)""", (aid,))
        if not person:
            abort(404)
        viewer = social.member_now()
        target = {"id": person["id"], "role": person["role"], "class_id": person["class_id"]}
        return portal_page("student/person.html", person=person,
                           online=social.person_online(viewer, person),
                           show_last_seen=bool(social.prefs("account", person["id"])["last_seen"]),
                           messageable=social.can_message(viewer, "account", target),
                           blocked=social.is_blocked("account", acc["id"], "account", person["id"]),
                           posts=social.feed_posts(viewer, author={"kind": "account", "id": person["id"]}, limit=5))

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
            flash("You can’t message this account right now.", "error")
            return redirect(url_for("student_chat"))
        found = comm.find_direct("account", acc["id"], "account", target)
        if found:
            return redirect(url_for("student_thread", tid=found["id"]))
        tid = comm.create_thread(
            "direct", None, None, [("account", acc["id"], 1), ("account", target, 1)],
            "account", acc["id"])
        # Facebook-like: once approved, chat is open (no request gate)
        db.execute("UPDATE comm_members SET accepted=1 WHERE thread_id=?", (tid,))
        social.notify("account", target, "chat", f"{acc['display_name']} started a chat with you.",
                      url_for("student_thread", tid=tid))
        return redirect(url_for("student_thread", tid=tid))



    @app.route("/student/chat/<int:tid>", methods=["GET", "POST"])
    def student_thread(tid):
        acc = student_portal()
        if not approved(acc):
            flash("Your form teacher has not approved your account yet, so that page is locked.", "error")
            return redirect(url_for("student_home"))
        general = general_thread()
        if general and general["id"] == tid:
            join_general(acc["id"])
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
        return render_template("admin/student_signups.html", rows=signup_rows(me), me=me,
                               pupils=pupil_choices(), unlinked=unlinked_rows(me))

    @app.route("/admin/records/signups/<int:account_id>/link", methods=["POST"])
    @security.admin_required
    def records_signup_link(account_id):
        me = security.current_admin()
        if me["role"] != "owner":
            abort(403)
        row = db.one("SELECT * FROM comm_accounts WHERE id=? AND role IN ('student','parent')", (account_id,))
        pupil_id = request.form.get("student_id", type=int)
        pupil = db.one("SELECT * FROM students WHERE id=?", (pupil_id,)) if pupil_id else None
        if not row or not pupil:
            flash("Choose the pupil record to link to this account.", "error")
            return redirect(url_for("records_signups"))
        db.execute("UPDATE comm_accounts SET student_id=? WHERE id=?", (pupil["id"], account_id))
        try:
            join_general(account_id)
            if pupil["class_id"]:
                comm.ensure_class_thread(pupil["class_id"], "staff", 0)
        except Exception:
            pass
        security.audit("Linked an account to a pupil record", f"{row['display_name']} -> {pupil['name']}")
        flash(f"{row['display_name']} is now linked to {pupil['name']}.", "success")
        return redirect(url_for("records_signups"))

    @app.route("/admin/records/signups/<int:account_id>/<action>", methods=["POST"])
    @security.admin_required
    def records_signup_action(account_id, action):
        if action not in ("approve", "reject"):
            abort(404)
        me = security.current_admin()
        row = db.one("SELECT * FROM comm_accounts WHERE id=? AND role IN ('student','parent','teacher')", (account_id,))
        if not row:
            abort(404)
        if me["role"] != "owner":
            abort(403)
        if not row["approved"] and row["active"]:
            if action == "approve":
                # Link to a pupil record when chosen: a pupil links to
                # themselves, a parent links to their child. Without this the
                # account cannot see its class timetable, media or class group.
                pupil_id = request.form.get("student_id", type=int)
                pupil = db.one("SELECT * FROM students WHERE id=?", (pupil_id,)) if pupil_id else None
                if pupil is not None and row["role"] in ("student", "parent"):
                    db.execute("UPDATE comm_accounts SET student_id=? WHERE id=?", (pupil["id"], account_id))
                db.execute("UPDATE comm_accounts SET approved=1, active=1 WHERE id=?", (account_id,))
                try:
                    join_general(account_id)
                    if pupil is not None and pupil["class_id"]:
                        comm.ensure_class_thread(pupil["class_id"], "staff", 0)
                except Exception:
                    pass
                security.audit(f"Approved a {row['role']} account", row["display_name"])
                flash(f"{row['display_name']} ({row['role']}) approved.", "success")
            else:
                db.execute("UPDATE comm_accounts SET approved=0, active=0 WHERE id=?", (account_id,))
                security.audit(f"Rejected a {row['role']} account", row["display_name"])
                flash(f"The sign-up for {row['display_name']} was rejected.", "success")
        return redirect(url_for("records_signups"))

    def _delete_media(media_id):
        if not media_id:
            return
        old = db.one("SELECT filename, thumb FROM comm_media WHERE id=?", (media_id,))
        db.execute("DELETE FROM comm_media WHERE id=?", (media_id,))
        if old:
            comm_media.remove(old["filename"], old["thumb"])

    @app.route("/student/assignments/<int:aid>/file")
    def student_assignment_file(aid):
        acc = student_portal()
        if not approved(acc):
            return redirect(url_for("student_home"))
        a = db.one("SELECT * FROM assignments WHERE id=?", (aid,))
        if not a or a["class_id"] != acc["class_id"] or not a["attachment_id"]:
            abort(404)
        media = db.one("SELECT * FROM comm_media WHERE id=? AND archived=0", (a["attachment_id"],))
        if not media or not comm.media_visible(media, "account", acc["id"]):
            abort(404)
        target = comm_media.path(media["filename"])
        if not target:
            abort(404)
        return send_file(target, mimetype=media["mime"] or None,
                         download_name=media["title"] + Path(media["filename"]).suffix)

    @app.route("/student/assignments/<int:aid>/my-file")
    def student_assignment_my_file(aid):
        acc = student_portal()
        if not approved(acc):
            return redirect(url_for("student_home"))
        sub = db.one("""SELECT s.* FROM assignment_submissions s JOIN assignments a ON a.id=s.assignment_id
                        WHERE s.assignment_id=? AND s.student_account_id=? AND a.class_id=?""",
                     (aid, acc["id"], acc["class_id"]))
        if not sub or not sub["attachment_id"]:
            abort(404)
        media = db.one("SELECT * FROM comm_media WHERE id=? AND archived=0", (sub["attachment_id"],))
        if not media:
            abort(404)
        target = comm_media.path(media["filename"])
        if not target:
            abort(404)
        return send_file(target, mimetype=media["mime"] or None,
                         download_name=media["title"] + Path(media["filename"]).suffix)

    @app.route("/student/assignments/<int:aid>/submit", methods=["POST"])
    def student_assignment_submit(aid):
        acc = student_portal()
        if not approved(acc):
            flash("Your account is not approved yet.", "error")
            return redirect(url_for("student_home"))
        a = db.one("SELECT * FROM assignments WHERE id=?", (aid,))
        if not a or a["class_id"] != acc["class_id"]:
            abort(404)
        if acc["role"] != "student":
            flash("Only pupils can submit assignments. Parents can read progress in the family portal.", "error")
            return redirect(url_for("student_resources"))
        body = (request.form.get("body") or "").strip()[:5000]
        upload = request.files.get("file")
        has_file = bool(upload and upload.filename)
        if not body and not has_file:
            flash("Write something or attach a file before submitting.", "error")
            return redirect(url_for("student_resources"))
        existing = db.one("SELECT * FROM assignment_submissions WHERE assignment_id=? AND student_account_id=?",
                          (aid, acc["id"]))
        attachment_id = existing["attachment_id"] if existing else None
        if has_file:
            try:
                attachment_id = comm.save_attachment(
                    upload, title=f"{a['title']} — {acc['display_name']}", class_id=a["class_id"],
                    visibility="private", uploader_kind="account", uploader_id=acc["id"])
            except ValueError as exc:
                flash(str(exc), "error")
                return redirect(url_for("student_resources"))
        db.execute("""INSERT INTO assignment_submissions(assignment_id,student_account_id,body,attachment_id,submitted)
            VALUES(?,?,?,?,?) ON CONFLICT(assignment_id,student_account_id) DO UPDATE SET
            body=excluded.body, attachment_id=excluded.attachment_id, submitted=excluded.submitted,
            grade=NULL, feedback=NULL, marked_by=NULL, marked_at=NULL""",
            (aid, acc["id"], body, attachment_id, datetime.datetime.now().isoformat(timespec="seconds")))
        if has_file and existing and existing["attachment_id"] and existing["attachment_id"] != attachment_id:
            _delete_media(existing["attachment_id"])
        flash("Assignment submitted.", "success")
        return redirect(url_for("student_resources"))

    @app.route("/student/delete-account", methods=["POST"])
    def student_delete_account():
        acc = student_portal()
        if not security.check_pw(acc["password_hash"], request.form.get("password", "")):
            flash("That password is not correct, so your account was not deleted.", "error")
            return redirect(url_for("student_settings"))
        db.execute("UPDATE comm_accounts SET active=0, approved=0 WHERE id=?", (acc["id"],))
        security.audit("Account deleted by its owner", acc["display_name"])
        session.clear()
        flash("Your account has been deleted. Your school records are kept by the school office.", "success")
        return redirect(url_for("student_login"))

    @app.route("/student/logout", methods=["POST"])
    def student_logout():
        session.pop("student_portal", None)
        session.pop("student_next", None)
        return redirect(url_for("student_login"))