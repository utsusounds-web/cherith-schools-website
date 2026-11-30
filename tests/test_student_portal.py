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
        self.assertEqual(self.scalar("PRAGMA user_version"), 14)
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

    def pupil(self, name, password="pupilpass123", class_id=None):
        browser = Browser(self.app, "/student/login")
        data = {"name": name, "password": password}
        if class_id:
            data["class_id"] = str(class_id)
        browser.post("/student/login", data)
        return browser

    def test_pending_pupil_can_sign_in_with_their_full_name(self):
        self.make_student(self.class_a, "A-100", "Ado Biya")
        self.signup("Ado Biya", self.class_a)
        page = self.pupil("  ado   biya  ").get("/student").data.decode()
        self.assertIn("Ado Biya", page)
        self.assertIn("form teacher", page)

    def test_wrong_password_is_refused(self):
        self.make_student(self.class_a, "A-100", "Ado Biya")
        self.signup("Ado Biya", self.class_a)
        browser = Browser(self.app, "/student/login")
        page = browser.post("/student/login", {"name": "Ado Biya", "password": "nottherightpass"}).data.decode()
        self.assertIn("do not match", page)

    def test_two_pupils_with_the_same_name_choose_their_class(self):
        self.make_student(self.class_a, "A-100", "Ada Obi")
        self.make_student(self.class_b, "B-100", "Ada Obi")
        self.signup("Ada Obi", self.class_a)
        self.signup("Ada Obi", self.class_b)
        browser = Browser(self.app, "/student/login")
        first = browser.post("/student/login", {"name": "Ada Obi", "password": "pupilpass123"}).data.decode()
        self.assertIn("share this name", first)
        self.assertIn('name="class_id"', first)
        browser.post("/student/login", {"name": "Ada Obi", "password": "pupilpass123",
                                        "class_id": str(self.class_b)})
        page = browser.get("/student").data.decode()
        self.assertIn("SS2", page)

    def test_sign_out_returns_to_the_login_page(self):
        self.make_student(self.class_a, "A-100", "Ado Biya")
        browser, _ = self.signup("Ado Biya", self.class_a)
        browser.post("/student/logout", {})
        page = browser.get("/student").data.decode()
        self.assertIn("Sign in", page)

    def approve(self, account_id, browser=None):
        return (browser or self.owner).post(f"/admin/records/signups/{account_id}/approve", {})

    def test_form_teacher_approves_only_their_own_class(self):
        form_a = self.make_staff("form_a", "teacher")
        form_b = self.make_staff("form_b", "teacher")
        self.execute("UPDATE classes SET form_teacher_id=? WHERE id=?", (form_a, self.class_a))
        self.execute("UPDATE classes SET form_teacher_id=? WHERE id=?", (form_b, self.class_b))
        self.make_student(self.class_a, "A-100", "Ngozi Eze")
        self.signup("Ngozi Eze", self.class_a)
        account = self.account_id("Ngozi Eze")
        teacher_a = Browser(self.app)
        teacher_a.post("/admin/login", {"username": "form_a", "password": "securepass123"})
        teacher_b = Browser(self.app)
        teacher_b.post("/admin/login", {"username": "form_b", "password": "securepass123"})
        self.assertIn("Ngozi Eze", teacher_a.get("/admin/records/signups").data.decode())
        self.assertNotIn("Ngozi Eze", teacher_b.get("/admin/records/signups").data.decode())
        self.assertEqual(teacher_b.post(f"/admin/records/signups/{account}/approve", {}).status_code, 403)
        self.approve(account)
        self.assertEqual(self.scalar("SELECT approved FROM comm_accounts WHERE id=?", (account,)), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM comm_members WHERE member_kind='account' "
                                     "AND member_id=?", (account,)), 2)

    def test_owner_can_approve_any_class_and_the_menu_shows_the_queue(self):
        self.make_student(self.class_b, "B-100", "Tunde Bello")
        self.signup("Tunde Bello", self.class_b)
        page = self.owner.get("/admin").data.decode()
        self.assertIn("Pupil sign-ups", page)
        self.assertEqual(self.approve(self.account_id("Tunde Bello")).status_code, 200)
        self.assertEqual(self.scalar("SELECT approved FROM comm_accounts WHERE display_name='Tunde Bello'"), 1)

    def test_refusing_a_signup_blocks_sign_in_and_keeps_the_record(self):
        self.make_student(self.class_a, "A-100", "Ngozi Eze")
        self.signup("Ngozi Eze", self.class_a)
        account = self.account_id("Ngozi Eze")
        self.owner.post(f"/admin/records/signups/{account}/reject", {})
        self.assertEqual(self.scalar("SELECT approved || ':' || active FROM comm_accounts WHERE id=?",
                                     (account,)), "0:0")
        browser = Browser(self.app, "/student/login")
        page = browser.post("/student/login", {"name": "Ngozi Eze", "password": "pupilpass123"}).data.decode()
        self.assertIn("do not match", page)

    def test_classes_form_has_a_form_teacher_field(self):
        page = self.owner.get("/admin/records/classes/new").data.decode()
        self.assertIn('name="form_teacher_id"', page)

    def make_subject(self, name, code, sort):
        self.owner.post("/admin/records/subjects/new", {"name": name, "code": code, "sort": sort})
        return self.scalar("SELECT id FROM subjects WHERE name=?", (name,))

    def test_pending_pupil_only_sees_announcements_and_timetable(self):
        self.make_student(self.class_a, "A-100", "Ngozi Eze")
        browser, _ = self.signup("Ngozi Eze", self.class_a)
        page = browser.get("/student/timetable").data.decode()
        self.assertIn("SS1", page)
        home = browser.get("/student").data.decode()
        self.assertIn("Waiting for approval", home)
        self.assertIn("form teacher", home)
        self.assertNotIn("other pupils are approved", home)

    def test_approved_pupil_sees_news_timetable_and_profile(self):
        self.make_student(self.class_a, "A-100", "Ngozi Eze")
        self.signup("Ngozi Eze", self.class_a)
        self.approve(self.account_id("Ngozi Eze"))
        self.execute("INSERT INTO news(title,summary,body,published,created) VALUES(?,?,?,1,?)",
                     ("Sports day", "Friday on the field", "Come in house colours.", "2026-11-20 09:00:00"))
        subject = self.make_subject("Mathematics", "MTH", "1")
        self.execute("INSERT INTO timetable(class_id,day,period,subject_id) VALUES(?,?,?,?)",
                     (self.class_a, "Monday", 1, subject))
        browser = self.pupil("Ngozi Eze")
        home = browser.get("/student").data.decode()
        self.assertIn("Ngozi Eze", home)
        self.assertIn("SS1", home)
        news = browser.get("/student/announcements").data.decode()
        self.assertIn("Sports day", news)
        week = browser.get("/student/timetable").data.decode()
        self.assertIn("Mathematics", week)
        profile = browser.get("/student/profile").data.decode()
        self.assertIn("A-100", profile)

    def test_must_change_password_still_forces_the_password_page(self):
        self.make_student(self.class_a, "A-100", "Ngozi Eze")
        self.signup("Ngozi Eze", self.class_a)
        self.execute("UPDATE comm_accounts SET must_change=1 WHERE display_name='Ngozi Eze'")
        browser = self.pupil("Ngozi Eze")
        page = browser.get("/student/profile").data.decode()
        self.assertIn("Choose a new password", page)

    def add_media(self, title, visibility, class_id, filename="files/notes.txt"):
        self.execute("""INSERT INTO comm_media(title,filename,mime,size,kind,visibility,class_id,
                        uploaded_by_kind,uploaded_by_id,created)
                        VALUES(?,?,?,?,?,?,?,'staff',1,?)""",
                     (title, filename, "text/plain", 5, "document", visibility, class_id,
                      "2026-01-01 08:00:00"))
        return self.scalar("SELECT id FROM comm_media WHERE title=?", (title,))

    def test_resources_show_class_and_family_files_only(self):
        self.make_student(self.class_a, "A-100", "Ngozi Eze")
        self.signup("Ngozi Eze", self.class_a)
        self.approve(self.account_id("Ngozi Eze"))
        own = self.add_media("SS1 notes", "class", self.class_a)
        self.add_media("School calendar", "family", None)
        foreign = self.add_media("SS2 notes", "class", self.class_b)
        files = Path(self.data) / "media" / "files"
        files.mkdir(parents=True, exist_ok=True)
        (files / "notes.txt").write_text("hello")
        browser = self.pupil("Ngozi Eze")
        page = browser.get("/student/resources").data.decode()
        self.assertIn("SS1 notes", page)
        self.assertIn("School calendar", page)
        self.assertNotIn("SS2 notes", page)
        self.assertEqual(browser.get(f"/student/media/{own}").data, b"hello")
        self.assertEqual(browser.get(f"/student/media/{foreign}").status_code, 404)

    def test_pending_pupil_cannot_download_resources(self):
        self.make_student(self.class_a, "A-100", "Ngozi Eze")
        browser, _ = self.signup("Ngozi Eze", self.class_a)
        media = self.add_media("SS1 notes", "class", self.class_a)
        page = browser.get(f"/student/media/{media}").data.decode()
        self.assertIn("not approved", page)

    def approved_pupil(self, name, class_id, admission, dob="2010-05-06"):
        self.make_student(class_id, admission, name, dob=dob)
        self.signup(name, class_id, dob=dob)
        account = self.account_id(name)
        self.approve(account)
        return account

    def test_approved_pupils_share_the_common_room(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.approved_pupil("Tunde Bello", self.class_b, "B-100")
        general = self.scalar("SELECT id FROM comm_threads WHERE kind='general'")
        browser = self.pupil("Ngozi Eze")
        self.assertIn("School common room", browser.get("/student/chat").data.decode())
        browser.post(f"/student/chat/{general}", {"body": "Hello school"})
        other = self.pupil("Tunde Bello")
        self.assertIn("Hello school", other.get(f"/student/chat/{general}").data.decode())
        polled = other.get(f"/student/chat/{general}/poll?after=0").get_json()
        self.assertIn("Hello school", [m["body"] for m in polled["messages"]])

    def test_private_chat_is_invisible_to_other_pupils_and_to_staff(self):
        account_a = self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        account_b = self.approved_pupil("Tunde Bello", self.class_b, "B-100")
        self.approved_pupil("Ada Obi", self.class_b, "B-101")
        browser = self.pupil("Tunde Bello")
        browser.post("/student/chat/start", {"to": str(account_a)})
        with self.app.app_context():
            thread = comm.find_direct("account", account_b, "account", account_a)
        self.assertIsNotNone(thread)
        page = browser.get(f"/student/chat/{thread['id']}").data.decode()
        self.assertIn("Private chat", page)
        self.assertEqual(self.pupil("Ada Obi").get(f"/student/chat/{thread['id']}").status_code, 404)
        self.assertEqual(self.owner.get(f"/admin/comm/messages/{thread['id']}").status_code, 404)
        browser.post("/student/chat/start", {"to": str(account_a)})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM comm_threads WHERE kind='direct'"), 1)

    def test_pending_pupil_cannot_send_messages(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.make_student(self.class_b, "B-100", "Tunde Bello")
        pending, _ = self.signup("Tunde Bello", self.class_b)
        general = self.scalar("SELECT id FROM comm_threads WHERE kind='general'")
        page = pending.post(f"/student/chat/{general}", {"body": "Let me in"}).data.decode()
        self.assertIn("not approved", page)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM comm_messages WHERE body='Let me in'"), 0)