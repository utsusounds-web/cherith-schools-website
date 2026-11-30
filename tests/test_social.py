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

    # ---------- messenger upgrades ----------
    def general(self):
        return self.scalar("SELECT id FROM comm_threads WHERE kind='general'")

    def post_message(self, browser, tid, body):
        browser.post(f"/student/chat/{tid}", {"body": body})
        return self.scalar("SELECT id FROM comm_messages WHERE thread_id=? AND body=? ORDER BY id DESC",
                           (tid, body))

    def test_seen_advances_only_when_receipts_are_on(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.approved_pupil("Tunde Bello", self.class_a, "A-101")
        general = self.general()
        sender = self.pupil("Ngozi Eze")
        msg = self.post_message(sender, general, "Assembly at ten")
        reader = self.pupil("Tunde Bello")
        reader.post("/student/settings", {"typing": "on"})
        reader.get(f"/student/chat/{general}")
        self.assertLess(sender.get(f"/student/chat/{general}/poll?after=0").get_json()["seen"], msg)
        reader.post("/student/settings", {"typing": "on", "receipts": "on"})
        reader.get(f"/student/chat/{general}")
        self.assertGreaterEqual(sender.get(f"/student/chat/{general}/poll?after=0").get_json()["seen"], msg)

    def test_reaction_toggles_and_notifies_the_author(self):
        author = self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.approved_pupil("Tunde Bello", self.class_a, "A-101")
        general = self.general()
        msg = self.post_message(self.pupil("Ngozi Eze"), general, "Sports day")
        reader = self.pupil("Tunde Bello")
        first = reader.post(f"/chat/{general}/react", {"message_id": str(msg), "reaction": "like"}).get_json()
        self.assertEqual(first["counts"], {"like": 1})
        self.assertEqual(first["mine"], "like")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM social_notifications WHERE member_kind='account' "
                                     "AND member_id=? AND kind='reaction'", (author,)), 1)
        second = reader.post(f"/chat/{general}/react", {"message_id": str(msg), "reaction": "like"}).get_json()
        self.assertEqual(second["counts"], {})
        self.assertEqual(second["mine"], "")

    def test_only_the_author_can_edit_or_unsend(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.approved_pupil("Tunde Bello", self.class_a, "A-101")
        general = self.general()
        sender = self.pupil("Ngozi Eze")
        msg = self.post_message(sender, general, "Teh quiz")
        other = self.pupil("Tunde Bello")
        self.assertEqual(other.post(f"/chat/{general}/edit",
                                    {"message_id": str(msg), "body": "hacked"}).status_code, 403)
        self.assertEqual(other.post(f"/chat/{general}/unsend", {"message_id": str(msg)}).status_code, 403)
        sender.post(f"/chat/{general}/edit", {"message_id": str(msg), "body": "The quiz"})
        self.assertEqual(self.scalar("SELECT body FROM comm_messages WHERE id=?", (msg,)), "The quiz")
        self.assertIsNotNone(self.scalar("SELECT edited FROM comm_messages WHERE id=?", (msg,)))
        sender.post(f"/chat/{general}/unsend", {"message_id": str(msg)})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM comm_messages WHERE id=? AND deleted=1", (msg,)), 1)

    def test_pinning_the_common_room_needs_staff(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        general = self.general()
        sender = self.pupil("Ngozi Eze")
        msg = self.post_message(sender, general, "Rules")
        self.assertEqual(sender.post(f"/chat/{general}/pin", {"message_id": str(msg)}).status_code, 403)
        staff = self.make_staff("teacher1", "teacher")
        self.execute("INSERT INTO comm_members(thread_id,member_kind,member_id) VALUES(?, 'staff', ?)",
                     (general, staff))
        teacher = Browser(self.app)
        teacher.post("/admin/login", {"username": "teacher1", "password": "securepass123"})
        self.assertEqual(teacher.post(f"/chat/{general}/pin", {"message_id": str(msg)}).status_code, 200)
        self.assertEqual(self.scalar("SELECT pinned_msg FROM comm_threads WHERE id=?", (general,)), msg)

    def test_a_mention_notifies_the_pupil_and_raises_the_badge(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        mate = self.approved_pupil("Tunde Bello", self.class_a, "A-101")
        general = self.general()
        self.post_message(self.pupil("Ngozi Eze"), general, "Hello @Tunde Bello please bring your book")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM comm_mentions WHERE member_kind='account' "
                                     "AND member_id=?", (mate,)), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM social_notifications WHERE member_kind='account' "
                                     "AND member_id=? AND kind='mention'", (mate,)), 1)
        self.assertGreaterEqual(self.pupil("Tunde Bello").get("/social/status").get_json()["alerts"], 1)

    def test_muted_thread_does_not_count_towards_unread_badges(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.approved_pupil("Tunde Bello", self.class_a, "A-101")
        general = self.general()
        reader = self.pupil("Tunde Bello")
        self.assertEqual(reader.post(f"/chat/{general}/mute", {"on": "1"}).status_code, 200)
        self.post_message(self.pupil("Ngozi Eze"), general, "New notice")
        self.assertEqual(reader.get("/social/status").get_json()["unread"], 0)
        reader.post(f"/chat/{general}/mute", {"on": "0"})
        self.assertEqual(reader.get("/social/status").get_json()["unread"], 1)

    def test_version_changes_when_someone_reacts(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.approved_pupil("Tunde Bello", self.class_a, "A-101")
        general = self.general()
        sender = self.pupil("Ngozi Eze")
        msg = self.post_message(sender, general, "Hello")
        before = sender.get(f"/student/chat/{general}/poll?after=0").get_json()["version"]
        self.pupil("Tunde Bello").post(f"/chat/{general}/react",
                                       {"message_id": str(msg), "reaction": "love"})
        after = sender.get(f"/student/chat/{general}/poll?after=0").get_json()["version"]
        self.assertNotEqual(before, after)


if __name__ == "__main__":
    unittest.main()
