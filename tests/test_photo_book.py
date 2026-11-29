import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from schoolsite import create_app, db, security
from tests.test_site import Browser


def png(color=(40, 90, 160), size=(300, 200)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


class PhotoBookCase(unittest.TestCase):
    def setUp(self):
        security.HITS.clear()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / "data"
        self.app = create_app(self.data)
        self.app.config["TESTING"] = True
        self.admin = Browser(self.app)
        self.admin.post("/admin/setup", {"username": "boss", "password": "secret123"})
        self.admin.post("/admin/login", {"username": "boss", "password": "secret123"})
        self.visitor = Browser(self.app, "/contact")

    def scalar(self, sql, args=()):
        with self.app.app_context():
            row = db.one(sql, args)
            return row[0] if row else None

    def add_photo(self, album="SS3", title=""):
        self.admin.upload("/admin/gallery", {"photos": (io.BytesIO(png()), "page.png"),
                                             "album": album, "title": title})
        return self.scalar("SELECT MAX(id) FROM gallery")

    # ---------- the bookshelf ----------
    def test_image_books_list_albums_and_open_to_their_pages(self):
        self.add_photo("SS3")
        self.add_photo("SS3")
        self.add_photo("Sports")
        books = self.admin.get("/admin/gallery/books").data.decode()
        self.assertIn("SS3", books)
        self.assertIn("2 pages", books)
        self.assertIn("Sports", books)
        book = self.admin.get("/admin/gallery/book?album=SS3").data.decode()
        self.assertEqual(book.count('class="bookpage"'), 2)
        for chip in ("Auto", "Natural", "Warm", "Classic", "Cool", "Monochrome", "Vivid"):
            self.assertIn(chip, book)
        self.assertIn('name="look"', book)
        self.assertIn('type="range"', book)

    # ---------- saving a look ----------
    def test_saving_a_look_renders_on_the_public_gallery_without_touching_the_file(self):
        pid = self.add_photo()
        before = self.scalar("SELECT filename FROM gallery WHERE id=?", (pid,))
        self.admin.post(f"/admin/gallery/{pid}/look", {"look": "warm", "brightness": "108",
                                                       "contrast": "104", "saturation": "112",
                                                       "album": "SS3"})
        self.assertEqual(self.scalar("SELECT look FROM gallery WHERE id=?", (pid,)), "warm")
        self.assertEqual(self.scalar("SELECT filename FROM gallery WHERE id=?", (pid,)), before)
        page = self.visitor.get("/gallery").data.decode()
        self.assertIn("filter:brightness(108%) contrast(104%) saturate(112%)", page)
        self.assertIn("sepia(14%)", page)
        self.assertIn("data-grade=", page)

    def test_a_foreign_preset_is_dropped_and_sliders_are_clamped(self):
        pid = self.add_photo()
        self.admin.post(f"/admin/gallery/{pid}/look", {"look": "<script>alert(1)</script>",
                                                       "brightness": "999", "contrast": "-40",
                                                       "saturation": "abc"})
        self.assertEqual(self.scalar("SELECT look FROM gallery WHERE id=?", (pid,)), "")
        self.assertEqual(self.scalar("SELECT brightness FROM gallery WHERE id=?", (pid,)), 150)
        self.assertEqual(self.scalar("SELECT contrast FROM gallery WHERE id=?", (pid,)), 50)
        self.assertEqual(self.scalar("SELECT saturation FROM gallery WHERE id=?", (pid,)), 100)
        page = self.visitor.get("/gallery").data.decode()
        self.assertNotIn("alert(1)", page)

    def test_auto_grade_and_deliberate_looks_coexist(self):
        self.add_photo("Team")
        styled = self.add_photo("Team")
        self.admin.post(f"/admin/gallery/{styled}/look", {"look": "mono"})
        page = self.visitor.get("/gallery?album=Team").data.decode()
        self.assertIn("grayscale(100%)", page)
        self.assertIn("--g-b:102%", page)


class MagazineLookCase(unittest.TestCase):
    def setUp(self):
        security.HITS.clear()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = create_app(Path(self.temp.name) / "data")
        self.app.config["TESTING"] = True
        self.owner = Browser(self.app)
        self.owner.post("/admin/setup", {"username": "owner", "password": "securepass123"})
        self.owner.post("/admin/login", {"username": "owner", "password": "securepass123"})
        self.owner.post("/admin/records/classes/new", {"name": "SS3 Science", "sort": "1"})
        ss3 = self.scalar("SELECT id FROM classes WHERE name='SS3 Science'")
        self.owner.post("/admin/records/students/new",
                        {"admission_no": "SS3-001", "name": "Ada Obi", "gender": "Female",
                         "date_of_birth": "2008-03-04", "class_id": str(ss3),
                         "guardian_name": "Mrs Obi", "guardian_phone": "0803 000 0000"})
        self.leaver = self.scalar("SELECT id FROM students WHERE admission_no='SS3-001'")
        self.owner.upload("/admin/magazine/new", {"year": "2026", "title": "SS3 Magazine 2026",
                                                  "intro": "<p>Our leavers.</p>", "published": "1",
                                                  "cover": (io.BytesIO(png()), "cover.png")})
        self.issue = self.scalar("SELECT id FROM magazines WHERE year=2026")

    def scalar(self, sql, args=()):
        with self.app.app_context():
            row = db.one(sql, args)
            return row[0] if row else None

    def test_an_entry_look_shows_on_the_public_issue(self):
        self.owner.upload(f"/admin/magazine/{self.issue}/entries/new",
                          {"student_id": str(self.leaver), "name": "Ada Obi", "position": "Head Girl",
                           "article": "<p>The library taught me to think.</p>",
                           "sort": "1", "published": "1", "look": "mono",
                           "brightness": "104", "contrast": "106", "saturation": "100",
                           "photo": (io.BytesIO(png()), "pupil.png")})
        eid = self.scalar("SELECT MAX(id) FROM magazine_entries")
        self.assertEqual(self.scalar("SELECT look FROM magazine_entries WHERE id=?", (eid,)), "mono")
        page = self.owner.get("/magazine/2026").data.decode()
        self.assertIn("grayscale(100%)", page)
        self.assertIn("filter:brightness(104%) contrast(106%) saturate(100%)", page)
