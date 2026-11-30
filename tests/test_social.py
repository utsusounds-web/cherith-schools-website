import json
import tempfile
import unittest
from pathlib import Path

from schoolsite import create_app, db, presence, security, social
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

    # ---------- social feed ----------
    def make_post(self, browser, body, audience="school", group_id=None):
        data = {"body": body, "audience": audience}
        if group_id:
            data["group_id"] = str(group_id)
        browser.post("/social/post", data)
        return self.scalar("SELECT id FROM social_posts WHERE body=? ORDER BY id DESC", (body,))

    def feed(self, name, path="/student"):
        return self.pupil(name).get(path).data.decode()

    def test_school_and_class_feed_audiences(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.approved_pupil("Ada Obi", self.class_b, "B-100")
        author = self.pupil("Ngozi Eze")
        self.make_post(author, "School picnic on Friday")
        self.make_post(author, "SS1 test tomorrow", audience="class")
        page_a = self.feed("Ngozi Eze")
        self.assertIn("School picnic on Friday", page_a)
        self.assertIn("SS1 test tomorrow", page_a)
        page_b = self.feed("Ada Obi")
        self.assertIn("School picnic on Friday", page_b)
        self.assertNotIn("SS1 test tomorrow", page_b)

    def test_hidden_posts_disappear_and_pinned_posts_lead(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        author = self.pupil("Ngozi Eze")
        self.make_post(author, "Older news")
        second = self.make_post(author, "Pinned announcement")
        self.make_post(author, "Hidden note")
        self.execute("UPDATE social_posts SET pinned=1 WHERE id=?", (second,))
        self.execute("UPDATE social_posts SET hidden=1 WHERE body='Hidden note'")
        page = self.feed("Ngozi Eze")
        self.assertNotIn("Hidden note", page)
        self.assertLess(page.index("Pinned announcement"), page.index("Older news"))

    def test_group_posts_stay_inside_the_group(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.approved_pupil("Ada Obi", self.class_b, "B-100")
        author_account = self.account_id("Ngozi Eze")
        self.execute("""INSERT INTO social_groups(name, created_by_kind, created_by_id)
                        VALUES('Science club', 'account', ?)""", (author_account,))
        gid = self.scalar("SELECT id FROM social_groups WHERE name='Science club'")
        self.execute("INSERT INTO social_group_members(group_id,member_kind,member_id) VALUES(?, 'account', ?)",
                     (gid, author_account))
        self.make_post(self.pupil("Ngozi Eze"), "Club meeting at noon", audience="group", group_id=gid)
        self.assertIn("Club meeting at noon", self.feed("Ngozi Eze", f"/student/group/{gid}"))
        self.assertEqual(self.pupil("Ada Obi").get(f"/student/group/{gid}").status_code, 404)
        self.assertNotIn("Club meeting at noon", self.feed("Ada Obi"))

    def test_post_reactions_notify_the_author_and_toggle(self):
        author = self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.approved_pupil("Ada Obi", self.class_a, "A-101")
        post = self.make_post(self.pupil("Ngozi Eze"), "Great match today")
        reader = self.pupil("Ada Obi")
        first = reader.post(f"/social/post/{post}/react", {"reaction": "love"}).get_json()
        self.assertEqual(first["counts"], {"love": 1})
        self.assertEqual(first["mine"], "love")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM social_notifications WHERE kind='post_reaction' "
                                     "AND member_id=?", (author,)), 1)
        second = reader.post(f"/social/post/{post}/react", {"reaction": "love"}).get_json()
        self.assertEqual(second["counts"], {})

    def test_comments_appear_on_the_post_page(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.approved_pupil("Ada Obi", self.class_a, "A-101")
        post = self.make_post(self.pupil("Ngozi Eze"), "Trip photos")
        self.pupil("Ada Obi").post(f"/social/post/{post}/comment", {"body": "Lovely day"})
        page = self.pupil("Ngozi Eze").get(f"/student/post/{post}").data.decode()
        self.assertIn("Trip photos", page)
        self.assertIn("Lovely day", page)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM social_comments WHERE post_id=?", (post,)), 1)

    def test_sharing_creates_a_linked_post(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.approved_pupil("Ada Obi", self.class_a, "A-101")
        original = self.make_post(self.pupil("Ngozi Eze"), "Debate club wins")
        self.pupil("Ada Obi").post(f"/social/post/{original}/share", {"body": "So proud"})
        self.assertEqual(self.scalar("SELECT shared_post FROM social_posts WHERE body='So proud'"), original)

    def test_reports_reach_the_staff_desk(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.approved_pupil("Ada Obi", self.class_a, "A-101")
        post = self.make_post(self.pupil("Ngozi Eze"), "Unkind words")
        self.pupil("Ada Obi").post(f"/social/post/{post}/report", {"reason": "It is unkind"})
        page = self.owner.get("/admin/social").data.decode()
        self.assertIn("Unkind words", page)
        self.assertIn("It is unkind", page)


    # ---------- people, profiles and alerts ----------
    def test_people_search_narrows_the_directory(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        chidi = self.approved_pupil("Chidi Okafor", self.class_b, "B-200")
        page = self.pupil("Ngozi Eze").get("/student/people?q=okafor").data.decode()
        self.assertIn("Chidi Okafor", page)
        self.assertNotIn("Ngozi Eze", page)
        self.assertEqual(self.pupil("Ngozi Eze").get(f"/student/u/{chidi}").status_code, 200)

    def test_profile_shows_class_and_only_visible_presence(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        ada = self.approved_pupil("Ada Obi", self.class_a, "A-101")
        presence.touch(f"account:{ada}")
        page = self.pupil("Ngozi Eze").get(f"/student/u/{ada}").data.decode()
        self.assertIn("SS1", page)
        self.assertIn("Online now", page)
        chidi = self.approved_pupil("Chidi Okafor", self.class_b, "B-200")
        presence.touch(f"account:{chidi}")
        self.assertNotIn("Online now", self.pupil("Ngozi Eze").get(f"/student/u/{chidi}").data.decode())

    def test_alerts_list_marks_seen_and_prunes_old_rows(self):
        account = self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        with self.app.app_context():
            social.notify("account", account, "mention", "You were mentioned in the common room")
            db.execute("""INSERT INTO social_notifications(member_kind,member_id,kind,text,created)
                          VALUES('account',?,'old','Ancient news','2020-01-01 00:00:00')""", (account,))
        browser = self.pupil("Ngozi Eze")
        page = browser.get("/student/alerts").data.decode()
        self.assertIn("You were mentioned", page)
        self.assertNotIn("Ancient news", page)
        self.assertEqual(self.scalar("""SELECT COUNT(*) FROM social_notifications
            WHERE member_kind='account' AND member_id=? AND seen=0""", (account,)), 0)
        self.assertEqual(browser.get("/social/status").get_json()["alerts"], 0)


    # ---------- groups ----------
    def make_group(self, name="Debate club"):
        self.pupil("Ngozi Eze").post("/student/groups/new",
                                     {"name": name, "description": "We argue well"})
        return self.scalar("SELECT id FROM social_groups WHERE name=?", (name,))

    def test_pupil_creates_joins_and_leaves_a_group(self):
        owner = self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.approved_pupil("Ada Obi", self.class_a, "A-101")
        gid = self.make_group()
        self.assertEqual(self.scalar("""SELECT role FROM social_group_members
            WHERE group_id=? AND member_id=?""", (gid, owner)), "owner")
        self.assertIn("Debate club", self.pupil("Ada Obi").get("/student/groups").data.decode())
        self.pupil("Ada Obi").post(f"/student/group/{gid}/join", {})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM social_group_members WHERE group_id=?", (gid,)), 2)
        page = self.pupil("Ada Obi").get(f"/student/group/{gid}").data.decode()
        self.assertIn("2 members", page)
        self.pupil("Ada Obi").post(f"/student/group/{gid}/leave", {})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM social_group_members WHERE group_id=?", (gid,)), 1)

    def test_only_the_group_owner_renames(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.approved_pupil("Ada Obi", self.class_a, "A-101")
        gid = self.make_group()
        self.pupil("Ada Obi").post(f"/student/group/{gid}/join", {})
        self.assertEqual(self.pupil("Ada Obi").post(f"/student/group/{gid}/rename",
                                                    {"name": "Hijack"}).status_code, 403)
        self.pupil("Ngozi Eze").post(f"/student/group/{gid}/rename", {"name": "Debate society"})
        self.assertEqual(self.scalar("SELECT name FROM social_groups WHERE id=?", (gid,)), "Debate society")

    def test_group_chat_thread_follows_membership(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        ada = self.approved_pupil("Ada Obi", self.class_a, "A-101")
        gid = self.make_group()
        opened = self.pupil("Ngozi Eze").post(f"/student/group/{gid}/chat", {}, follow=False)
        self.assertEqual(opened.status_code, 302)
        self.assertIn("/student/chat/", opened.headers["Location"])
        tid = self.scalar("SELECT thread_id FROM social_groups WHERE id=?", (gid,))
        self.assertIsNotNone(tid)
        self.assertEqual(self.scalar("SELECT kind FROM comm_threads WHERE id=?", (tid,)), "group")
        self.pupil("Ada Obi").post(f"/student/group/{gid}/join", {})
        self.assertEqual(self.scalar("""SELECT COUNT(*) FROM comm_members
            WHERE thread_id=? AND member_kind='account' AND member_id=?""", (tid, ada)), 1)
        self.assertEqual(self.pupil("Ada Obi").get(f"/student/chat/{tid}").status_code, 200)
        self.pupil("Ada Obi").post(f"/student/group/{gid}/leave", {})
        self.assertEqual(self.scalar("""SELECT COUNT(*) FROM comm_members
            WHERE thread_id=? AND member_kind='account' AND member_id=?""", (tid, ada)), 0)

    def test_group_member_cap_is_enforced(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.approved_pupil("Ada Obi", self.class_a, "A-101")
        self.approved_pupil("Chidi Okafor", self.class_a, "A-102")
        gid = self.make_group()
        original = social.GROUP_CAP
        social.GROUP_CAP = 2
        try:
            self.pupil("Ada Obi").post(f"/student/group/{gid}/join", {})
            self.pupil("Chidi Okafor").post(f"/student/group/{gid}/join", {})
        finally:
            social.GROUP_CAP = original
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM social_group_members WHERE group_id=?", (gid,)), 2)


    # ---------- moderation ----------
    def reported_post(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.approved_pupil("Ada Obi", self.class_a, "A-101")
        post = self.make_post(self.pupil("Ngozi Eze"), "Unkind words")
        self.pupil("Ada Obi").post(f"/social/post/{post}/report", {"reason": "It is unkind"})
        return post, self.scalar("SELECT id FROM social_reports WHERE target_id=?", (post,))

    def test_staff_hide_a_reported_post(self):
        post, rid = self.reported_post()
        self.owner.post(f"/admin/social/report/{rid}/hide", {})
        self.assertEqual(self.scalar("SELECT hidden FROM social_posts WHERE id=?", (post,)), 1)
        self.assertEqual(self.scalar("SELECT handled FROM social_reports WHERE id=?", (rid,)), 1)
        self.assertNotIn("Unkind words", self.pupil("Ngozi Eze").get("/student").data.decode())

    def test_staff_delete_or_dismiss_a_reported_post(self):
        post, rid = self.reported_post()
        self.owner.post(f"/admin/social/report/{rid}/dismiss", {})
        self.assertEqual(self.scalar("SELECT hidden FROM social_posts WHERE id=?", (post,)), 0)
        self.assertEqual(self.scalar("SELECT handled FROM social_reports WHERE id=?", (rid,)), 1)
        self.owner.post(f"/admin/social/report/{rid}/delete", {})
        self.assertIsNone(self.scalar("SELECT id FROM social_posts WHERE id=?", (post,)))

    def test_staff_presence_lists_online_teachers(self):
        teacher = self.make_staff("teacher1", "teacher")
        presence.touch(f"staff:{teacher}")
        page = self.owner.get("/admin/comm/messages").data.decode()
        self.assertIn("teacher1", page)


if __name__ == "__main__":
    unittest.main()
