"""Teacher Portal: a separate home for staff teachers.

Teachers sign in at /teacher/login with their own password (a ``teacher_portal``
session, distinct from the management admin session), or create an account at
/teacher/signup and wait for management approval. Everything is limited to
the classes/subjects assigned to that teacher in Class subjects (owners see
every class). Pupils see the results in the pupil portal: assignments and
materials under Resources, class group chat under Chat, online classes under
Classes, and published report cards by admission number.
"""
import datetime
import re
import time
from functools import wraps
from pathlib import Path

from flask import abort, flash, redirect, render_template, request, session, url_for

from . import comm, comm_media, db, pwreset, security, social
from .records import (_accessible_classes, _class_allowed, _class_results, _components_for,
                      _grade, _grades_for, _subject_allowed)

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
PORTAL_HOURS = 12


def _pending(row):
    try:
        return bool(row["pending"])
    except Exception:
        return False


def _must_change(row):
    try:
        return bool(row["must_change"])
    except Exception:
        return False


def _current_teacher():
    me = security.current_admin()
    if not me or me["role"] not in ("teacher", "owner") or _pending(me):
        return None
    return me


def _me():
    me = _current_teacher()
    if not me:
        abort(403)
    return me


def portal_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        me = _current_teacher()
        if not me:
            return redirect(url_for("teacher_login", next=request.path))
        if _must_change(me) and request.endpoint not in ("teacher_password", "teacher_logout"):
            return redirect(url_for("teacher_password"))
        return view(*args, **kwargs)
    return wrapped


def _in(ids):
    return ",".join("?" for _ in ids), tuple(ids)


def _term(term_id=None):
    if term_id:
        row = db.one("SELECT * FROM terms WHERE id=?", (term_id,))
        if row:
            return row
    return db.one("SELECT * FROM terms ORDER BY is_current DESC, session DESC, id DESC LIMIT 1")


def _terms():
    return db.query("SELECT * FROM terms ORDER BY is_current DESC, session DESC, id DESC")


def _is_form_teacher(me, cls):
    return bool(cls and (me["role"] == "owner" or cls["form_teacher_id"] == me["id"]))


def _can_open_class(me, cid):
    """Teaches a subject in the class, is its form teacher, or is the owner."""
    if _class_allowed(me, cid):
        return True
    cls = db.one("SELECT * FROM classes WHERE id=?", (cid,))
    return _is_form_teacher(me, cls)


def _class_or_404(me, cid):
    cls = db.one("SELECT * FROM classes WHERE id=?", (cid,))
    if not cls or not _can_open_class(me, cid):
        abort(404)
    return cls


def _my_subjects(me, cid):
    if me["role"] == "owner":
        return db.query("""SELECT cs.subject_id, s.name AS subject_name, a.username AS teacher_name
            FROM class_subjects cs JOIN subjects s ON s.id=cs.subject_id
            LEFT JOIN admins a ON a.id=cs.teacher_id WHERE cs.class_id=? ORDER BY s.sort, s.name""", (cid,))
    return db.query("""SELECT cs.subject_id, s.name AS subject_name, a.username AS teacher_name
        FROM class_subjects cs JOIN subjects s ON s.id=cs.subject_id
        LEFT JOIN admins a ON a.id=cs.teacher_id
        WHERE cs.class_id=? AND cs.teacher_id=? ORDER BY s.sort, s.name""", (cid, me["id"]))


def _sheet_completion(term, cid, subject_id, pupil_count, component_count):
    if not term or not component_count or not pupil_count:
        return 0
    filled = db.one("""SELECT COUNT(*) AS n FROM scores sc JOIN students s ON s.id=sc.student_id
        WHERE sc.term_id=? AND sc.subject_id=? AND s.class_id=? AND s.active=1""",
        (term["id"], subject_id, cid))["n"]
    expected = pupil_count * component_count
    return round(filled * 100 / expected) if expected else 0


def register(app):
    # ---------------- teacher accounts: login / signup / password ----------------
    @app.route("/teacher/login", methods=["GET", "POST"])
    def teacher_login():
        nxt = (request.values.get("next") or "").strip()
        if not (nxt.startswith("/teacher") and not nxt.startswith("//")):
            nxt = ""
        if _current_teacher():
            return redirect(nxt or url_for("teacher_home"))
        error, who = "", ""
        if request.method == "POST":
            who = (request.form.get("username") or "").strip()[:120]
            password = request.form.get("password", "")
            key, ip_key = "teacher:" + who.casefold(), "teacher-ip:" + (request.remote_addr or "")
            if security.throttled(key, 6, 300) or security.throttled(ip_key, 20, 300):
                error = "Too many attempts. Please wait five minutes."
            else:
                rows = db.query("""SELECT * FROM admins WHERE role IN ('teacher','owner')
                    AND (username=? COLLATE NOCASE OR email=?)""", (who, who))
                hit = None
                for row in rows:
                    if security.check_pw(row["password_hash"], password):
                        hit = row
                        break
                if hit and not _pending(hit):
                    session.clear()
                    session["teacher_portal"] = {"id": hit["id"], "at": time.time(), "v": hit["session_version"]}
                    session.permanent = True
                    security.audit("Teacher signed in to the portal", hit["username"])
                    if _must_change(hit):
                        return redirect(url_for("teacher_password"))
                    return redirect(nxt or url_for("teacher_home"))
                if hit and _pending(hit):
                    error = "Your teacher account is still waiting for management approval. Please try again once it is approved."
                else:
                    security.record(key)
                    security.record(ip_key)
                    error = "That username/email and password do not match a teacher account."
        return render_template("teacher/login.html", error=error, who=who)

    @app.route("/teacher/signup", methods=["GET", "POST"])
    def teacher_signup():
        if _current_teacher():
            return redirect(url_for("teacher_home"))
        error, sent = "", False
        values = {"name": "", "email": "", "phone": "", "subjects": ""}
        if request.method == "POST":
            values = {k: (request.form.get(k) or "").strip() for k in values}
            key = "teacher-signup:" + (request.remote_addr or "")
            password = request.form.get("password", "")
            confirm = request.form.get("confirm", "")
            if security.throttled(key, 10, 900):
                error = "Too many sign-ups from this device. Try again later, or ask the school office."
            elif not values["name"]:
                error = "Type your full name."
            elif "@" not in values["email"] or "." not in values["email"].split("@")[-1]:
                error = "Type a valid email address — management may contact you about your application."
            elif len(password) < 8 or len(password) > 128:
                error = "Use a password of at least 8 characters."
            elif password != confirm:
                error = "The two passwords do not match."
            elif db.one("SELECT id FROM admins WHERE email=? COLLATE NOCASE", (values["email"],)):
                error = "An account with this email already exists. Sign in instead."
            else:
                words = re.sub(r"[^a-z0-9 ]+", "", values["name"].casefold()).split() or ["teacher"]
                base = (words[0][:1] + words[-1]) if len(words) > 1 else words[0]
                username, n = base[:24], 1
                while db.one("SELECT id FROM admins WHERE username=? COLLATE NOCASE", (username,)):
                    n += 1
                    username = f"{base[:20]}{n}"
                db.execute("""INSERT INTO admins(username,password_hash,role,email,phone,declared_subjects,pending,must_change)
                              VALUES(?,?, 'teacher', ?, ?, ?, 1, 0)""",
                           (username, security.hash_pw(password), values["email"][:190],
                            values["phone"][:40], values["subjects"][:300]))
                security.audit("Teacher sign-up waiting for approval", f"{values['name']} ({username})")
                security.record(key)
                sent = True
        return render_template("teacher/signup.html", error=error, values=values, sent=sent)

    @app.route("/teacher/logout", methods=["POST"])
    def teacher_logout():
        session.pop("teacher_portal", None)
        session.pop("admin_id", None)
        session.pop("session_version", None)
        return redirect(url_for("teacher_login"))

    @app.route("/teacher/password", methods=["GET", "POST"])
    @portal_required
    def teacher_password():
        me = _me()
        error = ""
        if request.method == "POST":
            new = request.form.get("password", "")
            if not security.check_pw(me["password_hash"], request.form.get("current", "")):
                error = "Your current password is not correct."
            elif len(new) < 8 or len(new) > 128:
                error = "Use a password of at least 8 characters."
            elif new != request.form.get("confirm", ""):
                error = "The two new passwords do not match."
            else:
                db.execute("UPDATE admins SET password_hash=?, must_change=0 WHERE id=?",
                           (security.hash_pw(new), me["id"]))
                flash("Your password has been changed.", "success")
                return redirect(url_for("teacher_home"))
        return render_template("teacher/password.html", me=me, error=error,
                               forced=_must_change(me))

    # ---------------- staff password reset by emailed code ----------------
    def _staff_reset_lookup(who):
        who = (who or "").strip()
        if not who:
            return None
        if "@" in who:
            row = db.one("""SELECT * FROM admins WHERE email=? COLLATE NOCASE ORDER BY id LIMIT 1""", (who,))
        else:
            row = db.one("SELECT * FROM admins WHERE username=? COLLATE NOCASE ORDER BY id LIMIT 1", (who,))
        if not row or _pending(row):
            return None
        return row if row["email"] else None

    @app.route("/admin/forgot-password", methods=["GET", "POST"])
    @app.route("/teacher/forgot-password", methods=["GET", "POST"])
    def admin_forgot():
        sent = done = False
        error = ""
        if request.method == "POST":
            who = (request.form.get("who") or "").strip()[:190]
            if (request.form.get("action") or "") == "reset":
                password = request.form.get("password", "")
                verify_key = "pwreset-verify:" + (request.remote_addr or "")
                if password != request.form.get("confirm", ""):
                    error = "The two passwords do not match."
                elif len(password) < 8 or len(password) > 128:
                    error = "Use a password of at least 8 characters."
                elif security.throttled(verify_key, 10, 900):
                    error = "Too many attempts. Please request a new code and try again later."
                else:
                    row = _staff_reset_lookup(who)
                    ok = False
                    if row:
                        ok, _why = pwreset.consume("admin", row["id"], (request.form.get("code") or "").strip(), password)
                    if not ok:
                        security.record(verify_key)
                        error = "That code is not correct or has expired. Request a new code and try again."
                    if ok:
                        security.audit("Staff password reset by emailed code", row["username"])
                        done = True
            else:
                key, ip_key = "pwreset:" + who.casefold(), "pwreset-ip:" + (request.remote_addr or "")
                if not security.throttled(key, 3, 900) and not security.throttled(ip_key, 20, 900):
                    security.record(key)
                    security.record(ip_key)
                    row = _staff_reset_lookup(who)
                    if row:
                        pwreset.issue("admin", row["id"], row["email"])
                sent = True
        return render_template("admin/forgot.html", sent=sent, error=error, done=done)

    # ---------------- management: teacher sign-up approvals ----------------
    @app.route("/admin/teacher-signups")
    @security.admin_required
    def teacher_signups_list():
        me = security.current_admin()
        if not me or me["role"] != "owner":
            abort(403)
        rows = db.query("SELECT * FROM admins WHERE role='teacher' AND pending=1 ORDER BY created, id")
        return render_template("admin/teacher_signups.html", rows=rows, me=me)

    @app.route("/admin/teacher-signups/<int:tid>/<action>", methods=["POST"])
    @security.admin_required
    def teacher_signup_action(tid, action):
        me = security.current_admin()
        if not me or me["role"] != "owner":
            abort(403)
        if action not in ("approve", "reject"):
            abort(404)
        row = db.one("SELECT * FROM admins WHERE id=? AND role='teacher' AND pending=1", (tid,))
        if not row:
            abort(404)
        if action == "approve":
            db.execute("UPDATE admins SET pending=0, must_change=0 WHERE id=?", (tid,))
            security.audit("Approved a teacher sign-up", row["username"])
            flash(f"{row['username']} approved. Assign their classes under Records → Class subjects.", "success")
        else:
            db.execute("UPDATE admins SET pending=2 WHERE id=?", (tid,))
            security.audit("Rejected a teacher sign-up", row["username"])
            flash("Teacher sign-up rejected.", "success")
        return redirect(url_for("teacher_signups_list"))

    # ---------------- today ----------------
    @app.route("/teacher")
    @portal_required
    def teacher_home():
        me = _me()
        classes = _accessible_classes(me)
        ids = [c["id"] for c in classes]
        for cid in ids:
            try:
                comm.ensure_class_thread(cid, "staff", me["id"])
            except Exception:
                pass
        pending, sessions, recent, today = [], [], [], []
        if ids:
            marks, args = _in(ids)
            pending = db.query(f"""SELECT s.id, s.submitted, a.title, a.id AS aid, ca.display_name
                FROM assignment_submissions s JOIN assignments a ON a.id=s.assignment_id
                JOIN comm_accounts ca ON ca.id=s.student_account_id
                WHERE a.class_id IN ({marks}) AND s.grade IS NULL ORDER BY s.submitted DESC LIMIT 20""", args)
            sessions = db.query(f"""SELECT * FROM comm_sessions s
                WHERE (s.class_id IN ({marks}) OR (s.host_kind='staff' AND s.host_id=?)
                       OR EXISTS(SELECT 1 FROM comm_attendance a WHERE a.session_id=s.id
                                 AND a.member_kind='staff' AND a.member_id=?))
                AND s.kind IN ('class','live','meeting') AND s.status IN ('scheduled','live')
                ORDER BY CASE s.status WHEN 'live' THEN 0 ELSE 1 END, s.starts_at LIMIT 10""",
                args + (me["id"], me["id"]))
            recent = db.query(f"""SELECT a.*, c.name AS class_name,
                (SELECT COUNT(*) FROM assignment_submissions s WHERE s.assignment_id=a.id) AS subs,
                (SELECT COUNT(*) FROM assignment_submissions s WHERE s.assignment_id=a.id AND s.grade IS NULL) AS unmarked
                FROM assignments a JOIN classes c ON c.id=a.class_id
                WHERE a.class_id IN ({marks}) ORDER BY a.created DESC LIMIT 8""", args)
            day = WEEKDAYS[datetime.date.today().weekday()]
            if me["role"] == "owner":
                today = db.query("""SELECT t.period, s.name AS subject, c.name AS class_name
                    FROM timetable t JOIN subjects s ON s.id=t.subject_id JOIN classes c ON c.id=t.class_id
                    WHERE t.day=? ORDER BY t.period""", (day,))
            else:
                today = db.query("""SELECT t.period, s.name AS subject, c.name AS class_name
                    FROM timetable t JOIN subjects s ON s.id=t.subject_id JOIN classes c ON c.id=t.class_id
                    JOIN class_subjects cs ON cs.class_id=t.class_id AND cs.subject_id=t.subject_id AND cs.teacher_id=?
                    WHERE t.day=? ORDER BY t.period""", (me["id"], day))
        form_classes = db.query("SELECT * FROM classes WHERE form_teacher_id=? ORDER BY sort, name", (me["id"],)) \
            if me["role"] != "owner" else []
        return render_template("teacher/home.html", me=me, classes=classes, pending=pending,
                               sessions=sessions, recent=recent, today=today, form_classes=form_classes)

    # ---------------- my classes & the class workspace ----------------
    @app.route("/teacher/classes")
    @portal_required
    def teacher_classes():
        me = _me()
        classes = _accessible_classes(me)
        rows = []
        for c in classes:
            tid = comm.ensure_class_thread(c["id"], "staff", me["id"])
            subjects = db.query("""SELECT s.name FROM class_subjects cs JOIN subjects s ON s.id=cs.subject_id
                WHERE cs.class_id=? ORDER BY s.sort, s.name""", (c["id"],))
            pupils = db.one("SELECT COUNT(*) AS n FROM students WHERE class_id=? AND active=1", (c["id"],))["n"]
            unmarked = db.one("""SELECT COUNT(*) AS n FROM assignment_submissions s JOIN assignments a ON a.id=s.assignment_id
                WHERE a.class_id=? AND s.grade IS NULL""", (c["id"],))["n"]
            rows.append({"cls": c, "thread_id": tid, "pupils": pupils, "unmarked": unmarked,
                         "subjects": ", ".join(s["name"] for s in subjects),
                         "is_form": c["form_teacher_id"] == me["id"]})
        return render_template("teacher/classes.html", me=me, rows=rows)

    @app.route("/teacher/classes/<int:cid>")
    @portal_required
    def teacher_class_workspace(cid):
        me = _me()
        cls = _class_or_404(me, cid)
        pupils = db.query("SELECT * FROM students WHERE class_id=? AND active=1 ORDER BY name", (cid,))
        my_subjects = _my_subjects(me, cid)
        all_subjects = db.query("""SELECT cs.subject_id, s.name AS subject_name, a.username AS teacher_name
            FROM class_subjects cs JOIN subjects s ON s.id=cs.subject_id
            LEFT JOIN admins a ON a.id=cs.teacher_id WHERE cs.class_id=? ORDER BY s.sort, s.name""", (cid,))
        thread_id = comm.ensure_class_thread(cid, "staff", me["id"])
        materials = db.query("""SELECT md.*, sub.name AS subject_name,
            COALESCE(a.username, ca.display_name, '') AS uploader_name
            FROM comm_media md LEFT JOIN subjects sub ON sub.id=md.subject_id
            LEFT JOIN admins a ON md.uploaded_by_kind='staff' AND a.id=md.uploaded_by_id
            LEFT JOIN comm_accounts ca ON md.uploaded_by_kind='account' AND ca.id=md.uploaded_by_id
            WHERE md.class_id=? AND md.archived=0 ORDER BY md.created DESC LIMIT 60""", (cid,))
        assignments = db.query("""SELECT a.*, sub.name AS subject_name,
            (SELECT COUNT(*) FROM assignment_submissions s WHERE s.assignment_id=a.id) AS subs,
            (SELECT COUNT(*) FROM assignment_submissions s WHERE s.assignment_id=a.id AND s.grade IS NULL) AS unmarked
            FROM assignments a LEFT JOIN subjects sub ON sub.id=a.subject_id
            WHERE a.class_id=? ORDER BY a.created DESC LIMIT 10""", (cid,))
        sessions = db.query("""SELECT * FROM comm_sessions WHERE class_id=? AND kind IN ('class','live','meeting')
            AND status IN ('scheduled','live') ORDER BY CASE status WHEN 'live' THEN 0 ELSE 1 END, starts_at LIMIT 5""", (cid,))
        term = _term()
        sheets = []
        if term:
            ncomp = len(_components_for(term))
            for s in my_subjects:
                sheets.append({**dict(s), "done": _sheet_completion(term, cid, s["subject_id"], len(pupils), ncomp)})
        today = datetime.date.today().isoformat()
        reg = db.one("SELECT COUNT(*) AS n FROM attendance WHERE day=? AND student_id IN (SELECT id FROM students WHERE class_id=?)",
                     (today, cid))["n"]
        return render_template("teacher/workspace.html", me=me, cls=cls, pupils=pupils,
                               my_subjects=my_subjects, all_subjects=all_subjects, thread_id=thread_id,
                               materials=materials, assignments=assignments, sessions=sessions,
                               sheets=sheets, term=term, reg_done=reg, reg_total=len(pupils), today=today,
                               is_form=_is_form_teacher(me, cls))

    @app.route("/teacher/classes/<int:cid>/materials", methods=["POST"])
    @portal_required
    def teacher_material_create(cid):
        me = _me()
        _class_or_404(me, cid)
        upload = request.files.get("file")
        if not upload or not upload.filename:
            flash("Choose a book or file to upload.", "error")
            return redirect(url_for("teacher_class_workspace", cid=cid))
        title = (request.form.get("title") or "").strip()[:160] or Path(upload.filename).stem
        subject_id = None
        raw = (request.form.get("subject_id") or "").strip()
        if raw:
            try:
                sid = int(raw)
                if _subject_allowed(me, cid, sid):
                    subject_id = sid
            except ValueError:
                subject_id = None
        try:
            mid = comm.save_attachment(upload, title=title, class_id=cid, visibility="class",
                                       uploader_kind="staff", uploader_id=me["id"])
        except ValueError as exc:
            flash(str(exc), "error")
            return redirect(url_for("teacher_class_workspace", cid=cid))
        db.execute("UPDATE comm_media SET subject_id=?, description=? WHERE id=?",
                   (subject_id, (request.form.get("description") or "").strip()[:500], mid))
        comm.ensure_class_thread(cid, "staff", me["id"])
        security.audit("Posted a material/book for a class", f"{title} (class {cid})")
        flash("Posted. Pupils in this class group chat can now access it under Resources.", "success")
        return redirect(url_for("teacher_class_workspace", cid=cid))

    @app.route("/teacher/materials/<int:mid>/delete", methods=["POST"])
    @portal_required
    def teacher_material_delete(mid):
        me = _me()
        row = db.one("SELECT * FROM comm_media WHERE id=? AND archived=0", (mid,))
        if not row or row["class_id"] is None or not _can_open_class(me, row["class_id"]):
            abort(404)
        if me["role"] != "owner" and not (row["uploaded_by_kind"] == "staff" and row["uploaded_by_id"] == me["id"]):
            abort(403)
        db.execute("DELETE FROM comm_media WHERE id=?", (mid,))
        comm_media.remove(row["filename"], row["thumb"])
        security.audit("Removed a class material", row["title"])
        flash("Material removed.", "success")
        return redirect(url_for("teacher_class_workspace", cid=row["class_id"]))

    # ---------------- register ----------------
    @app.route("/teacher/classes/<int:cid>/register", methods=["GET", "POST"])
    @portal_required
    def teacher_register(cid):
        me = _me()
        cls = _class_or_404(me, cid)
        day = (request.values.get("date") or datetime.date.today().isoformat())[:10]
        try:
            datetime.date.fromisoformat(day)
        except ValueError:
            day = datetime.date.today().isoformat()
        pupils = db.query("SELECT * FROM students WHERE class_id=? AND active=1 ORDER BY name", (cid,))
        if request.method == "POST":
            now = datetime.datetime.now().isoformat(timespec="seconds")
            for p in pupils:
                state = (request.form.get(f"state_{p['id']}") or "").strip()
                if state in ("present", "absent", "late"):
                    db.execute("""INSERT INTO attendance(student_id,day,state,recorded_by,updated)
                        VALUES(?,?,?,?,?) ON CONFLICT(student_id,day) DO UPDATE SET
                        state=excluded.state, recorded_by=excluded.recorded_by, updated=excluded.updated""",
                        (p["id"], day, state, me["username"], now))
            security.audit("Took the register", f"{cls['name']} {day}")
            flash(f"Register saved for {day}.", "success")
            return redirect(url_for("teacher_register", cid=cid, date=day))
        taken = {r["student_id"]: r["state"] for r in
                 db.query("SELECT student_id, state FROM attendance WHERE day=?", (day,))}
        return render_template("teacher/register.html", me=me, cls=cls, pupils=pupils,
                               taken=taken, day=day)

    # ---------------- alerts (notifications) ----------------
    @app.route("/teacher/alerts")
    @portal_required
    def teacher_alerts():
        me = _me()
        member = {"kind": "staff", "id": me["id"]}
        social.prune_notifications()
        rows = social.notifications(member)
        social.mark_seen(member)
        return render_template("teacher/alerts.html", me=me, rows=rows)

    # ---------------- timetable ----------------
    @app.route("/teacher/timetable")
    @portal_required
    def teacher_timetable():
        me = _me()
        if me["role"] == "owner":
            rows = db.query("""SELECT t.day, t.period, s.name AS subject, c.name AS class_name
                FROM timetable t JOIN subjects s ON s.id=t.subject_id JOIN classes c ON c.id=t.class_id
                ORDER BY t.day, t.period""")
        else:
            rows = db.query("""SELECT t.day, t.period, s.name AS subject, c.name AS class_name
                FROM timetable t JOIN subjects s ON s.id=t.subject_id JOIN classes c ON c.id=t.class_id
                JOIN class_subjects cs ON cs.class_id=t.class_id AND cs.subject_id=t.subject_id AND cs.teacher_id=?
                ORDER BY t.day, t.period""", (me["id"],))
        by_day = {d: [] for d in WEEKDAYS[:5]}
        for r in rows:
            by_day.setdefault(r["day"], []).append(r)
        return render_template("teacher/timetable.html", me=me, by_day=by_day, days=WEEKDAYS[:5])

    # ---------------- people picker (chat / calls / meetings) ----------------
    def _people_picker(me):
        """Everyone a teacher may start a chat, call or meeting with:
        management, fellow teachers, parents of pupils in their classes
        (for a form teacher, every parent in the form class), and pupils in
        the classes they teach."""
        class_ids = [c["id"] for c in _accessible_classes(me)]
        form_ids = [r["id"] for r in db.query("SELECT id FROM classes WHERE form_teacher_id=?", (me["id"],))]
        all_ids = sorted(set(class_ids) | set(form_ids))
        staff = db.query("""SELECT id, username, role FROM admins
                            WHERE role IN ('owner','teacher','admissions') AND pending=0 AND id<>?
                            ORDER BY role, username""", (me["id"],))
        management = [{"kind": "staff", "id": r["id"], "label": r["username"]} for r in staff if r["role"] in ("owner", "admissions")]
        teachers = [{"kind": "staff", "id": r["id"], "label": r["username"]} for r in staff if r["role"] == "teacher"]
        parents, pupils = [], []
        if all_ids:
            marks, args = _in(all_ids)
            pupils = [{"kind": "account", "id": r["id"], "label": r["display_name"]} for r in db.query(
                f"""SELECT DISTINCT ca.id, ca.display_name FROM comm_accounts ca
                    JOIN students s ON s.id=ca.student_id
                    WHERE s.class_id IN ({marks}) AND ca.role='student' AND ca.active=1 AND ca.approved=1
                    ORDER BY ca.display_name""", args)]
            parents = [{"kind": "account", "id": r["id"], "label": r["display_name"]} for r in db.query(
                f"""SELECT DISTINCT ca.id, ca.display_name FROM comm_accounts ca
                    JOIN students s ON s.id=ca.student_id
                    WHERE s.class_id IN ({marks}) AND ca.role='parent' AND ca.active=1 AND ca.approved=1
                    ORDER BY ca.display_name""", args)]
        return [("Management", management), ("Teachers", teachers),
                ("Parents in my classes", parents), ("Pupils in my classes", pupils)]

    def _picker_allowed(me):
        allowed = {}
        for _title, people in _people_picker(me):
            for p in people:
                allowed[f"{p['kind']}:{p['id']}"] = p
        return allowed

    def _parse_person(raw, allowed):
        if not raw or ":" not in raw:
            return None
        return allowed.get(raw)

    # ---------------- chat ----------------
    @app.route("/teacher/chat")
    @portal_required
    def teacher_chat():
        me = _me()
        rows = comm.thread_rows_for("staff", me["id"])
        cards = comm.thread_cards(rows, "staff", me["id"])
        return render_template("teacher/chat.html", me=me, cards=cards)

    # ---------------- subjects I teach (add / remove) ----------------
    @app.route("/teacher/subjects/add", methods=["POST"])
    @portal_required
    def teacher_subject_add():
        """A teacher claims a class+subject they teach.

        Works for as many subjects as they teach (each becomes its own score
        sheet), and again later when they are given more. Only unassigned
        pairs can be claimed; management can reassign at any time."""
        me = _me()
        cid = request.form.get("class_id", type=int)
        cls = db.one("SELECT * FROM classes WHERE id=?", (cid,)) if cid else None
        if not cls:
            abort(404)
        subject_id = request.form.get("subject_id", type=int)
        new_name = (request.form.get("new_subject_name") or "").strip()[:120]
        if new_name and not subject_id:
            existing = db.one("SELECT * FROM subjects WHERE name=? COLLATE NOCASE", (new_name,))
            if existing:
                subject_id = existing["id"]
            else:
                code = (request.form.get("new_subject_code") or "").strip()[:20]
                nxt = db.one("SELECT COALESCE(MAX(sort),0)+1 AS s FROM subjects")["s"]
                subject_id = db.execute("INSERT INTO subjects(name,code,sort) VALUES(?,?,?)",
                                        (new_name, code or None, nxt))
        subject = db.one("SELECT * FROM subjects WHERE id=?", (subject_id,)) if subject_id else None
        if not subject:
            flash("Choose a subject, or type a new subject name.", "error")
            return redirect(url_for("teacher_class_workspace", cid=cid))
        pair = db.one("SELECT * FROM class_subjects WHERE class_id=? AND subject_id=?", (cid, subject_id))
        if pair and pair["teacher_id"] == me["id"]:
            flash(f"You already teach {subject['name']} in {cls['name']}.", "error")
            return redirect(url_for("teacher_class_workspace", cid=cid))
        if pair and pair["teacher_id"] is not None:
            other = db.one("SELECT username FROM admins WHERE id=?", (pair["teacher_id"],))
            flash(f"{subject['name']} in {cls['name']} is already assigned to {other['username'] if other else 'another teacher'}. Ask management to reassign it.", "error")
            return redirect(url_for("teacher_class_workspace", cid=cid))
        if pair:
            db.execute("UPDATE class_subjects SET teacher_id=? WHERE id=?", (me["id"], pair["id"]))
        else:
            db.execute("INSERT INTO class_subjects(class_id,subject_id,teacher_id) VALUES(?,?,?)",
                       (cid, subject_id, me["id"]))
        comm.ensure_class_thread(cid, "staff", me["id"])
        security.audit("Teacher added a subject they teach", f"{cls['name']} {subject['name']}")
        flash(f"Added: you now teach {subject['name']} in {cls['name']} — its score sheet is ready.", "success")
        return redirect(url_for("teacher_score_sheet", cid=cid, subject_id=subject_id))

    @app.route("/teacher/subjects/remove", methods=["POST"])
    @portal_required
    def teacher_subject_remove():
        me = _me()
        cid = request.form.get("class_id", type=int)
        subject_id = request.form.get("subject_id", type=int)
        pair = db.one("SELECT * FROM class_subjects WHERE class_id=? AND subject_id=?", (cid, subject_id))
        if not pair or pair["teacher_id"] != me["id"]:
            abort(404)
        entered = db.one("SELECT COUNT(*) AS n FROM scores WHERE subject_id=? AND student_id IN (SELECT id FROM students WHERE class_id=?)",
                         (subject_id, cid))["n"]
        if entered:
            flash("This subject already has entered scores, so it cannot be removed here. Ask management to reassign it.", "error")
            return redirect(url_for("teacher_class_workspace", cid=cid))
        db.execute("DELETE FROM class_subjects WHERE id=?", (pair["id"],))
        security.audit("Teacher removed a subject", f"class {cid} subject {subject_id}")
        flash("Subject removed from your teaching list.", "success")
        return redirect(url_for("teacher_class_workspace", cid=cid))

    # ---------------- score sheets (per class x subject) ----------------
    @app.route("/teacher/scores")
    @portal_required
    def teacher_scores():
        me = _me()
        term = _term(request.args.get("term_id", type=int))
        if me["role"] == "owner":
            pairs = db.query("""SELECT cs.class_id, cs.subject_id, c.name AS class_name, s.name AS subject_name,
                a.username AS teacher_name FROM class_subjects cs
                JOIN classes c ON c.id=cs.class_id JOIN subjects s ON s.id=cs.subject_id
                LEFT JOIN admins a ON a.id=cs.teacher_id ORDER BY c.sort, c.name, s.sort, s.name""")
        else:
            pairs = db.query("""SELECT cs.class_id, cs.subject_id, c.name AS class_name, s.name AS subject_name,
                a.username AS teacher_name FROM class_subjects cs
                JOIN classes c ON c.id=cs.class_id JOIN subjects s ON s.id=cs.subject_id
                LEFT JOIN admins a ON a.id=cs.teacher_id
                WHERE cs.teacher_id=? ORDER BY c.sort, c.name, s.sort, s.name""", (me["id"],))
        components = _components_for(term) if term else []
        sheets = []
        for p in pairs:
            n_pupils = db.one("SELECT COUNT(*) AS n FROM students WHERE class_id=? AND active=1", (p["class_id"],))["n"]
            sheets.append({**dict(p), "done": _sheet_completion(term, p["class_id"], p["subject_id"], n_pupils, len(components)),
                           "pupils": n_pupils})
        return render_template("teacher/scores.html", me=me, term=term, terms=_terms(),
                               sheets=sheets, components=components,
                               all_subjects=db.query("SELECT * FROM subjects ORDER BY sort, name"),
                               all_classes=db.query("SELECT * FROM classes ORDER BY sort, name"))

    @app.route("/teacher/scores/<int:cid>/<int:subject_id>", methods=["GET", "POST"])
    @portal_required
    def teacher_score_sheet(cid, subject_id):
        me = _me()
        cls = _class_or_404(me, cid)
        if not _subject_allowed(me, cid, subject_id):
            abort(404)
        subject = db.one("SELECT * FROM subjects WHERE id=?", (subject_id,))
        term = _term(request.args.get("term_id", type=int) or request.form.get("term_id", type=int))
        if not term or not subject:
            abort(404)
        components = _components_for(term)
        pupils = db.query("SELECT * FROM students WHERE class_id=? AND active=1 ORDER BY name", (cid,))
        locked = bool(term["published"])
        if request.method == "POST":
            if locked:
                flash("This term is published and locked. Ask management to reopen it.", "error")
                return redirect(url_for("teacher_score_sheet", cid=cid, subject_id=subject_id, term_id=term["id"]))
            parsed, bad = {}, []
            for p in pupils:
                for comp in components:
                    raw = (request.form.get(f"s_{p['id']}_{comp['id']}") or "").strip()
                    if raw == "":
                        parsed[(p["id"], comp["id"])] = None
                        continue
                    try:
                        value = float(raw)
                    except ValueError:
                        bad.append(p["name"])
                        continue
                    if value < 0 or value > float(comp["max_score"]):
                        bad.append(p["name"])
                        continue
                    parsed[(p["id"], comp["id"])] = value
            if bad:
                flash("Check these scores — each must be a number between 0 and its maximum: " + ", ".join(sorted(set(bad))[:6]), "error")
                return redirect(url_for("teacher_score_sheet", cid=cid, subject_id=subject_id, term_id=term["id"]))
            now = datetime.datetime.now().isoformat(timespec="seconds")
            for (student_id, comp_id), value in parsed.items():
                if value is None:
                    db.execute("""DELETE FROM scores WHERE student_id=? AND subject_id=? AND term_id=? AND component_id=?""",
                               (student_id, subject_id, term["id"], comp_id))
                else:
                    db.execute("""INSERT INTO scores(student_id,subject_id,term_id,component_id,score,entered_by,updated)
                        VALUES(?,?,?,?,?,?,?) ON CONFLICT(student_id,subject_id,term_id,component_id)
                        DO UPDATE SET score=excluded.score, entered_by=excluded.entered_by, updated=excluded.updated""",
                        (student_id, subject_id, term["id"], comp_id, value, me["username"], now))
            security.audit("Entered scores", f"{cls['name']} {subject['name']} {term['session']} {term['name']}")
            flash("Score sheet saved. It now feeds each pupil's result sheet automatically.", "success")
            return redirect(url_for("teacher_score_sheet", cid=cid, subject_id=subject_id, term_id=term["id"]))
        existing = {(r["student_id"], r["component_id"]): r["score"] for r in db.query(
            "SELECT student_id, component_id, score FROM scores WHERE term_id=? AND subject_id=?",
            (term["id"], subject_id))}
        bands = _grades_for(term)
        subject_max = sum(float(c["max_score"]) for c in components)
        display = []
        for p in pupils:
            cells, total, entered = [], 0.0, 0
            for comp in components:
                v = existing.get((p["id"], comp["id"]))
                cells.append(v)
                if v is not None:
                    total += float(v)
                    entered += 1
            percent = (total / subject_max * 100) if entered and subject_max else None
            display.append({"student": p, "cells": cells, "total": total, "entered": entered,
                            "percent": percent, "grade": _grade(percent, bands)})
        return render_template("teacher/score_sheet.html", me=me, cls=cls, subject=subject, term=term,
                               terms=_terms(), components=components, display=display, locked=locked)

    # ---------------- form teacher broadsheet / print / publish ----------------
    def _form_class_or_404(me, cid):
        cls = db.one("SELECT * FROM classes WHERE id=?", (cid,))
        if not cls or not _is_form_teacher(me, cls):
            abort(404)
        return cls

    @app.route("/teacher/classes/<int:cid>/results")
    @portal_required
    def teacher_results(cid):
        me = _me()
        cls = _form_class_or_404(me, cid)
        term = _term(request.args.get("term_id", type=int))
        if not term:
            abort(404)
        data = _class_results(term, cid)
        pub = db.one("SELECT * FROM class_term_results WHERE class_id=? AND term_id=?", (cid, term["id"]))
        complete = all(s["complete"] for s in data["students"]) and bool(data["students"])
        return render_template("teacher/broadsheet.html", me=me, cls=cls, term=term, terms=_terms(),
                               data=data, pub=pub, complete=complete)

    @app.route("/teacher/classes/<int:cid>/results/remarks", methods=["POST"])
    @portal_required
    def teacher_results_remark(cid):
        me = _me()
        _form_class_or_404(me, cid)
        term = _term(request.form.get("term_id", type=int))
        student_id = request.form.get("student_id", type=int)
        pupil = db.one("SELECT * FROM students WHERE id=? AND class_id=?", (student_id, cid)) if student_id else None
        if not term or not pupil or term["published"]:
            abort(404)
        comment = (request.form.get("teacher_comment") or "").strip()[:2000]
        db.execute("""INSERT INTO report_notes(student_id,term_id,teacher_comment) VALUES(?,?,?)
            ON CONFLICT(student_id,term_id) DO UPDATE SET teacher_comment=excluded.teacher_comment""",
            (student_id, term["id"], comment))
        flash(f"Remark saved for {pupil['name']}.", "success")
        return redirect(url_for("teacher_results", cid=cid, term_id=term["id"]))

    @app.route("/teacher/classes/<int:cid>/results/publish", methods=["POST"])
    @portal_required
    def teacher_results_publish(cid):
        me = _me()
        cls = _form_class_or_404(me, cid)
        term = _term(request.form.get("term_id", type=int))
        if not term:
            abort(404)
        db.execute("""INSERT INTO class_term_results(class_id,term_id,published_by,published_at) VALUES(?,?,?,?)
            ON CONFLICT(class_id,term_id) DO UPDATE SET published_by=excluded.published_by, published_at=excluded.published_at""",
            (cid, term["id"], me["id"], datetime.datetime.now().isoformat(timespec="seconds")))
        security.audit("Published class results for parents", f"{cls['name']} {term['session']} {term['name']}")
        flash("Published. Parents can now check these results by admission number and date of birth.", "success")
        return redirect(url_for("teacher_results", cid=cid, term_id=term["id"]))

    @app.route("/teacher/classes/<int:cid>/results/unpublish", methods=["POST"])
    @portal_required
    def teacher_results_unpublish(cid):
        me = _me()
        cls = _form_class_or_404(me, cid)
        term = _term(request.form.get("term_id", type=int))
        if not term:
            abort(404)
        db.execute("DELETE FROM class_term_results WHERE class_id=? AND term_id=?", (cid, term["id"]))
        security.audit("Unpublished class results", f"{cls['name']} {term['session']} {term['name']}")
        flash("Unpublished. Parents can no longer see these results.", "success")
        return redirect(url_for("teacher_results", cid=cid, term_id=term["id"]))

    @app.route("/teacher/classes/<int:cid>/results/print")
    @portal_required
    def teacher_results_print(cid):
        me = _me()
        cls = _form_class_or_404(me, cid)
        term = _term(request.args.get("term_id", type=int))
        if not term:
            abort(404)
        data = _class_results(term, cid)
        sheets = [{**dict(r["student"]), "class_name": cls["name"]} for r in data["students"]]
        return render_template("teacher/results_print.html", me=me, cls=cls, term=term,
                               data=data, sheets=sheets, reports=data["students"])

    # ---------------- assignments (collect & mark) ----------------
    @app.route("/teacher/assignments", methods=["GET", "POST"])
    @portal_required
    def teacher_assignments():
        me = _me()
        classes = _accessible_classes(me)
        if request.method == "POST":
            try:
                class_id = int(request.form.get("class_id") or 0)
            except ValueError:
                class_id = 0
            if not _class_allowed(me, class_id):
                flash("Choose one of your assigned classes.", "error")
                return redirect(url_for("teacher_assignments"))
            title = (request.form.get("title") or "").strip()[:160]
            instructions = (request.form.get("instructions") or "").strip()[:5000]
            due_at = (request.form.get("due_at") or "").strip()
            subject_id = None
            raw = (request.form.get("subject_id") or "").strip()
            if raw:
                try:
                    sid = int(raw)
                    if _subject_allowed(me, class_id, sid):
                        subject_id = sid
                except ValueError:
                    subject_id = None
            if not title:
                flash("Give the assignment a title.", "error")
            else:
                attachment_id = None
                upload = request.files.get("file")
                if upload and upload.filename:
                    try:
                        attachment_id = comm.save_attachment(
                            upload, title=title, class_id=class_id, visibility="class",
                            uploader_kind="staff", uploader_id=me["id"])
                    except ValueError as exc:
                        flash(str(exc), "error")
                        return redirect(url_for("teacher_assignments", class_id=class_id))
                db.execute("""INSERT INTO assignments(class_id,subject_id,title,instructions,due_at,attachment_id,created_by,created)
                              VALUES(?,?,?,?,?,?,?,?)""",
                           (class_id, subject_id, title, instructions, due_at or None, attachment_id, me["id"],
                            datetime.datetime.now().isoformat(timespec="seconds")))
                security.audit("Created an assignment", f"{title} (class {class_id}, teacher portal)")
                comm.ensure_class_thread(class_id, "staff", me["id"])
                flash("Assignment posted. Pupils will see it under Resources & Assignments.", "success")
            return redirect(url_for("teacher_assignments", class_id=class_id))
        selected = request.args.get("class_id", type=int) or (classes[0]["id"] if classes else 0)
        if selected and not _class_allowed(me, selected):
            selected = classes[0]["id"] if classes else 0
        items = db.query("""SELECT a.*, c.name AS class_name, sub.name AS subject_name,
            (SELECT COUNT(*) FROM assignment_submissions s WHERE s.assignment_id=a.id) AS subs,
            (SELECT COUNT(*) FROM assignment_submissions s WHERE s.assignment_id=a.id AND s.grade IS NULL) AS unmarked
            FROM assignments a JOIN classes c ON c.id=a.class_id LEFT JOIN subjects sub ON sub.id=a.subject_id
            WHERE a.class_id=? ORDER BY a.created DESC LIMIT 100""", (selected,)) if selected else []
        subjects = db.query("""SELECT s.id, s.name FROM class_subjects cs JOIN subjects s ON s.id=cs.subject_id
            WHERE cs.class_id=? ORDER BY s.sort, s.name""", (selected,)) if selected else []
        return render_template("teacher/assignments.html", me=me, classes=classes, selected=selected,
                               items=items, subjects=subjects)

    @app.route("/teacher/assignments/<int:aid>")
    @portal_required
    def teacher_assignment_detail(aid):
        me = _me()
        a = db.one("""SELECT a.*, c.name AS class_name, sub.name AS subject_name, am.title AS attachment_title
            FROM assignments a JOIN classes c ON c.id=a.class_id LEFT JOIN subjects sub ON sub.id=a.subject_id
            LEFT JOIN comm_media am ON am.id=a.attachment_id WHERE a.id=?""", (aid,))
        if not a or not _class_allowed(me, a["class_id"]):
            abort(404)
        subs = db.query("""SELECT s.*, ca.display_name, ca.username, mm.title AS file_title
            FROM assignment_submissions s JOIN comm_accounts ca ON ca.id=s.student_account_id
            LEFT JOIN comm_media mm ON mm.id=s.attachment_id
            WHERE s.assignment_id=? ORDER BY s.submitted DESC""", (aid,))
        return render_template("teacher/assignment_detail.html", me=me, a=a, subs=subs)

    @app.route("/teacher/assignments/submissions/<int:sid>/mark", methods=["POST"])
    @portal_required
    def teacher_assignment_mark(sid):
        me = _me()
        sub = db.one("""SELECT s.*, a.class_id FROM assignment_submissions s JOIN assignments a ON a.id=s.assignment_id
                        WHERE s.id=?""", (sid,))
        if not sub or not _class_allowed(me, sub["class_id"]):
            abort(404)
        grade = (request.form.get("grade") or "").strip()[:40]
        feedback = (request.form.get("feedback") or "").strip()[:2000]
        db.execute("""UPDATE assignment_submissions SET grade=?, feedback=?, marked_by=?, marked_at=? WHERE id=?""",
                   (grade or None, feedback or None, me["id"],
                    datetime.datetime.now().isoformat(timespec="seconds"), sid))
        security.audit("Marked an assignment submission", f"submission/{sid}")
        try:
            title_row = db.one("SELECT title FROM assignments WHERE id=?", (sub["assignment_id"],))
            label = (title_row["title"] if title_row else "Assignment")
            text = f"Your assignment “{label}” was marked" + (f": {grade}." if grade else ".")
            social.notify("account", sub["student_account_id"], "assignment", text,
                          url_for("student_resources"))
        except Exception:
            pass
        flash("Submission marked. The pupil will see the grade and feedback.", "success")
        return redirect(url_for("teacher_assignment_detail", aid=sub["assignment_id"]))

    @app.route("/teacher/feed-post", methods=["POST"])
    @portal_required
    def teacher_feed_post():
        """Post to the pupil feed as staff (announcement to the school or one class)."""
        me = _me()
        body = (request.form.get("body") or "").replace("\r", "").strip()[:4000]
        if not body:
            flash("Write something first.", "error")
            return redirect(url_for("teacher_home"))
        audience = request.form.get("audience", "school")
        if audience.startswith("class:"):
            try:
                cid = int(audience.split(":", 1)[1])
            except (ValueError, IndexError):
                cid = 0
            if not _class_allowed(me, cid):
                flash("Choose everyone, or one of your assigned classes.", "error")
                return redirect(url_for("teacher_home"))
            audience = f"class:{cid}"
        else:
            audience = "school"
        db.execute("""INSERT INTO social_posts(author_kind,author_id,body,audience,group_id,photo)
                      VALUES('staff',?,?,?,?,NULL)""", (me["id"], body, audience, None))
        security.audit("Posted to the pupil feed", audience)
        flash("Posted to the pupil feed.", "success")
        return redirect(url_for("teacher_home"))

    # ---------------- chat threads (inside the portal) ----------------
    @app.route("/teacher/chat/<int:tid>", methods=["GET", "POST"])
    @portal_required
    def teacher_thread(tid):
        me = _me()
        thread = comm.thread_access(tid, "staff", me["id"])
        if not thread:
            abort(404)
        if request.method == "POST":
            body = (request.form.get("body") or "").replace("\r", "").strip()[:4000]
            if body:
                reply_to = comm.valid_reply(tid, request.form.get("reply_to", type=int))
                comm.insert_message(tid, "staff", me["id"], me["username"], body, reply_to=reply_to)
            return redirect(url_for("teacher_thread", tid=tid))
        msgs = comm.message_cards(tid, "staff", me["id"])
        comm.mark_read(tid, "staff", me["id"])
        members = comm.thread_members(tid)
        title = comm.thread_label(thread, members, "staff", me["id"])
        return render_template("teacher/thread.html", me=me, thread=thread, msgs=msgs, title=title,
                               kind="staff", mid=me["id"], members=members,
                               pinned=next((m for m in msgs if m.get("pinned")), None))

    def _notify_chat_person(me, person, tid):
        try:
            if person["kind"] == "account":
                acc = db.one("SELECT role FROM comm_accounts WHERE id=?", (person["id"],))
                url = url_for("family_thread", tid=tid) if acc and acc["role"] == "parent" \
                    else url_for("student_thread", tid=tid)
                social.notify("account", person["id"], "chat", f"{me['username']} sent you a message.", url)
            else:
                social.notify("staff", person["id"], "chat", f"{me['username']} sent you a message.",
                              url_for("comm_thread", tid=tid))
        except Exception:
            pass

    @app.route("/teacher/chat/new", methods=["GET", "POST"])
    @portal_required
    def teacher_compose():
        """Start a direct or group chat with management, a fellow teacher,
        a pupil, or a parent of a pupil in my classes (form teachers: every
        parent in their form class)."""
        me = _me()
        groups = _people_picker(me)
        allowed = _picker_allowed(me)
        if request.method == "POST":
            body = (request.form.get("body") or "").replace("\r", "").strip()[:4000]
            kind = request.form.get("kind") or "direct"
            if kind == "group":
                title = (request.form.get("title") or "").strip()[:160]
                chosen, seen = [], set()
                for raw in request.form.getlist("members"):
                    p = allowed.get(raw)
                    if p and (p["kind"], p["id"]) not in seen:
                        seen.add((p["kind"], p["id"]))
                        chosen.append(p)
                if not title:
                    flash("Give the group a name.", "error")
                    return redirect(url_for("teacher_compose"))
                if not chosen:
                    flash("Choose at least one person for the group.", "error")
                    return redirect(url_for("teacher_compose"))
                tid = comm.create_thread("group", title, None,
                                         [("staff", me["id"], 1)] + [(p["kind"], p["id"], 1) for p in chosen],
                                         "staff", me["id"])
                if body:
                    comm.insert_message(tid, "staff", me["id"], me["username"], body)
                for p in chosen:
                    _notify_chat_person(me, p, tid)
                security.audit("Started a group chat (teacher portal)", f"thread/{tid}")
                return redirect(url_for("teacher_thread", tid=tid))
            person = _parse_person(request.form.get("person") or "", allowed)
            if not person:
                flash("Choose a person from the list.", "error")
                return redirect(url_for("teacher_compose"))
            found = comm.find_direct("staff", me["id"], person["kind"], person["id"])
            if found:
                tid = found["id"]
            else:
                tid = comm.create_thread("direct", None, None,
                                         [("staff", me["id"], 1), (person["kind"], person["id"], 1)],
                                         "staff", me["id"])
                _notify_chat_person(me, person, tid)
            if body:
                comm.insert_message(tid, "staff", me["id"], me["username"], body)
            return redirect(url_for("teacher_thread", tid=tid))
        return render_template("teacher/compose.html", me=me, groups=groups)

    # ---------------- video/voice calls (inside the portal) ----------------
    @app.route("/teacher/calls")
    @portal_required
    def teacher_calls():
        me = _me()
        comm.cleanup_ringing()
        recent = db.query("""SELECT s.*, c.status AS call_status, c.caller_name, c.callee_name
                             FROM comm_sessions s JOIN comm_calls c ON c.session_id=s.id
                             JOIN comm_attendance a ON a.session_id=s.id AND a.member_kind='staff' AND a.member_id=?
                             WHERE s.kind='call' ORDER BY s.created DESC LIMIT 20""", (me["id"],))
        incoming = [{"session_id": c["session_id"], "caller": c["caller"], "created": c["created"],
                     "accept": url_for("teacher_call_answer", sid=c["session_id"]),
                     "decline": url_for("teacher_call_decline", sid=c["session_id"])}
                    for c in comm.incoming_calls("staff", me["id"])]
        return render_template("teacher/calls.html", me=me, recent=recent, incoming=incoming,
                               groups=_people_picker(me))

    @app.route("/teacher/calls/start", methods=["POST"])
    @portal_required
    def teacher_call_start():
        me = _me()
        person = _parse_person(request.form.get("person") or "", _picker_allowed(me))
        if not person:
            flash("Choose who to call from the list.", "error")
            return redirect(url_for("teacher_calls"))
        sid = comm.start_call("staff", me["id"], me["username"], person["kind"], person["id"], person["label"])
        security.audit("Started a call (teacher portal)", f"session/{sid} to {person['label']}")
        return redirect(url_for("teacher_call", sid=sid))

    def _teacher_call_row(sid):
        return db.one("""SELECT s.*, c.status AS call_status, c.caller_kind, c.caller_id, c.caller_name,
                        c.callee_kind, c.callee_id, c.callee_name, c.created AS call_created, c.answered
                        FROM comm_sessions s JOIN comm_calls c ON c.session_id=s.id
                        WHERE s.id=? AND s.kind='call'""", (sid,))

    @app.route("/teacher/calls/<int:sid>")
    @portal_required
    def teacher_call(sid):
        me = _me()
        row = _teacher_call_row(sid)
        if not row or not comm.call_access(row, "staff", me["id"]):
            abort(404)
        comm.cleanup_ringing()
        row = _teacher_call_row(sid)
        room = None
        if row["status"] == "live":
            room = comm.providers.room_details(comm.providers.config(), row, presenter=True,
                                               allow_chat=True, allow_screen=True, broadcast=False,
                                               identity=f"staff-{me['id']}", name=me["username"])
            comm.attendance_join(sid, "staff", me["id"], me["username"], "participant")
        return render_template("teacher/call.html", me=me, session=row, room=room,
                               is_caller=(row["caller_kind"] == "staff" and row["caller_id"] == me["id"]),
                               participants=comm.session_participants(sid))

    @app.route("/teacher/calls/<int:sid>/answer", methods=["POST"])
    @portal_required
    def teacher_call_answer(sid):
        me = _me()
        row = comm.call_own(sid, "staff", me["id"])
        if row["callee_kind"] == "staff" and row["callee_id"] == me["id"] and row["call_status"] == "ringing":
            comm.answer_call(row, "staff", me["id"], me["username"])
        return redirect(url_for("teacher_call", sid=sid))

    @app.route("/teacher/calls/<int:sid>/decline", methods=["POST"])
    @portal_required
    def teacher_call_decline(sid):
        me = _me()
        row = comm.call_own(sid, "staff", me["id"])
        if row["callee_kind"] == "staff" and row["callee_id"] == me["id"] and row["call_status"] == "ringing":
            comm.decline_call(row, "staff", me["id"])
        return redirect(url_for("teacher_calls"))

    @app.route("/teacher/calls/<int:sid>/end", methods=["POST"])
    @portal_required
    def teacher_call_end(sid):
        me = _me()
        row = comm.call_own(sid, "staff", me["id"])
        comm.end_call(row, "staff", me["id"])
        return redirect(url_for("teacher_calls"))

    @app.route("/teacher/calls/<int:sid>/status")
    @portal_required
    def teacher_call_status(sid):
        me = _me()
        comm.call_own(sid, "staff", me["id"])
        comm.cleanup_ringing()
        row = comm.call_own(sid, "staff", me["id"])
        from flask import jsonify
        return jsonify({"state": row["call_status"], "session": row["status"], "answered": bool(row["answered"])})

    # ---------------- meetings (inside the portal) ----------------
    @app.route("/teacher/meetings/new", methods=["GET", "POST"])
    @portal_required
    def teacher_meeting_new():
        """Schedule a meeting and invite management, teachers, pupils or
        parents — account invitees are emailed the time + join link at once
        (via comm.attendance_invite) and alerted in their portal."""
        me = _me()
        groups = _people_picker(me)
        if request.method == "POST":
            title = (request.form.get("title") or "").strip()[:120]
            if not title:
                flash("Give the meeting a short name.", "error")
                return redirect(url_for("teacher_meeting_new"))
            raw_when = (request.form.get("starts_at") or "").strip()
            try:
                when = datetime.datetime.fromisoformat(raw_when) if raw_when else comm.now() + datetime.timedelta(hours=1)
            except ValueError:
                when = comm.now() + datetime.timedelta(hours=1)
            try:
                minutes = max(15, min(240, int(request.form.get("duration", "45") or 45)))
            except ValueError:
                minutes = 45
            allowed = _picker_allowed(me)
            invitees, seen = [], set()
            for raw in request.form.getlist("members"):
                p = allowed.get(raw)
                if p and (p["kind"], p["id"]) not in seen:
                    seen.add((p["kind"], p["id"]))
                    invitees.append(p)
            sid = comm.create_session("meeting", title, (request.form.get("description") or "").strip()[:2000],
                                      "staff", me["id"], me["username"], when, minutes, access="invite",
                                      waiting=request.form.get("waiting") == "1")
            comm.invite_staff(sid, "staff", me["id"])
            for p in invitees:
                comm.attendance_invite(sid, p["kind"], p["id"], p["label"], "participant", f"staff:{me['id']}")
            security.audit("Scheduled a meeting (teacher portal)", f"session/{sid} ({len(invitees)} invited)")
            flash(f"Meeting scheduled — {len(invitees)} people invited by alert/email.", "success")
            return redirect(url_for("teacher_session_detail", sid=sid))
        default_start = (comm.now() + datetime.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
        return render_template("teacher/meeting_new.html", me=me, groups=groups, default_start=default_start)

    # ---------------- online classes (inside the portal) ----------------
    @app.route("/teacher/classes/<int:cid>/online/start", methods=["POST"])
    @portal_required
    def teacher_online_start(cid):
        """Start a live video class for this class right now.

        Every pupil account in the class is invited automatically (alert +
        email with the join link via comm.attendance_invite), and the class
        group chat is ensured. The teacher can end it from the session page
        (turning the call off for everyone)."""
        me = _me()
        cls = _class_or_404(me, cid)
        title = (request.form.get("title") or "").strip()[:120] or f"{cls['name']} online class"
        try:
            minutes = max(15, min(240, int(request.form.get("duration", "45") or 45)))
        except ValueError:
            minutes = 45
        sid = comm.create_session("class", title, (request.form.get("description") or "").strip()[:2000],
                                  "staff", me["id"], me["username"], comm.now(), minutes,
                                  class_id=cid, access="class", waiting=False)
        comm.invite_staff(sid, "staff", me["id"])
        for row in comm.class_teachers(cid):
            if row["id"] != me["id"]:
                comm.attendance_invite(sid, "staff", row["id"], row["username"], "participant", "system")
        invited = 0
        for row in comm.class_accounts(cid):
            comm.attendance_invite(sid, "account", row["id"], row["display_name"], "participant", "system")
            invited += 1
        comm.ensure_class_thread(cid, "staff", me["id"])
        row = db.one("SELECT * FROM comm_sessions WHERE id=?", (sid,))
        comm.start_session(row)
        security.audit("Started an online class (teacher portal)", f"session/{sid} class {cid}")
        flash(f"Online class started — {invited} pupil account(s) in {cls['name']} were invited by alert and email.", "success")
        return redirect(url_for("teacher_session_detail", sid=sid))
    def _session_or_404(me, sid):
        row = db.one("SELECT * FROM comm_sessions WHERE id=? AND kind<>'call'", (sid,))
        if not row or not comm.session_access(row, "staff", me["id"]):
            abort(404)
        return row

    @app.route("/teacher/sessions/<int:sid>")
    @portal_required
    def teacher_session_detail(sid):
        me = _me()
        row = _session_or_404(me, sid)
        participants = comm.session_participants(sid)
        materials = []
        if row["kind"] == "class" and row["class_id"]:
            materials = db.query("""SELECT md.*, sub.name AS subject_name FROM comm_media md
                LEFT JOIN subjects sub ON sub.id=md.subject_id
                WHERE md.class_id=? AND md.archived=0 ORDER BY md.created DESC LIMIT 30""", (row["class_id"],))
        return render_template("teacher/session.html", me=me, session=row,
                               host=comm.is_host(row, "staff", me["id"]),
                               can_manage=comm.manage_session(row, "staff", me["id"]),
                               participants=participants, materials=materials,
                               label=comm.session_label(row), live_count=comm.live_viewers(sid))

    @app.route("/teacher/sessions/<int:sid>/start", methods=["POST"])
    @portal_required
    def teacher_session_start(sid):
        me = _me()
        row = _session_or_404(me, sid)
        if not comm.manage_session(row, "staff", me["id"]):
            abort(403)
        comm.start_session(row)
        security.audit("Started a session (teacher portal)", f"session/{sid}")
        return redirect(url_for("teacher_session_detail", sid=sid))

    @app.route("/teacher/sessions/<int:sid>/end", methods=["POST"])
    @portal_required
    def teacher_session_end(sid):
        me = _me()
        row = _session_or_404(me, sid)
        if not comm.manage_session(row, "staff", me["id"]):
            abort(403)
        comm.end_session(row)
        security.audit("Ended a session (teacher portal)", f"session/{sid}")
        flash("Session ended.", "success")
        return redirect(url_for("teacher_session_detail", sid=sid))

    @app.route("/teacher/sessions/<int:sid>/room")
    @portal_required
    def teacher_session_room(sid):
        me = _me()
        row = _session_or_404(me, sid)
        if row["status"] != "live":
            return redirect(url_for("teacher_session_detail", sid=sid))
        host = comm.is_host(row, "staff", me["id"]) or me["role"] == "owner"
        comm.attendance_join(sid, "staff", me["id"], me["username"], "host" if host else "participant")
        role = comm.attendance_role(sid, "staff", me["id"]) or ("host" if host else "participant")
        presenter = role in ("host", "presenter") or (row["kind"] == "class" and host)
        room = comm.providers.room_details(comm.providers.config(), row, presenter=presenter,
                                           allow_chat=bool(row["allow_chat"]),
                                           allow_screen=bool(row["allow_screen"]),
                                           broadcast=row["kind"] == "live" and not presenter,
                                           identity=f"staff-{me['id']}", name=me["username"])
        return render_template("teacher/room.html", me=me, session=row, room=room, role=role,
                               is_host=host, presenter=presenter,
                               participants=comm.session_participants(sid),
                               label=comm.session_label(row), live_count=comm.live_viewers(sid))

    @app.route("/teacher/sessions")
    @portal_required
    def teacher_sessions():
        me = _me()
        classes = _accessible_classes(me)
        ids = [c["id"] for c in classes]
        sessions = []
        if ids:
            marks, args = _in(ids)
            sessions = db.query(f"""SELECT * FROM comm_sessions s
                WHERE (s.class_id IN ({marks}) OR (s.host_kind='staff' AND s.host_id=?)
                       OR EXISTS(SELECT 1 FROM comm_attendance a WHERE a.session_id=s.id
                                 AND a.member_kind='staff' AND a.member_id=?))
                AND s.kind IN ('class','live','meeting') ORDER BY CASE s.status WHEN 'live' THEN 0 WHEN 'scheduled' THEN 1 ELSE 2 END, s.starts_at DESC LIMIT 30""",
                args + (me["id"], me["id"]))
        return render_template("teacher/sessions.html", me=me, sessions=sessions, classes=classes)
