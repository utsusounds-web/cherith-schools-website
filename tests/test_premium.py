import io
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from schoolsite import comm, create_app, db, security
from tests.test_site import Browser


def png(color=(30, 90, 160), size=(320, 200)):
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "PNG")
    return b.getvalue()


CSS = Path(__file__).resolve().parent.parent.joinpath("schoolsite", "static", "css", "site.css")


class PremiumCase(unittest.TestCase):
    def setUp(self):
        security.HITS.clear()
        self.dir = tempfile.mkdtemp()
        self.app = create_app(self.dir)
        self.admin = Browser(self.app)
        self.admin.post("/admin/setup", {"username": "boss", "password": "secret123"})
        self.admin.post("/admin/login", {"username": "boss", "password": "secret123"})
        self.visitor = Browser(self.app, "/contact")

    def settings(self, group, **fields):
        return self.admin.upload(f"/admin/settings/{group}", fields)

    def scalar(self, sql, args=()):
        c = sqlite3.connect(Path(self.dir, "site.db"))
        try:
            row = c.execute(sql, args).fetchone()
            return row[0] if row else None
        finally:
            c.close()

    def home(self):
        return self.visitor.get("/").data.decode()

    # ---------- public shell ----------
    def test_public_shell_has_contact_bar_portals_dropdowns_and_privacy(self):
        self.settings("contact", address="12 School Road", phone="0803 000 0000", email="hi@school.test",
                      facebook="https://facebook.com/school")
        home = self.home()
        self.assertIn('class="tb-place"', home)
        self.assertIn("12 School Road", home)
        self.assertIn('href="/family/login"', home)          # parent portal
        self.assertIn('href="/results"', home)               # student results portal
        self.assertGreaterEqual(home.count('class="navdrop"'), 1)
        for label in ("About", "School Life", "News &amp; Events"):
            self.assertIn(label, home)
        self.assertIn("Apply Now", home)
        self.assertNotIn("Privacy policy", home)
        self.settings("seo", privacy_url="/p/privacy-policy")
        self.assertIn("Privacy policy", self.home())
        self.admin.post("/admin/menu/new", {"label": "Our blog", "url": "https://blog.example.com", "sort": "99", "visible": "1"})
        self.assertIn("Our blog", self.home())          # the menu is still the admin's own list

    def test_home_invites_families_into_the_chat(self):
        band = self.home().split('class="chatinvite"', 1)[-1]
        self.assertIn("Visit Brooke", band)
        self.assertIn('href="/family/login"', band)
        self.assertIn('href="/student/login"', band)
        c = sqlite3.connect(Path(self.dir, "site.db"))
        c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('comm_chat_name',?)", ("Village Talk",))
        c.commit()
        c.close()
        self.assertIn("Visit Village Talk", self.home())

    # ---------- hero banner ----------
    def test_a_flag_banner_becomes_the_photo_hero(self):
        self.admin.upload("/admin/banners/new", {
            "image": (io.BytesIO(png(size=(2000, 1100))), "hero.png"), "title": "Catch Them Young",
            "subtitle": "Learning for life.", "button_text": "Begin Admission", "button_url": "/admissions",
            "is_hero": "1", "text_align": "center", "hero_height": "tall", "overlay": "55", "focus": "top center",
            "mobile_image": (io.BytesIO(png(size=(900, 1100))), "hero-phone.png"), "published": "1"})
        self.admin.upload("/admin/banners/new", {"image": (io.BytesIO(png()), "strip.png"),
                                                 "title": "Sports day", "sort": "2", "published": "1"})
        home = self.home()
        self.assertIn('class="hero brandhero photohero"', home)
        self.assertIn("/uploads/banners/", home)
        self.assertIn('class="hero-overlay"', home)
        self.assertIn("--hero-align:center", home)
        self.assertIn("--hero-height:tall", home)
        self.assertIn("object-position:top center", home)
        self.assertIn("<picture", home)                      # a phone-specific picture is offered
        self.assertIn("Catch Them Young", home)
        self.assertIn("Learning for life.", home)
        self.assertEqual(home.count('class="slife-item"'), 1)   # the hero is not repeated in the strip
        css = CSS.read_text()
        self.assertIn(".hero.brandhero.photohero{", css)
        self.assertIn(".hero-overlay{", css)

    def test_value_cards_and_admin_features_share_one_even_strip(self):
        self.admin.post("/admin/features/new", {"title": "Small classes", "text": "Every child is known.", "sort": "1"})
        home = self.home()
        self.assertEqual(home.count('class="valuesrow"'), 1)
        self.assertNotIn('class="valuesrow more"', home)
        strip = home.split('class="valuesrow"', 1)[1]
        self.assertIn("Small classes", strip)
        self.assertLess(strip.index("A Caring Community"), strip.index("Small classes"))
        self.assertIn("grid-template-columns:repeat(5", CSS.read_text())

    def test_a_new_banner_form_opens_on_its_real_defaults(self):
        form = self.admin.get("/admin/banners/new").data.decode()
        self.assertIn('<option value="left" selected>', form)
        self.assertIn('<option value="medium" selected>', form)
        self.assertIn('<option value="center" selected>', form)

    # ---------- central button system ----------
    def test_buttons_are_designed_once_and_set_in_the_admin(self):
        self.settings("look", font_style="elegant", show_topbar="1",
                      btn_shape="pill", btn_size="large", btn_case="upper", btn_hover="lift")
        home = self.home()
        for needle in ("--btn-radius:999px", "--btn-font:", "--btn-caps:uppercase", "--btn-lift:"):
            self.assertIn(needle, home)
        css = CSS.read_text()
        self.assertIn(".btn{", css)
        self.assertIn("border-radius:var(--btn-radius", css)
        self.assertIn("padding:var(--btn-pad", css)

    # ---------- home sequence ----------
    def test_home_follows_the_premium_sequence(self):
        self.settings("home", welcome_title="A school that builds the whole child", welcome_text="We **teach** with care.",
                      academic_levels="Nursery | 3–5 years | /admissions\nPrimary | 6–11 years | /admissions",
                      difference_title="The Cherith Difference", difference_text="**Order and warmth** in equal measure.",
                      show_features="1", show_news="1", show_cta="1",
                      cta_title="Give Your Child a Strong Foundation.")
        self.admin.post("/admin/features/new", {"title": "Academic excellence", "text": "High expectations.", "sort": "1"})
        home = self.home()
        for needle in ("Our values", "About us", "Read our story", "Nursery", "Primary",
                       "The Cherith Difference", "Explore the school", "Choose academic level",
                       "Submit application", "Join Cherith", "Give Your Child a Strong Foundation."):
            self.assertIn(needle, home)
        order = [home.index(x) for x in ('class="hero brandhero', "Our values", 'class="section about"',
                                         "The Cherith Difference", "Explore the school",
                                         "Latest news and events", "Give Your Child a Strong Foundation.")]
        self.assertEqual(order, sorted(order))
        self.assertLess(home.index('class="section about"'), home.index("Read our story"))

    # ---------- magazine second picture ----------
    def test_magazine_entries_keep_the_pupils_own_picture(self):
        self.admin.post("/admin/records/classes/new", {"name": "SS3 Science", "sort": "1"})
        cls = self.scalar("SELECT id FROM classes WHERE name='SS3 Science'")
        self.admin.post("/admin/records/students/new", {
            "admission_no": "SS3-001", "name": "Ada Obi", "gender": "Female", "date_of_birth": "2008-03-04",
            "class_id": str(cls), "guardian_name": "Mrs Obi", "guardian_phone": "0803 000 0000"})
        pupil = self.scalar("SELECT id FROM students WHERE admission_no='SS3-001'")
        self.admin.upload("/admin/magazine/new", {"year": "2026", "title": "Leavers 2026", "published": "1",
                                                 "cover": (io.BytesIO(png()), "cover.png")})
        issue = self.scalar("SELECT id FROM magazines WHERE year=2026")
        self.admin.upload(f"/admin/magazine/{issue}/entries/new", {
            "student_id": str(pupil), "name": "Ada Obi", "position": "Head Girl", "article": "<p>My story.</p>",
            "photo": (io.BytesIO(png()), "portrait.png"),
            "own_photo": (io.BytesIO(png((200, 60, 90))), "spread.png"), "sort": "1", "published": "1"})
        own = self.scalar("SELECT own_photo FROM magazine_entries WHERE student_id=?", (pupil,))
        self.assertTrue(own)
        with self.app.test_request_context():
            account = comm.provision_account(db.one("SELECT * FROM students WHERE id=?", (pupil,)), "parent")[0]
        family = Browser(self.app, "/family/login")
        family.post("/family/login", {"username": account["username"], "password": account["password"]})
        family.post("/family/password", {"password": "familypass123", "confirm": "familypass123"})
        article = family.get(f"/magazine/2026/{self.scalar('SELECT id FROM magazine_entries WHERE student_id=?', (pupil,))}").data.decode()
        self.assertIn(own, article)
        self.assertIn("The magazine feature", article)
        entry = self.scalar("SELECT id FROM magazine_entries WHERE student_id=?", (pupil,))
        file = Path(self.dir, "uploads", own)
        self.assertTrue(file.exists())
        self.admin.post(f"/admin/magazine/entries/{entry}/delete")
        self.assertFalse(file.exists())

    # ---------- gallery grade ----------
    def test_every_gallery_photo_gets_an_editorial_grade(self):
        self.admin.upload("/admin/gallery", {"album": "Sports", "title": "Relay",
                                             "photos": (io.BytesIO(png()), "relay.png")})
        page = self.visitor.get("/gallery").data.decode()
        self.assertIn('class="photograded"', page)
        self.assertIn("--g-b:", page)
        css = CSS.read_text()
        self.assertIn(".photograded{filter:", css)
        admin = self.admin.get("/admin/gallery").data.decode()
        for needle in ('name="brightness"', 'name="contrast"', 'name="saturation"'):
            self.assertIn(needle, admin)
        self.assertIsNotNone(self.scalar("SELECT brightness FROM gallery"))
        self.settings("look", gallery_grade="0")
        self.assertNotIn("--g-b:", self.visitor.get("/gallery").data.decode())


if __name__ == "__main__":
    unittest.main()
