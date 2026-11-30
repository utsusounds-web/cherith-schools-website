import datetime
import tempfile
import unittest
from pathlib import Path

from schoolsite import comm, create_app, db, security
from tests.test_site import Browser


class StudentPortalCase(unittest.TestCase):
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
        self.class_a = self.make_class("SS1", "1")
        self.class_b = self.make_class("SS2", "2")

    def scalar(self, sql, args=()):
        with self.app.app_context():
            row = db.one(sql, args)
            return row[0] if row else None

    def execute(self, sql, args=()):
        with self.app.app_context():
            return db.execute(sql, args)

    def make_class(self, name, sort):
        self.owner.post("/admin/records/classes/new", {"name": name, "sort": sort})
        return self.scalar("SELECT id FROM classes WHERE name=?", (name,))

    def make_staff(self, username, role):
        self.owner.post("/admin/admins", {"username": username, "password": "securepass123", "role": role})
        return self.scalar("SELECT id FROM admins WHERE username=?", (username,))

    def make_student(self, class_id, admission_no, name, dob="2010-05-06"):
        self.owner.post("/admin/records/students/new",
                        {"admission_no": admission_no, "name": name, "gender": "Female",
                         "date_of_birth": dob, "class_id": str(class_id),
                         "guardian_name": "Mrs " + name.split()[0], "guardian_phone": "0803 000 0000"})
        return self.scalar("SELECT id FROM students WHERE admission_no=?", (admission_no,))

    def test_schema_v10_has_identity_columns_and_general_room(self):
        self.assertEqual(self.scalar("PRAGMA user_version"), 10)
        self.assertEqual(self.scalar(
            "SELECT COUNT(*) FROM pragma_table_info('comm_accounts') WHERE name IN ('login_name','approved')"), 2)
        self.assertEqual(self.scalar(
            "SELECT COUNT(*) FROM pragma_table_info('classes') WHERE name='form_teacher_id'"), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM comm_threads WHERE kind='general'"), 1)
        self.assertEqual(self.scalar("SELECT title FROM comm_threads WHERE kind='general'"), "School common room")

    def signup(self, name, class_id, dob="2010-05-06", password="pupilpass123"):
        browser = Browser(self.app, "/student/signup")
        response = browser.post("/student/signup", {"name": name, "class_id": str(class_id),
                                                    "date_of_birth": dob, "password": password,
                                                    "confirm": password})
        return browser, response

    def account_id(self, name):
        return self.scalar("SELECT id FROM comm_accounts WHERE display_name=? ORDER BY id DESC", (name,))

    def test_signup_creates_a_pending_account_matched_by_name_class_and_dob(self):
        self.make_student(self.class_a, "A-100", "Ngozi Eze")
        browser, response = self.signup("Ngozi  Eze", self.class_a)
        page = response.data.decode()
        self.assertIn("form teacher", page)
        row = self.scalar("SELECT approved || ':' || active || ':' || login_name FROM comm_accounts "
                          "WHERE display_name='Ngozi Eze'")
        self.assertEqual(row, "0:1:ngozi eze")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM comm_members WHERE member_kind='account' "
                                     "AND member_id=?", (self.account_id("Ngozi Eze"),)), 1)

    def test_signup_refuses_a_wrong_date_of_birth(self):
        self.make_student(self.class_a, "A-100", "Ngozi Eze")
        _browser, response = self.signup("Ngozi Eze", self.class_a, dob="2011-01-01")
        self.assertIn("could not find your record", response.data.decode())
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM comm_accounts"), 0)

    def test_signup_refuses_a_second_account_for_the_same_pupil(self):
        self.make_student(self.class_a, "A-100", "Ngozi Eze")
        self.signup("Ngozi Eze", self.class_a)
        _browser, response = self.signup("Ngozi Eze", self.class_a)
        self.assertIn("already have an account", response.data.decode())
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM comm_accounts"), 1)