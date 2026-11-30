"""Pupil self-service portal: sign-up, form-teacher approval and a pupil-only social space."""
import datetime
import re
import time

from flask import (abort, flash, jsonify, redirect, render_template, request, send_file,
                   session, url_for)

from . import comm, comm_media, db, security, settings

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
                           s.active AS student_active, c.name AS class_name
                    FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                    JOIN classes c ON c.id=s.class_id
                    WHERE ca.id=? AND ca.role='student'""", (p["id"],))
    if not row or not row["active"] or not row["student_active"]:
        session.pop("student_portal", None)
        if required:
            raise StudentAuthRequired()
        return None
    return row


def login_rows(name):
    key = norm_name(name)
    sql = """SELECT ca.*, s.name AS student_name, s.admission_no, s.class_id, s.active AS student_active,
                    c.name AS class_name
             FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
             JOIN classes c ON c.id=s.class_id
             WHERE ca.role='student' AND ca.active=1 AND s.active=1 AND """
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


def register(app):
    @app.errorhandler(StudentAuthRequired)
    def _student_login(_):
        return redirect(url_for("student_login", next=request.path))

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
                               label=label)

    @app.route("/student")
    def student_home():
        acc = student_portal()
        return render_template("student/home.html", acc=acc,
                               label=settings.all()["student_portal_label"])

    @app.route("/student/logout", methods=["POST"])
    def student_logout():
        session.pop("student_portal", None)
        session.pop("student_next", None)
        return redirect(url_for("student_login"))