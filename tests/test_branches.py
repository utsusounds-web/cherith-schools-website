import tempfile
import unittest
from pathlib import Path

from schoolsite import create_app, db, security
from tests.test_site import Browser


class BranchCase(unittest.TestCase):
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

    def branch(self, name, published="1", main=None, **fields):
        data = {"name": name, "published": published, **fields}
        if main is not None:
            data["is_main"] = main
        self.admin.post("/admin/branches/new", data)
        return self.scalar("SELECT id FROM branches WHERE name=?", (name,))

    # ---------- the public campus directory ----------
    def test_a_school_with_two_branches_gets_a_campus_page_and_menu_link(self):
        self.branch("Main Campus", short_name="Main", address="12 Allen Avenue, Ikeja",
                    phone="0803 111 2222", email="main@example.com", hours="Mon–Fri, 8am–4pm",
                    main="1", sort="1")
        self.branch("Ajah Campus", address="5 Lekki Road, Ajah", phone="0803 333 4444", sort="2")
        page = self.visitor.get("/branches").data.decode()
        self.assertIn("Main Campus", page)
        self.assertIn("Ajah Campus", page)
        self.assertIn("12 Allen Avenue, Ikeja", page)
        self.assertIn("0803 333 4444", page)
        self.assertIn("Main campus", page)
        home = self.visitor.get("/").data.decode()
        self.assertIn('href="/branches"', home)
        self.assertIn(">Branches<", home)
        self.assertIn("Our branches", home)
        self.assertEqual(self.scalar("PRAGMA user_version"), 11)

    def test_a_hidden_branch_never_reaches_the_website(self):
        self.branch("Hidden Campus", published="")
        self.branch("Main Campus", main="1")
        page = self.visitor.get("/branches").data.decode()
        self.assertIn("Main Campus", page)
        self.assertNotIn("Hidden Campus", page)
        home = self.visitor.get("/").data.decode()
        self.assertNotIn("Hidden Campus", home)
        self.assertIn("Our branches", home)
        self.assertNotIn(">Branches<", home)

    def test_the_main_branch_address_replaces_the_topbar_location(self):
        self.branch("Main Campus", address="12 Allen Avenue, Ikeja", main="1")
        home = self.visitor.get("/").data.decode()
        self.assertIn("12 Allen Avenue, Ikeja", home)

    # ---------- records follow the branch ----------
    def test_a_class_belongs_to_a_branch_and_survives_its_removal(self):
        bid = self.branch("Main Campus")
        self.admin.post("/admin/records/classes/new", {"name": "JSS 1", "sort": "1", "branch_id": str(bid)})
        cid = self.scalar("SELECT id FROM classes WHERE name='JSS 1'")
        self.assertEqual(self.scalar("SELECT branch_id FROM classes WHERE id=?", (cid,)), bid)
        listing = self.admin.get("/admin/records/classes").data.decode()
        self.assertIn("Main Campus", listing)
        self.admin.post(f"/admin/branches/{bid}/delete")
        self.assertEqual(self.scalar("SELECT branch_id FROM classes WHERE id=?", (cid,)), None)
        self.assertIsNotNone(cid)

    # ---------- admissions ----------
    def test_applicants_can_choose_a_campus(self):
        self.branch("Main Campus", sort="1")
        self.branch("Ajah Campus", sort="2")
        page = self.visitor.get("/admissions").data.decode()
        self.assertIn('name="campus"', page)
        self.assertIn('<option value="Ajah Campus"', page)
        self.visitor.post("/admissions", {"child_name": "Ada Obi", "date_of_birth": "2018-01-02",
                                          "class_applying": "Primary 1", "campus": "Ajah Campus",
                                          "parent_name": "Mrs Ada Obi", "phone": "08010000000"})
        rid = self.scalar("SELECT MAX(id) FROM applications")
        self.assertEqual(self.scalar("SELECT campus FROM applications WHERE id=?", (rid,)), "Ajah Campus")
        detail = self.admin.get(f"/admin/applications/{rid}").data.decode()
        self.assertIn("Ajah Campus", detail)
        bad = self.visitor.post("/admissions", {"child_name": "Ada Obi", "date_of_birth": "2018-01-02",
                                                "class_applying": "Primary 1", "campus": "Nowhere",
                                                "parent_name": "Mrs Ada Obi", "phone": "08010000000"})
        self.assertIn(b"Choose one of the options", bad.data)
