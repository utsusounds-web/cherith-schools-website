import tempfile
import unittest
from pathlib import Path

from schoolsite import create_app, db, presence, security
from tests.test_site import Browser


class AlumniCase(unittest.TestCase):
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

    def make_student(self, class_id, admission_no, name, dob="2008-04-09"):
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

    def enable_alumni(self):
        self.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('social_alumni','1')")

    def mark_alumni(self, admission_no, year="2021"):
        self.owner.post("/admin/alumni/mark", {"admission_no": admission_no, "alumni_year": year})

    def joined_alumnus(self, name="Amara Nwosu", admission="OLD-1", dob="2008-04-09"):
        self.make_student(self.class_a, admission, name, dob=dob)
        self.mark_alumni(admission)
        self.enable_alumni()
        browser = Browser(self.app, "/alumni/join")
        browser.post("/alumni/join", {"name": name, "date_of_birth": dob,
                                      "password": "alumnipass123", "confirm": "alumnipass123"})
        account = self.scalar("SELECT id FROM comm_accounts WHERE display_name=?", (name,))
        self.owner.post(f"/admin/alumni/{account}/approve", {})
        return account

    # ---------- joining ----------
    def test_marked_former_pupil_joins_and_signs_in_after_approval(self):
        self.make_student(self.class_a, "OLD-1", "Amara Nwosu")
        self.mark_alumni("OLD-1", "2021")
        self.assertEqual(self.scalar("SELECT alumni_year FROM students WHERE admission_no='OLD-1'"), "2021")
        self.enable_alumni()
        browser = Browser(self.app, "/alumni/join")
        response = browser.post("/alumni/join", {"name": "Amara Nwosu", "date_of_birth": "2008-04-09",
                                                 "password": "alumnipass123", "confirm": "alumnipass123"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("approval", response.data.decode().lower())
        account = self.scalar("SELECT id FROM comm_accounts WHERE display_name='Amara Nwosu'")
        self.assertEqual(self.scalar("SELECT role FROM comm_accounts WHERE id=?", (account,)), "alumni")
        self.assertEqual(self.scalar("SELECT approved FROM comm_accounts WHERE id=?", (account,)), 0)
        self.owner.post(f"/admin/alumni/{account}/approve", {})
        self.assertEqual(self.scalar("SELECT approved FROM comm_accounts WHERE id=?", (account,)), 1)
        page = self.pupil("Amara Nwosu", password="alumnipass123")
        self.assertIn("Amara Nwosu", page.get("/student").data.decode())

    def test_join_is_closed_when_the_switch_is_off(self):
        self.make_student(self.class_a, "OLD-1", "Amara Nwosu")
        self.mark_alumni("OLD-1")
        self.assertEqual(Browser(self.app).get("/alumni/join").status_code, 404)

    def test_a_student_who_is_not_marked_alumni_cannot_join(self):
        self.make_student(self.class_a, "CUR-1", "Chidi Okafor")
        self.enable_alumni()
        response = Browser(self.app, "/alumni/join").post("/alumni/join", {
            "name": "Chidi Okafor", "date_of_birth": "2008-04-09",
            "password": "alumnipass123", "confirm": "alumnipass123"})
        self.assertIn("could not find", response.data.decode().lower())
        self.assertIsNone(self.scalar("SELECT id FROM comm_accounts WHERE display_name='Chidi Okafor'"))

    def test_alumni_appear_in_the_people_directory(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.joined_alumnus()
        page = self.pupil("Ngozi Eze").get("/student/people").data.decode()
        self.assertIn("Amara Nwosu", page)
        self.assertIn("Alumni", page)

    # ---------- pupil accepts first ----------
    def test_alumni_chat_request_needs_the_pupil_to_accept(self):
        pupil_account = self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.joined_alumnus()
        start = Browser(self.app, "/student/login")
        start.post("/student/login", {"name": "Amara Nwosu", "password": "alumnipass123"})
        start.post("/student/chat/start", {"to": str(pupil_account)})
        tid = self.scalar("""SELECT thread_id FROM comm_members
            WHERE member_kind='account' AND member_id=? AND accepted=0""", (pupil_account,))
        self.assertIsNotNone(tid)
        ngozi = self.pupil("Ngozi Eze")
        chat_page = ngozi.get("/student/chat").data.decode()
        self.assertIn("Chat request", chat_page)
        self.assertIn("Amara Nwosu", chat_page)
        self.assertEqual(ngozi.get(f"/student/chat/{tid}", follow=False).status_code, 302)
        ngozi.post(f"/student/chat/{tid}/accept", {})
        self.assertEqual(self.scalar("""SELECT accepted FROM comm_members
            WHERE thread_id=? AND member_kind='account' AND member_id=?""", (tid, pupil_account)), 1)
        self.assertEqual(ngozi.get(f"/student/chat/{tid}").status_code, 200)

    def test_declining_removes_the_request_thread(self):
        pupil_account = self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.joined_alumnus()
        start = Browser(self.app, "/student/login")
        start.post("/student/login", {"name": "Amara Nwosu", "password": "alumnipass123"})
        start.post("/student/chat/start", {"to": str(pupil_account)})
        tid = self.scalar("""SELECT thread_id FROM comm_members
            WHERE member_kind='account' AND member_id=? AND accepted=0""", (pupil_account,))
        self.pupil("Ngozi Eze").post(f"/student/chat/{tid}/decline", {})
        self.assertIsNone(self.scalar("SELECT id FROM comm_threads WHERE id=?", (tid,)))


if __name__ == "__main__":
    unittest.main()
