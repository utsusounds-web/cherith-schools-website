import datetime
import io
import os
import re
import sqlite3
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlparse

from schoolsite import calls, create_app, db, operations, security, workflow
from schoolsite.schema import SCHEMA
from tests.test_site import Browser, png


def smtp_env(**values):
    env = {k: v for k, v in os.environ.items() if not k.startswith("SCHOOL_SMTP_")}
    env.update({"SCHOOL_SMTP_" + k.upper(): v for k, v in values.items()})
    return patch.dict(os.environ, env, clear=True)


class WorkflowTests(unittest.TestCase):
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

    def submit(self, **extra):
        values = dict(child_name="Test Child", date_of_birth="2018-01-02", class_applying="Class A",
                      parent_name="Test Parent", phone="08012345678", email="parent@example.test")
        values.update(extra)
        return self.visitor.post("/admissions", values)

    def scalar(self, sql):
        with self.app.app_context():
            return db.one(sql)[0]

    def tracking(self):
        with self.visitor.c.session_transaction() as session:
            return session["thanks"]["code"]

    def staff(self, name, role):
        self.owner.post("/admin/admins", {"username": name, "password": "securepass123", "role": role})
        client = Browser(self.app)
        client.post("/admin/login", {"username": name, "password": "securepass123"})
        return client

    def test_tracking_requires_private_code_and_hides_personal_and_internal_details(self):
        self.assertIn(b"APP-0001", self.submit().data)
        code = self.tracking()
        self.assertGreaterEqual(len(code), 32)
        with self.app.app_context():
            row = db.one("SELECT * FROM applications")
            self.assertNotEqual(row["tracking_hash"], code)
            self.assertEqual(row["tracking_hash"], workflow.tracking_digest(code))
        self.owner.post("/admin/applications/1", {"status": "contacted", "assigned_to": "1", "follow_up": "2030-01-02", "note": "Private staff discussion", "parent_update": "Please call the school office."})
        result = self.visitor.post("/admissions/track", {"reference": "APP-0001", "code": code})
        self.assertIn(b"Contacted", result.data)
        self.assertIn(b"Please call the school office.", result.data)
        for private in (b"Private staff discussion", b"Test Child", b"Test Parent", b"08012345678", b"parent@example.test"):
            self.assertNotIn(private, result.data)
        self.assertEqual(result.headers["Cache-Control"], "no-store, private")
        self.assertEqual(result.headers["Referrer-Policy"], "no-referrer")
        for ref, bad in (("APP-0001", "wrong"), ("APP-9999", code), ("APP-0001", "")):
            self.assertIn(b"not recognised", self.visitor.post("/admissions/track", {"reference": ref, "code": bad}).data)
        exported = self.owner.get("/admin/export/applications.csv").data
        self.assertNotIn(b"tracking_hash", exported)
        self.assertNotIn(code.encode(), exported)

    def test_replacement_code_invalidates_old_and_requires_verified_identity(self):
        self.submit()
        old = self.tracking()
        self.assertEqual(self.owner.post("/admin/applications/1/tracking-reset", follow=False).status_code, 400)
        result = self.owner.post("/admin/applications/1/tracking-reset", {"verified": "1"})
        import re
        new = re.search(r'class="tracking-code">([^<]+)', result.data.decode())[1]
        self.assertIn(b"not recognised", self.visitor.post("/admissions/track", {"reference": "APP-0001", "code": old}).data)
        self.assertIn(b"Progress", self.visitor.post("/admissions/track", {"reference": "APP-0001", "code": new}).data)

    def test_admissions_open_close_dates_enforced_on_post(self):
        self.owner.post("/admin/settings/admissions", {"admissions_closed": "Closed for this term"})
        self.assertIn(b"Closed for this term", self.visitor.get("/admissions").data)
        self.assertEqual(self.submit().status_code, 403)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM applications"), 0)
        tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        today = datetime.date.today().isoformat()
        self.owner.post("/admin/settings/admissions", {"accept_applications": "1", "admissions_start": tomorrow})
        self.assertEqual(self.submit().status_code, 403)
        result = self.owner.post("/admin/settings/admissions", {"accept_applications": "1", "admissions_start": tomorrow, "admissions_end": today})
        self.assertIn(b"Closing date must", result.data)
        self.owner.post("/admin/settings/admissions", {"accept_applications": "1", "admissions_start": today, "admissions_end": today})
        self.assertIn(b"APP-0001", self.submit().data)

    def test_contact_and_date_validation(self):
        self.assertIn(b"phone number or email", self.visitor.post("/contact", {"name": "Parent", "message": "Hello"}).data)
        self.assertIn(b"7 to 15 digits", self.submit(phone="abcd123").data)
        self.assertIn(b"cannot be in the future", self.submit(date_of_birth="2099-01-01").data)
        self.assertIn(b"valid date", self.submit(date_of_birth="nonsense").data)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM applications"), 0)
        self.assertIn(b"Your message has been sent", self.visitor.post("/contact", {"name": "Parent", "message": "Hello", "phone": "+234 (803) 123-4567"}).data)

    def test_roles_enforced_on_pages_mutations_and_navigation(self):
        self.submit()
        editor = self.staff("editor", "editor")
        admissions = self.staff("admissions", "admissions")
        for path in ("/admin/inbox", "/admin/applications/1", "/admin/export/applications.csv", "/admin/backup", "/admin/admins", "/admin/operations", "/admin/activity", "/admin/settings/admissions"):
            self.assertEqual(editor.get(path, follow=False).status_code, 403, path)
        self.assertEqual(editor.post("/admin/applications/1/status", {"status": "admitted"}).status_code, 403)
        home = editor.get("/admin").data
        self.assertNotIn(b"Test Child", home)
        self.assertNotIn(b"Applications and messages", home)
        self.assertNotIn(b"Staff access", home)
        self.assertEqual(editor.get("/admin/news").status_code, 200)
        self.assertEqual(editor.get("/admin/videos").status_code, 200)
        self.assertEqual(editor.get("/admin/calls", follow=False).status_code, 403)
        self.assertEqual(editor.post("/admin/news/new", {"title": "Editor news", "published": "1"}).status_code, 200)
        self.assertIn(b"Editor news", self.visitor.get("/news").data)
        for path in ("/admin/news", "/admin/admins", "/admin/backup", "/admin/operations", "/admin/settings/home"):
            self.assertEqual(admissions.get(path, follow=False).status_code, 403, path)
        self.assertEqual(admissions.get("/admin/inbox").status_code, 200)
        self.assertEqual(admissions.get("/admin/calls").status_code, 200)
        self.assertEqual(admissions.get("/admin/videos", follow=False).status_code, 403)
        self.assertEqual(admissions.post("/admin/inbox/applications/1/delete").status_code, 403)
        self.assertIn(b"Application updated", admissions.post("/admin/applications/1", {"status": "contacted", "assigned_to": "3"}).data)
        self.assertEqual(self.scalar("SELECT assigned_to FROM applications"), 3)

    def test_teacher_private_calls_expire_and_can_be_revoked(self):
        teacher = self.staff("teacher", "teacher")
        moved = teacher.get("/admin", follow=False)
        self.assertEqual(moved.status_code, 302)
        self.assertTrue(moved.headers["Location"].endswith("/admin/records"))
        self.assertEqual(teacher.get("/admin/records").status_code, 200)
        self.assertEqual(teacher.get("/admin/calls").status_code, 200)
        for path in ("/admin/news", "/admin/videos", "/admin/gallery", "/admin/inbox", "/admin/admins", "/admin/backup"):
            self.assertEqual(teacher.get(path, follow=False).status_code, 403, path)
        guide = teacher.get("/admin/guide")
        self.assertEqual(guide.status_code, 200)
        self.assertIn(b"Running a parent meeting", guide.data)

        created = teacher.post("/admin/calls", {"title": "JSS 2 parent meeting", "audience": "parent", "hours": "2"})
        self.assertIn(b"Invitation link", created.data)
        found = re.search(rb'value="(https?://[^"]+/call/[^"]+)"', created.data)
        self.assertTrue(found)
        path = urlparse(found[1].decode()).path
        with self.app.app_context():
            row = db.one("SELECT * FROM calls WHERE id=1")
            token = path.rsplit("/", 1)[-1]
            self.assertEqual(row["token_hash"], calls.digest(token))
            self.assertNotEqual(row["token_hash"], token)
        joined = self.visitor.get(path)
        self.assertEqual(joined.status_code, 200)
        domain = self.app.config["VIDEO_DOMAIN"]
        self.assertIn(b"Parent and teacher meeting", joined.data)
        self.assertIn(domain.encode(), joined.data)
        self.assertIn(f"https://{domain}", joined.headers["Content-Security-Policy"])
        self.assertIn(f'camera=(self "https://{domain}")', joined.headers["Permissions-Policy"])
        self.assertEqual(joined.headers["Cache-Control"], "no-store, private")
        self.assertEqual(joined.headers["Referrer-Policy"], "no-referrer")
        self.assertNotIn(b"You are logged in as admin", joined.data)
        staff_view = teacher.get("/admin/calls/1/join")
        self.assertEqual(staff_view.status_code, 200)
        self.assertIn(b"Back to calls", staff_view.data)
        self.assertEqual(self.owner.get("/admin/calls/1/join").status_code, 200)

        other = self.staff("teacher2", "teacher")
        other_calls = other.get("/admin/calls").data
        self.assertIn(b"No rooms yet", other_calls)
        self.assertNotIn(b"<td><strong>JSS 2 parent meeting</strong></td>", other_calls)
        self.assertEqual(other.get("/admin/calls/1/join", follow=False).status_code, 404)
        self.assertEqual(other.post("/admin/calls/1/link", follow=False).status_code, 404)
        self.assertEqual(other.post("/admin/calls/1/close", follow=False).status_code, 404)

        rotated = teacher.post("/admin/calls/1/link")
        second = re.search(rb'value="(https?://[^"]+/call/[^"]+)"', rotated.data)
        self.assertTrue(second)
        new_path = urlparse(second[1].decode()).path
        self.assertNotEqual(path, new_path)
        self.assertEqual(self.visitor.get(path).status_code, 404)
        self.assertEqual(self.visitor.get(new_path).status_code, 200)

        teacher.post("/admin/calls/1/close")
        self.assertIn(b"This invitation has ended", self.visitor.get(new_path).data)
        self.assertEqual(teacher.get("/admin/calls/1/join", follow=False).status_code, 302)
        token, token_hash = calls.new_token()
        with self.app.app_context():
            db.execute("INSERT INTO calls(title,room,token_hash,host,audience,expires) VALUES(?,?,?,?,?,?)",
                       ("Old room", calls.new_room(), token_hash, "owner", "parent", time.time() - 5))
        self.assertEqual(self.visitor.get(f"/call/{token}").status_code, 404)

    def test_password_and_access_changes_revoke_sessions(self):
        second = Browser(self.app)
        second.post("/admin/login", {"username": "owner", "password": "securepass123"})
        self.owner.post("/admin/password", {"old": "securepass123", "new": "newsecure123", "new2": "newsecure123"})
        self.assertEqual(second.get("/admin", follow=False).status_code, 302)
        self.assertEqual(self.owner.get("/admin", follow=False).status_code, 200)
        editor = self.staff("editor", "editor")
        self.owner.post("/admin/admins/2/access", {"role": "admissions"})
        self.assertEqual(editor.get("/admin/news", follow=False).status_code, 302)
        self.assertIn(b"at least one owner", self.owner.post("/admin/admins/1/access", {"role": "editor"}).data)
        self.assertEqual(self.scalar("SELECT role FROM admins WHERE id=1"), "owner")

    def test_search_filters_and_pagination(self):
        with self.app.app_context():
            c = db.conn()
            with c:
                c.executemany("INSERT INTO applications(child_name,parent_name,status,assigned_to) VALUES(?,?,?,?)", [(f"Child {i}", "Parent", "contacted" if i % 2 else "new", 1 if i % 2 else None) for i in range(45)])
                c.executemany("INSERT INTO messages(name,email,message,handled) VALUES(?,?,?,?)", [(f"Sender {i}", "p@example.test", "Test", i % 2) for i in range(43)])
        first = self.owner.get("/admin/inbox").data
        self.assertIn(b"Page 1 of 3", first)
        self.assertIn(b"Child 44", first)
        self.assertNotIn(b">Child 1<", first)
        last = self.owner.get("/admin/inbox?ap=3&mp=3").data
        self.assertIn(b">Child 1<", last)
        self.assertIn(b"Page 3 of 3", last)
        found = self.owner.get("/admin/inbox?q=APP-0001").data
        self.assertIn(b">Child 0<", found)
        self.assertNotIn(b">Child 1<", found)
        filtered = self.owner.get("/admin/inbox?status=contacted&owner=1&handled=1").data
        self.assertIn(b"Child 43", filtered)
        self.assertNotIn(b"Child 44", filtered)
        self.assertEqual(self.owner.get("/admin/inbox?ap=bad&mp=-8&q=%27%20OR%201=1--").status_code, 200)

    def test_notification_queue_and_mocked_tls_delivery(self):
        self.owner.post("/admin/settings/admissions", {"accept_applications": "1", "notification_email": "staff@example.test"})
        self.submit()
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM outbox WHERE state='pending'"), 2)
        with self.app.app_context(), smtp_env():
            self.assertEqual(operations.send_pending(), 0)
        env = smtp_env(host="smtp.example.test", **{"from": "office@example.test"}, user="office", password="not-real")
        with self.app.app_context(), env, patch("schoolsite.operations.smtplib.SMTP") as smtp:
            server = smtp.return_value
            server.__enter__.return_value = server
            self.assertEqual(operations.send_pending(), 2)
            self.assertEqual(server.starttls.call_count, 2)
            self.assertEqual(server.send_message.call_count, 2)
            self.assertNotIn("Test Child", str(server.send_message.call_args[0][0]))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM outbox WHERE state='sent'"), 2)

    def test_delivery_failures_retry_and_never_claim_sent(self):
        self.submit()
        env = smtp_env(host="smtp.example.test", **{"from": "office@example.test"})
        with self.app.app_context(), env, patch("schoolsite.operations.smtplib.SMTP", side_effect=OSError("private provider error")):
            for _ in range(5):
                operations.send_pending()
                db.execute("UPDATE outbox SET next_attempt=0")
            row = db.one("SELECT * FROM outbox")
            self.assertEqual(row["state"], "failed")
            self.assertEqual(row["attempts"], 5)
            self.assertEqual(row["last_error"], "OSError")
        self.owner.post("/admin/operations", {"action": "retry", "id": "1"})
        self.assertEqual(self.scalar("SELECT state FROM outbox"), "pending")

    def test_backup_restore_preserves_content_and_holds_unsent_mail(self):
        self.submit()
        self.owner.upload("/admin/settings/identity", {"school_name": "School Test", "logo": (io.BytesIO(png()), "logo.png")})
        with self.app.app_context():
            archive = operations.scheduled_backup(force=True)
            for _ in range(8):
                operations.scheduled_backup(force=True)
            self.assertEqual(len(list(operations.backup_folder().glob("school-backup-*.zip"))), 7)
            archive = operations.scheduled_backup()
        target = Path(self.temp.name) / "restored"
        operations.restore_backup(archive, target)
        restored = create_app(target)
        with restored.app_context():
            self.assertEqual(db.one("SELECT child_name FROM applications")[0], "Test Child")
            self.assertEqual(db.one("SELECT value FROM settings WHERE key='school_name'")[0], "School Test")
            self.assertEqual(db.one("SELECT state FROM outbox")[0], "held")
            self.assertEqual(db.one("SELECT session_version FROM admins")[0], 2)
            self.assertTrue(list((target / "uploads" / "branding").glob("*.png")))
        with self.assertRaises(ValueError):
            operations.restore_backup(archive, target)
        with zipfile.ZipFile(archive) as z:
            self.assertIn("manifest.json", z.namelist())
            self.assertNotIn("secret.key", z.namelist())
        self.assertEqual(self.visitor.get("/uploads/../backups/" + archive.name).status_code, 404)

    def test_restore_rejects_unsafe_or_corrupted_archives(self):
        bad = Path(self.temp.name) / "bad.zip"
        with zipfile.ZipFile(bad, "w") as archive:
            archive.writestr("../escape.txt", "bad")
        with self.assertRaises(ValueError):
            operations.restore_backup(bad, Path(self.temp.name) / "bad-restore")
        self.assertFalse((Path(self.temp.name) / "escape.txt").exists())
        with self.app.app_context():
            original = operations.backup_bytes()
        with zipfile.ZipFile(io.BytesIO(original)) as source, zipfile.ZipFile(bad, "w") as dest:
            for name in source.namelist():
                dest.writestr(name, source.read(name) + (b"corruption" if name == "site.db" else b""))
        with self.assertRaises(ValueError):
            operations.restore_backup(bad, Path(self.temp.name) / "corrupt-restore")

    def test_existing_database_migrates_without_losing_accounts_or_content(self):
        legacy = Path(self.temp.name) / "legacy"
        legacy.mkdir()
        c = sqlite3.connect(legacy / "site.db")
        try:
            c.executescript(SCHEMA)
            c.execute("INSERT INTO admins(username,password_hash) VALUES('original','unchanged-hash')")
            c.execute("INSERT INTO settings(key,value) VALUES('school_name','Existing school')")
            c.execute("INSERT INTO applications(child_name) VALUES('Existing application')")
            c.commit()
        finally:
            c.close()
        upgraded = create_app(legacy)
        with upgraded.app_context():
            row = db.one("SELECT * FROM admins")
            self.assertEqual(row["password_hash"], "unchanged-hash")
            self.assertEqual(row["role"], "owner")
            self.assertEqual(db.one("SELECT child_name FROM applications")[0], "Existing application")
        create_app(legacy)
        self.assertEqual(len(list((legacy / "backups").glob("before-upgrade-*.sqlite3"))), 1)

    def test_setup_is_local_only_and_tracking_is_throttled(self):
        fresh = create_app(Path(self.temp.name) / "fresh")
        self.assertEqual(fresh.test_client().get("/admin/setup", environ_overrides={"REMOTE_ADDR": "203.0.113.5"}).status_code, 403)
        for _ in range(10):
            self.visitor.post("/admissions/track", {"reference": "APP-0001", "code": "bad"})
        self.assertIn(b"Too many attempts", self.visitor.post("/admissions/track", {"reference": "APP-0001", "code": "bad"}).data)
        self.assertIn("no-store", self.owner.get("/admin/inbox").headers["Cache-Control"])

    def test_admin_guide_is_available_to_every_role(self):
        guide = self.owner.get("/admin/guide")
        self.assertEqual(guide.status_code, 200)
        self.assertIn(b"Owner checklist", guide.data)
        editor = self.staff("guide-editor", "editor")
        self.assertIn(b"What you can change", editor.get("/admin/guide").data)
        admissions = self.staff("guide-admissions", "admissions")
        self.assertIn(b"Your daily routine", admissions.get("/admin/guide").data)

    def test_smtp_settings_can_live_in_the_data_folder_env_file(self):
        (self.data / "school.env").write_text(
            "SCHOOL_SMTP_HOST=smtp.example.test\nSCHOOL_SMTP_PORT=587\nSCHOOL_SMTP_SECURITY=starttls\n"
            "SCHOOL_SMTP_USER=office@example.test\nSCHOOL_SMTP_PASSWORD=app-password\n"
            "SCHOOL_SMTP_FROM=office@example.test\n")
        with smtp_env(), self.app.app_context():
            config, status = operations.smtp_config()
            self.assertEqual(config["host"], "smtp.example.test")
            self.assertEqual(config["port"], 587)
            self.assertIn("SMTP configured", status)

    def test_missing_app_password_is_reported_without_attempting_delivery(self):
        (self.data / "school.env").write_text(
            "SCHOOL_SMTP_HOST=smtp.example.test\nSCHOOL_SMTP_FROM=office@example.test\nSCHOOL_SMTP_USER=office@example.test\n")
        with smtp_env(), self.app.app_context():
            config, status = operations.smtp_config()
            self.assertIsNone(config)
            self.assertIn("app password", status)
            with self.assertRaises(ValueError):
                operations.send_test_email("not-an-email")

    def test_staff_alert_falls_back_to_the_sending_address(self):
        (self.data / "school.env").write_text(
            "SCHOOL_SMTP_HOST=smtp.example.test\nSCHOOL_SMTP_PASSWORD=app-password\n"
            "SCHOOL_SMTP_USER=office@example.test\nSCHOOL_SMTP_FROM=office@example.test\n")
        with smtp_env():
            self.assertIn(b"APP-0001", self.submit().data)
        self.assertEqual(self.scalar("SELECT recipient FROM outbox WHERE subject LIKE 'New submission:%'"), "office@example.test")


if __name__ == "__main__":
    unittest.main()
