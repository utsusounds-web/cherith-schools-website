import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from schoolsite import create_app, richtext, security
from tests.test_site import Browser


def png(size=(1200, 800)):
    buf = io.BytesIO()
    Image.new("RGB", size, (30, 90, 160)).save(buf, "PNG")
    return buf.getvalue()


class RichTextTests(unittest.TestCase):
    def test_legacy_markdown_still_renders(self):
        out = str(richtext.render("## Welcome\n\n- One\n- Two\n\n**Bold** and *soft* [page](/about)"))
        self.assertIn("<h2>Welcome</h2>", out)
        self.assertIn("<li>One</li>", out)
        self.assertIn("<strong>Bold</strong>", out)
        self.assertIn("<em>soft</em>", out)
        self.assertIn('href="/about"', out)

    def test_html_is_cleaned_but_formatting_survives(self):
        out = str(richtext.render(
            '<p><strong>Bold</strong> <u>under</u> <span style="color:#ff0000;font-size:1.25em">red</span></p>'
            '<script>alert(1)</script><img src=x onerror=alert(1)>'
            '<a href="javascript:alert(1)">bad</a><a href="https://example.test">good</a>'))
        self.assertIn("<strong>Bold</strong>", out)
        self.assertIn("<u>under</u>", out)
        self.assertIn("color:#ff0000", out.replace("color: #ff0000", "color:#ff0000"))
        self.assertIn("font-size:1.25em", out.replace("font-size: 1.25em", "font-size:1.25em"))
        self.assertNotIn("<script", out.lower())
        self.assertNotIn("onerror", out.lower())
        self.assertNotIn("javascript:", out.lower())
        self.assertIn('href="https://example.test"', out)
        self.assertIn('rel="noopener"', out)
        self.assertNotIn("bad</a>", out)


class EditorCase(unittest.TestCase):
    def setUp(self):
        security.HITS.clear()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / "data"
        self.app = create_app(self.data)
        self.app.config["TESTING"] = True
        self.admin = Browser(self.app)
        self.admin.post("/admin/setup", {"username": "owner", "password": "securepass123"})
        self.admin.post("/admin/login", {"username": "owner", "password": "securepass123"})
        self.visitor = Browser(self.app, "/contact")

    def test_admin_text_boxes_are_rich_and_banner_filters_are_sliders(self):
        page = self.admin.get("/admin/pages/new").data.decode()
        self.assertIn("data-rich", page)
        self.assertIn("js/admin.js", page)
        settings_page = self.admin.get("/admin/settings/intros").data.decode()
        self.assertIn("data-rich", settings_page)
        self.admin.upload("/admin/banners/new",
                          {"image": (io.BytesIO(png()), "b.png"), "title": "Full picture", "published": "1"})
        banner = self.admin.get("/admin/banners/1/edit").data.decode()
        self.assertIn('type="range"', banner)
        self.assertIn("data-photo-filter", banner)

    def test_banner_keeps_the_whole_picture_and_its_filters(self):
        self.admin.upload("/admin/banners/new",
                          {"image": (io.BytesIO(png((1200, 800))), "b.png"), "title": "Full picture",
                           "brightness": "120", "contrast": "90", "saturation": "140", "published": "1"})
        with self.app.app_context():
            from schoolsite import db
            row = db.one("SELECT width, height, brightness, contrast, saturation FROM banners")
        self.assertEqual((row["width"], row["height"]), (1200, 800))
        self.assertEqual((row["brightness"], row["contrast"], row["saturation"]), (120, 90, 140))
        home = self.visitor.get("/").data.decode()
        self.assertIn("brightness(120%) contrast(90%) saturate(140%)", home)
        # pictures live in the School life strip, each in its own shape and shown whole
        self.assertIn("data-schoollife", home)
        self.assertIn('class="slife-item" style="--ar:1200/800"', home)
        self.assertNotIn("bgb", home)                       # no blurred stand-in behind a box-fitted picture
        # the brand hero owns the top of the page; the pictures come after it
        self.assertLess(home.index('class="hero brandhero"'), home.index("data-schoollife"))
        css = Path(__file__).resolve().parent.parent.joinpath("schoolsite", "static", "css", "site.css").read_text()
        self.assertIn("aspect-ratio:var(--ar", css)
        # never taller than half the screen: a tall or square picture is shown whole instead of cropped
        self.assertIn("height:min(54vh,440px)", css)
        self.assertIn(".slife-item img{width:100%;height:100%;object-fit:cover;display:block}", css)
        self.admin.upload("/admin/banners/1/edit",
                          {"image": (io.BytesIO(png()), "b.png"), "title": "Full picture",
                           "brightness": "500", "contrast": "10", "saturation": "-5", "published": "1"})
        with self.app.app_context():
            row = db.one("SELECT brightness, contrast, saturation FROM banners")
        self.assertEqual((row["brightness"], row["contrast"], row["saturation"]), (150, 50, 50))

    def test_banner_saved_before_sizes_were_kept_keeps_its_real_shape_after_a_restart(self):
        self.admin.upload("/admin/banners/new",
                          {"image": (io.BytesIO(png((900, 1200))), "tall.png"), "title": "Older banner", "published": "1"})
        self.admin.upload("/admin/banners/new",
                          {"image": (io.BytesIO(png()), "gone.png"), "sort": "2", "published": "1"})
        with self.app.app_context():
            from schoolsite import db
            db.execute("UPDATE banners SET width=0, height=0")
            db.execute("UPDATE banners SET image='banners/missing.jpg' WHERE sort=2")
        home = Browser(create_app(self.data), "/").get("/").data.decode()
        self.assertIn("--ar:900/1200", home)                # the real shape is read back from the file
        self.assertNotIn("--ar:0/0", home)
        self.assertIn('style="--ar:3/2"', home)              # a lost file falls back to a safe wide shape

    def test_styled_page_text_is_saved_and_rendered_safely(self):
        self.admin.post("/admin/pages/new",
                        {"title": "Leavers", "slug": "leavers",
                         "body": '<p><strong>Styled</strong> <span style="color:#c24d7b">pink</span></p>'
                                 '<script>alert(1)</script><p onclick="alert(2)">Safe</p>',
                         "published": "1"})
        page = self.visitor.get("/p/leavers").data.decode()
        self.assertIn("<strong>Styled</strong>", page)
        self.assertIn("color:#c24d7b", page.replace("color: #c24d7b", "color:#c24d7b"))
        self.assertIn("<p>Safe</p>", page)
        self.assertNotIn("alert(1)", page.lower())
        self.assertNotIn("onclick", page.lower())
