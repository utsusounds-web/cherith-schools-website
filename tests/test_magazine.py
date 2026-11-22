import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from schoolsite import comm, create_app, db, security
from tests.test_site import Browser


def png(color=(30, 90, 160), size=(240, 320)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


class MagazineCase(unittest.TestCase):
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
        self.ss3 = self.make_class("SS3 Science", "1")
        self.jss = self.make_class("JSS 3", "2")
        self.leaver = self.make_student(self.ss3, "SS3-001", "Ada Obi")
        self.younger = self.make_student(self.jss, "JSS-001", "Tunde Bello")
        self.issue = self.make_issue(2026, "SS3 Magazine 2026")

    def scalar(self, sql, args=()):
        with self.app.app_context():
            row = db.one(sql, args)
            return row[0] if row else None

    def make_class(self, name, sort):
        self.owner.post("/admin/records/classes/new", {"name": name, "sort": sort})
        return self.scalar("SELECT id FROM classes WHERE name=?", (name,))

    def make_student(self, class_id, admission_no, name):
        self.owner.post("/admin/records/students/new",
                        {"admission_no": admission_no, "name": name, "gender": "Female",
                         "date_of_birth": "2008-03-04", "class_id": str(class_id),
                         "guardian_name": "Mrs " + name.split()[0], "guardian_phone": "0803 000 0000"})
        return self.scalar("SELECT id FROM students WHERE admission_no=?", (admission_no,))

    def make_issue(self, year, title, published="1"):
        self.owner.upload("/admin/magazine/new",
                          {"year": str(year), "title": title, "intro": "<p>Our leavers.</p>",
                           "published": published, "cover": (io.BytesIO(png()), "cover.png")})
        return self.scalar("SELECT id FROM magazines WHERE year=?", (year,))

    def make_entry(self, student_id, name, position, article, published="1", issue=None):
        self.owner.upload(f"/admin/magazine/{issue or self.issue}/entries/new",
                          {"student_id": str(student_id), "name": name, "position": position,
                           "article": article, "sort": "1", "published": published,
                           "photo": (io.BytesIO(png()), "pupil.png")})
        return self.scalar("SELECT id FROM magazine_entries WHERE student_id=? ORDER BY id DESC", (student_id,))

    def provision(self, student_id, role="parent"):
        with self.app.test_request_context():
            return comm.provision_account(db.one("SELECT * FROM students WHERE id=?", (student_id,)), role)[0]

    def family_ready(self, account):
        browser = Browser(self.app, "/family/login")
        browser.post("/family/login", {"username": account["username"], "password": account["password"]})
        browser.post("/family/password", {"password": "familypass123", "confirm": "familypass123"})
        return browser

    # ---------- staff create the issue ----------
    def test_public_cover_shows_names_and_positions_but_not_the_article(self):
        entry = self.make_entry(self.leaver, "Ada Obi", "Head Girl",
                                "<p>The library taught me to think.</p><p>Mr Bello made physics fun.</p>")
        self.assertTrue(entry)
        cover = self.owner.get("/magazine").data.decode()
        self.assertIn("SS3 Magazine 2026", cover)
        issue = self.owner.get("/magazine/2026").data.decode()
        self.assertIn("Ada Obi", issue)
        self.assertIn("Head Girl", issue)
        self.assertIn("Read full article", issue)
        self.assertNotIn("The library taught me to think.", issue)

    def test_full_article_needs_a_family_sign_in(self):
        entry = self.make_entry(self.leaver, "Ada Obi", "Head Girl", "<p>The library taught me to think.</p>")
        anonymous = Browser(self.app, "/contact").get(f"/magazine/2026/{entry}", follow=False)
        self.assertEqual(anonymous.status_code, 302)
        self.assertIn("/family/login", anonymous.headers["Location"])
        account = self.provision(self.leaver)
        family = self.family_ready(account)
        article = family.get(f"/magazine/2026/{entry}").data.decode()
        self.assertIn("The library taught me to think.", article)
        self.assertIn("Ada Obi", article)

    def test_only_ss3_pupils_can_be_added(self):
        self.owner.upload(f"/admin/magazine/{self.issue}/entries/new",
                          {"student_id": str(self.younger), "name": "", "position": "",
                           "article": "<p>Hello</p>", "sort": "1", "published": "1",
                           "photo": (io.BytesIO(png()), "pupil.png")})
        self.assertIsNone(self.scalar("SELECT id FROM magazine_entries WHERE student_id=?", (self.younger,)))
        self.assertIn("SS3", self.owner.get(f"/admin/magazine/{self.issue}/entries/new").data.decode())

    def test_drafts_stay_private(self):
        entry = self.make_entry(self.leaver, "Ada Obi", "", "<p>Draft words.</p>", published="0")
        issue = self.owner.get("/magazine/2026").data.decode()
        self.assertNotIn("Ada Obi", issue)
        account = self.provision(self.leaver)
        family = self.family_ready(account)
        self.assertEqual(family.get(f"/magazine/2026/{entry}", follow=False).status_code, 404)
        self.owner.post(f"/admin/magazine/{self.issue}/edit",
                        {"year": "2026", "title": "SS3 Magazine 2026", "intro": "", "published": "0"})
        self.assertEqual(self.owner.get("/magazine/2026", follow=False).status_code, 404)

    def test_each_pupil_appears_once_and_issue_delete_is_clean(self):
        self.make_entry(self.leaver, "Ada Obi", "", "<p>First.</p>")
        self.owner.upload(f"/admin/magazine/{self.issue}/entries/new",
                          {"student_id": str(self.leaver), "name": "Ada Obi", "position": "",
                           "article": "<p>Second.</p>", "sort": "2", "published": "1",
                           "photo": (io.BytesIO(png()), "pupil.png")})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM magazine_entries WHERE student_id=?", (self.leaver,)), 1)
        entry = self.scalar("SELECT id FROM magazine_entries WHERE student_id=?", (self.leaver,))
        photo = self.scalar("SELECT photo FROM magazine_entries WHERE id=?", (entry,))
        self.owner.post(f"/admin/magazine/{self.issue}/delete")
        self.assertFalse(Path(self.data, "uploads", photo).exists())
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM magazine_entries"), 0)

    def test_staff_roles_can_open_the_magazine_admin(self):
        self.owner.post("/admin/admins", {"username": "teacher", "password": "securepass123", "role": "teacher"})
        teacher = Browser(self.app)
        teacher.post("/admin/login", {"username": "teacher", "password": "securepass123"})
        self.assertEqual(teacher.get("/admin/magazine").status_code, 200)
        self.owner.post("/admin/admins", {"username": "content", "password": "securepass123", "role": "editor"})
        editor = Browser(self.app)
        editor.post("/admin/login", {"username": "content", "password": "securepass123"})
        self.assertEqual(editor.get("/admin/magazine").status_code, 200)
