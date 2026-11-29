import io
import os
import re
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

from PIL import Image

from schoolsite import create_app, db, operations, security


def png(color=(214, 51, 108), size=(300, 200)):
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "PNG")
    return b.getvalue()


class Browser:
    """Test client that handles the CSRF token like a real browser does."""
    def __init__(self, app, warm="/admin/login"):
        self.c, self.warm = app.test_client(), warm

    def get(self, url, follow=True):
        return self.c.get(url, follow_redirects=follow)

    def post(self, url, data=None, follow=True, **kw):
        self.c.get(self.warm, follow_redirects=True)
        with self.c.session_transaction() as s:
            token = s["_csrf"]
        return self.c.post(url, data={**(data or {}), "csrf_token": token}, follow_redirects=follow, **kw)

    def upload(self, url, data):
        return self.post(url, data, content_type="multipart/form-data")


class SiteTests(unittest.TestCase):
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

    def scalar(self, sql):
        c = sqlite3.connect(Path(self.dir, "site.db"))
        try:
            return c.execute(sql).fetchone()[0]
        finally:
            c.close()

    # ---------- the admin can reach every screen ----------
    def test_admin_menu_is_five_foldable_groups_that_keep_position(self):
        home = self.admin.get("/admin").data.decode()
        self.assertEqual(home.count("data-nav-group="), 5)
        self.assertEqual(home.count("data-nav-toggle"), 5)
        for key in ("comm", "records", "content", "money", "admin"):
            self.assertIn(f'data-nav-group="{key}"', home)
        for label in ("Communication &amp; Media", "School records", "Website content",
                      "Admissions &amp; fees", "Admin &amp; help"):
            self.assertIn(label, home)
        self.assertIn('class="navgroup open" data-nav-group="comm"',
                      self.admin.get("/admin/comm").data.decode())
        self.assertIn('class="navgroup open" data-nav-group="records"',
                      self.admin.get("/admin/records/register").data.decode())
        self.assertIn('class="navgroup open" data-nav-group="content"',
                      self.admin.get("/admin/settings/identity").data.decode())
        self.assertIn('class="navgroup open" data-nav-group="money"',
                      self.admin.get("/admin/fees").data.decode())
        self.assertIn('class="navgroup open" data-nav-group="admin"',
                      self.admin.get("/admin/guide").data.decode())
        self.assertGreaterEqual(home.count("data-subgroup="), 5)
        for label in ("Pages and pictures", "People and home", "Site settings",
                      "Every day", "Set up"):
            self.assertIn(label, home)
        self.assertIn('data-subgroup="pages" open',
                      self.admin.get("/admin/banners").data.decode())
        self.assertIn('data-subgroup="daily" open',
                      self.admin.get("/admin/records/register").data.decode())
        self.assertIn('data-subgroup="settings" open',
                      self.admin.get("/admin/settings/identity").data.decode())
        script = Path(__file__).resolve().parent.parent.joinpath(
            "schoolsite", "static", "js", "admin.js").read_text()
        self.assertIn("adminSidebarScroll", script)
        self.assertIn("data-nav-toggle", script)
        self.assertIn("data-subgroup", script)

    def test_every_admin_page_loads(self):
        paths = ["/admin"] + [f"/admin/settings/{g}" for g in ("identity", "look", "contact", "home", "intros", "admissions", "announce", "records", "seo")]
        paths += [f"/admin/{s}" for s in ("pages", "news", "staff", "faqs", "downloads", "features", "testimonials", "menu", "gallery", "videos", "inbox", "admins", "security", "password", "calls", "records")]
        paths += ["/admin/comm", "/admin/comm/messages", "/admin/comm/messages/new", "/admin/comm/calls",
                  "/admin/comm/meetings/new", "/admin/comm/classes", "/admin/comm/classes/new",
                  "/admin/comm/live", "/admin/comm/live/new", "/admin/comm/media", "/admin/comm/media/new",
                  "/admin/comm/history", "/admin/comm/settings", "/admin/comm/settings/accounts"]
        paths += ["/admin/magazine", "/admin/magazine/new"]
        paths += [f"/admin/{s}/new" for s in ("pages", "news", "staff", "faqs", "downloads", "features", "testimonials", "menu", "videos")]
        paths += [f"/admin/records/{s}" for s in ("classes", "subjects", "assignments", "terms", "components", "grades", "students", "register", "scores", "reports")]
        paths += [f"/admin/records/{s}/new" for s in ("classes", "subjects", "assignments", "terms", "components", "grades", "students")]
        for p in paths:
            self.assertEqual(self.admin.get(p).status_code, 200, p)

    # ---------- name, logo, colours, fonts ----------
    def test_identity_and_theme_change_the_whole_site(self):
        r = self.settings("identity", school_name="Hope Academy", short_name="Hope", motto="Light and learning",
                          logo=(io.BytesIO(png()), "logo.png"))
        self.assertIn(b"Saved", r.data)
        r = self.settings("look", color_primary="#006400", color_accent="#ffa500", font_style="serif")
        self.assertIn(b"Saved", r.data)
        home = self.visitor.get("/").data.decode()
        for needle in ("Hope Academy", "Light and learning", "/uploads/branding/", "--primary:#006400", "--accent:#ffa500", "Georgia"):
            self.assertIn(needle, home)
        self.assertNotIn("Cherith", home)
        for page in ("/about", "/contact", "/news", "/staff", "/admin/login"):
            self.assertIn("Hope Academy", self.visitor.get(page).data.decode(), page)
        logo_url = re.search(r'/uploads/branding/[0-9a-f]+\.png', home).group(0)
        logo = self.visitor.get(logo_url)
        try:
            self.assertEqual(logo.status_code, 200)
        finally:
            logo.close()
        # replacing the logo deletes the old file
        old = Path(self.dir, "uploads", logo_url.removeprefix("/uploads/"))
        self.assertTrue(old.exists())
        self.settings("identity", school_name="Hope Academy", logo=(io.BytesIO(png((0, 0, 255))), "new.png"))
        self.assertFalse(old.exists())
        # removing the logo works
        self.settings("identity", school_name="Hope Academy", remove_logo="1")
        self.assertNotIn("/uploads/branding/", self.visitor.get("/").data.decode())

    def test_validation(self):
        self.assertIn(b"This field is required", self.settings("identity", school_name="").data)
        self.assertIn(b"Choose a colour", self.settings("look", color_primary="red", color_accent="#ffffff", font_style="sans").data)
        self.assertIn(b"not a valid image", self.settings("identity", school_name="X", logo=(io.BytesIO(b"nope"), "a.png")).data)
        self.assertIn(b"embed link", self.settings("contact", map_embed="https://evil.example/x").data)
        self.assertIn(b"Start the link with", self.settings("announce", announcement_link="javascript:alert(1)").data)
        self.assertIn("Cherith Schools", self.visitor.get("/").data.decode())  # nothing was half-saved

    def test_background_and_surface_colours_are_changeable(self):
        home = self.visitor.get("/").data.decode()
        self.assertIn("--bg:#ffe3ee", home)                      # the default soft tint for section bands
        self.assertIn("--surface:#fff2f8", home)                 # the default form and sidebar colour
        self.assertIn("Saved", self.settings("look", color_primary="#1b3a6b", color_accent="#c24d7b", color_background="#fdf3e1", color_surface="#fffaf0", font_style="elegant", show_topbar="1").data.decode())
        home = self.visitor.get("/").data.decode()
        self.assertIn("--bg:#fdf3e1", home)
        self.assertIn("--surface:#fffaf0", home)
        self.assertIn(b"Choose a colour", self.settings("look", color_primary="#1b3a6b", color_accent="#c24d7b", color_background="white", color_surface="#ffffff", font_style="elegant").data)

    def test_public_header_is_white_and_offers_an_apply_button(self):
        home = self.visitor.get("/").data.decode()
        self.assertIn('<header class="top">', home)
        self.assertIn('class="navapply"', home)
        self.assertIn('href="/admissions" class="navapply"', home)
        css = Path(__file__).resolve().parent.parent.joinpath("schoolsite", "static", "css", "site.css").read_text()
        self.assertIn("header.top{background:#fff", css)
        self.assertIn("position:sticky", css)
        self.assertIn("nav.main a.navapply{background:var(--accent)", css)

    def test_home_leads_with_a_brand_hero_then_school_life(self):
        self.admin.upload("/admin/banners/new", {"image": (io.BytesIO(png(size=(2000, 900))), "day.png"),
                                                 "title": "Sports day", "published": "1"})
        home = self.visitor.get("/").data.decode()
        self.assertIn('class="hero brandhero"', home)
        self.assertIn('class="hero-crest"', home)
        self.assertIn("data-schoollife", home)
        self.assertLess(home.index('class="hero brandhero"'), home.index("data-schoollife"))
        css = Path(__file__).resolve().parent.parent.joinpath("schoolsite", "static", "css", "site.css").read_text()
        self.assertIn(".hero.brandhero{", css)
        self.assertIn("radial-gradient", css)
        self.assertIn("var(--primary-deep)", css)

    def test_inner_pages_have_a_navy_heading_band_and_a_quick_contact_rail(self):
        page = self.visitor.get("/about").data.decode()
        for needle in ('class="pagehead"', 'class="crumbs"', 'class="pagegrid"', 'class="rail"'):
            self.assertIn(needle, page)
        self.assertIn('class="pagegrid"', self.visitor.get("/faq").data.decode())
        css = Path(__file__).resolve().parent.parent.joinpath("schoolsite", "static", "css", "site.css").read_text()
        self.assertIn(".pagehead{background:linear-gradient(135deg,var(--primary-deep),var(--primary))", css)
        self.assertIn(".rail{position:sticky", css)

    # ---------- contact, social, banner, maintenance ----------
    def test_contact_social_announcement_and_maintenance(self):
        self.settings("contact", address="12 School Road", phone="0803 000 0000", email="hi@school.test", whatsapp="+234 803 000 0000",
                      facebook="https://facebook.com/school", hours="Mon-Fri",
                      map_embed='<iframe src="https://www.google.com/maps/embed?pb=abc" width="600"></iframe>', contact_intro="Say hello")
        page = self.visitor.get("/contact").data.decode()
        for needle in ("12 School Road", "0803 000 0000", "hi@school.test", "wa.me/2348030000000", "google.com/maps/embed?pb=abc", "Say hello"):
            self.assertIn(needle, page)
        self.assertIn("facebook.com/school", self.visitor.get("/").data.decode())
        self.settings("announce", announcement_on="1", announcement_text="School resumes Monday", announcement_link="/news")
        self.assertIn("School resumes Monday", self.visitor.get("/about").data.decode())
        self.settings("announce", maintenance_on="1", maintenance_text="Back soon!")
        r = self.visitor.get("/about")
        self.assertEqual(r.status_code, 503)
        self.assertIn(b"Back soon!", r.data)
        self.assertEqual(self.admin.get("/about").status_code, 200)          # admin still sees the site
        self.assertEqual(self.visitor.get("/admin/login").status_code, 200)  # and can log in
        self.settings("announce", announcement_on="0", maintenance_on="0")
        self.assertEqual(self.visitor.get("/about").status_code, 200)

    # ---------- home page controls ----------
    def test_home_page_controls(self):
        self.admin.post("/admin/features/new", {"icon": "", "title": "Qualified teachers", "text": "Experienced and caring.", "sort": "1"})
        self.settings("home", hero_title="Where children flourish", hero_subtitle="Come and see", hero_btn1_text="Apply", hero_btn1_url="/admissions",
                      stat1_value="450+", stat1_label="Students", stat2_value="30", stat2_label="Teachers", welcome_title="Hello", welcome_text="We **love** learning",
                      show_features="1", features_title="Why us", show_news="1", show_testimonials="1", show_cta="1", cta_title="Join now",
                      head_name="Mrs Obi", head_title="Principal", head_message="Welcome, everyone.")
        home = self.visitor.get("/").data.decode()
        for needle in ("Where children flourish", "Come and see", "450+", "Students", "<strong>love</strong>", "Why us", "Join now", "Mrs Obi", "Welcome, everyone."):
            self.assertIn(needle, home)
        self.settings("home", show_features="0", show_cta="0", hero_title="", welcome_text="")
        home = self.visitor.get("/").data.decode()
        self.assertNotIn("Why us", home)
        self.assertNotIn("Join now", home)
        self.assertIn("Welcome to Cherith Schools", home)
        self.admin.upload("/admin/banners/new", {"image": (io.BytesIO(png(size=(2400, 900))), "b.png"), "title": "Open day", "published": "1"})
        self.assertIn("/uploads/banners/", self.visitor.get("/").data.decode())

    # ---------- pages, menu, rich text ----------
    def test_pages_menu_and_rich_text_safety(self):
        body = "## History\nWe began in **1990**.\n\n- one\n- two\n\n<script>alert(1)</script>\n\n[Click](javascript:alert(1)) and [ok](https://example.com)"
        self.admin.post("/admin/pages/new", {"title": "Our History", "slug": "our-history", "body": body, "published": "1", "add_to_menu": "1"})
        page = self.visitor.get("/p/our-history").data.decode()
        self.assertIn("<h2>History</h2>", page)
        self.assertIn("<strong>1990</strong>", page)
        self.assertIn("<li>two</li>", page)
        self.assertNotIn("<script>alert", page)
        self.assertNotIn('href="javascript', page)
        self.assertIn('href="https://example.com"', page)
        self.assertIn('href="/p/our-history"', self.visitor.get("/").data.decode())   # added to the menu
        # a bad address is refused; a built-in page cannot be deleted
        self.assertIn(b"lowercase letters", self.admin.post("/admin/pages/new", {"title": "X", "slug": "Bad Slug!", "published": "1"}).data)
        self.assertIn(b"cannot be deleted", self.admin.post("/admin/pages/1/delete").data)
        # editing the built-in About page changes the public About page
        self.admin.post("/admin/pages/1/edit", {"title": "About us", "slug": "about", "body": "Brand new about text", "published": "1"})
        self.assertIn("Brand new about text", self.visitor.get("/about").data.decode())
        # hide a menu item, add an external link
        self.admin.post("/admin/menu/new", {"label": "Our blog", "url": "https://blog.example.com", "sort": "99", "visible": "1"})
        nav = self.visitor.get("/").data.decode()
        self.assertIn("Our blog", nav)
        self.admin.post("/admin/menu/4/edit", {"label": "Admissions", "url": "/admissions", "sort": "4"})  # visible unticked
        self.assertNotIn('href="/admissions" >Admissions', self.visitor.get("/about").data.decode().split("<main")[0])

    # ---------- news, events, staff, faq, downloads ----------
    def test_news_events_staff_faq_downloads(self):
        self.admin.upload("/admin/news/new", {"title": "Sports Day", "summary": "Fun", "body": "Come along", "is_event": "1", "event_date": "2099-12-01",
                                              "event_time": "10 am", "location": "Field", "published": "1", "image": (io.BytesIO(png()), "p.png")})
        self.admin.post("/admin/news/new", {"title": "Hidden post", "body": "x"})  # published unticked
        self.admin.post("/admin/news/new", {"title": "Old Fair", "body": "x", "is_event": "1", "event_date": "2001-05-05", "published": "1"})
        self.assertIn("Sports Day", self.visitor.get("/news").data.decode())
        self.assertNotIn("Hidden post", self.visitor.get("/news").data.decode())
        ev = self.visitor.get("/events").data.decode()
        self.assertIn("Sports Day", ev)
        self.assertIn("Old Fair", ev)
        self.assertEqual(self.visitor.get("/news/2").status_code, 404)
        self.admin.upload("/admin/staff/new", {"name": "Mr Bello", "role": "Principal", "sort": "1", "photo": (io.BytesIO(png()), "s.png")})
        self.assertIn("Mr Bello", self.visitor.get("/staff").data.decode())
        self.admin.post("/admin/faqs/new", {"question": "Uniform?", "answer": "Blue and white.", "sort": "5", "published": "1"})
        self.assertIn("Blue and white.", self.visitor.get("/faq").data.decode())
        self.admin.upload("/admin/downloads/new", {"title": "Prospectus", "published": "1", "filename": (io.BytesIO(b"%PDF-1.4 test"), "Prospectus 2026.pdf")})
        r = self.visitor.get("/downloads")
        url = re.search(r'/uploads/documents/[^"]+\.pdf', r.data.decode()).group(0)
        got = self.visitor.get(url)
        try:
            self.assertEqual(got.status_code, 200)
            self.assertIn("attachment", got.headers["Content-Disposition"])
        finally:
            got.close()
        bad = self.admin.upload("/admin/downloads/new", {"title": "Bad", "published": "1", "filename": (io.BytesIO(b"MZ"), "virus.exe")})
        self.assertIn(b"Allowed documents", bad.data)
        self.admin.post("/admin/downloads/1/delete")
        self.assertFalse(list(Path(self.dir, "uploads", "documents").glob("*")))   # file removed with its record

    # ---------- gallery ----------
    def test_gallery(self):
        self.admin.upload("/admin/gallery", {"photos": [(io.BytesIO(png()), "a.png"), (io.BytesIO(png((0, 255, 0))), "b.png")], "album": "Sports Day"})
        self.admin.upload("/admin/gallery", {"photos": (io.BytesIO(png()), "c.png"), "title": "Assembly", "album": "Assembly"})
        page = self.visitor.get("/gallery").data.decode()
        self.assertEqual(page.count("<figure>"), 3)
        self.assertIn('class="photobtn"', page)
        self.assertIn("data-lightbox", page)
        self.assertIn('data-src="/uploads/gallery/', page)
        self.assertEqual(self.visitor.get("/gallery?album=Assembly").data.decode().count("<figure>"), 1)
        self.admin.post("/admin/gallery/1/edit", {"title": "Race", "album": "Sports Day"})
        self.assertIn("Race", self.visitor.get("/gallery").data.decode())
        before = len(list(Path(self.dir, "uploads", "gallery").glob("*")))
        self.admin.post("/admin/gallery/1/delete")
        self.assertEqual(len(list(Path(self.dir, "uploads", "gallery").glob("*"))), before - 1)
        self.assertIn(b"not a valid image", self.admin.upload("/admin/gallery", {"photos": (io.BytesIO(b"junk"), "x.jpg")}).data)

    def test_videos_upload_embed_publish_and_backup(self):
        self.assertNotIn(b'href="/videos"', self.visitor.get("/").data)
        self.assertIn(b"Paste a YouTube or Vimeo video link",
                      self.admin.post("/admin/videos/new", {"title": "Bad", "url": "https://evil.example/watch?v=dQw4w9WgXcQ"}).data)
        self.admin.post("/admin/videos/new", {"title": "This week at school", "url": "https://youtu.be/dQw4w9WgXcQ", "sort": "1", "published": "1"})
        self.admin.post("/admin/videos/new", {"title": "Sports day film", "url": "https://vimeo.com/123456789", "sort": "2", "published": "1"})
        page = self.visitor.get("/videos").data.decode()
        self.assertIn("This week at school", page)
        self.assertIn("https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ", page)
        self.assertIn("https://player.vimeo.com/video/123456789", page)
        self.assertIn(b'href="/videos"', self.visitor.get("/").data)
        clip = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 4096
        self.admin.upload("/admin/videos/new", {"title": "Assembly clip", "video": (io.BytesIO(clip), "clip.mp4"),
                                                "sort": "3", "published": "1"})
        self.assertIn("<video", self.visitor.get("/videos").data.decode())
        with sqlite3.connect(Path(self.dir, "site.db")) as c:
            upid, source = c.execute("SELECT id, source FROM videos WHERE title='Assembly clip'").fetchone()
            embed_id = c.execute("SELECT id FROM videos WHERE title='This week at school'").fetchone()[0]
        uploaded = Path(self.dir, "uploads", source)
        self.assertTrue(uploaded.exists())
        ranged = self.visitor.c.get("/uploads/" + source, headers={"Range": "bytes=0-3"})
        self.assertEqual(ranged.status_code, 206)
        self.assertEqual(ranged.headers["Content-Range"], f"bytes 0-3/{len(clip)}")
        ranged.close()
        with self.app.app_context():
            self.assertTrue(operations.backup_bytes().startswith(b"PK"))
        self.admin.post(f"/admin/videos/{embed_id}/edit", {"title": "This week at school", "description": "", "sort": "1"})
        self.assertNotIn("This week at school", self.visitor.get("/videos").data.decode())
        self.admin.post(f"/admin/videos/{upid}/delete")
        self.assertFalse(uploaded.exists())
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM videos"), 2)

    # ---------- forms, inbox, CSV ----------
    def test_applications_messages_and_inbox(self):
        self.settings("admissions", accept_applications="1", admissions_open="1", admission_classes="Primary 1\nPrimary 2", admissions_thanks="Thanks, we got it!",
                      admissions_intro="## Steps\n\nCall us.")
        page = self.visitor.get("/admissions").data.decode()
        self.assertIn("Primary 2", page)
        self.assertIn("Call us.", page)
        r = self.visitor.post("/admissions", {"child_name": "=cmd|' /C calc'!A0", "date_of_birth": "2018-01-02", "class_applying": "Primary 1", "parent_name": "Mr T", "phone": "08010000000"})
        self.assertIn(b"Thanks, we got it!", r.data)
        self.assertIn(b"Choose one of the options", self.visitor.post("/admissions", {"child_name": "A", "date_of_birth": "2018-01-02", "class_applying": "PhD", "parent_name": "B", "phone": "1"}).data)
        self.assertIn(b"This field is required", self.visitor.post("/contact", {"name": "", "message": ""}).data)
        self.assertIn(b"Your message has been sent", self.visitor.post("/contact", {"name": "Parent", "message": "<b>Hello</b> school", "email": "parent@school.test"}).data)
        self.visitor.post("/contact", {"name": "Bot", "message": "spam", "website": "http://spam"})   # honeypot
        inbox = self.admin.get("/admin/inbox").data.decode()
        self.assertIn("Mr T", inbox)
        self.assertIn("&lt;b&gt;Hello&lt;/b&gt; school", inbox)   # escaped, not run
        self.assertNotIn("Bot", inbox)
        self.admin.post("/admin/applications/1/status", {"status": "admitted"})
        self.assertIn('value="admitted" selected', self.admin.get("/admin/inbox").data.decode())
        csv_text = self.admin.get("/admin/export/applications.csv").data.decode()
        self.assertIn("'=cmd", csv_text)    # spreadsheet formula injection neutralised
        self.assertEqual(self.admin.get("/admin/export/messages.csv").status_code, 200)
        self.admin.post("/admin/inbox/messages/1/done")
        self.admin.post("/admin/inbox/applications/1/delete")
        self.assertNotIn("Mr T", self.admin.get("/admin/inbox").data.decode())

    def test_submitting_a_form_shows_a_confirmation_page(self):
        self.settings("admissions", accept_applications="1", admissions_open="1", admission_classes="Primary 1", admissions_thanks="Thank you. We have your form.",
                      admissions_next="Please wait for feedback from the school.")
        self.assertEqual(self.visitor.get("/admissions/thanks", follow=False).status_code, 302)   # cannot open the page without applying
        r = self.visitor.post("/admissions", {"child_name": "Tom", "date_of_birth": "2018-01-02", "class_applying": "Primary 1", "parent_name": "Mr T", "phone": "08010000000"}, follow=False)
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith("/admissions/thanks"))
        page = self.visitor.get("/admissions/thanks")
        self.assertEqual(page.request.path, "/admissions/thanks")
        text = page.data.decode()
        self.assertIn("Thank you. We have your form.", text)
        self.assertIn("APP-0001", text)
        self.assertIn("Please wait for feedback from the school.", text)
        self.assertIn("Submit another application", text)
        self.assertEqual(self.visitor.get("/contact/thanks", follow=False).status_code, 302)         # wrong kind of form
        self.visitor.post("/contact", {"name": "P", "message": "hi", "email": "parent@school.test"})
        self.assertIn("Your message has been sent", self.visitor.get("/contact/thanks").data.decode())
        bad = self.visitor.post("/admissions", {"child_name": "", "date_of_birth": "x", "class_applying": "Primary 1", "parent_name": "", "phone": ""}, follow=False)
        self.assertEqual(bad.status_code, 200)                                                        # stays on the form with the errors
        self.assertIn("required", self.visitor.get("/admissions").data.decode())                      # browser also stops empty fields

    def test_only_pictures_added_by_the_admin_appear(self):
        home = self.visitor.get("/").data.decode()
        self.assertNotIn("<img", home)                      # a brand-new site shows no pictures at all
        self.assertNotIn("data-schoollife", home)
        self.assertNotIn("rel=\"icon\"", home)
        self.assertEqual(self.visitor.get("/static/img/art/hero.jpg", follow=False).status_code, 404)
        self.assertEqual(self.visitor.get("/favicon.ico", follow=False).status_code, 204)
        for page in ("/about", "/news", "/gallery", "/staff", "/contact", "/admissions", "/faq"):
            self.assertNotIn("<img", self.visitor.get(page).data.decode(), page)
        self.admin.upload("/admin/banners/new", {"image": (io.BytesIO(png(size=(1600, 900))), "school.png"), "published": "1"})
        home = self.visitor.get("/").data.decode()
        self.assertIn("data-schoollife", home)              # the admin's own picture now appears
        self.assertEqual(home.count("<img"), 1)
        self.admin.upload("/admin/settings/identity", {"school_name": "Hope", "logo": (io.BytesIO(png()), "l.png")})
        self.assertEqual(self.visitor.get("/favicon.ico", follow=False).status_code, 302)

    def test_banners_are_controlled_by_the_admin(self):
        self.assertIn(b"Nothing appears until you add one", self.admin.get("/admin/banners").data)
        self.assertIn(b"Please choose a file", self.admin.upload("/admin/banners/new", {"title": "No picture", "published": "1"}).data)   # a picture is required
        self.admin.upload("/admin/banners/new", {"image": (io.BytesIO(png(size=(2000, 800))), "one.png"), "title": "Admissions", "subtitle": "Apply now",
                                                 "button_text": "Apply", "button_url": "/admissions", "sort": "1", "published": "1"})
        self.admin.upload("/admin/banners/new", {"image": (io.BytesIO(png((0, 90, 160), (2000, 800))), "two.png"), "title": "Sports day", "sort": "2", "published": "1"})
        self.admin.upload("/admin/banners/new", {"image": (io.BytesIO(png((9, 9, 9), (2000, 800))), "three.png"), "title": "Hidden one", "sort": "3"})   # not published
        home = self.visitor.get("/").data.decode()
        self.assertIn("data-schoollife", home)
        self.assertEqual(home.count('class="slife-item"'), 2)   # two published pictures, all shown at once
        self.assertIn("Admissions", home)
        self.assertIn("Sports day", home)
        self.assertNotIn("Hidden one", home)
        self.assertLess(home.index("Admissions"), home.index("Sports day"))
        self.admin.post("/admin/banners/2/delete")
        home = self.visitor.get("/").data.decode()
        self.assertEqual(home.count('class="slife-item"'), 1)
        self.assertEqual(len(list(Path(self.dir, "uploads", "banners").glob("*"))), 2)   # the deleted banner's file is gone

    def test_a_new_site_contains_no_invented_content(self):
        dash = self.admin.get("/admin").data.decode()                      # looked at before any visitor arrives
        self.assertIn("<strong>0</strong><span>new applications</span>", dash)
        self.assertIn("<strong>0</strong><span>new messages</span>", dash)
        self.assertIn("<strong>0</strong><span>visits today</span>", dash)
        self.assertIn("<strong>0</strong><span>visits in 7 days</span>", dash)
        for table in ("news", "staff", "gallery", "faqs", "features", "testimonials", "downloads", "banners", "applications", "messages", "visits"):
            self.assertEqual(self.scalar(f"SELECT COUNT(*) FROM {table}"), 0, table)
        invented = ["Learning, character", "Why families", "What parents say", "Ready to join", "Admissions are open", "Qualified teachers",
                    "450", "98%", "Mon", "Nursery", "Primary 1", "Thank you for visiting", "Mrs.", "Principal", "info@", "0800", "example"]
        for page in ("/", "/about", "/academics", "/admissions", "/news", "/events", "/gallery", "/staff", "/faq", "/downloads", "/contact"):
            html = self.visitor.get(page).data.decode()
            body = html.split("<main", 1)[1].split("</footer>")[0]
            for word in invented:
                self.assertNotIn(word, body, f"{word!r} found on {page}")
        self.assertIn("This page has not been written yet", self.visitor.get("/about").data.decode())
        self.assertIn("<strong>12</strong><span>visits today</span>", self.admin.get("/admin").data.decode())   # only the real visits just made are counted

    def test_visit_counter_can_be_reset_before_launch(self):
        self.visitor.get("/"); self.visitor.get("/about")
        self.assertIn("<strong>2</strong><span>visits today</span>", self.admin.get("/admin").data.decode())
        self.visitor.post("/contact", {"name": "P", "message": "hello", "email": "parent@school.test"})
        self.assertIn(b"set back to zero", self.admin.post("/admin/reset-visits").data)
        dash = self.admin.get("/admin").data.decode()
        self.assertIn("<strong>0</strong><span>visits today</span>", dash)
        self.assertIn("<strong>0</strong><span>visits in 7 days</span>", dash)
        self.assertIn("<strong>1</strong><span>new message</span>", dash)          # real messages are untouched
        self.assertEqual(self.visitor.post("/admin/reset-visits", follow=False).status_code, 302)   # visitors cannot reset it
        self.assertIn("<strong>1</strong><span>new message</span>", self.admin.get("/admin").data.decode())

    def test_nothing_in_the_project_mentions_how_it_was_built(self):
        root = Path(__file__).resolve().parent.parent
        words = re.compile(r"claude|anthropic|chatgpt|openai|\bAI\b|artificial intelligence|language model|generated by", re.I)
        for p in root.rglob("*"):
            if p.is_file() and p.suffix in (".py", ".html", ".css", ".js", ".md", ".txt") and "tests" not in p.parts and p.name != "README.md" or p.name == "README.md":
                hit = words.search(p.read_text(encoding="utf-8", errors="ignore"))
                self.assertIsNone(hit, f"{p.relative_to(root)}: {hit.group(0) if hit else ''}")
        self.assertEqual(self.visitor.get("/", follow=False).headers["Server"], "web")

    def test_public_forms_are_rate_limited(self):
        for i in range(6):
            self.visitor.post("/contact", {"name": f"P{i}", "message": "hi", "email": "parent@school.test"})
        self.assertIn(b"Too many submissions", self.visitor.post("/contact", {"name": "P7", "message": "hi", "email": "parent@school.test"}).data)

    # ---------- admins, password, backup, dashboard, SEO ----------
    def test_admin_accounts_backup_dashboard_seo(self):
        self.admin.post("/admin/admins", {"username": "second", "password": "another123"})
        self.assertIn("second", self.admin.get("/admin/admins").data.decode())
        self.assertIn(b"can", self.admin.post("/admin/admins/1/delete").data)          # cannot delete yourself
        self.assertIn("boss", self.admin.get("/admin/admins").data.decode())
        self.assertIn(b"Password changed", self.admin.post("/admin/password", {"old": "secret123", "new": "brandnew99", "new2": "brandnew99"}).data)
        other = Browser(self.app)
        self.assertIn(b"Dashboard", other.post("/admin/login", {"username": "boss", "password": "brandnew99"}).data)
        self.admin.upload("/admin/gallery", {"photos": (io.BytesIO(png()), "a.png")})
        z = self.admin.get("/admin/backup")
        self.assertEqual(z.headers["Content-Type"], "application/zip")
        names = zipfile.ZipFile(io.BytesIO(z.data)).namelist()
        self.assertIn("site.db", names)
        self.assertTrue(any(n.startswith("uploads/gallery/") for n in names))
        self.visitor.get("/")
        self.assertIn("visits today", self.admin.get("/admin").data.decode())
        self.admin.post("/admin/news/new", {"title": "Open Day", "body": "x", "published": "1"})
        self.admin.post("/admin/pages/new", {"title": "Facilities", "slug": "facilities", "published": "1"})
        sm = self.visitor.get("/sitemap.xml").data.decode()
        self.assertIn("/news/1", sm)
        self.assertIn("/p/facilities", sm)
        self.assertIn("Disallow: /admin", self.visitor.get("/robots.txt").data.decode())
        self.settings("seo", meta_description="A great school", portal_url="https://results.example.com", portal_label="Check results", footer_text="Bye")
        home = self.visitor.get("/").data.decode()
        self.assertIn('content="A great school"', home)
        self.assertIn("Check results", home)
        self.assertIn("results.example.com", home)

    # ---------- security ----------
    def test_security(self):
        self.assertEqual(self.app.test_client().post("/contact", data={"name": "x", "message": "y"}).status_code, 400)   # no CSRF token
        for path in ("/admin", "/admin/settings/identity", "/admin/news", "/admin/backup", "/admin/inbox"):
            r = self.visitor.get(path, follow=False)
            self.assertEqual(r.status_code, 302, path)
            self.assertIn("/admin/login", r.headers["Location"])
        self.assertEqual(self.visitor.post("/admin/settings/identity", {"school_name": "Hacked"}, follow=False).status_code, 302)
        self.assertIn("Cherith Schools", self.visitor.get("/").data.decode())
        for p in ("/uploads/../site.db", "/uploads/..%2fsite.db", "/uploads/%2e%2e/secret.key"):
            self.assertEqual(self.visitor.get(p, follow=False).status_code, 404, p)
        h = self.visitor.get("/").headers
        self.assertEqual(h["X-Content-Type-Options"], "nosniff")
        self.assertIn("script-src 'self'", h["Content-Security-Policy"])
        self.assertEqual(h["X-Frame-Options"], "SAMEORIGIN")
        guesser = Browser(self.app)
        for _ in range(6):
            guesser.post("/admin/login", {"username": "boss", "password": "wrong"})
        self.assertIn(b"Too many wrong attempts", guesser.post("/admin/login", {"username": "boss", "password": "secret123"}).data)
        self.assertNotIn(b"secret123", Path(self.dir, "site.db").read_bytes())      # passwords are stored hashed
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM admins"), 1)

    def test_restart_after_all_menu_items_are_deleted(self):
        with self.app.app_context():
            db.execute("DELETE FROM menu_items")
        again = create_app(self.dir)                       # used to hit a duplicate built-in page and fail to start
        with again.app_context():
            self.assertEqual(db.one("SELECT COUNT(*) FROM menu_items")[0], 11)
            self.assertEqual(db.one("SELECT COUNT(*) FROM pages")[0], 2)

    def test_phone_photos_are_turned_upright(self):
        def phone_jpeg(size=(80, 40)):
            b = io.BytesIO()
            img = Image.new("RGB", size, (200, 30, 40))
            exif = Image.Exif()
            exif[274] = 6                                  # orientation: rotate 90 degrees
            img.save(b, "JPEG", exif=exif)
            return b.getvalue()

        self.admin.upload("/admin/gallery", {"photos": (io.BytesIO(phone_jpeg()), "phone.jpg")})
        saved = next(Path(self.dir, "uploads", "gallery").glob("*.jpg"))
        with Image.open(saved) as img:
            self.assertEqual(img.size, (40, 80))

    def test_proxy_headers_are_trusted_when_enabled(self):
        os.environ["SCHOOL_TRUST_PROXY"] = "1"
        try:
            app = create_app(tempfile.mkdtemp())
        finally:
            os.environ.pop("SCHOOL_TRUST_PROXY", None)
        c = app.test_client()
        site = c.get("/sitemap.xml", headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "school.example"})
        self.assertIn("https://school.example/", site.data.decode())

    def test_every_visit_shows_the_logo_loading_beat(self):
        html = self.visitor.get("/").data.decode()
        self.assertIn('id="pageloader"', html)
        self.assertIn("Loading Cherith Schools", html)
        self.assertIn("loader-mark", html)  # letter mark until a logo is uploaded
        returning = self.app.test_client()
        returning.set_cookie("school_loaded", "1")
        self.assertIn('id="pageloader"', returning.get("/").data.decode())
        # with a logo, the splash shows the school logo itself, centred
        self.settings("identity", school_name="Cherith Schools", logo=(io.BytesIO(png()), "logo.png"))
        self.assertRegex(self.visitor.get("/").data.decode(), r'<div class="loader-inner">\s*<img src="/uploads/branding/')
        # entering the admin counts too: its pages replace the body block
        self.assertIn('id="pageloader"', self.visitor.get("/admin/login").data.decode())


if __name__ == "__main__":
    unittest.main()
