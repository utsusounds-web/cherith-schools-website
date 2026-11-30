import re
import sqlite3
import tempfile
import time
import unittest

from schoolsite import create_app, db, security
from tests.test_site import Browser

RECOVERY = re.compile(r"<li>([a-z2-9]{5}-[a-z2-9]{5})</li>")

V11_TABLES = ("social_groups", "social_group_members", "social_posts", "social_post_reactions",
              "social_comments", "social_notifications", "social_reports", "social_stories",
              "comm_reactions", "comm_mentions")


def drop_column(c, table, column):
    if column in {r[1] for r in c.execute(f"PRAGMA table_info({table})")}:
        c.execute(f"ALTER TABLE {table} DROP COLUMN {column}")


class SecurityTests(unittest.TestCase):
    def setUp(self):
        security.HITS.clear()
        self.temp = tempfile.TemporaryDirectory()
        self.app = create_app(self.temp.name)
        self.admin = Browser(self.app)
        self.admin.post("/admin/setup", {"username": "boss", "password": "secret123"})
        self.admin.post("/admin/login", {"username": "boss", "password": "secret123"})

    def tearDown(self):
        self.temp.cleanup()

    def scalar(self, sql, args=()):
        c = sqlite3.connect(f"{self.temp.name}/site.db")
        try:
            return c.execute(sql, args).fetchone()[0]
        finally:
            c.close()

    def enable_2fa(self):
        self.admin.post("/admin/security/totp/start")
        with self.admin.c.session_transaction() as s:
            secret = s["totp_setup"]["secret"]
        self.enable_code = security.totp_now(secret)
        page = self.admin.post("/admin/security/totp/enable", {"code": self.enable_code}).data.decode()
        codes = RECOVERY.findall(page)
        self.assertEqual(len(codes), 10)
        return secret, codes

    # ---------- passcodes ----------
    def test_codes_are_six_digits_and_accept_one_step_of_drift(self):
        secret = security.new_totp_secret()
        code = security.totp_now(secret)
        self.assertRegex(code, r"^\d{6}$")
        self.assertEqual(security.totp_counter(secret, code), int(time.time()) // 30)
        self.assertEqual(security.totp_counter(secret, security.totp_now(secret, -1)),
                         int(time.time()) // 30 - 1)
        self.assertIsNone(security.totp_counter(secret, "000000" if code != "000000" else "111111"))
        self.assertIsNone(security.totp_counter(secret, code[:-1]))
        self.assertIsNone(security.totp_counter("", code))

    # ---------- failed attempts are recorded, players can't tell ----------
    def test_failed_sign_ins_are_audited_without_revealing_the_username(self):
        stranger = Browser(self.app)
        page = stranger.post("/admin/login", {"username": "nobody", "password": "whatever"}).data
        self.assertIn(b"Wrong username or password", page)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM audit_log WHERE actor='nobody' AND action='Wrong password'"), 1)
        self.admin.post("/admin/logout")
        page = self.admin.post("/admin/login", {"username": "boss", "password": "nope"}).data
        self.assertIn(b"Wrong username or password", page)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM audit_log WHERE actor='boss' AND action='Wrong password'"), 1)
        # the real password still works and the history is visible in the panel
        self.admin.post("/admin/login", {"username": "boss", "password": "secret123"})
        self.assertIn(b"Wrong password", self.admin.get("/admin/security").data)

    # ---------- two-step setup ----------
    def test_two_step_setup_shows_a_key_then_codes_once(self):
        self.assertIn(b"Set up two-step sign-in", self.admin.get("/admin/security").data)
        page = self.admin.post("/admin/security/totp/start").data.decode()
        secret = re.search(r'<p class="secret">([A-Z2-7 ]+)</p>', page).group(1).replace(" ", "")
        self.assertTrue(29 <= len(secret) <= 32)
        self.assertIn("otpauth://totp/", page)
        self.assertEqual(self.scalar("SELECT totp_enabled FROM admins"), 0)
        wrong = self.admin.post("/admin/security/totp/enable", {"code": "123456"}).data
        self.assertIn(b"not right", wrong)
        page = self.admin.post("/admin/security/totp/enable", {"code": security.totp_now(secret)}).data.decode()
        self.assertEqual(len(RECOVERY.findall(page)), 10)
        self.assertEqual(self.scalar("SELECT totp_enabled FROM admins"), 1)
        self.assertEqual(len(self.scalar("SELECT recovery_hashes FROM admins").split(",")), 10)
        self.assertIn(b"On", self.admin.get("/admin/security").data)

    def test_signed_in_session_requires_the_second_step(self):
        secret, _ = self.enable_2fa()
        self.admin.post("/admin/logout")
        page = self.admin.post("/admin/login", {"username": "boss", "password": "secret123"}).data
        self.assertIn(b"Two-step sign-in for boss", page)
        self.assertIn(b"Admin login", self.admin.get("/admin").data)
        used = self.enable_code
        # the code used to switch two-step on can't be replayed
        page = self.admin.post("/admin/verify", {"code": used}).data
        self.assertIn(b"already been used", page)
        page = self.admin.post("/admin/verify", {"code": security.totp_now(secret, 1)}).data
        self.assertIn(b"Dashboard", page)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM audit_log WHERE action='Signed in'"), 2)

    def test_wrong_codes_are_audited_and_a_recovery_code_works_once(self):
        secret, codes = self.enable_2fa()
        self.admin.post("/admin/logout")
        self.admin.post("/admin/login", {"username": "boss", "password": "secret123"})
        self.assertIn(b"not right", self.admin.post("/admin/verify", {"code": "000000"}).data)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM audit_log WHERE action='Wrong sign-in code'"), 1)
        self.assertIn(b"Dashboard", self.admin.post("/admin/verify", {"recovery": codes[0]}).data)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM audit_log WHERE action='Used a recovery code'"), 1)
        self.assertEqual(self.scalar("SELECT recovery_hashes FROM admins").count(","), 8)

        self.admin.post("/admin/logout")
        self.admin.post("/admin/login", {"username": "boss", "password": "secret123"})
        self.assertIn(b"not valid", self.admin.post("/admin/verify", {"recovery": codes[0]}).data)
        self.assertIn(b"Dashboard", self.admin.post("/admin/verify", {"code": security.totp_now(secret, 1)}).data)

    def test_turning_two_step_off_needs_the_password_and_a_code(self):
        secret, _ = self.enable_2fa()
        page = self.admin.post("/admin/security/totp/disable", {"password": "wrong", "code": security.totp_now(secret)}).data
        self.assertIn(b"password is not correct", page)
        self.assertEqual(self.scalar("SELECT totp_enabled FROM admins"), 1)
        page = self.admin.post("/admin/security/totp/disable", {"password": "secret123", "code": security.totp_now(secret)}).data
        self.assertIn(b"Two-step sign-in is off", page)
        self.assertEqual(self.scalar("SELECT totp_enabled FROM admins"), 0)
        self.assertIsNone(self.scalar("SELECT totp_secret FROM admins"))
        self.assertIn(b"Dashboard", self.admin.get("/admin").data)

    def test_replacing_recovery_codes_invalidates_the_old_set(self):
        secret, old = self.enable_2fa()
        page = self.admin.post("/admin/security/recovery", {"code": security.totp_now(secret, 1)}).data.decode()
        new = RECOVERY.findall(page)
        self.assertEqual(len(new), 10)
        self.assertNotEqual(set(new), set(old))
        self.assertIsNone(security.recovery_use(self.scalar("SELECT recovery_hashes FROM admins"), old[0]))
        self.assertIsNotNone(security.recovery_use(self.scalar("SELECT recovery_hashes FROM admins"), new[0]))

    # ---------- sessions ----------
    def test_sign_out_everywhere_keeps_this_browser_and_drops_the_others(self):
        other = Browser(self.app)
        other.post("/admin/login", {"username": "boss", "password": "secret123"})
        self.assertEqual(other.get("/admin").status_code, 200)
        page = self.admin.post("/admin/security/signout").data
        self.assertIn(b"Every other device is signed out", page)
        self.assertEqual(self.admin.get("/admin").status_code, 200)
        self.assertIn(b"Admin login", other.get("/admin").data)

    def test_every_role_can_manage_their_own_security(self):
        self.admin.post("/admin/admins", {"username": "teacher1", "password": "secret123", "role": "teacher"})
        teacher = Browser(self.app)
        teacher.post("/admin/login", {"username": "teacher1", "password": "secret123"})
        self.assertEqual(teacher.get("/admin/security").status_code, 200)
        self.assertIn(b"Set up two-step sign-in", teacher.get("/admin/security").data)
        self.assertIn(b"Set up your authenticator app", teacher.post("/admin/security/totp/start").data)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM admins WHERE username='teacher1' AND totp_enabled=1"), 0)
        self.assertIn(b"Admin login", Browser(self.app).get("/admin/security").data)

    # ---------- transport ----------
    def test_hsts_is_sent_on_https_only(self):
        secure = self.app.test_client().get("/", base_url="https://school.example")
        self.assertEqual(secure.headers.get("Strict-Transport-Security"), "max-age=15552000; includeSubDomains")
        plain = self.app.test_client().get("/", base_url="http://school.example")
        self.assertIsNone(plain.headers.get("Strict-Transport-Security"))

    def test_version_nine_database_without_login_name_upgrades_cleanly(self):
        """The live database may sit at v9, where comm_accounts has no login_name/approved.
        Booting must add those columns before anything (like an index) refers to them."""
        c = sqlite3.connect(self.app.config["DB_PATH"])
        with c:
            c.execute("DROP INDEX IF EXISTS comm_accounts_login")
            c.execute("ALTER TABLE comm_accounts DROP COLUMN login_name")
            c.execute("ALTER TABLE comm_accounts DROP COLUMN approved")
            c.execute("ALTER TABLE classes DROP COLUMN form_teacher_id")
            c.execute("INSERT INTO classes(id, name, sort) VALUES(901, 'JSS1', 1)")
            c.execute("INSERT INTO students(id, admission_no, name, class_id) VALUES(902, 'OLD-1', 'Ada Obi', 901)")
            c.execute("INSERT INTO comm_accounts(id, username, password_hash, role, student_id, display_name, active, must_change) "
                      "VALUES(903, 'ada902', 'x', 'student', 902, 'Ada Obi', 1, 0)")
            c.execute("PRAGMA user_version=9")
        c.close()
        upgraded = create_app(self.temp.name)
        with upgraded.app_context():
            self.assertEqual(db.one("PRAGMA user_version")[0], 11)
            columns = {r[1] for r in db.query("PRAGMA table_info(comm_accounts)")}
            self.assertIn("login_name", columns)
            self.assertIn("approved", columns)
            self.assertIn("form_teacher_id", {r[1] for r in db.query("PRAGMA table_info(classes)")})
            self.assertTrue(db.one("SELECT 1 FROM sqlite_master WHERE type='index' AND name='comm_accounts_login'"))
            row = db.one("SELECT login_name, approved FROM comm_accounts WHERE id=903")
            self.assertEqual(row[0], "ada obi")
            self.assertEqual(row[1], 1)

    def test_v10_database_upgrades_to_v11(self):
        c = sqlite3.connect(self.app.config["DB_PATH"])
        with c:
            for table in reversed(V11_TABLES):
                c.execute(f"DROP TABLE IF EXISTS {table}")
            for table, columns in {
                "comm_accounts": ("prefs", "last_seen", "bio", "status"),
                "admins": ("prefs",),
                "comm_members": ("muted",),
                "comm_threads": ("pinned_msg",),
                "comm_messages": ("edited", "reply_to"),
            }.items():
                for column in columns:
                    drop_column(c, table, column)
            c.execute("PRAGMA user_version=10")
        c.close()
        upgraded = create_app(self.temp.name)
        with upgraded.app_context():
            self.assertEqual(db.one("PRAGMA user_version")[0], 11)
            tables = {r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type='table'")}
            for name in V11_TABLES:
                self.assertIn(name, tables)
            for table, columns in {
                "comm_accounts": ("prefs", "last_seen", "bio", "status"),
                "admins": ("prefs",),
                "comm_members": ("muted",),
                "comm_threads": ("pinned_msg",),
                "comm_messages": ("edited", "reply_to"),
            }.items():
                present = {r[1] for r in db.query(f"PRAGMA table_info({table})")}
                for column in columns:
                    self.assertIn(column, present, f"{table}.{column}")

    def test_database_upgrades_in_place_to_version_four(self):
        self.assertEqual(self.scalar("PRAGMA user_version"), 11)
        with self.app.app_context():
            db.execute("UPDATE admins SET totp_enabled=1, totp_secret='ABC'")
        upgraded = create_app(self.temp.name)
        with upgraded.app_context():
            self.assertEqual(db.one("PRAGMA user_version")[0], 11)
            self.assertEqual(db.one("SELECT totp_enabled FROM admins")[0], 1)
            self.assertEqual(db.one("SELECT totp_secret FROM admins")[0], "ABC")


if __name__ == "__main__":
    unittest.main()
