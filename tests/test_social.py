import json
import tempfile
import unittest
from pathlib import Path

from schoolsite import create_app, db, presence, security
from tests.test_site import Browser


class SocialCase(unittest.TestCase):
    def setUp(self):
        security.HITS.clear()
        presence.reset()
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

    def tearDown(self):
        presence.reset()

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

    def signup(self, name, class_id, dob="2010-05-06", password="pupilpass123"):
        browser = Browser(self.app, "/student/signup")
        return browser, browser.post("/student/signup", {"name": name, "class_id": str(class_id),
                                                         "date_of_birth": dob, "password": password,
                                                         "confirm": password})

    def account_id(self, name):
        return self.scalar("SELECT id FROM comm_accounts WHERE display_name=? ORDER BY id DESC", (name,))

    def approve(self, account_id):
        return self.owner.post(f"/admin/records/signups/{account_id}/approve", {})

    def approved_pupil(self, name, class_id, admission, dob="2010-05-06"):
        self.make_student(class_id, admission, name, dob=dob)
        self.signup(name, class_id, dob=dob)
        account = self.account_id(name)
        self.approve(account)
        return account

    def pupil(self, name, password="pupilpass123"):
        browser = Browser(self.app, "/student/login")
        browser.post("/student/login", {"name": name, "password": password})
        return browser

    def make_parent(self, username, display_name):
        admission = "P-" + username
        self.make_student(self.class_a, admission, display_name + " Child", dob="2014-02-03")
        student = self.scalar("SELECT id FROM students WHERE admission_no=?", (admission,))
        password = security.hash_pw("parentpass123")
        return self.execute("""INSERT INTO comm_accounts(username,password_hash,role,display_name,
                             student_id,active,approved,must_change) VALUES(?,?,?,?,?,1,1,0)""",
                            (username, password, "parent", display_name, student))

    # ---------- privacy settings ----------
    def test_pupil_privacy_preferences_save_and_reload(self):
        account = self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        browser = self.pupil("Ngozi Eze")
        page = browser.get("/student/settings")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'name="online"', page.data)
        browser.post("/student/settings", {"receipts": "on", "typing": "on", "chat": "class", "call": "none"})
        prefs = json.loads(self.scalar("SELECT prefs FROM comm_accounts WHERE id=?", (account,)))
        self.assertEqual(prefs["online"], 0)
        self.assertEqual(prefs["chat"], "class")
        self.assertEqual(prefs["call"], "none")
        self.assertEqual(prefs["receipts"], 1)
        page = browser.get("/student/settings").data.decode()
        self.assertIn('value="class" selected', page)

    def test_family_settings_save_without_presence_fields(self):
        self.make_parent("parent1", "Mrs Eze")
        browser = Browser(self.app, "/family/login")
        browser.post("/family/login", {"username": "parent1", "password": "parentpass123"})
        page = browser.get("/family/settings")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn(b'name="online"', page.data)
        browser.post("/family/settings", {"typing": "on"})
        prefs = json.loads(self.scalar("SELECT prefs FROM comm_accounts WHERE username='parent1'"))
        self.assertEqual(prefs["receipts"], 0)
        self.assertEqual(prefs["typing"], 1)

    def test_staff_privacy_saves_to_the_admin_row(self):
        staff = self.make_staff("teacher1", "teacher")
        browser = Browser(self.app)
        browser.post("/admin/login", {"username": "teacher1", "password": "securepass123"})
        self.assertEqual(browser.get("/admin/privacy").status_code, 200)
        browser.post("/admin/privacy", {"online": "on", "typing": "on"})
        prefs = json.loads(self.scalar("SELECT prefs FROM admins WHERE id=?", (staff,)))
        self.assertEqual(prefs["online"], 1)
        self.assertEqual(prefs["typing"], 1)
        self.assertEqual(prefs["receipts"], 0)

    # ---------- presence ----------
    def test_status_reveals_classmates_only_and_marks_you_online(self):
        mine = self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        mate = self.approved_pupil("Tunde Bello", self.class_a, "A-101")
        other = self.approved_pupil("Ada Obi", self.class_b, "B-100")
        with self.app.app_context():
            presence.touch(f"account:{mine}")
            presence.touch(f"account:{mate}")
            presence.touch(f"account:{other}")
        data = self.pupil("Ngozi Eze").get("/social/status").get_json()
        self.assertIn(f"account:{mate}", data["online"])
        self.assertNotIn(f"account:{other}", data["online"])
        with self.app.app_context():
            self.assertTrue(presence.is_online(f"account:{mine}"))

    def test_privacy_switch_hides_you_from_classmates(self):
        mine = self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        mate = self.approved_pupil("Tunde Bello", self.class_a, "A-101")
        self.execute("UPDATE comm_accounts SET prefs=? WHERE id=?", (json.dumps({"online": 0}), mate))
        with self.app.app_context():
            presence.touch(f"account:{mate}")
        data = self.pupil("Ngozi Eze").get("/social/status").get_json()
        self.assertNotIn(f"account:{mate}", data["online"])
        self.assertIn(f"account:{mine}", data["online"])

    def test_typing_records_for_members_and_refuses_others(self):
        account = self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        general = self.scalar("SELECT id FROM comm_threads WHERE kind='general'")
        browser = self.pupil("Ngozi Eze")
        response = browser.post("/social/typing", {"thread_id": str(general)})
        self.assertEqual(response.status_code, 200)
        with self.app.app_context():
            self.assertEqual(presence.typing_names(general, {f"account:{account}"}), ["Ngozi"])
        # A thread the pupil is not in is refused.
        tid = self.execute("INSERT INTO comm_threads(kind,title) VALUES('group','Staff only')")
        self.execute("INSERT INTO comm_members(thread_id,member_kind,member_id) VALUES(?, 'staff', 1)", (tid,))
        blocked = browser.post("/social/typing", {"thread_id": str(tid)})
        self.assertEqual(blocked.status_code, 403)

    def test_classmates_only_preference_blocks_cross_class_chat_start(self):
        mine = self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        far = self.approved_pupil("Ada Obi", self.class_b, "B-100")
        browser = self.pupil("Ngozi Eze")
        browser.post("/student/settings", {"receipts": "on", "typing": "on", "chat": "class"})
        browser.post("/student/chat/start", {"to": str(far)})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM comm_threads WHERE kind='direct'"), 0)
        near = self.approved_pupil("Tunde Bello", self.class_a, "A-101")
        browser.post("/student/chat/start", {"to": str(near)})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM comm_threads WHERE kind='direct'"), 1)


if __name__ == "__main__":
    unittest.main()
