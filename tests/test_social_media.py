import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from schoolsite import create_app, db, presence, security
from tests.test_site import Browser


def png(color=(40, 120, 90), size=(200, 160)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


class SocialMediaCase(unittest.TestCase):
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

    def approved_pupil(self, name, class_id, admission, dob="2010-05-06"):
        self.owner.post("/admin/records/students/new",
                        {"admission_no": admission, "name": name, "gender": "Female",
                         "date_of_birth": dob, "class_id": str(class_id),
                         "guardian_name": "Mrs " + name.split()[0], "guardian_phone": "0803 000 0000"})
        browser = Browser(self.app, "/student/signup")
        browser.post("/student/signup", {"name": name, "class_id": str(class_id), "date_of_birth": dob,
                                         "password": "pupilpass123", "confirm": "pupilpass123"})
        account = self.scalar("SELECT id FROM comm_accounts WHERE display_name=? ORDER BY id DESC", (name,))
        self.owner.post(f"/admin/records/signups/{account}/approve", {})
        return account

    def pupil(self, name, password="pupilpass123"):
        browser = Browser(self.app, "/student/login")
        browser.post("/student/login", {"name": name, "password": password})
        return browser

    def test_photo_posts_stay_off_until_the_owner_allows_them(self):
        account = self.approved_pupil("Ada Obi", self.class_a, "A-1")
        browser = self.pupil("Ada Obi")
        browser.upload("/social/post", {"body": "Hello school",
                                        "photo": (io.BytesIO(png()), "a.png")})
        self.assertIsNone(self.scalar("SELECT photo FROM social_posts WHERE author_id=?", (account,)))

    def test_owner_switch_allows_a_photo_post(self):
        account = self.approved_pupil("Ada Obi", self.class_a, "A-1")
        self.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('social_photos','1')")
        browser = self.pupil("Ada Obi")
        browser.upload("/social/post", {"body": "Sports day",
                                        "photo": (io.BytesIO(png()), "a.png")})
        photo = self.scalar("SELECT photo FROM social_posts WHERE author_id=?", (account,))
        self.assertTrue(photo and photo.startswith("social/"))
        self.assertIn("/uploads/" + photo, browser.get("/student").data.decode())

    def test_stories_need_the_owner_switch(self):
        self.approved_pupil("Ada Obi", self.class_a, "A-1")
        browser = self.pupil("Ada Obi")
        response = browser.upload("/student/stories", {"photo": (io.BytesIO(png()), "s.png"),
                                                       "caption": "Hi"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM social_stories"), 0)

    def test_story_shows_on_the_feed_for_a_day(self):
        self.approved_pupil("Ada Obi", self.class_a, "A-1")
        self.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('social_stories','1')")
        browser = self.pupil("Ada Obi")
        browser.upload("/student/stories", {"photo": (io.BytesIO(png()), "s.png"),
                                            "caption": "Morning assembly"})
        story = self.scalar("SELECT id FROM social_stories ORDER BY id DESC")
        self.assertIsNotNone(story)
        self.assertIn("Stories", browser.get("/student").data.decode())
        page = browser.get(f"/student/story/{story}")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Morning assembly", page.data.decode())
        self.execute("UPDATE social_stories SET expires=datetime('now','-1 day') WHERE id=?", (story,))
        self.assertEqual(browser.get(f"/student/story/{story}").status_code, 404)


if __name__ == "__main__":
    unittest.main()
