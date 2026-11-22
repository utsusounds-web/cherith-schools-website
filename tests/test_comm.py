import datetime
import io
import os
import re
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from schoolsite import comm, create_app, db, providers, security, settings
from tests.test_site import Browser


def png(color=(30, 90, 160), size=(220, 160)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


class CommCase(unittest.TestCase):
    """One school: two classes, two assigned teachers, an editor and families."""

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
        self.class_a = self.make_class("JSS 1", "1")
        self.class_b = self.make_class("JSS 2", "2")
        self.teacher_a = self.make_staff("ada", "teacher")
        self.teacher_b = self.make_staff("bola", "teacher")
        self.editor = self.make_staff("editor", "editor")
        self.assign(self.class_a, self.teacher_a)
        self.assign(self.class_b, self.teacher_b)
        self.pupil_a = self.make_student(self.class_a, "A-100", "Ngozi Eze")
        self.pupil_b = self.make_student(self.class_b, "B-100", "Tunde Bello")
        with self.app.test_request_context():
            self.parent_a = comm.provision_account(db.one("SELECT * FROM students WHERE id=?", (self.pupil_a,)), "parent")[0]
            self.parent_b = comm.provision_account(db.one("SELECT * FROM students WHERE id=?", (self.pupil_b,)), "parent")[0]
            self.student_a = comm.provision_account(db.one("SELECT * FROM students WHERE id=?", (self.pupil_a,)), "student")[0]
            self.account_a = db.one("SELECT id FROM comm_accounts WHERE username=?", (self.parent_a["username"],))["id"]
            self.account_b = db.one("SELECT id FROM comm_accounts WHERE username=?", (self.parent_b["username"],))["id"]
            self.student_acc = db.one("SELECT id FROM comm_accounts WHERE username=?", (self.student_a["username"],))["id"]

    # ---------- helpers ----------
    def login(self, username, password):
        browser = Browser(self.app)
        browser.post("/admin/login", {"username": username, "password": password})
        return browser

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

    def make_subject(self, name, code, sort="1"):
        self.owner.post("/admin/records/subjects/new", {"name": name, "code": code, "sort": sort})
        return self.scalar("SELECT id FROM subjects WHERE name=?", (name,))

    def make_staff(self, username, role):
        self.owner.post("/admin/admins", {"username": username, "password": "securepass123", "role": role})
        return self.scalar("SELECT id FROM admins WHERE username=?", (username,))

    def assign(self, class_id, teacher_id):
        subject = self.make_subject("Subject " + str(class_id), "S" + str(class_id))
        self.owner.post("/admin/records/assignments/new",
                        {"class_id": str(class_id), "subject_id": str(subject), "teacher_id": str(teacher_id)})

    def make_student(self, class_id, admission_no, name):
        self.owner.post("/admin/records/students/new",
                        {"admission_no": admission_no, "name": name, "gender": "Female",
                         "date_of_birth": "2015-03-04", "class_id": str(class_id),
                         "guardian_name": "Mrs " + name.split()[0], "guardian_phone": "0803 000 0000"})
        return self.scalar("SELECT id FROM students WHERE admission_no=?", (admission_no,))

    def family(self, username, password):
        browser = Browser(self.app, "/family/login")
        browser.post("/family/login", {"username": username, "password": password})
        return browser

    def family_ready(self, account):
        """Log in and clear the forced password change."""
        browser = self.family(account["username"], account["password"])
        browser.post("/family/password", {"password": "familypass123", "confirm": "familypass123"})
        return browser

    def session_id(self, title):
        return self.scalar("SELECT id FROM comm_sessions WHERE title=? ORDER BY id DESC LIMIT 1", (title,))

    # ---------- pages and roles ----------
    def test_owner_can_open_every_screen(self):
        paths = ["/admin/comm", "/admin/comm/messages", "/admin/comm/messages/new",
                 "/admin/comm/calls", "/admin/comm/meetings/new", "/admin/comm/classes",
                 "/admin/comm/classes/new", "/admin/comm/live", "/admin/comm/live/new",
                 "/admin/comm/media", "/admin/comm/media/new", "/admin/comm/history",
                 "/admin/comm/settings", "/admin/comm/settings/accounts"]
        for path in paths:
            self.assertEqual(self.owner.get(path).status_code, 200, path)
        page = self.owner.get("/admin/comm/settings").data.decode()
        self.assertIn("JaaS app id", page)
        self.assertIn("JaaS sign-in key (kid)", page)

    def test_roles_are_separated(self):
        editor = self.login("editor", "securepass123")
        for path in ("/admin/comm", "/admin/comm/messages", "/admin/comm/calls", "/admin/comm/media"):
            self.assertEqual(editor.get(path).status_code, 403, path)
        teacher = self.login("ada", "securepass123")
        self.assertEqual(teacher.get("/admin/comm").status_code, 200)
        self.assertEqual(teacher.get("/admin/comm/settings").status_code, 403)
        self.assertEqual(teacher.get("/admin/comm/live/new").status_code, 403)
        self.assertEqual(teacher.get("/admin/comm/settings/accounts").status_code, 403)

    def test_csrf_is_required(self):
        client = self.app.test_client()
        client.post("/admin/login", data={"username": "owner", "password": "securepass123"})
        response = client.post("/admin/comm/messages/new", data={"kind": "direct", "body": "no token"})
        self.assertEqual(response.status_code, 400)

    # ---------- messages ----------
    def test_direct_message_is_private_and_pollable(self):
        self.owner.post("/admin/comm/messages/new",
                        {"kind": "direct", "person": f"staff:{self.teacher_a}", "body": "Staff briefing at noon."})
        tid = self.scalar("SELECT id FROM comm_threads WHERE kind='direct' ORDER BY id DESC LIMIT 1")
        self.assertIsNotNone(tid)
        ada = self.login("ada", "securepass123")
        self.assertEqual(ada.get(f"/admin/comm/messages/{tid}").status_code, 200)
        bola = self.login("bola", "securepass123")
        self.assertEqual(bola.get(f"/admin/comm/messages/{tid}").status_code, 404)
        ada.post(f"/admin/comm/messages/{tid}", {"body": "Understood, thank you."})
        poll = self.owner.get(f"/admin/comm/messages/{tid}/poll?after=0").get_json()
        self.assertEqual([m["body"] for m in poll["messages"]],
                         ["Staff briefing at noon.", "Understood, thank you."])
        self.owner.post(f"/admin/comm/messages/{tid}/archive", {})
        self.assertEqual(self.scalar("SELECT archived FROM comm_threads WHERE id=?", (tid,)), 1)

    def test_class_groups_follow_class_assignment(self):
        teacher = self.login("ada", "securepass123")
        teacher.post("/admin/comm/classes/new",
                     {"class_id": str(self.class_b), "title": "Not mine", "duration": "45"})
        self.assertIsNone(self.session_id("Not mine"))
        teacher.post("/admin/comm/classes/new",
                     {"class_id": str(self.class_a), "title": "JSS 1 live class", "duration": "45",
                      "starts_at": "2026-12-01T10:00"})
        self.assertIsNotNone(self.session_id("JSS 1 live class"))
        teacher.post("/admin/comm/messages/new",
                     {"kind": "class", "class_id": str(self.class_a), "body": "Bring your textbooks."})
        thread = self.scalar("SELECT id FROM comm_threads WHERE kind='class' AND class_id=?", (self.class_a,))
        self.assertIsNotNone(thread)
        self.assertEqual(teacher.get(f"/admin/comm/messages/{thread}").status_code, 200)
        other = self.login("bola", "securepass123")
        self.assertEqual(other.get(f"/admin/comm/messages/{thread}").status_code, 404)

    def test_family_inbox_and_student_message_rule(self):
        self.owner.post("/admin/comm/messages/new",
                        {"kind": "direct", "person": f"account:{self.account_a}",
                         "body": "Your daughter did well today."})
        tid = self.scalar("SELECT id FROM comm_threads WHERE kind='direct' ORDER BY id DESC LIMIT 1")
        parent = self.family_ready(self.parent_a)
        self.assertEqual(parent.get("/family/messages").status_code, 200)
        self.assertEqual(parent.get(f"/family/messages/{tid}").status_code, 200)
        parent.post(f"/family/messages/{tid}", {"body": "Thank you for the update."})
        poll = self.owner.get(f"/admin/comm/messages/{tid}/poll?after=0").get_json()
        self.assertEqual(poll["messages"][-1]["body"], "Thank you for the update.")
        pupil = self.family_ready(self.student_a)
        self.assertEqual(pupil.get("/family/messages/new").status_code, 200)
        with self.app.app_context():
            values = dict(settings.all())
        values["comm_student_messages"] = "0"
        self.owner.post("/admin/settings/comm", values)
        self.assertEqual(self.owner.get("/admin/comm/settings").status_code, 200)
        self.assertEqual(pupil.get("/family/messages/new").status_code, 403)

    # ---------- calls ----------
    def test_call_answer_and_end(self):
        self.owner.post("/admin/comm/calls", {"action": "call", "person": f"staff:{self.teacher_a}"})
        sid = self.scalar("SELECT id FROM comm_sessions WHERE kind='call' ORDER BY id DESC LIMIT 1")
        self.assertEqual(self.scalar("SELECT status FROM comm_calls WHERE session_id=?", (sid,)), "ringing")
        ada = self.login("ada", "securepass123")
        self.assertIn(b"is calling you", ada.get("/admin/comm/calls").data)
        ada.post(f"/admin/comm/calls/{sid}/answer", {})
        self.assertEqual(self.scalar("SELECT status FROM comm_calls WHERE session_id=?", (sid,)), "answered")
        self.assertIn("live", self.owner.get(f"/admin/comm/calls/{sid}/status").get_json()["session"])
        room = self.owner.get(f"/admin/comm/calls/{sid}")
        self.assertEqual(room.status_code, 200)
        self.assertIn(b"roomiframe", room.data)
        self.owner.post(f"/admin/comm/calls/{sid}/end", {})
        self.assertEqual(self.scalar("SELECT status FROM comm_sessions WHERE id=?", (sid,)), "ended")
        history = self.owner.get("/admin/comm/history")
        self.assertIn(b"Call with", history.data)

    def test_call_decline_and_missed(self):
        self.owner.post("/admin/comm/calls", {"action": "call", "person": f"staff:{self.teacher_b}"})
        sid = self.scalar("SELECT id FROM comm_sessions WHERE kind='call' ORDER BY id DESC LIMIT 1")
        bola = self.login("bola", "securepass123")
        bola.post(f"/admin/comm/calls/{sid}/decline", {})
        self.assertEqual(self.scalar("SELECT status FROM comm_calls WHERE session_id=?", (sid,)), "declined")
        self.owner.post("/admin/comm/calls", {"action": "call", "person": f"staff:{self.teacher_b}"})
        missed = self.scalar("SELECT id FROM comm_sessions WHERE kind='call' ORDER BY id DESC LIMIT 1")
        old = (datetime.datetime.now() - datetime.timedelta(minutes=5)).isoformat(" ")
        self.execute("UPDATE comm_calls SET created=? WHERE session_id=?", (old, missed))
        bola.get("/admin/comm/calls")
        self.assertEqual(self.scalar("SELECT status FROM comm_calls WHERE session_id=?", (missed,)), "missed")
        self.assertIn(b"Missed", self.owner.get("/admin/comm/history").data)

    def test_meeting_invite_and_room(self):
        self.owner.post("/admin/comm/meetings/new",
                        {"title": "Parents evening", "starts_at": "2026-12-02T17:00", "duration": "60",
                         "waiting": "1"})
        sid = self.session_id("Parents evening")
        self.assertIsNotNone(sid)
        self.owner.post(f"/admin/comm/sessions/{sid}/invite",
                        {"invite_kind": "staff", "person": f"staff:{self.teacher_a}", "role": "presenter"})
        ada = self.login("ada", "securepass123")
        self.assertEqual(ada.get(f"/admin/comm/sessions/{sid}").status_code, 200)
        self.owner.post(f"/admin/comm/sessions/{sid}/start", {})
        room = ada.get(f"/admin/comm/sessions/{sid}/room")
        self.assertEqual(room.status_code, 200)
        self.assertIn(b"iframe", room.data)
        self.owner.post(f"/admin/comm/sessions/{sid}/invite", {"invite_kind": "link"})
        self.owner.post(f"/admin/comm/sessions/{sid}/end", {})
        self.assertEqual(self.scalar("SELECT status FROM comm_sessions WHERE id=?", (sid,)), "ended")

    def test_live_event_is_broadcast_only_for_families(self):
        teacher = self.login("ada", "securepass123")
        self.assertEqual(teacher.post("/admin/comm/live/new", {"title": "No"}).status_code, 403)
        self.owner.post("/admin/comm/live/new",
                        {"title": "Graduation livestream", "starts_at": "2026-12-10T09:00", "duration": "90"})
        sid = self.session_id("Graduation livestream")
        self.owner.post(f"/admin/comm/sessions/{sid}/invite",
                        {"invite_kind": "staff", "person": f"staff:{self.teacher_a}", "role": "presenter"})
        self.owner.post(f"/admin/comm/sessions/{sid}/start", {})
        parent = self.family_ready(self.parent_b)
        page = parent.get(f"/family/sessions/{sid}")
        self.assertEqual(page.status_code, 200)
        room = parent.get(f"/family/sessions/{sid}")
        self.assertEqual(room.status_code, 200)
        body = room.data.decode()
        self.assertIn("startWithAudioMuted=true", body)
        self.assertIn("toolbarButtons", body)
        self.assertIn("broadcast", body.lower())
        self.assertEqual(self.owner.get(f"/family/sessions/{sid}", follow=False).status_code, 302)

    # ---------- media ----------
    def test_media_upload_and_access_rules(self):
        self.owner.post("/admin/comm/media/new",
                        {"title": "JSS 1 notes", "visibility": "class", "class_id": str(self.class_a),
                         "file": (io.BytesIO(png()), "notes.png")},
                        content_type="multipart/form-data")
        mid = self.scalar("SELECT id FROM comm_media WHERE title='JSS 1 notes'")
        self.assertIsNotNone(mid)
        ada = self.login("ada", "securepass123")
        bola = self.login("bola", "securepass123")
        self.assertEqual(ada.get(f"/media/{mid}/file").status_code, 200)
        self.assertEqual(ada.get("/admin/comm/media").status_code, 200)
        self.assertEqual(bola.get(f"/media/{mid}/file").status_code, 200)
        parent = self.family_ready(self.parent_a)
        stranger = self.family_ready(self.parent_b)
        self.assertEqual(parent.get(f"/media/{mid}/file").status_code, 200)
        self.assertEqual(parent.get(f"/media/{mid}/file?thumb=1").status_code, 200)
        self.assertEqual(stranger.get(f"/media/{mid}/file").status_code, 404)
        self.assertEqual(parent.get(f"/admin/comm/media/{mid}", follow=False).status_code, 302)
        self.owner.post(f"/admin/comm/media/{mid}/archive", {})
        self.assertEqual(self.scalar("SELECT archived FROM comm_media WHERE id=?", (mid,)), 1)
        self.owner.post(f"/admin/comm/media/{mid}/delete", {})
        self.assertIsNone(self.scalar("SELECT id FROM comm_media WHERE id=?", (mid,)))

    def test_bad_uploads_and_guest_tokens_are_refused(self):
        self.owner.post("/admin/comm/media/new",
                        {"title": "Fake file", "visibility": "staff", "file": (io.BytesIO(b"MZ\x90\x00"), "virus.exe")},
                        content_type="multipart/form-data")
        self.assertIsNone(self.scalar("SELECT id FROM comm_media WHERE title='Fake file'"))
        self.assertEqual(self.owner.get("/join/not-a-real-token").status_code, 410)

    def test_history_is_private_to_participants(self):
        self.owner.post("/admin/comm/meetings/new", {"title": "Board meeting", "duration": "30"})
        sid = self.session_id("Board meeting")
        adam = self.login("ada", "securepass123")
        self.assertEqual(adam.get(f"/admin/comm/sessions/{sid}").status_code, 404)
        self.assertEqual(adam.get(f"/admin/comm/calls/{sid}").status_code, 404)
        history = adam.get("/admin/comm/history").data.decode()
        self.assertNotIn("Board meeting", history)


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.saved = {k: os.environ.pop(k, None) for k in providers.JAAS_KEYS}
        self.addCleanup(self.restore)

    def restore(self):
        for name, value in self.saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def key_pem(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                 serialization.NoEncryption()).decode()

    def test_jaas_token_and_room_url(self):
        os.environ["JAAS_APP_ID"] = "vpaas-magic-cookie-example"
        os.environ["JAAS_KID"] = "vpaas-magic-cookie-example/key1"
        os.environ["JAAS_PRIVATE_KEY"] = self.key_pem()
        cfg = {"video_domain": "meet.jit.si", "jaas_app": os.environ["JAAS_APP_ID"],
               "jaas_kid": os.environ["JAAS_KID"], "jaas_domain": "8x8.vc", "jaas_ready": True}
        token = providers.jaas_token(cfg, "room-1", "staff-7", "Ada", True)
        self.assertEqual(len(token.split(".")), 3)
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        import base64
        import json
        claims = json.loads(base64.urlsafe_b64decode(payload))
        self.assertEqual(claims["sub"], "vpaas-magic-cookie-example")
        self.assertTrue(claims["context"]["user"]["moderator"])
        url = providers.jitsi_url(cfg, "room-1", identity="staff-7", name="Ada")
        self.assertTrue(url.startswith("https://8x8.vc/vpaas-magic-cookie-example/room-1?jwt="))
        self.assertIn("#config.prejoinPageEnabled=false", url)

    def test_incomplete_jaas_falls_back_to_public_jitsi(self):
        os.environ["JAAS_APP_ID"] = "vpaas-magic-cookie-example"
        cfg = {"video_domain": "meet.jit.si", "jaas_app": "vpaas-magic-cookie-example",
               "jaas_kid": "", "jaas_domain": "8x8.vc", "jaas_ready": False}
        self.assertEqual(providers.jaas_token(cfg, "room-1", "a", "A", True), "")
        self.assertTrue(providers.jitsi_url(cfg, "room-1").startswith("https://meet.jit.si/room-1#"))
