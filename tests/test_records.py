import datetime
import io
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path

from schoolsite import create_app, db, security
from schoolsite.schema import SCHEMA
from tests.test_site import Browser


class RecordsTests(unittest.TestCase):
    def setUp(self):
        security.HITS.clear()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / "data"
        self.app = create_app(self.data)
        self.app.config["TESTING"] = True
        self.owner = Browser(self.app)
        self.owner.post("/admin/setup", {"username": "owner", "password": "securepass123"})
        self.owner.post("/admin/login", {"username": "owner", "password": "securepass123"})
        self.visitor = Browser(self.app, "/contact")

    # ---------- helpers ----------
    def scalar(self, sql, args=()):
        with self.app.app_context():
            return db.one(sql, args)[0]

    def make_class(self, name, sort="1"):
        self.owner.post("/admin/records/classes/new", {"name": name, "sort": sort})
        return self.scalar("SELECT id FROM classes WHERE name=?", (name,))

    def make_subject(self, name, code="", sort="1"):
        self.owner.post("/admin/records/subjects/new", {"name": name, "code": code, "sort": sort})
        return self.scalar("SELECT id FROM subjects WHERE name=?", (name,))

    def make_teacher(self, username):
        self.owner.post("/admin/admins", {"username": username, "password": "securepass123", "role": "teacher"})
        return self.scalar("SELECT id FROM admins WHERE username=?", (username,))

    def assign(self, class_id, subject_id, teacher_id):
        self.owner.post("/admin/records/assignments/new",
                        {"class_id": str(class_id), "subject_id": str(subject_id), "teacher_id": str(teacher_id)})

    def make_term(self, name="First term", session="2026/2027", start="2026-09-01", end="2026-12-15", current=True):
        values = {"session": session, "name": name, "start_date": start, "end_date": end}
        if current:
            values["is_current"] = "1"
        self.owner.post("/admin/records/terms/new", values)
        return self.scalar("SELECT id FROM terms WHERE session=? AND name=?", (session, name))

    def make_student(self, class_id, admission_no, name):
        response = self.owner.post("/admin/records/students/new", {
            "admission_no": admission_no, "name": name, "gender": "Female",
            "date_of_birth": "2015-03-04", "class_id": str(class_id),
            "guardian_name": "Mrs " + name.split()[0], "guardian_phone": "0803 000 0000"})
        self.assertIn(b"Pupil record saved.", response.data)
        return self.scalar("SELECT id FROM students WHERE admission_no=?", (admission_no,))

    def components(self):
        with self.app.app_context():
            return [row["id"] for row in db.query("SELECT id FROM assessment_components ORDER BY sort, id")]

    def prepare(self, teacher_id=1):
        """One class, one subject, one term, two pupils."""
        class_id = self.make_class("JSS 1")
        subject_id = self.make_subject("Mathematics", "MTH")
        self.assign(class_id, subject_id, teacher_id)
        term_id = self.make_term()
        ada = self.make_student(class_id, "A-1", "Ada Obi")
        bola = self.make_student(class_id, "A-2", "Bola Ade")
        return {"class": class_id, "subject": subject_id, "term": term_id, "pupils": (ada, bola)}

    def post_scores(self, term_id, class_id, subject_id, marks, browser=None):
        values = {"term_id": str(term_id), "pair": f"{class_id}:{subject_id}"}
        for (student_id, component_id), mark in marks.items():
            values[f"s{student_id}_c{component_id}"] = str(mark)
        return (browser or self.owner).post("/admin/records/scores", values)

    def post_register(self, class_id, day, states, browser=None):
        values = {"class_id": str(class_id), "day": day}
        for student_id, state in states.items():
            values[f"state_{student_id}"] = state
        return (browser or self.owner).post("/admin/records/register", values)

    def report_url(self, student_id, term_id):
        return f"/admin/records/reports/{student_id}?term_id={term_id}"

    def complete_marks(self, record, ada_marks=(20, 20, 60), bola_marks=(10, 10, 30)):
        ca1, ca2, exam = self.components()
        ada, bola = record["pupils"]
        return {(ada, ca1): ada_marks[0], (ada, ca2): ada_marks[1], (ada, exam): ada_marks[2],
                (bola, ca1): bola_marks[0], (bola, ca2): bola_marks[1], (bola, exam): bola_marks[2]}

    def login(self, username):
        client = Browser(self.app)
        client.post("/admin/login", {"username": username, "password": "securepass123"})
        return client

    # ---------- defaults and navigation ----------
    def test_a_new_install_has_records_with_sensible_defaults(self):
        self.assertEqual(self.scalar("PRAGMA user_version"), 14)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM assessment_components"), 3)
        self.assertEqual(self.scalar("SELECT SUM(max_score) FROM assessment_components"), 100)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM grade_bands"), 6)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM classes"), 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM students"), 0)
        page = self.owner.get("/admin/records").data
        for needle in (b"Set-up checklist", b"No term has been created yet", b"Assessment weights", b"Grade scale"):
            self.assertIn(needle, page)
        dashboard = self.owner.get("/admin").data
        self.assertIn(b"Set up classes and pupils", dashboard)
        self.assertIn(b"Record assessment scores", dashboard)
        guide = self.owner.get("/admin/guide").data
        for needle in (b"Set up classes, subjects and pupils", b"Print and publish a report card", b"School records"):
            self.assertIn(needle, guide)
        self.make_teacher("guide-teacher")
        self.assertIn(b"Registers, scores and reports", self.login("guide-teacher").get("/admin/guide").data)

    def test_every_records_screen_loads_for_the_owner(self):
        paths = ["/admin/records", "/admin/records/classes", "/admin/records/subjects", "/admin/records/assignments",
                 "/admin/records/terms", "/admin/records/components", "/admin/records/grades", "/admin/records/students",
                 "/admin/records/students/new", "/admin/records/students/import", "/admin/records/students/export",
                 "/admin/records/register", "/admin/records/scores", "/admin/records/reports",
                 "/admin/records/timetable", "/admin/records/timetable/print", "/admin/fees", "/admin/settings/records"]
        paths += [f"/admin/records/{slug}/new" for slug in ("classes", "subjects", "assignments", "terms", "components", "grades")]
        for path in paths:
            self.assertEqual(self.owner.get(path).status_code, 200, path)

    # ---------- set-up ----------
    def test_setup_creates_records_and_guards_deletes(self):
        class_id = self.make_class("JSS 1")
        self.assertIn(b"That already exists", self.owner.post("/admin/records/classes/new", {"name": "JSS 1"}).data)
        subject_id = self.make_subject("Mathematics", "MTH")
        teacher_id = self.make_teacher("teacher1")
        self.assign(class_id, subject_id, teacher_id)
        self.assertEqual(self.scalar("SELECT teacher_id FROM class_subjects"), teacher_id)

        first = self.make_term("First term")
        second = self.make_term("Second term")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM terms WHERE is_current=1"), 1)
        self.assertEqual(self.scalar("SELECT id FROM terms WHERE is_current=1"), second)
        self.assertIn(b"Enter a valid date", self.owner.post(
            "/admin/records/terms/new", {"session": "2026/2027", "name": "Third term", "start_date": "nursery"}).data)

        self.assertIn(b"Must be at most 1000", self.owner.post(
            "/admin/records/components/new", {"name": "Project", "max_score": "5000", "sort": "4"}).data)
        self.assertIn(b"Must be at most 100", self.owner.post(
            "/admin/records/grades/new", {"min_percent": "140", "grade": "X", "sort": "7"}).data)
        for band in (1, 2, 3, 4, 5):
            self.owner.post(f"/admin/records/grades/{band}/delete")
        self.assertIn(b"Keep at least one grade band", self.owner.post("/admin/records/grades/6/delete").data)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM grade_bands"), 1)
        self.owner.post("/admin/records/grades/new", {"min_percent": "95", "grade": "A+", "remark": "Outstanding", "sort": "0"})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM grade_bands"), 2)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM terms"), 2)

    def test_pupil_records_validate_and_are_searchable(self):
        class_id = self.make_class("JSS 1")
        blank = self.owner.post("/admin/records/students/new", {"admission_no": "", "name": "", "class_id": ""}).data
        self.assertIn(b"Enter the pupil", blank)
        self.assertIn(b"Choose a class.", blank)
        future = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        self.assertIn(b"cannot be in the future", self.owner.post(
            "/admin/records/students/new",
            {"admission_no": "A-1", "name": "Ada", "class_id": str(class_id), "date_of_birth": future}).data)
        self.assertIn(b"valid email", self.owner.post(
            "/admin/records/students/new",
            {"admission_no": "A-1", "name": "Ada", "class_id": str(class_id), "guardian_email": "nope"}).data)
        self.make_student(class_id, "A-1", "Ada Obi")
        self.assertIn(b"already used", self.owner.post(
            "/admin/records/students/new", {"admission_no": "A-1", "name": "Another", "class_id": str(class_id)}).data)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM students"), 1)
        page = self.owner.get("/admin/records/students?q=Obi").data
        self.assertIn(b"Ada Obi", page)
        self.assertNotIn(b"Another", page)

    def test_pupils_get_the_next_number_when_the_box_is_left_empty(self):
        class_id = self.make_class("JSS 1")
        year = datetime.date.today().year
        self.owner.post("/admin/records/students/new", {
            "admission_no": f"CS/{year}/004", "name": "Manual Number", "class_id": str(class_id)})
        self.owner.post("/admin/records/students/new", {"name": "Ada Obi", "class_id": str(class_id)})
        self.assertEqual(self.scalar("SELECT admission_no FROM students WHERE name='Ada Obi'"), f"CS/{year}/005")
        self.owner.post("/admin/records/students/new", {"name": "Bola Ade", "class_id": str(class_id)})
        self.assertEqual(self.scalar("SELECT admission_no FROM students WHERE name='Bola Ade'"), f"CS/{year}/006")
        ada = self.scalar("SELECT id FROM students WHERE name='Ada Obi'")
        self.owner.post(f"/admin/records/students/{ada}/edit",
                        {"admission_no": "", "name": "Ada Obi", "class_id": str(class_id), "active": "1"})
        self.assertEqual(self.scalar("SELECT admission_no FROM students WHERE id=?", (ada,)), f"CS/{year}/005")

    def test_removing_a_pupil_removes_their_private_records(self):
        record = self.prepare()
        ada = record["pupils"][0]
        self.post_scores(record["term"], record["class"], record["subject"],
                         self.complete_marks(record))
        self.post_register(record["class"], "2026-09-02", {ada: "present"})
        self.owner.post(f"/admin/records/reports/{ada}/notes", {"term_id": str(record["term"]), "teacher_comment": "Doing well"})
        self.owner.post(f"/admin/records/students/{ada}/delete")
        for table in ("scores", "attendance", "report_notes"):
            self.assertEqual(self.scalar(f"SELECT COUNT(*) FROM {table} WHERE student_id=?", (ada,)), 0, table)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM students"), 1)

    # ---------- register ----------
    def test_class_register_saves_changes_clears_and_rejects_future_days(self):
        record = self.prepare()
        ada, bola = record["pupils"]
        day = "2026-09-02"
        self.assertIn(b"Attendance saved.", self.post_register(record["class"], day, {ada: "present", bola: "late"}).data)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM attendance"), 2)
        self.assertIn(b"Attendance saved.", self.post_register(record["class"], day, {ada: "absent", bola: "late"}).data)
        self.assertEqual(self.scalar("SELECT state FROM attendance WHERE student_id=?", (ada,)), "absent")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM attendance"), 2)
        self.assertIn(b"Choose Present, Absent or Late", self.post_register(record["class"], day, {ada: "nonsense"}).data)
        self.post_register(record["class"], day, {ada: "", bola: ""})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM attendance"), 0)
        future = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        self.assertIn(b"not a future day", self.post_register(record["class"], future, {ada: "present"}).data)
        self.assertEqual(self.scalar("SELECT day FROM attendance WHERE student_id=?", (ada,)),
                         datetime.date.today().isoformat())

    # ---------- scores ----------
    def test_scores_are_checked_against_each_maximum_and_can_be_cleared(self):
        record = self.prepare()
        ada, bola = record["pupils"]
        ca1, ca2, exam = self.components()
        marks = self.complete_marks(record)
        self.assertIn(b"Scores saved. 6 marks recorded.", self.post_scores(
            record["term"], record["class"], record["subject"], marks).data)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM scores"), 6)
        too_high = dict(marks)
        too_high[(ada, ca1)] = 40
        self.assertIn(b"use a mark from 0 to 20", self.post_scores(
            record["term"], record["class"], record["subject"], too_high).data)
        self.assertEqual(self.scalar("SELECT score FROM scores WHERE student_id=? AND component_id=?", (ada, ca1)), 20)
        cleared = dict(marks)
        del cleared[(bola, ca2)]
        self.assertIn(b"Scores saved. 5 marks recorded.", self.post_scores(
            record["term"], record["class"], record["subject"], cleared).data)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM scores"), 5)
        page = self.owner.get(f"/admin/records/scores?term_id={record['term']}&pair={record['class']}:{record['subject']}").data
        self.assertIn(b"1 empty mark", page)

    # ---------- report cards ----------
    def test_report_card_calculates_grades_positions_and_attendance_and_can_be_customised(self):
        record = self.prepare()
        ada, bola = record["pupils"]
        self.post_scores(record["term"], record["class"], record["subject"], self.complete_marks(record))
        self.post_register(record["class"], "2026-09-02", {ada: "present", bola: "late"})
        self.owner.post(f"/admin/records/reports/{ada}/notes",
                        {"term_id": str(record["term"]), "teacher_comment": "Excellent work", "head_comment": "Well done"})

        listing = self.owner.get(
            f"/admin/records/reports?term_id={record['term']}&class_id={record['class']}").data
        self.assertIn(b"All 2 reports are complete", listing)
        self.assertIn(b"100 / 100", listing)
        self.assertIn(b"50 / 100", listing)
        self.assertIn(b"Draft", listing)

        page = self.owner.get(self.report_url(ada, record["term"]))
        body = page.data.decode()
        for needle in ("Ada Obi", "A-1", "JSS 1", "Excellent", "DRAFT — not published", "data-print",
                       "1 of 1 days", "Excellent work", "Well done", "CA 1"):
            self.assertIn(needle, body)
        self.assertNotIn("(1 late)", body)
        self.assertIn("1 of 1 days (1 late)", self.owner.get(self.report_url(bola, record["term"])).data.decode())
        self.assertRegex(body, r"Position in class</span><strong>1</strong>")
        self.assertRegex(body, r"Overall grade</span><strong>A — Excellent</strong>")
        self.assertEqual(page.headers["Cache-Control"], "no-store, private")
        self.assertIn(b"noindex", page.data)

        saved = self.owner.post("/admin/settings/records", {
            "report_title": "End of term report", "report_next_term": "12 January 2027",
            "report_teacher_label": "Form teacher", "report_head_label": "Principal",
            "report_footer": "Keep this card safely."})
        self.assertIn(b"Saved", saved.data)
        body = self.owner.get(self.report_url(ada, record["term"])).data.decode()
        self.assertIn("End of term report", body)
        self.assertIn("12 January 2027", body)
        self.assertIn("Form teacher’s comment", body)
        self.assertIn("Principal’s comment", body)
        self.assertIn("Keep this card safely.", body)
        for hidden in ("CA 1", "Attendance", "Position in class", "Position"):
            self.assertNotIn(hidden, body)

    def test_teacher_comments_cannot_overwrite_the_head_comment(self):
        teacher_id = self.make_teacher("teacher1")
        record = self.prepare(teacher_id=teacher_id)
        ada = record["pupils"][0]
        self.owner.post(f"/admin/records/reports/{ada}/notes",
                        {"term_id": str(record["term"]), "teacher_comment": "Old", "head_comment": "Head says hello"})
        teacher = self.login("teacher1")
        page = teacher.get(self.report_url(ada, record["term"])).data
        self.assertIn(b"Old", page)
        self.assertIn(b"Head says hello", page)
        self.assertNotIn(b'name="head_comment"', page)
        teacher.post(f"/admin/records/reports/{ada}/notes",
                     {"term_id": str(record["term"]), "teacher_comment": "Updated by teacher",
                      "head_comment": "Teacher tried to write this"})
        self.assertEqual(self.scalar("SELECT teacher_comment FROM report_notes WHERE student_id=?", (ada,)),
                         "Updated by teacher")
        self.assertEqual(self.scalar("SELECT head_comment FROM report_notes WHERE student_id=?", (ada,)),
                         "Head says hello")

    # ---------- publishing ----------
    def test_publishing_requires_every_mark_and_locks_the_term(self):
        record = self.prepare()
        term_id, class_id, subject_id = record["term"], record["class"], record["subject"]
        publish = f"/admin/records/terms/{term_id}/publish"
        self.assertIn(b"Enter assessment scores before publishing.", self.owner.post(publish).data)

        ada, bola = record["pupils"]
        ca1, ca2, exam = self.components()
        self.post_scores(term_id, class_id, subject_id, {(ada, ca1): 20, (ada, ca2): 20, (ada, exam): 60})
        self.assertIn(b"3 score entries are missing", self.owner.post(publish).data)
        self.assertEqual(self.scalar("SELECT published FROM terms"), 0)

        self.post_scores(term_id, class_id, subject_id, self.complete_marks(record))
        self.assertIn(b"Results published.", self.owner.post(publish).data)
        self.assertEqual(self.scalar("SELECT published FROM terms"), 1)
        self.assertEqual(self.scalar("SELECT published_by FROM terms"), "owner")
        self.assertIsNotNone(self.scalar("SELECT components_snapshot FROM terms"))

        scores_page = self.owner.get(f"/admin/records/scores?term_id={term_id}&pair={class_id}:{subject_id}").data
        self.assertIn(b"Results are published.", scores_page)
        self.assertIn(b"disabled", scores_page)
        self.assertIn(b"Reopen the term before changing scores.",
                      self.post_scores(term_id, class_id, subject_id, self.complete_marks(record, (1, 1, 1))).data)
        self.assertEqual(self.scalar("SELECT SUM(score) FROM scores"), 150)
        self.assertIn(b"Reopen the term before changing comments.", self.owner.post(
            f"/admin/records/reports/{ada}/notes", {"term_id": str(term_id), "teacher_comment": "late edit"}).data)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM report_notes"), 0)

        before = self.owner.get(self.report_url(ada, term_id)).data
        self.assertNotIn(b"DRAFT", before)
        self.owner.post(f"/admin/records/components/{self.components()[0]}/edit",
                        {"name": "CA 1", "max_score": "50", "sort": "1"})
        self.assertEqual(self.scalar("SELECT max_score FROM assessment_components WHERE id=?", (self.components()[0],)), 50)
        self.assertEqual(before, self.owner.get(self.report_url(ada, term_id)).data)

        self.assertIn(b"Results reopened.", self.owner.post(f"/admin/records/terms/{term_id}/reopen").data)
        self.assertEqual(self.scalar("SELECT published FROM terms"), 0)
        self.assertIn(b"Save scores", self.owner.get(
            f"/admin/records/scores?term_id={term_id}&pair={class_id}:{subject_id}").data)

    # ---------- teacher access ----------
    def test_teachers_only_reach_their_own_classes_and_cannot_publish(self):
        teacher_id = self.make_teacher("teacher1")
        record = self.prepare(teacher_id=teacher_id)
        other_class = self.make_class("JSS 2", "2")
        other_subject = self.make_subject("English", "ENG", "2")
        self.assign(other_class, other_subject, 1)
        other_pupil = self.make_student(other_class, "B-1", "Chidi Eze")

        teacher = self.login("teacher1")
        moved = teacher.get("/admin", follow=False)
        self.assertEqual(moved.status_code, 302)
        self.assertTrue(moved.headers["Location"].endswith("/admin/records"))
        home = teacher.get("/admin/records").data
        self.assertIn(b"My classes", home)
        self.assertIn(b"JSS 1", home)
        self.assertNotIn(b"JSS 2", home)
        for path in ("/admin/records/students", "/admin/records/classes", "/admin/records/subjects",
                     "/admin/records/assignments", "/admin/records/terms", "/admin/records/components",
                     "/admin/records/grades", "/admin/records/students/import", "/admin/records/students/export",
                     "/admin/fees"):
            self.assertEqual(teacher.get(path, follow=False).status_code, 403, path)

        self.assertEqual(teacher.get(f"/admin/records/register?class_id={record['class']}").status_code, 200)
        self.assertEqual(teacher.get(f"/admin/records/register?class_id={other_class}", follow=False).status_code, 404)
        self.assertEqual(teacher.get(
            f"/admin/records/scores?term_id={record['term']}&pair={record['class']}:{record['subject']}").status_code, 200)
        self.assertEqual(teacher.get(
            f"/admin/records/scores?term_id={record['term']}&pair={other_class}:{other_subject}",
            follow=False).status_code, 404)
        self.assertEqual(teacher.get(self.report_url(record["pupils"][0], record["term"])).status_code, 200)
        self.assertEqual(teacher.get(self.report_url(other_pupil, record["term"]), follow=False).status_code, 404)
        self.assertEqual(teacher.post(f"/admin/records/terms/{record['term']}/publish", follow=False).status_code, 403)
        self.assertEqual(teacher.post(f"/admin/records/terms/{record['term']}/reopen", follow=False).status_code, 403)

        self.assertIn(b"Attendance saved.", self.post_register(
            record["class"], "2026-09-03", {record["pupils"][0]: "present"}, browser=teacher).data)
        self.assertEqual(teacher.post(
            "/admin/records/scores",
            {"term_id": str(record["term"]), "pair": f"{other_class}:{other_subject}",
             f"s{other_pupil}_c{self.components()[0]}": "10"}, follow=False).status_code, 404)

    # ---------- bulk pupil import and export ----------
    def test_pupils_can_be_exported_and_imported_from_csv(self):
        class_id = self.make_class("JSS 1")
        self.make_student(class_id, "A-1", "Ada Obi")
        with self.app.app_context():
            db.execute("INSERT INTO students(admission_no,name,class_id,active) VALUES('A-9','=SUM(1,2)',?,1)",
                       (class_id,))
        self.assertIn(b"Add many pupils at once", self.owner.get("/admin/records/students").data)

        export = self.owner.get("/admin/records/students/export")
        self.assertEqual(export.headers["Content-Disposition"], 'attachment; filename="pupils.csv"')
        body = export.data.decode()
        self.assertIn("Admission number,Full name,Gender,Date of birth,Class,Guardian name,Guardian phone,Guardian email,Active", body)
        self.assertIn("A-1,Ada Obi", body)
        self.assertIn("'=SUM(1,2)", body)
        self.assertNotIn(",=SUM(1,2)", body)

        csv_text = ("Admission number,Full name,Gender,Date of birth,Class,Guardian name,Guardian phone,Guardian email,Active (yes/no)\n"
                    "A-2,Bola Ade,F,2014-05-06,JSS 1,Mrs Ade,0803 000 0000,ade@example.com,yes\n"
                    "A-3,Chidi Eze,Male,2013-01-02,Nursery 2,Mrs Eze,0804 000 0000,,no\n"
                    "A-1,Someone Else,,2013-02-03,JSS 1,,,\n")
        preview = self.owner.upload("/admin/records/students/import",
                                    {"file": (io.BytesIO(csv_text.encode()), "pupils.csv")})
        self.assertIn(b"Check before importing", preview.data)
        self.assertIn(b"Ready", preview.data)
        self.assertIn(b"No class named", preview.data)
        self.assertIn(b"already used", preview.data)
        self.assertIn(b"Nothing has been saved yet", preview.data)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM students"), 2)

        confirmed = self.owner.post("/admin/records/students/import", {"data": csv_text, "confirm": "1"})
        self.assertIn(b"1 pupil imported.", confirmed.data)
        self.assertIn(b"Not imported", confirmed.data)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM students"), 3)
        self.assertEqual(self.scalar("SELECT gender FROM students WHERE admission_no='A-2'"), "Female")
        self.assertEqual(self.scalar("SELECT class_id FROM students WHERE admission_no='A-2'"), class_id)
        self.assertEqual(self.scalar("SELECT active FROM students WHERE admission_no='A-2'"), 1)

        pasted = self.owner.post("/admin/records/students/import", {
            "data": "full name,admission number,class\nChidi Eze,A-3,JSS 1\n", "confirm": "1"})
        self.assertIn(b"Chidi Eze", pasted.data)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM students"), 4)
        self.assertIn(b"Enter the pupil", self.owner.post(
            "/admin/records/students/import",
            {"data": "admission number,full name,class\nA-5,,JSS 1\n", "confirm": "1"}).data)
        self.assertIn(b"first row must be a heading", self.owner.post(
            "/admin/records/students/import", {"data": "A-4,No header,JSS 1\n"}).data)

        self.make_teacher("importer")
        teacher = self.login("importer")
        self.assertEqual(teacher.get("/admin/records/students/import", follow=False).status_code, 403)
        self.assertEqual(teacher.get("/admin/records/students/export", follow=False).status_code, 403)

    def test_a_sheet_without_numbers_gets_numbers_automatically(self):
        class_id = self.make_class("JSS 1")
        year = datetime.date.today().year
        text = "Full name,Class,Guardian phone\nAda Obi,JSS 1,0803 000 0000\nBola Ade,JSS 1,\n"
        done = self.owner.post("/admin/records/students/import", {"data": text, "confirm": "1"})
        self.assertIn(b"2 pupils imported.", done.data)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM students WHERE class_id=?", (class_id,)), 2)
        self.assertEqual(self.scalar("SELECT admission_no FROM students WHERE name='Ada Obi'"), f"CS/{year}/001")

    def test_a_list_of_names_can_be_added_to_one_class_in_a_single_step(self):
        class_id = self.make_class("JSS 1")
        year = datetime.date.today().year
        text = "Ada Obi\nBola Ade\nChidi Eze\n"
        preview = self.owner.post("/admin/records/students/import", {"data": text, "class_id": str(class_id)})
        self.assertIn(b"Check before importing", preview.data)
        self.assertIn(f"CS/{year}/001".encode(), preview.data)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM students"), 0)
        done = self.owner.post("/admin/records/students/import",
                               {"data": text, "class_id": str(class_id), "confirm": "1"})
        self.assertIn(b"3 pupils imported.", done.data)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM students WHERE class_id=?", (class_id,)), 3)
        self.assertEqual(self.scalar("SELECT COUNT(DISTINCT admission_no) FROM students"), 3)

    def test_a_form_teacher_can_add_and_edit_pupils_in_their_class_only(self):
        teacher_id = self.make_teacher("form1")
        mine = self.make_class("JSS 1")
        other = self.make_class("JSS 2", "2")
        self.owner.post(f"/admin/records/classes/{mine}/edit",
                        {"name": "JSS 1", "sort": "1", "form_teacher_id": str(teacher_id)})
        teacher = self.login("form1")
        self.assertIn(b"/admin/records/students", teacher.get("/admin/records").data)
        page = teacher.get("/admin/records/students")
        self.assertIn(b"Add a pupil", page.data)
        form = teacher.get("/admin/records/students/new").data.decode()
        self.assertIn("JSS 1", form)
        self.assertNotIn("JSS 2", form)

        saved = teacher.post("/admin/records/students/new", {"name": "Ngozi Eze", "class_id": str(mine)})
        self.assertIn(b"Pupil record saved.", saved.data)
        ngozi = self.scalar("SELECT id FROM students WHERE name='Ngozi Eze'")
        self.assertTrue(self.scalar("SELECT admission_no FROM students WHERE id=?", (ngozi,)))
        self.assertIn(b"Choose a class you look after", teacher.post(
            "/admin/records/students/new", {"name": "Wrong Class", "class_id": str(other)}).data)

        outsider = self.make_student(other, "B-1", "Chidi Eze")
        self.assertNotIn(b"Chidi Eze", teacher.get("/admin/records/students").data)
        self.assertEqual(teacher.get(f"/admin/records/students/{outsider}/edit", follow=False).status_code, 404)
        self.assertEqual(teacher.post(f"/admin/records/students/{outsider}/delete", follow=False).status_code, 403)
        self.assertEqual(teacher.post(f"/admin/records/students/{ngozi}/delete", follow=False).status_code, 403)
        self.assertIn(b"Ngozi Eze", teacher.get(f"/admin/records/students/{ngozi}/edit").data)
        self.assertNotIn(b'button class="link">Remove', teacher.get("/admin/records/students").data)
        self.assertIn(b"Ngozi Eze", teacher.get("/admin/records/students?q=Ngozi").data)
        export = teacher.get("/admin/records/students/export").data.decode()
        self.assertIn("Ngozi Eze", export)
        self.assertNotIn("Chidi Eze", export)

        preview = teacher.post("/admin/records/students/import", {"data": "Tunde Bakare\n", "class_id": str(mine)})
        self.assertIn(b"Check before importing", preview.data)
        self.assertIn(b"Choose a class you look after", teacher.post(
            "/admin/records/students/import", {"data": "Bad Pupil\n", "class_id": str(other)}).data)

    # ---------- fees ledger ----------
    def test_fees_are_invoiced_and_paid_in_parts_with_receipts(self):
        record = self.prepare()
        ada, bola = record["pupils"]
        term_id, class_id = record["term"], record["class"]
        base = f"/admin/fees?term_id={term_id}&class_id={class_id}"
        page = self.owner.get(base).data.decode()
        self.assertIn("No fee items yet", page)
        self.assertIn("No invoice yet", page)

        item = {"term_id": str(term_id), "class_id": str(class_id), "title": "Tuition", "amount": "25,000", "sort": "0"}
        self.assertIn(b"Fee item added", self.owner.post("/admin/fees/items/save", item).data)
        self.owner.post("/admin/fees/items/save",
                        {"term_id": str(term_id), "class_id": str(class_id), "title": "Bus", "amount": "5000", "sort": "1"})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM fee_items"), 2)
        self.assertEqual(self.scalar("SELECT SUM(amount) FROM fee_items"), 30000.0)
        self.assertIn("₦30,000.00", self.owner.get(base).data.decode())
        self.assertIn(b"Enter an amount above zero.", self.owner.post(
            "/admin/fees/items/save", {**item, "amount": "-5"}).data)
        self.assertIn(b"Enter an amount above zero.", self.owner.post(
            "/admin/fees/items/save", {**item, "amount": "nonsense"}).data)

        generated = self.owner.post("/admin/fees/invoices/generate",
                                    {"term_id": str(term_id), "class_id": str(class_id)})
        self.assertIn(b"for 2 pupils in JSS 1", generated.data)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM invoices"), 2)
        self.assertEqual(self.scalar("SELECT amount FROM invoices WHERE student_id=?", (ada,)), 30000.0)
        invoice_id = self.scalar("SELECT id FROM invoices WHERE student_id=?", (ada,))
        self.assertIn(b"Not paid", self.owner.get(base).data)

        paid = self.owner.post(f"/admin/fees/invoices/{invoice_id}/payments",
                               {"amount": "10000", "method": "transfer", "reference": "TRX-9",
                                "note": "first instalment"})
        self.assertIn(b"Payment of", paid.data)
        self.assertIn(b"10,000.00 paid", paid.data)
        self.assertIn(b"20,000.00 outstanding", paid.data)
        self.assertEqual(self.scalar("SELECT received_by FROM payments"), "owner")
        self.assertIn(b"Part paid", self.owner.get(base).data)
        self.assertIn(b"more than the balance", self.owner.post(
            f"/admin/fees/invoices/{invoice_id}/payments", {"amount": "25000", "method": "cash"}).data)
        self.assertIn(b"Choose how the payment was made", self.owner.post(
            f"/admin/fees/invoices/{invoice_id}/payments", {"amount": "5", "method": "barter"}).data)
        self.owner.post(f"/admin/fees/invoices/{invoice_id}/payments", {"amount": "20000", "method": "cash"})
        self.assertEqual(self.scalar("SELECT SUM(amount) FROM payments"), 30000.0)
        self.assertIn(b"Paid", self.owner.get(base).data)

        first = self.scalar("SELECT MIN(id) FROM payments")
        receipt = self.owner.get(f"/admin/fees/payments/{first}/receipt")
        self.assertEqual(receipt.status_code, 200)
        body = receipt.data.decode()
        for needle in ("Fees receipt", "Ada Obi", "A-1", "JSS 1", "2026/2027", "First term", "TRX-9",
                       "₦10,000.00", "₦30,000.00", "Thank you. Please keep this receipt.", "owner"):
            self.assertIn(needle, body)
        self.assertEqual(receipt.headers["Cache-Control"], "no-store, private")
        self.assertIn("noindex", body)

        edit = self.owner.get(f"{base}&edit_item={self.scalar('SELECT id FROM fee_items ORDER BY id')}").data
        self.assertIn(b"Save item", edit)
        self.owner.post("/admin/fees/items/save", {
            "term_id": str(term_id), "class_id": str(class_id), "item_id": str(self.scalar("SELECT MIN(id) FROM fee_items")),
            "title": "Tuition", "amount": "26000", "sort": "0"})
        self.assertEqual(self.scalar("SELECT SUM(amount) FROM fee_items"), 31000.0)
        self.owner.post("/admin/fees/invoices/generate", {"term_id": str(term_id), "class_id": str(class_id)})
        self.assertEqual(self.scalar("SELECT amount FROM invoices WHERE student_id=?", (ada,)), 31000.0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM payments"), 2)

        second = self.scalar("SELECT MAX(id) FROM payments")
        self.owner.post(f"/admin/fees/payments/{second}/delete")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM payments"), 1)
        self.assertEqual(self.owner.get(f"/admin/fees/payments/{second}/receipt").status_code, 404)

        self.make_teacher("bursar")
        teacher = self.login("bursar")
        self.assertEqual(teacher.get("/admin/fees", follow=False).status_code, 403)
        self.assertEqual(teacher.post(f"/admin/fees/invoices/{invoice_id}/payments",
                                      {"amount": "5", "method": "cash"}, follow=False).status_code, 403)

    # ---------- class timetable ----------
    def test_class_timetable_saves_slots_flags_double_booked_teachers_and_prints(self):
        teacher_id = self.make_teacher("mrs-okafor")
        record = self.prepare(teacher_id=teacher_id)
        other_class = self.make_class("JSS 2", "2")
        other_subject = self.make_subject("English", "ENG", "2")
        self.assign(other_class, other_subject, teacher_id)
        third_class = self.make_class("JSS 3", "3")
        third_subject = self.make_subject("Basic Science", "BSC", "3")
        self.assign(third_class, third_subject, 1)

        page = self.owner.get(f"/admin/records/timetable?class_id={record['class']}").data
        self.assertIn(b"Class timetable", page)
        self.assertIn(b"Mathematics", page)
        self.assertIn(b"slot_1_1", page)
        self.assertIn(b"Save timetable", page)

        saved = self.owner.post("/admin/records/timetable", {
            "class_id": str(record["class"]), "slot_1_1": str(record["subject"]),
            "slot_1_2": str(record["subject"]), "slot_2_3": "999"})
        self.assertIn(b"Timetable saved.", saved.data)
        self.assertNotIn(b"Teacher clash", saved.data)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM timetable"), 2)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM timetable WHERE period=1 AND day=1"), 1)
        self.assertEqual(self.scalar("SELECT subject_id FROM timetable WHERE day=1 AND period=2"), record["subject"])

        clash = self.owner.post("/admin/records/timetable",
                                {"class_id": str(other_class), "slot_1_1": str(other_subject)})
        self.assertIn(b"Teacher clash", clash.data)
        self.assertIn(b"mrs-okafor", clash.data)
        self.assertIn(b"Monday, period 1", clash.data)

        printed = self.owner.get(f"/admin/records/timetable/print?class_id={other_class}").data.decode()
        for needle in ("Class timetable", "JSS 2", "English", "mrs-okafor", "Monday"):
            self.assertIn(needle, printed)
        self.assertIn("noindex", printed)
        self.assertIn("data-print", printed)

        self.owner.post("/admin/records/timetable", {"class_id": str(record["class"])})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM timetable WHERE class_id=?", (record["class"],)), 0)
        self.owner.post("/admin/records/timetable",
                        {"class_id": str(record["class"]), "slot_3_4": str(record["subject"])})

        teacher = self.login("mrs-okafor")
        own = teacher.get(f"/admin/records/timetable?class_id={record['class']}")
        self.assertEqual(own.status_code, 200)
        self.assertIn(b"Mathematics", own.data)
        self.assertNotIn(b"Save timetable", own.data)
        self.assertEqual(teacher.get(f"/admin/records/timetable?class_id={third_class}", follow=False).status_code, 404)
        self.assertEqual(teacher.post("/admin/records/timetable",
                                      {"class_id": str(record["class"]), "slot_1_5": str(record["subject"])},
                                      follow=False).status_code, 403)

    # ---------- parents check published results ----------
    def test_parents_see_only_their_published_report_after_matching_twice(self):
        record = self.prepare()
        ada, bola = record["pupils"]
        self.post_scores(record["term"], record["class"], record["subject"], self.complete_marks(record))
        parent = Browser(self.app, "/results")

        lookup = self.visitor.get("/results").data
        self.assertIn(b"Admission number", lookup)
        self.assertIn(b"Check results", self.visitor.get("/").data)

        pending = parent.post("/results", {"admission_no": "A-1", "date_of_birth": "2015-03-04"}).data
        self.assertIn(b"Ada Obi", pending)
        self.assertIn(b"No published report card is available yet", pending)
        self.assertNotIn(b"Mathematics", pending)
        self.assertIn(b"Check another pupil", pending)

        self.assertIn(b"Results published.", self.owner.post(f"/admin/records/terms/{record['term']}/publish").data)
        page = parent.get("/results")
        self.assertEqual(page.status_code, 200)
        body = page.data.decode()
        for needle in ("Ada Obi", "A-1", "JSS 1", "Mathematics", "A — Excellent", "Published results",
                       "Position in class"):
            self.assertIn(needle, body)
        self.assertNotIn("Bola Ade", body)
        self.assertNotIn("DRAFT", body)
        self.assertNotIn("Edit comments", body)
        self.assertNotIn("Save comments", body)
        self.assertEqual(page.headers["Cache-Control"], "no-store, private")
        self.assertIn("noindex", body)

        other = Browser(self.app, "/results")
        wrong = other.post("/results", {"admission_no": "A-1", "date_of_birth": "2014-01-01"}).data
        self.assertIn(b"do not match a pupil on our list", wrong)
        self.assertNotIn(b"Mathematics", wrong)
        unknown = Browser(self.app, "/results")
        self.assertIn(b"do not match", unknown.post(
            "/results", {"admission_no": "ZZ-9", "date_of_birth": "2015-03-04"}).data)

        self.assertIn(b"Admission number", parent.post("/results/leave").data)
        self.assertIn(b"Admission number", parent.get("/results").data)

    # ---------- migration and privacy ----------
    def test_upgrade_from_a_version_two_database_adds_records_and_defaults_once(self):
        legacy = Path(self.temp.name) / "legacy"
        legacy.mkdir()
        connection = sqlite3.connect(legacy / "site.db")
        try:
            connection.executescript(SCHEMA)
            connection.execute("INSERT INTO admins(username,password_hash) VALUES('original','hash')")
            connection.execute("INSERT INTO settings(key,value) VALUES('school_name','Existing school')")
            connection.execute("PRAGMA user_version=2")
            connection.commit()
        finally:
            connection.close()
        upgraded = create_app(legacy)
        with upgraded.app_context():
            self.assertEqual(db.one("PRAGMA user_version")[0], 14)
            self.assertEqual(db.one("SELECT COUNT(*) FROM assessment_components")[0], 3)
            self.assertEqual(db.one("SELECT COUNT(*) FROM grade_bands")[0], 6)
            self.assertEqual(db.one("SELECT COUNT(*) FROM students")[0], 0)
            self.assertEqual(db.one("SELECT totp_enabled FROM admins")[0], 0)
            self.assertEqual(db.one("SELECT value FROM settings WHERE key='school_name'")[0], "Existing school")
        create_app(legacy)
        with upgraded.app_context():
            self.assertEqual(db.one("SELECT COUNT(*) FROM assessment_components")[0], 3)
            self.assertEqual(db.one("SELECT COUNT(*) FROM grade_bands")[0], 6)

    def test_records_are_never_public(self):
        record = self.prepare()
        ada = record["pupils"][0]
        self.make_student(record["class"], "A-3", "Unique Private Pupil")
        html = self.visitor.get("/").data.decode()
        self.assertNotIn("Unique Private Pupil", html)
        self.assertEqual(self.visitor.get(f"/admin/records/reports/{ada}", follow=False).status_code, 302)
        self.assertEqual(self.visitor.get("/admin/records", follow=False).status_code, 302)


if __name__ == "__main__":
    unittest.main()
