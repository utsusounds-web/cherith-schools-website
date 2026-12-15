"""Student records: classes, registers, assessment scores and printable report cards."""
import csv
import datetime
import io
import json
import re
import sqlite3
from decimal import Decimal, InvalidOperation
from functools import wraps

from flask import abort, flash, redirect, render_template, request, Response, send_file, url_for
from pathlib import Path

from . import comm, comm_media, crud, db, forms, security, settings, social
from .security import admin_required

ATTENDANCE_STATES = (("present", "Present"), ("absent", "Absent"), ("late", "Late"))
WEEKDAYS = [(1, "Monday"), (2, "Tuesday"), (3, "Wednesday"), (4, "Thursday"), (5, "Friday")]


def owner_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not security.can("owner"):
            abort(403)
        return view(*args, **kwargs)
    return admin_required(wrapped)


def _form_classes(me):
    if me["role"] == "owner":
        return _classes()
    return db.query("SELECT * FROM classes WHERE form_teacher_id=? ORDER BY sort, name", (me["id"],))


def students_staff_required(view):
    """Owners add anywhere; a form teacher may add pupils to the classes they look after."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        me = security.current_admin()
        if not (security.can("owner") or (me["role"] == "teacher" and _form_classes(me))):
            abort(403)
        return view(*args, **kwargs)
    return admin_required(wrapped)


def _admission_prefix():
    s = settings.all()
    chosen = re.sub(r"[^A-Za-z0-9]", "", s["pupil_no_prefix"] or "")
    if chosen:
        return chosen.upper()[:10]
    short = re.sub(r"[^A-Za-z0-9]", "", s["short_name"] or "")
    if short:
        return short.upper()[:10]
    initials = "".join(word[0] for word in re.findall(r"[A-Za-z0-9]+", s["school_name"] or ""))
    return initials.upper()[:6] or "PUPIL"


def next_admission_no(taken=None):
    """The next school number, e.g. CS/2026/001, skipping any number already in use."""
    year = datetime.date.today().year
    prefix = _admission_prefix()
    if taken is None:
        taken = {row["admission_no"].strip().casefold() for row in db.query("SELECT admission_no FROM students")}
    pattern = re.compile(rf"^{re.escape(prefix)}/{year}/(\d+)$", re.I)
    seq = max((int(m.group(1)) for m in map(pattern.match, taken) if m), default=0)
    while True:
        seq += 1
        candidate = f"{prefix}/{year}/{seq:03d}"
        if candidate.casefold() not in taken:
            taken.add(candidate.casefold())
            return candidate


def _terms():
    return db.query("SELECT * FROM terms ORDER BY is_current DESC, session DESC, id DESC")


def _pick_term(term_id=None):
    rows = _terms()
    if not rows:
        return None
    if term_id:
        for row in rows:
            if row["id"] == term_id:
                return row
        return None
    return next((row for row in rows if row["is_current"]), rows[0])


def _classes():
    return db.query("SELECT * FROM classes ORDER BY sort, name")


def _components(live=True):
    return db.query("SELECT * FROM assessment_components ORDER BY sort, id")


def _grades():
    return db.query("SELECT * FROM grade_bands ORDER BY min_percent DESC, sort, id")


def _class_options():
    return [(row["id"], row["name"]) for row in _classes()]


def _teacher_options():
    return [(row["id"], row["username"]) for row in
            db.query("SELECT id, username FROM admins WHERE role IN ('owner','teacher') ORDER BY username")]


def _pairs(me):
    sql = """SELECT cs.class_id, cs.subject_id, c.name AS class_name, s.name AS subject_name, s.code AS subject_code
             FROM class_subjects cs JOIN classes c ON c.id=cs.class_id JOIN subjects s ON s.id=cs.subject_id"""
    if me["role"] == "owner":
        return db.query(sql + " ORDER BY c.sort, c.name, s.sort, s.name")
    return db.query(sql + " WHERE cs.teacher_id=? ORDER BY c.sort, c.name, s.sort, s.name", (me["id"],))


def _class_allowed(me, class_id):
    if me["role"] == "owner":
        return bool(db.one("SELECT 1 FROM classes WHERE id=?", (class_id,)))
    return bool(db.one("SELECT 1 FROM class_subjects WHERE class_id=? AND teacher_id=?", (class_id, me["id"])))


def _subject_allowed(me, class_id, subject_id):
    if me["role"] == "owner":
        return bool(db.one("SELECT 1 FROM class_subjects WHERE class_id=? AND subject_id=?", (class_id, subject_id)))
    return bool(db.one("SELECT 1 FROM class_subjects WHERE class_id=? AND subject_id=? AND teacher_id=?",
                       (class_id, subject_id, me["id"])))


def _accessible_classes(me):
    if me["role"] == "owner":
        return _classes()
    return db.query("""SELECT DISTINCT c.* FROM classes c JOIN class_subjects cs ON cs.class_id=c.id
                       WHERE cs.teacher_id=? ORDER BY c.sort, c.name""", (me["id"],))


def _student(student_id):
    row = db.one("SELECT s.*, c.name AS class_name FROM students s JOIN classes c ON c.id=s.class_id WHERE s.id=?",
                 (student_id,))
    if not row:
        abort(404)
    return row


def _day(value, fallback=None):
    try:
        return datetime.date.fromisoformat(value or "").isoformat()
    except ValueError:
        return fallback


def _num(value):
    return "" if value is None else (f"{value:g}" if isinstance(value, (int, float)) else str(value))


def _grade(percent, bands):
    if percent is None:
        return None
    for band in bands:
        if percent >= band["min_percent"]:
            return band
    return None


def _load_json(raw, fallback):
    try:
        value = json.loads(raw or "")
    except (TypeError, ValueError):
        return fallback
    return value if isinstance(value, (list, dict)) else fallback


def _components_for(term):
    if term["published"] and term["components_snapshot"]:
        return _load_json(term["components_snapshot"], [])
    return [dict(row) for row in _components()]


def _grades_for(term):
    if term["published"] and term["grades_snapshot"]:
        return _load_json(term["grades_snapshot"], [])
    return [dict(row) for row in _grades()]


def _subjects_for(term, class_id):
    if term["published"] and term["subjects_snapshot"]:
        snapshot = _load_json(term["subjects_snapshot"], {})
        if str(class_id) in snapshot:
            return snapshot[str(class_id)]
    return [dict(row) for row in db.query(
        """SELECT s.id, s.name, s.code, s.sort FROM class_subjects cs JOIN subjects s ON s.id=cs.subject_id
           WHERE cs.class_id=? ORDER BY s.sort, s.name""", (class_id,))]


def _attendance_for(term, student_ids):
    if not student_ids:
        return {}
    where, args = ["student_id IN (%s)" % ",".join("?" for _ in student_ids)], list(student_ids)
    if term["start_date"]:
        where.append("day>=?")
        args.append(term["start_date"])
    if term["end_date"]:
        where.append("day<=?")
        args.append(term["end_date"])
    rows = db.query("SELECT student_id, COUNT(*) AS total, "
                    "SUM(CASE WHEN state IN ('present','late') THEN 1 ELSE 0 END) AS present, "
                    "SUM(CASE WHEN state='late' THEN 1 ELSE 0 END) AS late "
                    "FROM attendance WHERE " + " AND ".join(where) + " GROUP BY student_id", args)
    return {row["student_id"]: {"total": row["total"], "present": row["present"] or 0, "late": row["late"] or 0}
            for row in rows}


def _rank(values):
    """Competition ranking: tied scores share a position."""
    ordered = sorted(values, key=lambda item: item[1], reverse=True)
    result, position, previous = {}, 1, None
    for index, (key, value) in enumerate(ordered):
        if previous is not None and value != previous:
            position = index + 1
        result[key] = position
        previous = value
    return result


def _class_results(term, class_id):
    components = _components_for(term)
    bands = _grades_for(term)
    subjects = _subjects_for(term, class_id)
    if term["published"]:
        students = db.query("""SELECT s.* FROM students s WHERE s.class_id=? AND
                               (s.active=1 OR EXISTS(SELECT 1 FROM scores x WHERE x.student_id=s.id AND x.term_id=?))
                               ORDER BY s.name""", (class_id, term["id"]))
    else:
        students = db.query("SELECT s.* FROM students s WHERE s.class_id=? AND s.active=1 ORDER BY s.name", (class_id,))
    student_ids = [row["id"] for row in students]
    subject_ids = [row["id"] for row in subjects]
    scores = {}
    if student_ids and subject_ids:
        score_rows = db.query("SELECT * FROM scores WHERE term_id=? AND subject_id IN (%s)"
                              % ",".join("?" for _ in subject_ids),
                              [term["id"]] + subject_ids)
        scores = {(row["student_id"], row["subject_id"], row["component_id"]): row["score"] for row in score_rows}
    notes = {row["student_id"]: dict(row) for row in db.query(
        "SELECT * FROM report_notes WHERE term_id=? AND student_id IN (%s)"
        % ",".join("?" for _ in student_ids), [term["id"]] + student_ids)} if student_ids else {}
    attendance = _attendance_for(term, student_ids)

    results, subject_totals = [], {}
    for student in students:
        rows, total, obtainable, recorded = [], 0, 0, 0
        for subject in subjects:
            cells, subject_total, entered = [], 0, 0
            for component in components:
                value = scores.get((student["id"], subject["id"], component["id"]))
                cells.append({"name": component["name"], "max_score": component["max_score"],
                              "score": value, "entered": value is not None})
                if value is not None:
                    subject_total += value
                    entered += 1
            subject_max = sum(component["max_score"] for component in components)
            percent = (subject_total / subject_max * 100) if entered and subject_max else None
            row = {"id": subject["id"], "name": subject["name"], "code": subject.get("code"),
                   "components": cells, "total": subject_total, "max_score": subject_max,
                   "entered": entered, "complete": bool(components) and entered == len(components),
                   "percent": percent, "grade": _grade(percent, bands), "position": None}
            rows.append(row)
            subject_totals.setdefault(subject["id"], []).append((student["id"], subject_total))
            if entered:
                total += subject_total
                obtainable += subject_max
                recorded += 1
        percent = (total / obtainable * 100) if obtainable else None
        results.append({"student": student, "subjects": rows, "total": total, "obtainable": obtainable,
                        "percent": percent, "grade": _grade(percent, bands), "recorded_subjects": recorded,
                        "complete": bool(rows) and all(row["complete"] for row in rows),
                        "attendance": attendance.get(student["id"], {"total": 0, "present": 0, "late": 0}),
                        "notes": notes.get(student["id"], {}), "position": None})

    for subject_id, values in subject_totals.items():
        ranked = _rank([(student_id, total) for student_id, total in values if total])
        for result in results:
            for row in result["subjects"]:
                if row["id"] == subject_id and row["entered"]:
                    row["position"] = ranked.get(result["student"]["id"])
    overall = _rank([(result["student"]["id"], result["total"]) for result in results if result["recorded_subjects"]])
    for result in results:
        result["position"] = overall.get(result["student"]["id"])
    return {"students": results, "components": components, "subjects": subjects, "bands": bands}


def _missing_scores(term_id):
    components = _components()
    if not components:
        return None, "Add at least one assessment component before publishing."
    classes = db.query("SELECT DISTINCT s.class_id FROM scores sc JOIN students s ON s.id=sc.student_id WHERE sc.term_id=?",
                       (term_id,))
    if not classes:
        return None, "Enter assessment scores before publishing."
    missing = 0
    for row in classes:
        class_id = row["class_id"]
        subjects = _subjects_for({"published": 0, "subjects_snapshot": None}, class_id)
        students = db.query("SELECT id FROM students WHERE class_id=? AND active=1", (class_id,))
        expected = len(subjects) * len(students) * len(components)
        present = db.one("""SELECT COUNT(*) FROM scores sc JOIN students s ON s.id=sc.student_id
                            WHERE sc.term_id=? AND s.class_id=? AND s.active=1""", (term_id, class_id))[0]
        missing += max(0, expected - present)
    return missing, ""


def _subject_snapshot():
    rows = db.query("""SELECT cs.class_id, s.id, s.name, s.code, s.sort FROM class_subjects cs
                       JOIN subjects s ON s.id=cs.subject_id ORDER BY cs.class_id, s.sort, s.name""")
    data = {}
    for row in rows:
        data.setdefault(str(row["class_id"]), []).append(
            {"id": row["id"], "name": row["name"], "code": row["code"], "sort": row["sort"]})
    return data


def register(app):
    def records_home():
        me = security.current_admin()
        term = _pick_term()
        classes = _accessible_classes(me)
        pairs = _pairs(me)
        if me["role"] == "owner":
            pupils = db.one("SELECT COUNT(*) FROM students WHERE active=1")[0]
        elif classes:
            pupils = db.one("SELECT COUNT(*) FROM students WHERE active=1 AND class_id IN (%s)"
                            % ",".join("?" for _ in classes), [c["id"] for c in classes])[0]
        else:
            pupils = 0
        summary = {"classes": len(classes), "students": pupils, "scores": db.one("SELECT COUNT(*) FROM scores")[0]}
        checklist = [(label, done, link, why) for label, done, link, why in (
            ("Create a class", db.one("SELECT COUNT(*) FROM classes")[0] > 0, url_for("records_classes_list"),
             "For example JSS 1, JSS 2 or Primary 5."),
            ("Add subjects", db.one("SELECT COUNT(*) FROM subjects")[0] > 0, url_for("records_subjects_list"),
             "Mathematics, English, Basic Science and so on."),
            ("Add students", db.one("SELECT COUNT(*) FROM students")[0] > 0, url_for("records_students"),
             "Leave the admission number empty and the school numbers each pupil."),
            ("Assign subjects to classes", db.one("SELECT COUNT(*) FROM class_subjects")[0] > 0,
             url_for("records_assignments_list"), "Choose the teacher responsible for each subject."),
            ("Create a term", db.one("SELECT COUNT(*) FROM terms")[0] > 0, url_for("records_terms_list"),
             "Scores and report cards belong to one term."),
            ("Check assessment weights and grades", db.one("SELECT COUNT(*) FROM assessment_components")[0] > 0
             and db.one("SELECT COUNT(*) FROM grade_bands")[0] > 0,
             url_for("records_components_list"), "Defaults are CA 1, CA 2 and Exam, but you can change them."),
            ("Enter scores", summary["scores"] > 0, url_for("records_scores"),
             "Open a class and subject, then enter each pupil’s marks."),
        )]
        return render_template("admin/records_home.html", term=term, classes=classes, pairs=pairs,
                               summary=summary, checklist=checklist, me=me,
                               form_classes=_form_classes(me) if me["role"] != "owner" else [])

    app.add_url_rule("/admin/records", "records_home", admin_required(records_home))

    # ---------------- setup ----------------
    crud.register(app, owner_required, slug="records_classes", path="/admin/records/classes",
                  title="Classes", singular="Class", table="classes",
                  note="Create the classes that pupils belong to. A class cannot be deleted while it still has pupils or subjects. If your school has several campuses, you can attach each class to a branch.",
                  fields=[{"name": "name", "label": "Class name", "required": True, "maxlength": 80},
                          {"name": "branch_id", "label": "Branch or campus (optional)", "type": "select",
                           "options": lambda: [(row["id"], row["name"]) for row in
                                               db.query("SELECT id, name FROM branches ORDER BY is_main DESC, sort, name")],
                           "help": "Leave as “Not set” if your school has one campus."},
                          {"name": "form_teacher_id", "label": "Form teacher (optional)", "type": "select",
                           "options": _teacher_options,
                           "help": "The form teacher approves pupil accounts and can add pupils to this class."},
                          {"name": "sort", "label": "Order (1 comes first)", "type": "number", "min": 0, "max": 999, "default": 0}],
                  columns=[("name", "Class"), ("branch_name", "Branch"), ("form_teacher", "Form teacher"), ("sort", "Order")],
                  list_sql="""SELECT c.id, c.name, COALESCE(b.name, '—') AS branch_name,
                              COALESCE(a.username, '—') AS form_teacher, c.sort
                              FROM classes c LEFT JOIN branches b ON b.id=c.branch_id
                              LEFT JOIN admins a ON a.id=c.form_teacher_id ORDER BY c.sort, c.name""")
    crud.register(app, owner_required, slug="records_subjects", path="/admin/records/subjects",
                  title="Subjects", singular="Subject", table="subjects",
                  note="A subject can be offered by several classes. A subject with scores cannot be deleted.",
                  fields=[{"name": "name", "label": "Subject name", "required": True, "maxlength": 80},
                          {"name": "code", "label": "Short code (optional)", "maxlength": 20, "help": "For example MTH or ENG."},
                          {"name": "sort", "label": "Order (1 comes first)", "type": "number", "min": 0, "max": 999, "default": 0}],
                  columns=[("name", "Subject"), ("code", "Code"), ("sort", "Order")],
                  before_delete=lambda row: ("Scores already exist for this subject. Remove those scores before deleting it."
                                             if db.one("SELECT 1 FROM scores WHERE subject_id=? LIMIT 1", (row["id"],)) else ""),
                  list_sql="SELECT id, name, code, sort FROM subjects ORDER BY sort, name")
    crud.register(app, owner_required, slug="records_assignments", path="/admin/records/assignments",
                  title="Class subjects", singular="Class subject", table="class_subjects",
                  note="Choose the class, subject and teacher. Teachers can only open registers, scores and reports for classes where they are assigned here.",
                  fields=[{"name": "class_id", "label": "Class", "type": "select", "required": True, "options": _class_options},
                          {"name": "subject_id", "label": "Subject", "type": "select", "required": True,
                           "options": lambda: [(row["id"], row["name"]) for row in db.query("SELECT id,name FROM subjects ORDER BY sort,name")]},
                          {"name": "teacher_id", "label": "Teacher", "type": "select", "required": True, "options": _teacher_options}],
                  columns=[("class_name", "Class"), ("subject_name", "Subject"), ("teacher_name", "Teacher")],
                  before_delete=lambda row: ("Scores already exist for this class and subject. Keep the assignment, or remove the scores first."
                                             if db.one("SELECT 1 FROM scores WHERE subject_id=? AND student_id IN "
                                                       "(SELECT id FROM students WHERE class_id=?) LIMIT 1",
                                                       (row["subject_id"], row["class_id"])) else ""),
                  list_sql="""SELECT cs.id, c.name AS class_name, s.name AS subject_name, COALESCE(a.username,'Unassigned') AS teacher_name
                              FROM class_subjects cs JOIN classes c ON c.id=cs.class_id JOIN subjects s ON s.id=cs.subject_id
                              LEFT JOIN admins a ON a.id=cs.teacher_id ORDER BY c.sort, c.name, s.sort, s.name""")
    crud.register(app, owner_required, slug="records_terms", path="/admin/records/terms",
                  title="Terms", singular="Term", table="terms",
                  note="Scores, attendance and report cards belong to a term. Tick one term as current so it opens by default.",
                  fields=[{"name": "session", "label": "Session", "required": True, "maxlength": 30, "help": "For example 2026/2027."},
                          {"name": "name", "label": "Term name", "required": True, "maxlength": 40, "help": "For example First term."},
                          {"name": "start_date", "label": "First day", "type": "date"},
                          {"name": "end_date", "label": "Last day", "type": "date"},
                          {"name": "is_current", "label": "This is the current term", "type": "bool"}],
                  columns=[("session", "Session"), ("name", "Term"), ("dates", "Dates"), ("current_text", "Current"),
                           ("published_text", "Results")],
                  after_save=lambda saved, values, editing: db.execute(
                      "UPDATE terms SET is_current=0 WHERE id<>? AND ?=1", (saved, values.get("is_current") or 0)),
                  before_delete=lambda row: ("This term has scores or report comments. Keep it for the records."
                                             if db.one("SELECT 1 FROM scores WHERE term_id=? LIMIT 1", (row["id"],))
                                             or db.one("SELECT 1 FROM report_notes WHERE term_id=? LIMIT 1", (row["id"],)) else ""),
                  list_sql="""SELECT id, session, name,
                              COALESCE(start_date,'') || CASE WHEN end_date IS NOT NULL THEN ' to ' || end_date ELSE '' END AS dates,
                              CASE is_current WHEN 1 THEN 'Yes' ELSE 'No' END AS current_text,
                              CASE published WHEN 1 THEN 'Published' ELSE 'Draft' END AS published_text
                              FROM terms ORDER BY is_current DESC, session DESC, id DESC""")
    crud.register(app, owner_required, slug="records_components", path="/admin/records/components",
                  title="Assessment weights", singular="Assessment component", table="assessment_components",
                  note="The marks that make up each subject. The default is CA 1 (20) + CA 2 (20) + Exam (60) = 100. Change these before publishing results.",
                  fields=[{"name": "name", "label": "Component name", "required": True, "maxlength": 30},
                          {"name": "max_score", "label": "Maximum score", "type": "number", "decimal": True,
                           "required": True, "min": 0.01, "max": 1000, "step": "0.01"},
                          {"name": "sort", "label": "Order (1 comes first)", "type": "number", "min": 0, "max": 999, "default": 0}],
                  columns=[("name", "Component"), ("max_score", "Maximum"), ("sort", "Order")],
                  before_delete=lambda row: ("Scores use this component. Remove the scores first, or keep the component."
                                             if db.one("SELECT 1 FROM scores WHERE component_id=? LIMIT 1", (row["id"],)) else ""),
                  list_sql="SELECT id, name, max_score, sort FROM assessment_components ORDER BY sort, id")
    crud.register(app, owner_required, slug="records_grades", path="/admin/records/grades",
                  title="Grade scale", singular="Grade", table="grade_bands",
                  note="A percentage earns the first grade whose minimum it reaches. Always keep a grade starting at 0%.",
                  fields=[{"name": "min_percent", "label": "Minimum percentage", "type": "number", "decimal": True,
                           "required": True, "min": 0, "max": 100, "step": "0.01"},
                          {"name": "grade", "label": "Grade", "required": True, "maxlength": 10},
                          {"name": "remark", "label": "Remark", "maxlength": 80},
                          {"name": "sort", "label": "Order (1 comes first)", "type": "number", "min": 0, "max": 999, "default": 0}],
                  columns=[("min_percent", "From"), ("grade", "Grade"), ("remark", "Remark"), ("sort", "Order")],
                  before_delete=lambda row: ("Keep at least one grade band so every score has a grade."
                                             if db.one("SELECT COUNT(*) FROM grade_bands")[0] <= 1 else ""),
                  list_sql="SELECT id, min_percent, grade, remark, sort FROM grade_bands ORDER BY min_percent DESC, sort, id")

    # ---------------- students ----------------
    def student_values(form, existing=None, taken=None):
        values = {name: (form.get(name) or "").strip() for name in
                  ("admission_no", "name", "gender", "date_of_birth", "class_id", "guardian_name", "guardian_phone", "guardian_email")}
        errors = {}
        if len(values["admission_no"]) > 40:
            errors["admission_no"] = "Use at most 40 characters for the admission number."
        elif not values["admission_no"]:
            values["admission_no"] = existing["admission_no"] if existing is not None else next_admission_no(taken)
        if not values["name"] or len(values["name"]) > 120:
            errors["name"] = "Enter the pupil’s full name (up to 120 characters)."
        if values["gender"] not in ("", "Male", "Female", "Other"):
            errors["gender"] = "Choose a gender or leave it blank."
        try:
            values["class_id"] = int(values["class_id"])
        except (TypeError, ValueError):
            errors["class_id"] = "Choose a class."
        else:
            if not db.one("SELECT 1 FROM classes WHERE id=?", (values["class_id"],)):
                errors["class_id"] = "Choose a class from the list."
        if values["date_of_birth"]:
            try:
                born = datetime.date.fromisoformat(values["date_of_birth"])
            except ValueError:
                errors["date_of_birth"] = "Enter a valid date of birth."
            else:
                if born > datetime.date.today():
                    errors["date_of_birth"] = "The date of birth cannot be in the future."
        if values["guardian_email"] and not forms.EMAIL.fullmatch(values["guardian_email"]):
            errors["guardian_email"] = "Enter a valid email address."
        for key, limit in (("guardian_name", 120), ("guardian_phone", 40)):
            if len(values[key]) > limit:
                errors[key] = f"Use at most {limit} characters."
        if existing is not None:
            values["active"] = 1 if form.get("active") else 0
        else:
            values["active"] = 1
        return values, errors

    def students():
        me = security.current_admin()
        classes = _form_classes(me)
        allowed = [c["id"] for c in classes]
        q = request.args.get("q", "").strip()[:120]
        class_id = request.args.get("class_id", type=int)
        where, args = ["s.class_id IN (%s)" % ",".join("?" for _ in allowed)], list(allowed)
        if q:
            where.append("(s.name LIKE ? OR s.admission_no LIKE ? OR s.guardian_name LIKE ? OR s.guardian_phone LIKE ?)")
            args.extend([f"%{q}%"] * 4)
        if class_id in allowed:
            where.append("s.class_id=?")
            args.append(class_id)
        else:
            class_id = None
        rows = (db.query("SELECT s.*, c.name AS class_name FROM students s JOIN classes c ON c.id=s.class_id WHERE "
                         + " AND ".join(where) + " ORDER BY c.sort, c.name, s.name", args) if allowed else [])
        return render_template("admin/records_students.html", rows=rows, classes=classes, q=q, class_id=class_id)

    app.add_url_rule("/admin/records/students", "records_students", students_staff_required(students))

    def student_form(student_id=None):
        me = security.current_admin()
        classes = _form_classes(me)
        allowed = {c["id"] for c in classes}
        existing = _student(student_id) if student_id else None
        if existing is not None and existing["class_id"] not in allowed:
            abort(404)
        values = dict(existing) if existing else {"gender": "", "active": 1}
        if existing is None and len(classes) == 1:
            values["class_id"] = classes[0]["id"]
        errors = {}
        if request.method == "POST":
            values, errors = student_values(request.form, existing)
            if values["class_id"] not in allowed and "class_id" not in errors:
                errors["class_id"] = "Choose a class you look after."
            if existing is not None:
                values["id"] = existing["id"]
            if not errors:
                try:
                    if existing:
                        db.execute("""UPDATE students SET admission_no=?,name=?,gender=?,date_of_birth=?,class_id=?,
                                      guardian_name=?,guardian_phone=?,guardian_email=?,active=? WHERE id=?""",
                                   (values["admission_no"], values["name"], values["gender"] or None,
                                    values["date_of_birth"] or None, values["class_id"], values["guardian_name"] or None,
                                    values["guardian_phone"] or None, values["guardian_email"] or None,
                                    values["active"], existing["id"]))
                        security.audit("Student updated", f"students/{existing['id']}")
                    else:
                        saved = db.execute("""INSERT INTO students(admission_no,name,gender,date_of_birth,class_id,
                                               guardian_name,guardian_phone,guardian_email,active) VALUES(?,?,?,?,?,?,?,?,?)""",
                                           (values["admission_no"], values["name"], values["gender"] or None,
                                            values["date_of_birth"] or None, values["class_id"], values["guardian_name"] or None,
                                            values["guardian_phone"] or None, values["guardian_email"] or None, 1))
                        security.audit("Student added", f"students/{saved}")
                except sqlite3.IntegrityError:
                    errors["admission_no"] = "That admission number is already used."
                else:
                    flash(f"Pupil record saved. Admission number {values['admission_no']}.", "success")
                    return redirect(url_for("records_students"))
        return render_template("admin/records_student_form.html", values=values, errors=errors, editing=bool(existing),
                               classes=classes)

    app.add_url_rule("/admin/records/students/new", "records_student_new", students_staff_required(student_form), methods=["GET", "POST"])
    app.add_url_rule("/admin/records/students/<int:student_id>/edit", "records_student_edit",
                     students_staff_required(student_form), methods=["GET", "POST"])

    def student_delete(student_id):
        row = _student(student_id)
        db.execute("DELETE FROM students WHERE id=?", (student_id,))
        security.audit("Student removed", f"students/{student_id}")
        flash(f"{row['name']} and their scores, attendance and comments were removed.", "success")
        return redirect(url_for("records_students"))

    app.add_url_rule("/admin/records/students/<int:student_id>/delete", "records_student_delete",
                     owner_required(student_delete), methods=["POST"])

    # ---------------- bulk pupil import and export ----------------
    PUPIL_COLUMNS = [("admission_no", "Admission number"), ("name", "Full name"), ("gender", "Gender"),
                     ("date_of_birth", "Date of birth"), ("class", "Class"), ("guardian_name", "Guardian name"),
                     ("guardian_phone", "Guardian phone"), ("guardian_email", "Guardian email"),
                     ("active", "Active (yes/no)")]
    HEADER_ALIASES = {"admission_number": "admission_no", "full_name": "name", "pupil": "name",
                      "pupil_name": "name", "class_name": "class", "dob": "date_of_birth",
                      "guardian": "guardian_name", "parent_name": "guardian_name",
                      "guardian_phone_number": "guardian_phone", "phone": "guardian_phone",
                      "guardian_email_address": "guardian_email", "email": "guardian_email",
                      "active_yes_no": "active"}
    IMPORT_BYTES = 200_000
    IMPORT_ROWS = 2000

    def _csv_cell(value):
        value = "" if value is None else str(value)
        return "'" + value if value.lstrip()[:1] in ("=", "+", "-", "@") or value[:1] in ("\t", "\r", "\n") else value

    def _header_key(cell):
        key = re.sub(r"[^a-z0-9]+", "_", cell.strip().lower()).strip("_")
        return HEADER_ALIASES.get(key, key)

    def _pupil_rows(text, allowed=None, default_class_id=None):
        allowed_rows = allowed if allowed is not None else _classes()
        every = {row["name"].strip().casefold(): row["id"] for row in _classes()}
        classes = {row["name"].strip().casefold(): row["id"] for row in allowed_rows}
        default_name = next((row["name"] for row in allowed_rows if row["id"] == default_class_id), "")
        taken = {row["admission_no"].strip().casefold() for row in db.query("SELECT admission_no FROM students")}
        lines = [raw for raw in csv.reader(io.StringIO(text)) if any(cell.strip() for cell in raw)]
        if not lines:
            return [], ""
        header = [_header_key(cell) for cell in lines[0]]
        csv_mode = "name" in header
        if not csv_mode and not default_class_id:
            return [], ("The first row must be a heading with at least “Full name”, or choose a class "
                        "and paste one name per line.")
        entries, seen = [], set()
        body = lines[1:] if csv_mode else lines
        for number, raw in enumerate(body, 2 if csv_mode else 1):
            if csv_mode:
                cells = {header[i]: raw[i].strip() for i in range(min(len(header), len(raw)))}
            else:
                if len(raw) != 1:
                    return [], "Write one pupil name per line, or start with a heading row."
                cells = {"name": raw[0].strip()}
            class_name = cells.get("class", "") or default_name
            values, errors = student_values({
                "admission_no": cells.get("admission_no", ""), "name": cells.get("name", ""),
                "gender": {"m": "Male", "f": "Female"}.get(cells.get("gender", "").lower(),
                                                           (cells.get("gender") or "").capitalize()),
                "date_of_birth": cells.get("date_of_birth", ""),
                "class_id": str(classes.get(class_name.casefold(), "")),
                "guardian_name": cells.get("guardian_name", ""),
                "guardian_phone": cells.get("guardian_phone", ""),
                "guardian_email": cells.get("guardian_email", "")}, taken=taken)
            if not class_name:
                errors["class_id"] = "Enter the class name."
            elif class_name.casefold() not in classes:
                errors["class_id"] = ("You can only add pupils to classes you look after."
                                      if class_name.casefold() in every else
                                      f"No class named “{class_name}”. Create it first, or fix the spelling.")
            typed = (cells.get("admission_no") or "").strip().casefold()
            if typed:
                if typed in seen:
                    errors["admission_no"] = "Another row in this file uses the same admission number."
                elif typed in taken:
                    errors["admission_no"] = "That admission number is already used."
                seen.add(typed)
            active = cells.get("active", "").lower()
            if active in ("", "yes", "y", "true", "1"):
                values["active"] = 1
            elif active in ("no", "n", "false", "0"):
                values["active"] = 0
            else:
                errors["active"] = "Write yes or no for Active."
            entries.append({"line": number, "values": values, "class_name": class_name or "—", "errors": errors})
            if len(entries) > IMPORT_ROWS:
                return [], f"This file has more than {IMPORT_ROWS} pupils. Split it into smaller files."
        return entries, ""

    def students_export():
        me = security.current_admin()
        places = [c["id"] for c in _form_classes(me)]
        rows = db.query("""SELECT s.admission_no, s.name, s.gender, s.date_of_birth, c.name AS class_name,
                                  s.guardian_name, s.guardian_phone, s.guardian_email, s.active
                           FROM students s JOIN classes c ON c.id=s.class_id
                           WHERE s.class_id IN (%s)
                           ORDER BY c.sort, c.name, s.name, s.admission_no""" % ",".join("?" for _ in places),
                        places) if places else []
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([label for _, label in PUPIL_COLUMNS])
        for row in rows:
            writer.writerow([_csv_cell(row["admission_no"]), _csv_cell(row["name"]), _csv_cell(row["gender"]),
                             _csv_cell(row["date_of_birth"]), _csv_cell(row["class_name"]),
                             _csv_cell(row["guardian_name"]), _csv_cell(row["guardian_phone"]),
                             _csv_cell(row["guardian_email"]), "yes" if row["active"] else "no"])
        security.audit("Pupils exported", f"{len(rows)} pupils")
        return Response(buf.getvalue(), mimetype="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="pupils.csv"'})

    app.add_url_rule("/admin/records/students/export", "records_students_export",
                     students_staff_required(students_export))

    def students_import():
        me = security.current_admin()
        classes = _form_classes(me)
        allowed = {c["id"] for c in classes}
        default_class_id = request.values.get("class_id", type=int)
        rows, error, text, done = [], "", "", 0
        if default_class_id and default_class_id not in allowed:
            error, default_class_id = "Choose a class you look after.", None
        if request.method == "POST":
            text = request.form.get("data", "")
            upload = request.files.get("file")
            if upload and upload.filename:
                raw = upload.read(IMPORT_BYTES + 1)
                if len(raw) > IMPORT_BYTES:
                    error = f"Keep the file under {IMPORT_BYTES // 1000} KB, or split it into smaller files."
                else:
                    try:
                        text = raw.decode("utf-8-sig")
                    except UnicodeDecodeError:
                        error = "Save the file as CSV with UTF-8 encoding, then try again."
            if not error and not text.strip():
                error = "Choose a CSV file, or paste the rows into the box."
            if not error:
                rows, error = _pupil_rows(text, classes, default_class_id)
                if not error and not rows:
                    error = "No pupil rows were found in this file."
            if not error and request.form.get("confirm") == "1":
                for entry in rows:
                    if entry["errors"]:
                        continue
                    v = entry["values"]
                    try:
                        db.execute("""INSERT INTO students(admission_no,name,gender,date_of_birth,class_id,
                                      guardian_name,guardian_phone,guardian_email,active) VALUES(?,?,?,?,?,?,?,?,?)""",
                                   (v["admission_no"], v["name"], v["gender"] or None, v["date_of_birth"] or None,
                                    v["class_id"], v["guardian_name"] or None, v["guardian_phone"] or None,
                                    v["guardian_email"] or None, v["active"]))
                    except sqlite3.IntegrityError:
                        entry["errors"]["admission_no"] = "That admission number is already used."
                    else:
                        done += 1
                if done:
                    security.audit("Pupils imported", f"{done} pupils from CSV")
                    flash(f"{done} pupil{'s' if done != 1 else ''} imported.", "success")
                if not any(entry["errors"] for entry in rows):
                    return redirect(url_for("records_students"))
                if not done:
                    error = "No rows could be imported. Fix the problems listed below and try again."
        ready = sum(1 for entry in rows if not entry["errors"])
        return render_template("admin/records_students_import.html", rows=rows, error=error, text=text,
                               done=done, ready=ready, classes=classes, default_class_id=default_class_id,
                               columns=[label for _, label in PUPIL_COLUMNS])

    app.add_url_rule("/admin/records/students/import", "records_students_import",
                     students_staff_required(students_import), methods=["GET", "POST"])

    # ---------------- fees ledger ----------------
    PAYMENT_METHODS = [("cash", "Cash"), ("transfer", "Bank transfer"), ("pos", "POS / card"),
                       ("cheque", "Cheque"), ("other", "Other")]

    def money(value):
        return f"{settings.all()['fee_currency']}{float(value or 0):,.2f}"

    app.jinja_env.filters["money"] = money

    def _amount(raw):
        if "-" in (raw or ""):
            return None
        cleaned = re.sub(r"[^0-9.]", "", (raw or "").replace(",", ""))
        try:
            value = Decimal(cleaned).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            return None
        return value if 0 < value <= Decimal("100000000") else None

    def _fee_choice():
        term = _pick_term(request.values.get("term_id", type=int))
        class_id = request.values.get("class_id", type=int)
        selected = next((row for row in _classes() if row["id"] == class_id), None)
        return term, selected

    def fees_home():
        term, selected = _fee_choice()
        items, rows, summary, total, edit_item = [], [], None, 0, None
        if term and selected:
            items = db.query("SELECT * FROM fee_items WHERE term_id=? AND class_id=? ORDER BY sort, id",
                             (term["id"], selected["id"]))
            total = round(sum(item["amount"] for item in items), 2)
            rows = db.query("""SELECT s.id AS student_id, s.name, s.admission_no, i.id AS invoice_id,
                                      i.amount AS invoice_amount, COALESCE(p.paid, 0) AS paid
                               FROM students s
                               LEFT JOIN invoices i ON i.student_id=s.id AND i.term_id=?
                               LEFT JOIN (SELECT invoice_id, SUM(amount) AS paid FROM payments GROUP BY invoice_id) p
                                      ON p.invoice_id=i.id
                               WHERE s.class_id=? AND s.active=1 ORDER BY s.name""", (term["id"], selected["id"]))
            summary = {"pupils": len(rows), "invoiced": round(sum(row["invoice_amount"] or 0 for row in rows), 2),
                       "paid": round(sum(row["paid"] or 0 for row in rows), 2)}
            summary["balance"] = round(summary["invoiced"] - summary["paid"], 2)
            edit_id = request.args.get("edit_item", type=int)
            edit_item = next((item for item in items if item["id"] == edit_id), None)
        return render_template("admin/fees.html", terms=_terms(), term=term, classes=_classes(), selected=selected,
                               items=items, rows=rows, summary=summary, total=total, edit_item=edit_item,
                               methods=PAYMENT_METHODS)

    app.add_url_rule("/admin/fees", "fees_home", owner_required(fees_home))

    def fee_item_save():
        term_id = request.form.get("term_id", type=int)
        class_id = request.form.get("class_id", type=int)
        if not db.one("SELECT 1 FROM terms WHERE id=?", (term_id,)) or not db.one("SELECT 1 FROM classes WHERE id=?",
                                                                                 (class_id,)):
            abort(404)
        back = redirect(url_for("fees_home", term_id=term_id, class_id=class_id))
        title = (request.form.get("title") or "").strip()
        amount = _amount(request.form.get("amount"))
        sort = request.form.get("sort", type=int) or 0
        item_id = request.form.get("item_id", type=int)
        existing = db.one("SELECT * FROM fee_items WHERE id=? AND term_id=? AND class_id=?",
                          (item_id, term_id, class_id)) if item_id else None
        if item_id and not existing:
            abort(404)
        if not title or len(title) > 120:
            flash("Enter a name for the fee item, up to 120 characters.", "error")
        elif amount is None:
            flash("Enter an amount above zero.", "error")
        elif existing:
            db.execute("UPDATE fee_items SET title=?, amount=?, sort=? WHERE id=?",
                       (title, float(amount), sort, item_id))
            security.audit("Fee item updated", f"fees/items/{item_id}")
            flash("Fee item saved. Generate invoices again so pupils get the new total.", "success")
        else:
            new_id = db.execute("INSERT INTO fee_items(term_id,class_id,title,amount,sort) VALUES(?,?,?,?,?)",
                                (term_id, class_id, title, float(amount), sort))
            security.audit("Fee item added", f"fees/items/{new_id}")
            flash("Fee item added. Generate invoices to give it to pupils.", "success")
        return back

    app.add_url_rule("/admin/fees/items/save", "fee_item_save", owner_required(fee_item_save), methods=["POST"])

    def fee_item_delete(item_id):
        item = db.one("SELECT * FROM fee_items WHERE id=?", (item_id,))
        if not item:
            abort(404)
        db.execute("DELETE FROM fee_items WHERE id=?", (item_id,))
        security.audit("Fee item removed", f"fees/items/{item_id}")
        flash("Fee item removed. Invoices already generated keep their amounts.", "success")
        return redirect(url_for("fees_home", term_id=item["term_id"], class_id=item["class_id"]))

    app.add_url_rule("/admin/fees/items/<int:item_id>/delete", "fee_item_delete",
                     owner_required(fee_item_delete), methods=["POST"])

    def fees_generate():
        term_id = request.form.get("term_id", type=int)
        class_id = request.form.get("class_id", type=int)
        term = db.one("SELECT * FROM terms WHERE id=?", (term_id,))
        room = db.one("SELECT * FROM classes WHERE id=?", (class_id,))
        if not term or not room:
            abort(404)
        items = db.query("SELECT amount FROM fee_items WHERE term_id=? AND class_id=?", (term_id, class_id))
        if not items:
            flash("Add at least one fee item before generating invoices.", "error")
            return redirect(url_for("fees_home", term_id=term_id, class_id=class_id))
        total = round(sum(item["amount"] for item in items), 2)
        pupils = db.query("SELECT id FROM students WHERE class_id=? AND active=1", (class_id,))
        c = db.conn()
        with c:
            for pupil in pupils:
                c.execute("""INSERT INTO invoices(student_id,term_id,amount) VALUES(?,?,?)
                             ON CONFLICT(student_id,term_id) DO UPDATE SET amount=excluded.amount""",
                          (pupil["id"], term_id, total))
        security.audit("Invoices generated", f"term {term_id} class {class_id}")
        flash(f"Invoices set to {money(total)} for {len(pupils)} pupils in {room['name']}.", "success")
        return redirect(url_for("fees_home", term_id=term_id, class_id=class_id))

    app.add_url_rule("/admin/fees/invoices/generate", "fees_generate",
                     owner_required(fees_generate), methods=["POST"])

    def fees_student(student_id):
        student = _student(student_id)
        term, _ = _fee_choice()
        invoice = db.one("SELECT * FROM invoices WHERE student_id=? AND term_id=?",
                         (student_id, term["id"])) if term else None
        payments = db.query("SELECT * FROM payments WHERE invoice_id=? ORDER BY id DESC",
                            (invoice["id"],)) if invoice else []
        paid = round(sum(payment["amount"] for payment in payments), 2)
        balance = round(invoice["amount"] - paid, 2) if invoice else 0
        return render_template("admin/fees_student.html", student=student, terms=_terms(), term=term,
                               invoice=invoice, payments=payments, paid=paid, balance=balance,
                               methods=PAYMENT_METHODS)

    app.add_url_rule("/admin/fees/students/<int:student_id>", "fees_student", owner_required(fees_student))

    def fee_payment_save(invoice_id):
        invoice = db.one("""SELECT i.*, s.class_id FROM invoices i JOIN students s ON s.id=i.student_id
                            WHERE i.id=?""", (invoice_id,))
        if not invoice:
            abort(404)
        back = redirect(url_for("fees_student", student_id=invoice["student_id"], term_id=invoice["term_id"]))
        amount = _amount(request.form.get("amount"))
        method = (request.form.get("method") or "").strip().lower()
        reference = (request.form.get("reference") or "").strip()[:80]
        note = (request.form.get("note") or "").strip()[:300]
        paid = db.one("SELECT COALESCE(SUM(amount),0) FROM payments WHERE invoice_id=?", (invoice_id,))[0]
        balance = round(invoice["amount"] - paid, 2)
        if amount is None:
            flash("Enter an amount above zero.", "error")
        elif amount > balance:
            flash(f"That is more than the balance of {money(balance)}.", "error")
        elif method not in dict(PAYMENT_METHODS):
            flash("Choose how the payment was made.", "error")
        else:
            payment_id = db.execute("""INSERT INTO payments(invoice_id,amount,method,reference,note,received_by)
                                       VALUES(?,?,?,?,?,?)""",
                                    (invoice_id, float(amount), method, reference or None, note or None,
                                     security.current_admin()["username"]))
            security.audit("Payment recorded", f"payments/{payment_id}")
            flash(f"Payment of {money(amount)} recorded.", "success")
        return back

    app.add_url_rule("/admin/fees/invoices/<int:invoice_id>/payments", "fee_payment_save",
                     owner_required(fee_payment_save), methods=["POST"])

    def fee_payment_delete(payment_id):
        payment = db.one("""SELECT p.*, i.student_id, i.term_id FROM payments p JOIN invoices i ON i.id=p.invoice_id
                            WHERE p.id=?""", (payment_id,))
        if not payment:
            abort(404)
        db.execute("DELETE FROM payments WHERE id=?", (payment_id,))
        security.audit("Payment removed", f"payments/{payment_id}")
        flash("Payment removed.", "success")
        return redirect(url_for("fees_student", student_id=payment["student_id"], term_id=payment["term_id"]))

    app.add_url_rule("/admin/fees/payments/<int:payment_id>/delete", "fee_payment_delete",
                     owner_required(fee_payment_delete), methods=["POST"])

    def fee_receipt(payment_id):
        payment = db.one("""SELECT p.*, i.student_id, i.amount AS invoice_amount, i.term_id,
                                   s.name AS student_name, s.admission_no, c.name AS class_name,
                                   t.name AS term_name, t.session,
                                   (SELECT COALESCE(SUM(x.amount),0) FROM payments x WHERE x.invoice_id=i.id) AS term_paid
                            FROM payments p JOIN invoices i ON i.id=p.invoice_id
                            JOIN students s ON s.id=i.student_id JOIN classes c ON c.id=s.class_id
                            JOIN terms t ON t.id=i.term_id WHERE p.id=?""", (payment_id,))
        if not payment:
            abort(404)
        return render_template("admin/fees_receipt.html", payment=payment,
                               balance=round(payment["invoice_amount"] - payment["term_paid"], 2))

    app.add_url_rule("/admin/fees/payments/<int:payment_id>/receipt", "fee_receipt",
                     owner_required(fee_receipt))

    # ---------------- class timetable ----------------
    def _periods():
        try:
            count = int(settings.all()["timetable_periods"])
        except ValueError:
            count = 8
        return list(range(1, max(1, min(12, count)) + 1))

    def _timetable_subjects(class_id):
        return db.query("""SELECT s.id, s.name, s.code, a.username AS teacher
                           FROM class_subjects cs JOIN subjects s ON s.id=cs.subject_id
                           LEFT JOIN admins a ON a.id=cs.teacher_id
                           WHERE cs.class_id=? ORDER BY s.sort, s.name""", (class_id,))

    def _timetable_grid(class_id):
        return {(row["day"], row["period"]): row["subject_id"]
                for row in db.query("SELECT day, period, subject_id FROM timetable WHERE class_id=?", (class_id,))}

    def _teacher_clashes(class_name):
        rows = db.query("""SELECT t.day, t.period, c.name AS class_name, a.username
                           FROM timetable t JOIN classes c ON c.id=t.class_id
                           JOIN class_subjects cs ON cs.class_id=t.class_id AND cs.subject_id=t.subject_id
                           JOIN admins a ON a.id=cs.teacher_id
                           ORDER BY t.day, t.period, a.username""")
        groups = {}
        for row in rows:
            groups.setdefault((row["day"], row["period"], row["username"]), set()).add(row["class_name"])
        labels = dict(WEEKDAYS)
        return [f"{username} is in {' and '.join(sorted(names))} at the same time "
                f"({labels.get(day, 'day ' + str(day))}, period {period})"
                for (day, period, username), names in sorted(groups.items())
                if len(names) > 1 and class_name in names]

    def timetable_view():
        me = security.current_admin()
        classes = _accessible_classes(me)
        if not classes:
            return render_template("admin/records_timetable.html", classes=[], selected=None, days=WEEKDAYS,
                                   periods=[], subjects=[], grid={})
        class_id = request.values.get("class_id", type=int) or classes[0]["id"]
        selected = next((row for row in classes if row["id"] == class_id), None)
        if not selected:
            abort(404)
        return render_template("admin/records_timetable.html", classes=classes, selected=selected,
                               days=WEEKDAYS, periods=_periods(), subjects=_timetable_subjects(class_id),
                               grid=_timetable_grid(class_id))

    app.add_url_rule("/admin/records/timetable", "records_timetable", admin_required(timetable_view))

    def timetable_save():
        class_id = request.form.get("class_id", type=int)
        room = db.one("SELECT * FROM classes WHERE id=?", (class_id,))
        if not room:
            abort(404)
        allowed = {row["id"] for row in _timetable_subjects(class_id)}
        entries = []
        for day, _ in WEEKDAYS:
            for period in _periods():
                raw = request.form.get(f"slot_{day}_{period}", "")
                if raw.isdigit() and int(raw) in allowed:
                    entries.append((class_id, day, period, int(raw)))
        c = db.conn()
        with c:
            c.execute("DELETE FROM timetable WHERE class_id=?", (class_id,))
            c.executemany("INSERT INTO timetable(class_id,day,period,subject_id) VALUES(?,?,?,?)", entries)
        security.audit("Timetable updated", f"classes/{class_id}")
        flash("Timetable saved.", "success")
        for clash in _teacher_clashes(room["name"]):
            flash(f"Teacher clash: {clash}.", "error")
        return redirect(url_for("records_timetable", class_id=class_id))

    app.add_url_rule("/admin/records/timetable", "records_timetable_save",
                     owner_required(timetable_save), methods=["POST"])

    def timetable_print():
        me = security.current_admin()
        classes = _accessible_classes(me)
        class_id = request.args.get("class_id", type=int)
        selected = next((row for row in classes if row["id"] == class_id), classes[0] if classes else None)
        if not selected:
            return redirect(url_for("records_timetable"))
        subjects = {row["id"]: row for row in _timetable_subjects(selected["id"])}
        return render_template("admin/records_timetable_print.html", selected=selected, days=WEEKDAYS,
                               periods=_periods(), subjects=subjects, grid=_timetable_grid(selected["id"]))

    app.add_url_rule("/admin/records/timetable/print", "records_timetable_print", admin_required(timetable_print))

    # ---------------- daily register ----------------
    def register_class():
        me = security.current_admin()
        classes = _accessible_classes(me)
        if not classes:
            return render_template("admin/records_register.html", classes=[], students=[], states=ATTENDANCE_STATES,
                                   class_id=None, day=datetime.date.today().isoformat(), selected=None, existing={},
                                   summary={"present": 0, "absent": 0, "late": 0, "unmarked": 0}, locked=False, me=me)
        class_id = request.values.get("class_id", type=int) or classes[0]["id"]
        selected = next((row for row in classes if row["id"] == class_id), None)
        if not selected:
            abort(404)
        day = _day(request.values.get("day"), datetime.date.today().isoformat())
        if day > datetime.date.today().isoformat():
            flash("You can record attendance for today or an earlier day, not a future day.", "error")
            day = datetime.date.today().isoformat()
        students = db.query("SELECT * FROM students WHERE class_id=? AND active=1 ORDER BY name", (class_id,))
        existing = {row["student_id"]: row["state"] for row in db.query(
            "SELECT * FROM attendance WHERE day=? AND student_id IN (%s)" % ",".join("?" for _ in students),
            [day] + [s["id"] for s in students])} if students else {}
        if request.method == "POST":
            states = {student["id"]: request.form.get(f"state_{student['id']}", "") for student in students}
            if any(value not in ("", "present", "absent", "late") for value in states.values()):
                flash("Choose Present, Absent or Late for each pupil.", "error")
            else:
                c = db.conn()
                with c:
                    for student_id, state in states.items():
                        if state:
                            c.execute("""INSERT INTO attendance(student_id,day,state,recorded_by) VALUES(?,?,?,?)
                                         ON CONFLICT(student_id,day) DO UPDATE SET state=excluded.state,
                                         recorded_by=excluded.recorded_by, updated=CURRENT_TIMESTAMP""",
                                      (student_id, day, state, me["username"]))
                        else:
                            c.execute("DELETE FROM attendance WHERE student_id=? AND day=?", (student_id, day))
                security.audit("Class register saved", f"class/{class_id}/{day}")
                flash("Attendance saved.", "success")
                return redirect(url_for("records_register", class_id=class_id, day=day))
        summary = {"present": 0, "absent": 0, "late": 0, "unmarked": 0}
        for student in students:
            state = existing.get(student["id"], "")
            summary[state or "unmarked"] += 1
        return render_template("admin/records_register.html", classes=classes, students=students,
                               states=ATTENDANCE_STATES, class_id=class_id, day=day, selected=selected,
                               existing=existing, summary=summary, locked=False, me=me)

    app.add_url_rule("/admin/records/register", "records_register", admin_required(register_class), methods=["GET", "POST"])

    # ---------------- assessment scores ----------------
    def scores():
        me = security.current_admin()
        pairs = _pairs(me)
        terms = _terms()
        term = _pick_term(request.values.get("term_id", type=int))
        pair = request.values.get("pair", "")
        class_id = subject_id = None
        if pair and ":" in pair:
            try:
                class_id, subject_id = (int(part) for part in pair.split(":", 1))
            except ValueError:
                abort(404)
            if not _subject_allowed(me, class_id, subject_id):
                abort(404)
        if not class_id and pairs:
            class_id, subject_id = pairs[0]["class_id"], pairs[0]["subject_id"]
            pair = f"{class_id}:{subject_id}"
        if not term or not class_id:
            return render_template("admin/records_scores.html", terms=terms, term=term, pairs=pairs, pair=pair,
                                   class_id=class_id, subject_id=subject_id, students=[], components=[], existing={},
                                   errors=[], missing=0, locked=False)
        components = _components()
        students = db.query("SELECT * FROM students WHERE class_id=? AND active=1 ORDER BY name", (class_id,))
        existing = {(row["student_id"], row["component_id"]): row["score"] for row in db.query(
            "SELECT * FROM scores WHERE term_id=? AND subject_id=?", (term["id"], subject_id))}
        locked = bool(term["published"])
        if request.method == "POST":
            if locked:
                flash("These results are published. Reopen the term before changing scores.", "error")
                return redirect(url_for("records_scores", term_id=term["id"], pair=pair))
            entered, errors, changed = {}, [], 0
            for student in students:
                for component in components:
                    key = f"s{student['id']}_c{component['id']}"
                    raw = (request.form.get(key) or "").strip()
                    entered[(student["id"], component["id"])] = raw
                    if raw == "":
                        continue
                    try:
                        value = float(raw)
                    except ValueError:
                        errors.append(f"{student['name']} — {component['name']}: enter a number.")
                        continue
                    if value < 0 or value > component["max_score"]:
                        errors.append(f"{student['name']} — {component['name']}: use a mark from 0 to {_num(component['max_score'])}.")
                    else:
                        entered[(student["id"], component["id"])] = value
            if errors:
                existing = {key: value for key, value in entered.items() if value != ""}
            else:
                c = db.conn()
                with c:
                    for student in students:
                        c.execute("DELETE FROM scores WHERE student_id=? AND subject_id=? AND term_id=?",
                                  (student["id"], subject_id, term["id"]))
                        for component in components:
                            value = entered.get((student["id"], component["id"]))
                            if value != "":
                                c.execute("""INSERT INTO scores(student_id,subject_id,term_id,component_id,score,entered_by)
                                             VALUES(?,?,?,?,?,?)""",
                                          (student["id"], subject_id, term["id"], component["id"], value, me["username"]))
                                changed += 1
                security.audit("Assessment scores saved",
                               f"term/{term['id']}/class/{class_id}/subject/{subject_id} ({changed} marks)")
                flash(f"Scores saved. {changed} mark{'s' if changed != 1 else ''} recorded.", "success")
                return redirect(url_for("records_scores", term_id=term["id"], pair=pair))
            for message in errors[:8]:
                flash(message, "error")
        filled = sum(1 for value in existing.values() if value != "" and value is not None)
        total = len(students) * len(components)
        return render_template("admin/records_scores.html", terms=terms, term=term, pairs=pairs, pair=pair,
                               class_id=class_id, subject_id=subject_id, students=students, components=components,
                               existing={key: ("" if value is None else value) for key, value in existing.items()},
                               errors=[], missing=max(0, total - filled), locked=locked)

    app.add_url_rule("/admin/records/scores", "records_scores", admin_required(scores), methods=["GET", "POST"])

    # ---------------- report cards ----------------
    def reports():
        me = security.current_admin()
        terms = _terms()
        term = _pick_term(request.args.get("term_id", type=int))
        classes = _accessible_classes(me)
        class_id = request.args.get("class_id", type=int)
        if class_id:
            selected = next((row for row in classes if row["id"] == class_id), None)
            if not selected:
                abort(404)
        else:
            selected = classes[0] if classes else None
        data = _class_results(term, selected["id"]) if term and selected else None
        return render_template("admin/records_reports.html", terms=terms, term=term, classes=classes,
                               selected=selected, data=data, me=me)

    app.add_url_rule("/admin/records/reports", "records_reports", admin_required(reports))

    def report_card(student_id):
        me = security.current_admin()
        student = _student(student_id)
        if not _class_allowed(me, student["class_id"]):
            abort(404)
        term = _pick_term(request.args.get("term_id", type=int))
        if not term:
            flash("Create a term before opening a report card.", "error")
            return redirect(url_for("records_reports"))
        data = _class_results(term, student["class_id"])
        result = next((row for row in data["students"] if row["student"]["id"] == student_id), None)
        if not result:
            abort(404)
        return render_template("admin/records_report_card.html", term=term, student=student, report=result,
                               data=data, me=me)

    app.add_url_rule("/admin/records/reports/<int:student_id>", "records_report", admin_required(report_card))

    def report_notes(student_id):
        me = security.current_admin()
        student = _student(student_id)
        if not _class_allowed(me, student["class_id"]):
            abort(404)
        term = _pick_term(request.form.get("term_id", type=int))
        if not term:
            abort(404)
        if term["published"]:
            flash("Results are published. Reopen the term before changing comments.", "error")
            return redirect(url_for("records_report", student_id=student_id, term_id=term["id"]))
        teacher = (request.form.get("teacher_comment") or "").replace("\r", "").strip()
        head = (request.form.get("head_comment") or "").replace("\r", "").strip()
        if len(teacher) > 2000 or len(head) > 2000:
            flash("Keep each comment under 2000 characters.", "error")
        else:
            if me["role"] != "owner":
                head = db.one("SELECT head_comment FROM report_notes WHERE student_id=? AND term_id=?",
                              (student_id, term["id"]))
                head = head["head_comment"] if head else ""
            db.execute("""INSERT INTO report_notes(student_id,term_id,teacher_comment,head_comment)
                          VALUES(?,?,?,?) ON CONFLICT(student_id,term_id) DO UPDATE SET
                          teacher_comment=excluded.teacher_comment, head_comment=excluded.head_comment,
                          updated=CURRENT_TIMESTAMP""", (student_id, term["id"], teacher or None, head or None))
            security.audit("Report comments saved", f"term/{term['id']}/students/{student_id}")
            flash("Comments saved.", "success")
        return redirect(url_for("records_report", student_id=student_id, term_id=term["id"]))

    app.add_url_rule("/admin/records/reports/<int:student_id>/notes", "records_report_notes",
                     admin_required(report_notes), methods=["POST"])

    def publish_term(term_id):
        term = db.one("SELECT * FROM terms WHERE id=?", (term_id,))
        if not term:
            abort(404)
        missing, message = _missing_scores(term_id)
        if message:
            flash(message, "error")
        elif missing:
            flash(f"Cannot publish yet: {missing} score entr{'y is' if missing == 1 else 'ies are'} missing. "
                  "Fill every subject and component, or enter 0 for a pupil who missed an assessment.", "error")
        else:
            components = [dict(row) for row in _components()]
            bands = [dict(row) for row in _grades()]
            db.execute("""UPDATE terms SET published=1, published_at=?, published_by=?,
                          components_snapshot=?, grades_snapshot=?, subjects_snapshot=? WHERE id=?""",
                       (datetime.datetime.now().isoformat(timespec="seconds"),
                        security.current_admin()["username"], json.dumps(components), json.dumps(bands),
                        json.dumps(_subject_snapshot()), term_id))
            security.audit("Results published", f"terms/{term_id}")
            flash("Results published. Scores and comments are now locked; print or share the report cards.", "success")
        return redirect(url_for("records_reports", term_id=term_id))

    app.add_url_rule("/admin/records/terms/<int:term_id>/publish", "records_term_publish",
                     owner_required(publish_term), methods=["POST"])

    def reopen_term(term_id):
        term = db.one("SELECT * FROM terms WHERE id=?", (term_id,))
        if not term:
            abort(404)
        db.execute("UPDATE terms SET published=0 WHERE id=?", (term_id,))
        security.audit("Results reopened", f"terms/{term_id}")
        flash("Results reopened. Scores and comments can be edited again.", "success")
        return redirect(url_for("records_reports", term_id=term_id))

    app.add_url_rule("/admin/records/terms/<int:term_id>/reopen", "records_term_reopen",
                     owner_required(reopen_term), methods=["POST"])

    # ---------------- assign teachers (bulk, management only) ----------------
    @app.route("/admin/assign-teachers", methods=["GET", "POST"])
    @admin_required
    def admin_assign_teachers():
        """Teacher-centric assignment: pick a teacher, tick the class×subject
        combinations they own (e.g. Physics in SS1+SS2 only, or JSS1–JSS3).
        Writes the same class_subjects rows the rest of the system reads."""
        me = security.current_admin()
        if not me or me["role"] != "owner":
            abort(403)
        teachers = db.query("SELECT id, username, role FROM admins WHERE role IN ('teacher','owner') AND pending=0 ORDER BY username")
        classes = _classes()
        subjects = db.query("SELECT * FROM subjects ORDER BY sort, name")
        class_ids = {c["id"] for c in classes}
        subject_ids = {s["id"] for s in subjects}
        selected = request.args.get("teacher_id", type=int) or request.form.get("teacher_id", type=int) \
            or (teachers[0]["id"] if teachers else 0)
        if request.method == "POST":
            teacher = db.one("SELECT * FROM admins WHERE id=? AND role IN ('teacher','owner') AND pending=0", (selected,))
            if not teacher:
                flash("Choose a teacher first.", "error")
                return redirect(url_for("admin_assign_teachers"))
            desired = set()
            for key in request.form:
                if key.startswith("pair_"):
                    try:
                        cid_s, sid_s = key[5:].split("_", 1)
                        cid, sid = int(cid_s), int(sid_s)
                    except (ValueError, IndexError):
                        continue
                    if cid in class_ids and sid in subject_ids:
                        desired.add((cid, sid))
            current = {(r["class_id"], r["subject_id"]) for r in
                       db.query("SELECT class_id, subject_id FROM class_subjects WHERE teacher_id=?", (selected,))}
            c = db.conn()
            for cid, sid in current - desired:
                c.execute("DELETE FROM class_subjects WHERE class_id=? AND subject_id=? AND teacher_id=?",
                          (cid, sid, selected))
            for cid, sid in desired:
                c.execute("""INSERT INTO class_subjects(class_id,subject_id,teacher_id) VALUES(?,?,?)
                    ON CONFLICT(class_id,subject_id) DO UPDATE SET teacher_id=excluded.teacher_id""",
                    (cid, sid, selected))
            c.commit()
            security.audit("Assigned classes/subjects to a teacher",
                           f"{teacher['username']} ({len(desired)} sheets)")
            flash(f"{teacher['username']} now has {len(desired)} score sheet(s) — one per ticked class and subject.", "success")
            return redirect(url_for("admin_assign_teachers", teacher_id=selected))
        assigned = {(r["class_id"], r["subject_id"]) for r in
                    db.query("SELECT class_id, subject_id FROM class_subjects WHERE teacher_id=?", (selected,))}
        return render_template("admin/assign_teachers.html", teachers=teachers, selected=selected,
                               classes=classes, subjects=subjects, assigned=assigned)

    # ---------------- assignments (teacher) ----------------
    # One canonical assignments place: the Teacher Workspace. These old
    # Records URLs simply redirect there so there is never a second copy.
    @app.route("/admin/records/assignments/manage", methods=["GET", "POST"])
    @admin_required
    def records_assignments_manage():
        return redirect(url_for("teacher_assignments", class_id=request.args.get("class_id", type=int)))

    @app.route("/admin/records/assignments/<int:aid>")
    @admin_required
    def records_assignment_detail(aid):
        return redirect(url_for("teacher_assignment_detail", aid=aid))

    def _assignment_file_response(media):
        if not media:
            abort(404)
        target = comm_media.path(media["filename"])
        if not target:
            abort(404)
        return send_file(target, mimetype=media["mime"] or None,
                         download_name=media["title"] + Path(media["filename"]).suffix)

    @app.route("/admin/records/assignments/<int:aid>/file")
    @admin_required
    def records_assignment_file(aid):
        me = security.current_admin()
        a = db.one("SELECT * FROM assignments WHERE id=?", (aid,))
        if not a or not _class_allowed(me, a["class_id"]) or not a["attachment_id"]:
            abort(404)
        return _assignment_file_response(db.one("SELECT * FROM comm_media WHERE id=? AND archived=0", (a["attachment_id"],)))

    @app.route("/admin/records/assignments/submissions/<int:sid>/file")
    @admin_required
    def records_submission_file(sid):
        me = security.current_admin()
        sub = db.one("""SELECT s.*, a.class_id FROM assignment_submissions s JOIN assignments a ON a.id=s.assignment_id
                        WHERE s.id=?""", (sid,))
        if not sub or not _class_allowed(me, sub["class_id"]) or not sub["attachment_id"]:
            abort(404)
        return _assignment_file_response(db.one("SELECT * FROM comm_media WHERE id=? AND archived=0", (sub["attachment_id"],)))

    @app.route("/admin/records/assignments/submissions/<int:sid>/mark", methods=["POST"])
    @admin_required
    def records_assignment_mark(sid):
        me = security.current_admin()
        sub = db.one("""SELECT s.*, a.class_id FROM assignment_submissions s JOIN assignments a ON a.id=s.assignment_id
            WHERE s.id=?""", (sid,))
        if not sub or not _class_allowed(me, sub["class_id"]):
            abort(404)
        grade = (request.form.get("grade") or "").strip()[:40]
        feedback = (request.form.get("feedback") or "").strip()[:2000]
        db.execute("""UPDATE assignment_submissions SET grade=?, feedback=?, marked_by=?, marked_at=?
            WHERE id=?""", (grade or None, feedback or None, me["id"],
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
        flash("Submission marked.", "success")
        return redirect(url_for("records_assignment_detail", aid=sub["assignment_id"]))
