import tempfile
import unittest
from pathlib import Path

from schoolsite import comm, create_app, db, presence, security
from tests.test_site import Browser


class FamilyJoinCase(unittest.TestCase):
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
        self.class_a = self.make_class("JSS 1", "1")
        self.class_b = self.make_class("JSS 2", "2")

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

    def make_student(self, class_id, admission_no, name, dob="2014-02-03"):
        self.owner.post("/admin/records/students/new",
                        {"admission_no": admission_no, "name": name, "gender": "Female",
                         "date_of_birth": dob, "class_id": str(class_id),
                         "guardian_name": "Mrs " + name.split()[0], "guardian_phone": "0803 000 0000"})
        return self.scalar("SELECT id FROM students WHERE admission_no=?", (admission_no,))

    def approved_pupil(self, name, class_id, admission, dob="2010-05-06"):
        self.make_student(class_id, admission, name, dob=dob)
        browser = Browser(self.app, "/student/signup")
        browser.post("/student/signup", {"name": name, "class_id": str(class_id),
                                         "date_of_birth": dob, "password": "pupilpass123",
                                         "confirm": "pupilpass123"})
        account = self.scalar("SELECT id FROM comm_accounts WHERE display_name=?", (name,))
        self.owner.post(f"/admin/records/signups/{account}/approve", {})
        return account

    def pupil(self, name, password="pupilpass123"):
        browser = Browser(self.app, "/student/login")
        browser.post("/student/login", {"name": name, "password": password})
        return browser

    def request_account(self, parent="Mrs Ada Obi", admission="A-100", dob="2014-02-03",
                        password="parentpass123"):
        browser = Browser(self.app, "/family/join")
        return browser.post("/family/join", {"name": parent, "admission_no": admission,
                                             "date_of_birth": dob, "password": password,
                                             "confirm": password})

    def account_id(self, parent):
        return self.scalar("SELECT id FROM comm_accounts WHERE display_name=? AND role='parent'", (parent,))

    def approved_parent(self, parent="Mrs Ada Obi", admission="A-100", dob="2014-02-03",
                        password="parentpass123", class_id=None, child="Ada Obi"):
        self.make_student(class_id or self.class_a, admission, child, dob=dob)
        self.request_account(parent, admission, dob, password)
        account = self.account_id(parent)
        self.owner.post(f"/admin/family/{account}/approve", {})
        browser = Browser(self.app, "/family/login")
        browser.post("/family/login", {"username": self.scalar(
            "SELECT username FROM comm_accounts WHERE id=?", (account,)), "password": password})
        return browser, account

    def family_login(self, parent, password="parentpass123"):
        username = self.scalar("SELECT username FROM comm_accounts WHERE id=?",
                               (self.account_id(parent),))
        browser = Browser(self.app, "/family/login")
        browser.post("/family/login", {"username": username, "password": password})
        return browser

    # ---------- joining ----------
    def test_parent_requests_an_account_and_signs_in_after_approval(self):
        self.make_student(self.class_a, "A-100", "Ada Obi")
        page = Browser(self.app).get("/family/join")
        self.assertEqual(page.status_code, 200)
        self.assertIn("family account", page.data.decode().lower())
        response = self.request_account()
        self.assertIn("approval", response.data.decode().lower())
        account = self.account_id("Mrs Ada Obi")
        self.assertEqual(self.scalar("SELECT role FROM comm_accounts WHERE id=?", (account,)), "parent")
        self.assertEqual(self.scalar("SELECT active FROM comm_accounts WHERE id=?", (account,)), 0)
        self.assertIsNotNone(self.scalar("SELECT password_hash FROM comm_accounts WHERE id=?", (account,)))
        username = self.scalar("SELECT username FROM comm_accounts WHERE id=?", (account,))
        try_login = Browser(self.app, "/family/login")
        denied = try_login.post("/family/login", {"username": username, "password": "parentpass123"})
        self.assertIn("waiting for the school office", denied.data.decode().lower())
        admin_page = self.owner.get("/admin/family").data.decode()
        self.assertIn("Mrs Ada Obi", admin_page)
        self.owner.post(f"/admin/family/{account}/approve", {})
        self.assertEqual(self.scalar("SELECT active FROM comm_accounts WHERE id=?", (account,)), 1)
        browser = self.family_login("Mrs Ada Obi")
        self.assertEqual(browser.get("/family").status_code, 200)
        chats = browser.get("/family/messages/new").data.decode()
        self.assertIn("Brooke", chats)

    def test_join_needs_the_childs_admission_number_and_date_of_birth(self):
        self.make_student(self.class_a, "A-100", "Ada Obi")
        response = self.request_account(dob="2011-01-01")
        self.assertIn("could not match", response.data.decode().lower())
        self.assertIsNone(self.account_id("Mrs Ada Obi"))

    def test_join_is_closed_when_the_switch_is_off(self):
        self.make_student(self.class_a, "A-100", "Ada Obi")
        self.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('comm_family_join','0')")
        self.assertEqual(Browser(self.app).get("/family/join").status_code, 404)
        login = Browser(self.app).get("/family/login").data.decode()
        self.assertNotIn("Create a family account", login)

    def test_one_family_account_per_child(self):
        self.make_student(self.class_a, "A-100", "Ada Obi")
        self.request_account()
        account = self.account_id("Mrs Ada Obi")
        self.owner.post(f"/admin/family/{account}/approve", {})
        second = self.request_account(parent="Mr Ben Obi")
        self.assertIn("already exists", second.data.decode().lower())
        self.assertIsNone(self.account_id("Mr Ben Obi"))

    def test_join_confirmation_gives_the_parent_their_username(self):
        self.make_student(self.class_a, "A-100", "Ada Obi")
        page = self.request_account().data.decode()
        self.assertIn("p.a-100", page)
        self.assertIn("keep this username", page.lower())

    def test_the_office_cannot_create_a_second_account_for_the_same_pupil(self):
        student = self.make_student(self.class_a, "A-100", "Ada Obi")
        self.owner.post("/admin/comm/settings/accounts/create",
                        {"student_id": str(student), "role": "parent"})
        self.assertIsNotNone(self.account_id("Mrs Ada"))
        page = self.owner.post("/admin/comm/settings/accounts/create",
                               {"student_id": str(student), "role": "parent"}).data.decode()
        self.assertIn("already has a parent account", page)
        self.assertEqual(self.scalar(
            "SELECT COUNT(*) FROM comm_accounts WHERE student_id=? AND role='parent'", (student,)), 1)

    def test_parent_can_sign_in_with_the_childs_admission_number(self):
        self.make_student(self.class_a, "A-100", "Ada Obi")
        self.request_account()
        account = self.account_id("Mrs Ada Obi")
        self.owner.post(f"/admin/family/{account}/approve", {})
        browser = Browser(self.app, "/family/login")
        browser.post("/family/login", {"username": "a-100", "password": "parentpass123"})
        self.assertIn("Ada Obi", browser.get("/family").data.decode())

    def test_admission_number_sign_in_matches_the_right_duplicate(self):
        student = self.make_student(self.class_a, "A-100", "Ada Obi")
        self.request_account()
        account = self.account_id("Mrs Ada Obi")
        self.owner.post(f"/admin/family/{account}/approve", {})
        self.execute("""INSERT INTO comm_accounts(username,password_hash,role,student_id,display_name,
                        active,approved,must_change) VALUES(?,?,?,?,?,1,1,0)""",
                     ("p.a-100-2", security.hash_pw("otherpass123"), "parent", student, "Mrs Ada Obi"))
        browser = Browser(self.app, "/family/login")
        browser.post("/family/login", {"username": "A-100", "password": "otherpass123"})
        self.assertIn("Ada Obi", browser.get("/family").data.decode())

    def test_blocked_parent_is_told_the_account_was_switched_off(self):
        self.make_student(self.class_a, "A-100", "Ada Obi")
        self.request_account()
        account = self.account_id("Mrs Ada Obi")
        self.owner.post(f"/admin/family/{account}/approve", {})
        self.owner.post(f"/admin/family/{account}/reject", {})
        username = self.scalar("SELECT username FROM comm_accounts WHERE id=?", (account,))
        page = Browser(self.app, "/family/login").post(
            "/family/login", {"username": username, "password": "parentpass123"}).data.decode()
        self.assertIn("switched off", page)

    def test_blocking_an_office_created_parent_keeps_the_account(self):
        student = self.make_student(self.class_a, "A-100", "Ada Obi")
        with self.app.test_request_context("/admin"):
            credentials = comm.provision_account(
                db.one("SELECT * FROM students WHERE id=?", (student,)), "parent")[0]
        account = self.scalar("SELECT id FROM comm_accounts WHERE username=?", (credentials["username"],))
        self.owner.post(f"/admin/family/{account}/reject", {})
        self.assertIsNotNone(self.scalar("SELECT password_hash FROM comm_accounts WHERE id=?", (account,)))
        page = Browser(self.app, "/family/login").post(
            "/family/login", {"username": credentials["username"],
                              "password": credentials["password"]}).data.decode()
        self.assertIn("switched off", page)

    def test_admin_accounts_page_flags_duplicate_accounts(self):
        student = self.make_student(self.class_a, "A-100", "Ada Obi")
        self.owner.post("/admin/comm/settings/accounts/create",
                        {"student_id": str(student), "role": "parent"})
        self.execute("""INSERT INTO comm_accounts(username,password_hash,role,student_id,display_name,
                        active,approved,must_change) VALUES(?,?,?,?,?,1,0,1)""",
                     ("p.a-100-2", security.hash_pw("otherpass123"), "parent", student, "Mrs Ada"))
        page = self.owner.get("/admin/comm/settings/accounts").data.decode()
        self.assertIn("Duplicate", page)

    def test_alumni_parent_can_sign_in_after_their_child_leaves(self):
        student = self.make_student(self.class_a, "OLD-1", "Chidi Obi")
        self.execute("UPDATE students SET active=0, alumni_year='2021' WHERE id=?", (student,))
        self.request_account(parent="Mrs Obi", admission="OLD-1")
        account = self.account_id("Mrs Obi")
        self.owner.post(f"/admin/family/{account}/approve", {})
        browser = self.family_login("Mrs Obi")
        self.assertEqual(browser.get("/family").status_code, 200)
        self.assertIn("Alumni", browser.get("/family").data.decode())

    def test_a_left_pupil_without_the_alumni_mark_cannot_request(self):
        student = self.make_student(self.class_a, "OLD-2", "Chidi Obi")
        self.execute("UPDATE students SET active=0 WHERE id=?", (student,))
        response = self.request_account(parent="Mrs Obi", admission="OLD-2")
        self.assertIn("no longer on the school roll", response.data.decode().lower())
        self.assertIsNone(self.account_id("Mrs Obi"))

    def test_only_the_owner_opens_family_requests(self):
        self.owner.post("/admin/admins", {"username": "ada", "password": "securepass123",
                                          "role": "teacher"})
        teacher = Browser(self.app)
        teacher.post("/admin/login", {"username": "ada", "password": "securepass123"})
        self.assertEqual(teacher.get("/admin/family").status_code, 403)

    # ---------- chatting ----------
    def test_parent_chats_with_another_parent(self):
        first, first_id = self.approved_parent("Mrs Ada Obi", "A-100", child="Ada Obi")
        second, second_id = self.approved_parent("Mrs Bisi Eze", "B-100", class_id=self.class_b,
                                                 child="Bisi Eze")
        page = first.get("/family/messages/new").data.decode()
        self.assertIn("Mrs Bisi Eze", page)
        first.post("/family/messages/new", {"person": f"account:{second_id}"})
        tid = self.scalar("""SELECT t.id FROM comm_threads t JOIN comm_members m ON m.thread_id=t.id
                             WHERE t.kind='direct' AND m.member_kind='account' AND m.member_id=?""",
                          (first_id,))
        self.assertIsNotNone(tid)
        self.assertIn("Mrs Ada Obi", second.get("/family/messages").data.decode())
        first.post(f"/family/messages/{tid}", {"body": "Good afternoon, is Bisi coming to the meeting?"})
        self.assertEqual(second.get(f"/family/messages/{tid}").status_code, 200)
        self.assertIn("Good afternoon", second.get(f"/family/messages/{tid}").data.decode())

    def test_parent_chat_with_a_pupil_waits_for_the_pupil_to_accept(self):
        self.make_student(self.class_a, "A-100", "Ada Obi")
        parent, parent_id = self.approved_parent()
        pupil_id = self.approved_pupil("Ngozi Eze", self.class_b, "N-200")
        parent.post("/family/messages/new", {"person": f"account:{pupil_id}"})
        tid = self.scalar("""SELECT thread_id FROM comm_members
                             WHERE member_kind='account' AND member_id=? AND accepted=0""", (pupil_id,))
        self.assertIsNotNone(tid)
        waiting = parent.get(f"/family/messages/{tid}").data.decode()
        self.assertIn("waiting", waiting.lower())
        parent.post(f"/family/messages/{tid}", {"body": "Hello Ngozi"})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM comm_messages WHERE thread_id=?", (tid,)), 0)
        ngozi = self.pupil("Ngozi Eze")
        self.assertIn("Chat request", ngozi.get("/student/chat").data.decode())
        ngozi.post(f"/student/chat/{tid}/accept", {})
        parent.post(f"/family/messages/{tid}", {"body": "Hello Ngozi"})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM comm_messages WHERE thread_id=?", (tid,)), 1)

    def test_parent_directory_lists_the_whole_school(self):
        self.make_student(self.class_a, "A-100", "Ada Obi")
        parent, parent_id = self.approved_parent()
        self.approved_pupil("Ngozi Eze", self.class_b, "N-200")
        page = parent.get("/family/messages/new").data.decode()
        self.assertIn("Ngozi Eze", page)
        self.assertIn("The school", page)
        self.assertIn("Brooke", page)


if __name__ == "__main__":
    unittest.main()
