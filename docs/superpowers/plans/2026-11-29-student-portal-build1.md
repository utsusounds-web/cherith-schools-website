# Student Portal (Build 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let pupils create their own account with their full school name, class and date of birth, have their form teacher approve it, then sign in to a branded pupil-only portal with announcements, timetable, class resources and school-wide pupil chat.

**Architecture:** Extend the existing communication engine (comm accounts, threads, members, messages, media) rather than add a second auth system. A new `schoolsite/student.py` module owns pupil identity (name matching, signup, login, approval) and the `/student` portal; it reuses `comm.thread_access`, `comm.create_thread`, `comm.insert_message`, `comm.visible_media` and the shared CSRF/security helpers. Schema v10 adds `classes.form_teacher_id`, `comm_accounts.login_name`, `comm_accounts.approved` and seeds one `general` thread.

**Tech Stack:** Python 3, Flask 3, Jinja2, SQLite (WAL, `PRAGMA user_version` ladder), vanilla JS (`comm.js`), unittest with Flask test client.

**Spec:** `docs/superpowers/specs/2026-11-29-student-portal-build1-design.md`

## Global Constraints

- Never ship or commit live data, backups, keys (`data/secret.key`), `site.db`, uploads or real passwords; `data/` stays out of commits, zips, logs and chat; no invented credentials and no real test emails.
- Provider API keys/secrets only on the server (env or private `data/school.env`), never in the DB or frontend. No automatic recording.
- White-label branding (name, colours, email, wording) stays admin-configurable; new copy comes from settings where a label is needed.
- Tests use generated pupils only, never real student data.
- Schema changes are additive in the `db.init` ladder; next version is `10`. Do not rewrite earlier migration blocks.
- Template changes require a server restart (Flask does not auto-reload templates in this app).
- Every commit uses the repository identity flags, never a global git config change:
  `git -c user.name="utsusounds-web" -c user.email="utsusounds-web@users.noreply.github.com" commit -m "..."`
- Do not push. Pushing needs explicit user approval.
- Build 1 chat is text-only between pupils. No attachments in pupil threads, no staff members in pupil direct/general threads, no class-group chat in the pupil portal (build 2 covers teacher-led classes and assignments).
- Run tests from `cherith_website` with `PYTHONPATH="$PWD" python -m unittest ...`. The full suite takes ~14 minutes; run it in the background.

---

### Task 1: Schema v10, general room seed and portal label

**Files:**
- Modify: `schoolsite/schema.py:43-44` (classes), `schoolsite/schema.py:102-106` (comm_accounts), `schoolsite/schema.py:152` (indexes)
- Modify: `schoolsite/db.py:142` (after the v9 block)
- Modify: `schoolsite/settings.py:169`
- Test: `tests/test_student_portal.py` (create)

**Interfaces:**
- Consumes: nothing new.
- Produces: columns `classes.form_teacher_id INTEGER`, `comm_accounts.login_name TEXT`, `comm_accounts.approved INTEGER NOT NULL DEFAULT 0`; one row in `comm_threads` with `kind='general'`; setting key `student_portal_label` (default `Student portal`).

- [ ] **Step 1: Write the failing test**

Create `tests/test_student_portal.py`:

```python
import datetime
import tempfile
import unittest
from pathlib import Path

from schoolsite import comm, create_app, db, security
from tests.test_site import Browser


class StudentPortalCase(unittest.TestCase):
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
        self.class_a = self.make_class("SS1", "1")
        self.class_b = self.make_class("SS2", "2")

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

    def make_staff(self, username, role):
        self.owner.post("/admin/admins", {"username": username, "password": "securepass123", "role": role})
        return self.scalar("SELECT id FROM admins WHERE username=?", (username,))

    def make_student(self, class_id, admission_no, name, dob="2010-05-06"):
        self.owner.post("/admin/records/students/new",
                        {"admission_no": admission_no, "name": name, "gender": "Female",
                         "date_of_birth": dob, "class_id": str(class_id),
                         "guardian_name": "Mrs " + name.split()[0], "guardian_phone": "0803 000 0000"})
        return self.scalar("SELECT id FROM students WHERE admission_no=?", (admission_no,))

    def test_schema_v10_has_identity_columns_and_general_room(self):
        self.assertEqual(self.scalar("PRAGMA user_version"), 10)
        self.assertEqual(self.scalar(
            "SELECT COUNT(*) FROM pragma_table_info('comm_accounts') WHERE name IN ('login_name','approved')"), 2)
        self.assertEqual(self.scalar(
            "SELECT COUNT(*) FROM pragma_table_info('classes') WHERE name='form_teacher_id'"), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM comm_threads WHERE kind='general'"), 1)
        self.assertEqual(self.scalar("SELECT title FROM comm_threads WHERE kind='general'"), "School common room")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH="$PWD" python -m unittest tests.test_student_portal -v`
Expected: FAIL on `PRAGMA user_version` returning 9 (or on the missing columns).

- [ ] **Step 3: Apply the schema and migration**

In `schoolsite/schema.py`, change the classes table to:

```sql
CREATE TABLE IF NOT EXISTS classes(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, sort INTEGER DEFAULT 0,
  branch_id INTEGER REFERENCES branches(id) ON DELETE SET NULL,
  form_teacher_id INTEGER REFERENCES admins(id) ON DELETE SET NULL);
```

Change the comm_accounts table to:

```sql
CREATE TABLE IF NOT EXISTS comm_accounts(id INTEGER PRIMARY KEY,
  username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'parent',
  student_id INTEGER REFERENCES students(id) ON DELETE CASCADE, display_name TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1, must_change INTEGER NOT NULL DEFAULT 0,
  login_name TEXT, approved INTEGER NOT NULL DEFAULT 0,
  created TEXT DEFAULT CURRENT_TIMESTAMP, last_login TEXT);
```

Add after `comm_accounts_student` in the index block:

```sql
CREATE INDEX IF NOT EXISTS comm_accounts_login ON comm_accounts(login_name);
```

In `schoolsite/db.py`, insert after the `if version < 9:` block (after line 142):

```python
        if version < 10:
            with c:
                for table, columns in {
                    "classes": {"form_teacher_id": "INTEGER REFERENCES admins(id) ON DELETE SET NULL"},
                    "comm_accounts": {"login_name": "TEXT", "approved": "INTEGER NOT NULL DEFAULT 0"},
                }.items():
                    present = {row[1] for row in c.execute(f"PRAGMA table_info({table})")}
                    for name, definition in columns.items():
                        if name not in present:
                            c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
                c.execute("CREATE INDEX IF NOT EXISTS comm_accounts_login ON comm_accounts(login_name)")
                c.execute("UPDATE comm_accounts SET approved=1 WHERE role='student'")
                c.execute("""UPDATE comm_accounts SET login_name=lower(trim((
                                  SELECT name FROM students WHERE students.id=comm_accounts.student_id)))
                             WHERE role='student' AND (login_name IS NULL OR login_name='')""")
                c.execute("""INSERT INTO comm_threads(kind,title,created_by_kind,created_by_id,last_at)
                             SELECT 'general','School common room','staff',0,?
                             WHERE NOT EXISTS (SELECT 1 FROM comm_threads WHERE kind='general')""",
                          (datetime.datetime.now().isoformat(" ", "seconds"),))
                c.execute("PRAGMA user_version=10")
```

- [ ] **Step 4: Add the portal label setting**

In `schoolsite/settings.py`, after `comm_portal_label`:

```python
    d("student_portal_label", "comm", "Student portal name", default="Student portal", maxlength=40),
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `PYTHONPATH="$PWD" python -m unittest tests.test_student_portal -v`
Expected: PASS (1 test).

- [ ] **Step 6: Commit**

```bash
git add schoolsite/schema.py schoolsite/db.py schoolsite/settings.py tests/test_student_portal.py
git -c user.name="utsusounds-web" -c user.email="utsusounds-web@users.noreply.github.com" commit -m "feat: schema v10 for pupil accounts and the common room"
```

---

### Task 2: Student identity, signup and pending home

**Files:**
- Create: `schoolsite/student.py`
- Create: `schoolsite/templates/student/layout.html`
- Create: `schoolsite/templates/student/home.html`
- Create: `schoolsite/templates/student/signup.html`
- Modify: `schoolsite/__init__.py:133-138` (import and register)
- Test: `tests/test_student_portal.py` (append helpers and tests)

**Interfaces:**
- Consumes: Task 1 columns, `comm.ensure_class_thread`, `comm.slug_username`, `security.hash_pw`, `settings.all`.
- Produces: `student.register(app)`, `student.norm_name(text)`, `student.student_portal(required=True)`, `student.login_rows(name)`, `student.general_thread()`, `student.join_general(account_id)`, `student.create_signup(values, password, confirm)` returning `(account_id, error)`; routes `student_signup`, `student_home`, `student_logout`; templates `student/layout.html`, `student/home.html`, `student/signup.html`.

- [ ] **Step 1: Append the failing tests**

Add these helpers and tests to `StudentPortalCase` in `tests/test_student_portal.py`:

```python
    def signup(self, name, class_id, dob="2010-05-06", password="pupilpass123"):
        browser = Browser(self.app, "/student/signup")
        response = browser.post("/student/signup", {"name": name, "class_id": str(class_id),
                                                    "date_of_birth": dob, "password": password,
                                                    "confirm": password})
        return browser, response

    def account_id(self, name):
        return self.scalar("SELECT id FROM comm_accounts WHERE display_name=? ORDER BY id DESC", (name,))

    def test_signup_creates_a_pending_account_matched_by_name_class_and_dob(self):
        self.make_student(self.class_a, "A-100", "Ngozi Eze")
        browser, response = self.signup("Ngozi  Eze", self.class_a)
        page = response.data.decode()
        self.assertIn("form teacher", page)
        row = self.scalar("SELECT approved || ':' || active || ':' || login_name FROM comm_accounts "
                          "WHERE display_name='Ngozi Eze'")
        self.assertEqual(row, "0:1:ngozi eze")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM comm_members WHERE member_kind='account' "
                                     "AND member_id=?", (self.account_id("Ngozi Eze"),)), 1)

    def test_signup_refuses_a_wrong_date_of_birth(self):
        self.make_student(self.class_a, "A-100", "Ngozi Eze")
        _browser, response = self.signup("Ngozi Eze", self.class_a, dob="2011-01-01")
        self.assertIn("could not find your record", response.data.decode())
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM comm_accounts"), 0)

    def test_signup_refuses_a_second_account_for_the_same_pupil(self):
        self.make_student(self.class_a, "A-100", "Ngozi Eze")
        self.signup("Ngozi Eze", self.class_a)
        _browser, response = self.signup("Ngozi Eze", self.class_a)
        self.assertIn("already have an account", response.data.decode())
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM comm_accounts"), 1)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH="$PWD" python -m unittest tests.test_student_portal -v`
Expected: FAIL (signup URL 404 / page missing "form teacher").

- [ ] **Step 3: Create `schoolsite/student.py`**

```python
"""Pupil self-service portal: sign-up, form-teacher approval and a pupil-only social space."""
import datetime
import re
import time

from flask import (abort, flash, jsonify, redirect, render_template, request, send_file,
                   session, url_for)

from . import comm, comm_media, db, security, settings

SESSION_HOURS = comm.FAMILY_HOURS
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")


class StudentAuthRequired(Exception):
    pass


def norm_name(text):
    text = re.sub(r"[^a-z0-9 ]+", "", (text or "").casefold())
    return re.sub(r"\s+", " ", text).strip()


def student_portal(required=True):
    p = session.get("student_portal") or {}
    if not p.get("id") or time.time() - p.get("at", 0) > SESSION_HOURS * 3600:
        session.pop("student_portal", None)
        if required:
            raise StudentAuthRequired()
        return None
    row = db.one("""SELECT ca.*, s.name AS student_name, s.admission_no, s.class_id, s.date_of_birth,
                           s.active AS student_active, c.name AS class_name
                    FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                    JOIN classes c ON c.id=s.class_id
                    WHERE ca.id=? AND ca.role='student'""", (p["id"],))
    if not row or not row["active"] or not row["student_active"]:
        session.pop("student_portal", None)
        if required:
            raise StudentAuthRequired()
        return None
    return row


def login_rows(name):
    key = norm_name(name)
    sql = """SELECT ca.*, s.name AS student_name, s.admission_no, s.class_id, s.active AS student_active,
                    c.name AS class_name
             FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
             JOIN classes c ON c.id=s.class_id
             WHERE ca.role='student' AND ca.active=1 AND s.active=1 AND """
    rows = db.query(sql + "ca.login_name=?", (key,))
    if not rows:
        rows = [r for r in db.query(sql + "1=1") if norm_name(r["student_name"]) == key]
    return rows


def general_thread():
    return db.one("SELECT * FROM comm_threads WHERE kind='general' ORDER BY id LIMIT 1")


def join_general(account_id):
    thread = general_thread()
    if thread:
        db.execute("INSERT OR IGNORE INTO comm_members(thread_id,member_kind,member_id,can_post) "
                   "VALUES(?,?,?,1)", (thread["id"], "account", account_id))
    return thread


def create_signup(values, password, confirm):
    name = re.sub(r"\s+", " ", (values.get("name") or "").strip())[:120]
    try:
        class_id = int(values.get("class_id") or "")
    except (TypeError, ValueError):
        return None, "Choose your class."
    try:
        born = datetime.date.fromisoformat(values.get("date_of_birth") or "").isoformat()
    except ValueError:
        return None, "Enter your date of birth."
    if not name:
        return None, "Type your full name as it is written in school."
    if len(password) < 8 or len(password) > 128:
        return None, "Use a password of at least 8 characters."
    if password != confirm:
        return None, "The two passwords do not match."
    cls = db.one("SELECT id FROM classes WHERE id=?", (class_id,))
    if not cls:
        return None, "Choose your class."
    candidates = db.query("SELECT * FROM students WHERE active=1 AND class_id=? AND date_of_birth=?",
                          (class_id, born))
    matches = [row for row in candidates if norm_name(row["name"]) == norm_name(name)]
    if not matches:
        return None, ("We could not find your record. Check your full name, class and date of birth, "
                      "or ask the school office.")
    student = matches[0]
    if db.one("SELECT 1 FROM comm_accounts WHERE student_id=? AND role='student'", (student["id"],)):
        return None, "You already have an account. Sign in, or ask the school office to reset your password."
    username = comm.slug_username("s", student["admission_no"])
    account_id = db.execute(
        """INSERT INTO comm_accounts(username,password_hash,role,student_id,display_name,
                                     login_name,active,approved,must_change)
           VALUES(?,?,?,?,?,?,1,0,0)""",
        (username, security.hash_pw(password), "student", student["id"], name, norm_name(name)))
    thread_id = comm.ensure_class_thread(student["class_id"])
    if thread_id:
        db.execute("INSERT OR IGNORE INTO comm_members(thread_id,member_kind,member_id,can_post) "
                   "VALUES(?,?,?,1)", (thread_id, "account", account_id))
    security.audit("Pupil created an account", name)
    return account_id, ""


def register(app):
    @app.errorhandler(StudentAuthRequired)
    def _student_login(_):
        return redirect(url_for("student_login", next=request.path))

    @app.route("/student/signup", methods=["GET", "POST"])
    def student_signup():
        label = settings.all()["student_portal_label"]
        if student_portal(required=False):
            return redirect(url_for("student_home"))
        error = ""
        values = {"name": "", "class_id": "", "date_of_birth": ""}
        classes = db.query("SELECT id, name FROM classes ORDER BY sort, name")
        if request.method == "POST":
            key = "student-signup:" + (request.remote_addr or "")
            if security.throttled(key, 10, 900):
                error = "Too many sign-ups from this device. Try again later, or ask the school office."
            else:
                values = {name: (request.form.get(name) or "").strip() for name in values}
                account_id, error = create_signup(values, request.form.get("password", ""),
                                                  request.form.get("confirm", ""))
                security.record(key)
                if account_id:
                    session["student_portal"] = {"id": account_id, "at": time.time()}
                    session.permanent = True
                    flash("Your account is created. Your form teacher will check it soon.", "success")
                    return redirect(url_for("student_home"))
        return render_template("student/signup.html", error=error, values=values, classes=classes,
                               label=label)

    @app.route("/student")
    def student_home():
        acc = student_portal()
        return render_template("student/home.html", acc=acc,
                               label=settings.all()["student_portal_label"])

    @app.route("/student/logout", methods=["POST"])
    def student_logout():
        session.pop("student_portal", None)
        session.pop("student_next", None)
        return redirect(url_for("student_login"))
```

- [ ] **Step 4: Create the student shell, home and signup templates**

`schoolsite/templates/student/layout.html`:

```html
{% extends "base.html" %}
{% block bodyclass %}studbody{% endblock %}
{% block body %}
<div class="studwrap">
  <header class="studtop">
    <a class="studbrand" href="{{ url_for('student_home') }}">
      {% if site.logo_url %}<img src="{{ site.logo_url }}" alt="">{% endif %}
      <span>{{ site.name }}<small>{{ label }}</small></span></a>
    <nav class="studnav" aria-label="{{ label }}">
      <a href="{{ url_for('student_home') }}" class="{{ 'on' if request.path == '/student' }}">Home</a>
    </nav>
    <form method="post" action="{{ url_for('student_logout') }}">{{ csrf_field() }}<button class="link">Sign out</button></form>
  </header>
  <main class="studmain">
    {% for cat, m in get_flashed_messages(with_categories=true) %}<div class="msg {{ cat }}" role="status">{{ m }}</div>{% endfor %}
    {% block student %}{% endblock %}
  </main>
  <footer class="studfoot"><span>{{ site.name }} · {{ label }}</span><span>Private to your pupil account</span></footer>
</div>
{% endblock %}
{% block scripts %}<script src="{{ url_for('static', filename='js/comm.js') }}"></script>{% endblock %}
```

`schoolsite/templates/student/home.html`:

```html
{% extends "student/layout.html" %}
{% block title %}Home · {{ site.name }}{% endblock %}
{% block student %}
<section class="studhero pending">
  <span class="eyebrow">Waiting for approval</span>
  <h1>Welcome, {{ acc.display_name }}</h1>
  <p class="meta">{{ acc.class_name }} · Admission {{ acc.admission_no }}</p>
  <p>Your form teacher will approve your account. Until then, announcements and your timetable are open.</p>
</section>
{% endblock %}
```

`schoolsite/templates/student/signup.html`:

```html
{% extends "base.html" %}
{% block title %}Create your account · {{ site.name }}{% endblock %}
{% block bodyclass %}authbody{% endblock %}
{% block body %}
<div class="authwrap">
  <a class="authbrand" href="{{ url_for('home') }}">
    {% if site.logo_url %}<img src="{{ site.logo_url }}" alt="">{% endif %}
    <span>{{ site.name }}<small>{{ label }}</small></span></a>
  <section class="authcard">
    <h1>Create your account</h1>
    <p class="meta">Use your full name as it is written in school, your class and your date of birth.</p>
    {% if error %}<div class="msg error" role="alert">{{ error }}</div>{% endif %}
    <form method="post">{{ csrf_field() }}
      <label>Full name<input name="name" value="{{ values.name }}" maxlength="120" required autocomplete="name"></label>
      <label>Class<select name="class_id" required>
        <option value="">Choose…</option>
        {% for c in classes %}<option value="{{ c.id }}" {{ 'selected' if values.class_id == c.id|string }}>{{ c.name }}</option>{% endfor %}
      </select></label>
      <label>Date of birth<input type="date" name="date_of_birth" value="{{ values.date_of_birth }}" required></label>
      <label>Password<input type="password" name="password" minlength="8" required autocomplete="new-password"></label>
      <label>Repeat password<input type="password" name="confirm" minlength="8" required autocomplete="new-password"></label>
      <button class="btn">Create account</button>
    </form>
    <p class="meta">Your form teacher checks the account. Until it is approved, only announcements and your timetable open.</p>
    <p class="meta">Already have an account? <a href="{{ url_for('student_login') }}">Sign in</a>.</p>
  </section>
</div>
{% endblock %}
```

`student_signup` renders this template in Task 2 while `student_login` is not defined yet: `url_for('student_login')` in the signup template would fail. Add a temporary plain text link in Task 2 and replace it in Task 3:

```html
    <p class="meta">Already have an account? Sign in from the school website’s Student portal link.</p>
```

- [ ] **Step 5: Register the module**

In `schoolsite/__init__.py`, change line 133 to:

```python
    from . import admin, comm, magazine, public, records, student
```

and after `comm.register(app)`:

```python
    student.register(app)
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `PYTHONPATH="$PWD" python -m unittest tests.test_student_portal -v`
Expected: PASS (4 tests).

- [ ] **Step 7: Commit**

```bash
git add schoolsite/student.py schoolsite/__init__.py schoolsite/templates/student tests/test_student_portal.py
git -c user.name="utsusounds-web" -c user.email="utsusounds-web@users.noreply.github.com" commit -m "feat: pupil signup matched on name, class and date of birth"
```

---

### Task 3: Full-name login, duplicate-name class picker, logout and public links

**Files:**
- Modify: `schoolsite/student.py` (add login and password routes inside `register`)
- Create: `schoolsite/templates/student/login.html`
- Create: `schoolsite/templates/student/password.html`
- Modify: `schoolsite/templates/student/signup.html` (link to login)
- Modify: `schoolsite/templates/base.html:37` and `:85` (public portal links)
- Test: `tests/test_student_portal.py` (append)

**Interfaces:**
- Consumes: `login_rows`, `student_portal`, `join_general`, `comm.ensure_class_thread`, `security.check_pw`, `security.throttled`, `security.record`.
- Produces: routes `student_login`, `student_password`; login template variables `name`, `choices`, `error`, `label`; session key `student_portal` and `student_next`.

- [ ] **Step 1: Append the failing tests**

```python
    def pupil(self, name, password="pupilpass123", class_id=None):
        browser = Browser(self.app, "/student/login")
        data = {"name": name, "password": password}
        if class_id:
            data["class_id"] = str(class_id)
        browser.post("/student/login", data)
        return browser

    def test_pending_pupil_can_sign_in_with_their_full_name(self):
        self.make_student(self.class_a, "A-100", "Ado Biya")
        self.signup("Ado Biya", self.class_a)
        page = self.pupil("  ado   biya  ").get("/student").data.decode()
        self.assertIn("Ado Biya", page)
        self.assertIn("form teacher", page)

    def test_wrong_password_is_refused(self):
        self.make_student(self.class_a, "A-100", "Ado Biya")
        self.signup("Ado Biya", self.class_a)
        page = self.pupil("Ado Biya", "nottherightpass").get("/student/login").data.decode()
        self.assertIn("do not match", page)

    def test_two_pupils_with_the_same_name_choose_their_class(self):
        self.make_student(self.class_a, "A-100", "Ada Obi")
        self.make_student(self.class_b, "B-100", "Ada Obi")
        self.signup("Ada Obi", self.class_a)
        self.signup("Ada Obi", self.class_b)
        first = self.pupil("Ada Obi").get("/student/login").data.decode()
        self.assertIn("share this name", first)
        self.assertIn('name="class_id"', first)
        page = self.pupil("Ada Obi", class_id=self.class_b).get("/student").data.decode()
        self.assertIn("SS2", page)

    def test_sign_out_returns_to_the_login_page(self):
        self.make_student(self.class_a, "A-100", "Ado Biya")
        browser, _ = self.signup("Ado Biya", self.class_a)
        browser.post("/student/logout", {})
        page = browser.get("/student").data.decode()
        self.assertIn("Sign in", page)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH="$PWD" python -m unittest tests.test_student_portal -v`
Expected: FAIL (login page 404).

- [ ] **Step 3: Add the login and password routes**

Insert these inside `register(app)` in `schoolsite/student.py`, immediately after the `student_signup` function:

```python
    @app.route("/student/login", methods=["GET", "POST"])
    def student_login():
        label = settings.all()["student_portal_label"]
        nxt = (request.values.get("next") or "").strip()
        if not (nxt.startswith("/") and not nxt.startswith("//")):
            nxt = ""
        if student_portal(required=False):
            return redirect(nxt or url_for("student_home"))
        error, name, choices = "", "", []
        if request.method == "POST":
            name = request.form.get("name", "").strip()[:120]
            chosen = request.form.get("class_id", "")
            key, ip_key = "student:" + norm_name(name), "student-ip:" + (request.remote_addr or "")
            if security.throttled(key, 6, 300) or security.throttled(ip_key, 20, 300):
                error = "Too many attempts. Please wait five minutes."
            else:
                rows = login_rows(name)
                if len(rows) > 1 and not chosen:
                    choices = rows
                    error = "Two pupils share this name. Choose your class and sign in again."
                else:
                    if chosen:
                        rows = [r for r in rows if str(r["class_id"]) == chosen]
                    hit = None
                    for row in rows:
                        if security.check_pw(row["password_hash"], request.form.get("password", "")):
                            hit = row
                            break
                    if hit:
                        session.clear()
                        session["student_portal"] = {"id": hit["id"], "at": time.time()}
                        session.permanent = True
                        db.execute("UPDATE comm_accounts SET last_login=? WHERE id=?",
                                   (comm.now_iso(), hit["id"]))
                        if hit["approved"]:
                            join_general(hit["id"])
                        if hit["must_change"]:
                            session["student_next"] = nxt
                            return redirect(url_for("student_password"))
                        return redirect(nxt or url_for("student_home"))
                    security.record(key)
                    security.record(ip_key)
                    error = "That name and password do not match an account."
        return render_template("student/login.html", error=error, name=name, choices=choices,
                               label=label)

    @app.route("/student/password", methods=["GET", "POST"])
    def student_password():
        acc = student_portal()
        error = ""
        if request.method == "POST":
            new = request.form.get("password", "")
            confirm = request.form.get("confirm", "")
            if len(new) < 8 or len(new) > 128:
                error = "Use at least 8 characters."
            elif new != confirm:
                error = "The two passwords do not match."
            else:
                db.execute("UPDATE comm_accounts SET password_hash=?, must_change=0 WHERE id=?",
                           (security.hash_pw(new), acc["id"]))
                flash("Your password has been changed.", "success")
                nxt = session.pop("student_next", "")
                return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//")
                                else url_for("student_home"))
        return render_template("student/password.html", acc=acc, error=error,
                               label=settings.all()["student_portal_label"])
```

- [ ] **Step 4: Create the login and password templates and restore the signup link**

`schoolsite/templates/student/login.html`:

```html
{% extends "base.html" %}
{% block title %}Sign in · {{ site.name }}{% endblock %}
{% block bodyclass %}authbody{% endblock %}
{% block body %}
<div class="authwrap">
  <a class="authbrand" href="{{ url_for('home') }}">
    {% if site.logo_url %}<img src="{{ site.logo_url }}" alt="">{% endif %}
    <span>{{ site.name }}<small>{{ label }}</small></span></a>
  <section class="authcard">
    <h1>Sign in</h1>
    <p class="meta">Use your full name as it is written in school and your password.</p>
    {% if error %}<div class="msg error" role="alert">{{ error }}</div>{% endif %}
    <form method="post">{{ csrf_field() }}
      <label>Full name<input name="name" value="{{ name }}" maxlength="120" required autocomplete="username"></label>
      <label>Password<input type="password" name="password" required autocomplete="current-password"></label>
      {% if choices %}
      <label>Your class<select name="class_id" required>
        <option value="">Choose…</option>
        {% for c in choices %}<option value="{{ c.class_id }}">{{ c.class_name }}</option>{% endfor %}
      </select></label>
      {% endif %}
      <button class="btn">Sign in</button>
    </form>
    <p class="meta">No account yet? <a href="{{ url_for('student_signup') }}">Create one</a>. Your form teacher approves it.</p>
    <p class="meta"><a href="{{ url_for('family_login') }}">Parent portal</a> · <a href="{{ url_for('admin_login') }}">Staff sign in</a></p>
  </section>
</div>
{% endblock %}
```

`schoolsite/templates/student/password.html`:

```html
{% extends "student/layout.html" %}
{% block title %}Choose a new password · {{ site.name }}{% endblock %}
{% block student %}
<div class="studpagehead"><h1>Choose a new password</h1></div>
{% if error %}<div class="msg error" role="alert">{{ error }}</div>{% endif %}
<section class="card">
  <form method="post" class="stack">{{ csrf_field() }}
    <label>New password<input type="password" name="password" minlength="8" required autocomplete="new-password"></label>
    <label>Repeat password<input type="password" name="confirm" minlength="8" required autocomplete="new-password"></label>
    <button class="btn inline">Save password</button>
  </form>
</section>
{% endblock %}
```

In `signup.html`, replace the temporary sign-in line with:

```html
    <p class="meta">Already have an account? <a href="{{ url_for('student_login') }}">Sign in</a>.</p>
```

- [ ] **Step 5: Point the public site at the pupil login**

In `schoolsite/templates/base.html`, replace the topbar portal span on line 37 with:

```html
    <span class="tb-portals"><a href="{{ url_for('family_login') }}">Parent portal</a><a href="{{ url_for('student_login') }}">{{ s.student_portal_label or 'Student portal' }}</a></span>
```

and in the footer Connect column, after the Family portal paragraph on line 85, add:

```html
      <p><a href="{{ url_for('student_login') }}">{{ s.student_portal_label or 'Student portal' }}</a></p>
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `PYTHONPATH="$PWD" python -m unittest tests.test_student_portal -v`
Expected: PASS (8 tests).

- [ ] **Step 7: Commit**

```bash
git add schoolsite/student.py schoolsite/templates/student schoolsite/templates/base.html tests/test_student_portal.py
git -c user.name="utsusounds-web" -c user.email="utsusounds-web@users.noreply.github.com" commit -m "feat: pupil sign in with a full name and class picker"
```

---

### Task 4: Form-teacher approval queue

**Files:**
- Modify: `schoolsite/student.py` (admin routes and badge global inside `register`)
- Modify: `schoolsite/records.py:315-326` (form teacher field and list column)
- Modify: `schoolsite/comm.py:1890-1901` (provisioned accounts get `login_name` and approval)
- Modify: `schoolsite/templates/admin/base_admin.html:76` (menu item and badge)
- Create: `schoolsite/templates/admin/student_signups.html`
- Test: `tests/test_student_portal.py` (append)

**Interfaces:**
- Consumes: `security.can`, `security.current_admin`, `security.audit`, `comm.ensure_class_thread`, `join_general`.
- Produces: routes `records_signups` (`/admin/records/signups`) and `records_signup_action` (`/admin/records/signups/<aid>/<action>`); Jinja global `student_signup_count()`; classes form field `form_teacher_id`.

- [ ] **Step 1: Append the failing tests**

```python
    def approve(self, account_id, browser=None):
        return (browser or self.owner).post(f"/admin/records/signups/{account_id}/approve", {})

    def test_form_teacher_approves_only_their_own_class(self):
        form_a = self.make_staff("form_a", "teacher")
        form_b = self.make_staff("form_b", "teacher")
        self.execute("UPDATE classes SET form_teacher_id=? WHERE id=?", (form_a, self.class_a))
        self.execute("UPDATE classes SET form_teacher_id=? WHERE id=?", (form_b, self.class_b))
        self.make_student(self.class_a, "A-100", "Ngozi Eze")
        self.signup("Ngozi Eze", self.class_a)
        account = self.account_id("Ngozi Eze")
        teacher_a = Browser(self.app)
        teacher_a.post("/admin/login", {"username": "form_a", "password": "securepass123"})
        teacher_b = Browser(self.app)
        teacher_b.post("/admin/login", {"username": "form_b", "password": "securepass123"})
        self.assertIn("Ngozi Eze", teacher_a.get("/admin/records/signups").data.decode())
        self.assertNotIn("Ngozi Eze", teacher_b.get("/admin/records/signups").data.decode())
        self.assertEqual(teacher_b.post(f"/admin/records/signups/{account}/approve", {}).status_code, 403)
        self.approve(account)
        self.assertEqual(self.scalar("SELECT approved FROM comm_accounts WHERE id=?", (account,)), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM comm_members WHERE member_kind='account' "
                                     "AND member_id=?", (account,)), 2)

    def test_owner_can_approve_any_class_and_the_menu_shows_the_queue(self):
        self.make_student(self.class_b, "B-100", "Tunde Bello")
        self.signup("Tunde Bello", self.class_b)
        page = self.owner.get("/admin").data.decode()
        self.assertIn("Pupil sign-ups", page)
        self.assertEqual(self.approve(self.account_id("Tunde Bello")).status_code, 200)
        self.assertEqual(self.scalar("SELECT approved FROM comm_accounts WHERE display_name='Tunde Bello'"), 1)

    def test_refusing_a_signup_blocks_sign_in_and_keeps_the_record(self):
        self.make_student(self.class_a, "A-100", "Ngozi Eze")
        self.signup("Ngozi Eze", self.class_a)
        account = self.account_id("Ngozi Eze")
        self.owner.post(f"/admin/records/signups/{account}/reject", {})
        self.assertEqual(self.scalar("SELECT approved || ':' || active FROM comm_accounts WHERE id=?",
                                     (account,)), "0:0")
        page = self.pupil("Ngozi Eze").get("/student/login").data.decode()
        self.assertIn("do not match", page)

    def test_classes_form_has_a_form_teacher_field(self):
        page = self.owner.get("/admin/records/classes/new").data.decode()
        self.assertIn('name="form_teacher_id"', page)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH="$PWD" python -m unittest tests.test_student_portal -v`
Expected: FAIL (signups route 404, missing menu label).

- [ ] **Step 3: Add the admin routes and badge global**

Inside `register(app)` in `schoolsite/student.py`, insert after `student_password`:

```python
    def signup_count():
        me = security.current_admin()
        if not me or not security.can("records"):
            return 0
        if security.can("owner"):
            return db.one("SELECT COUNT(*) AS n FROM comm_accounts WHERE role='student' AND approved=0 "
                          "AND active=1")["n"]
        return db.one("""SELECT COUNT(*) AS n FROM comm_accounts ca
                         JOIN students s ON s.id=ca.student_id
                         JOIN classes c ON c.id=s.class_id
                         WHERE ca.role='student' AND ca.approved=0 AND ca.active=1
                         AND c.form_teacher_id=?""", (me["id"],))["n"]

    app.jinja_env.globals["student_signup_count"] = signup_count

    def signup_rows(me):
        base = """SELECT ca.id, ca.display_name, ca.created, ca.login_name,
                         s.name AS student_name, s.admission_no, s.date_of_birth,
                         c.name AS class_name, c.form_teacher_id
                  FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                  JOIN classes c ON c.id=s.class_id
                  WHERE ca.role='student' AND ca.approved=0 AND ca.active=1"""
        if security.can("owner"):
            return db.query(base + " ORDER BY c.sort, c.name, ca.created")
        return db.query(base + " AND c.form_teacher_id=? ORDER BY c.sort, c.name, ca.created",
                        (me["id"],))

    @app.route("/admin/records/signups")
    @security.admin_required
    def records_signups():
        me = security.current_admin()
        return render_template("admin/student_signups.html", rows=signup_rows(me), me=me)

    @app.route("/admin/records/signups/<int:aid>/<action>", methods=["POST"])
    @security.admin_required
    def records_signup_action(aid, action):
        if action not in ("approve", "reject"):
            abort(404)
        me = security.current_admin()
        row = db.one("""SELECT ca.*, s.class_id, s.name AS student_name
                        FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                        WHERE ca.id=? AND ca.role='student'""", (aid,))
        if not row or row["approved"]:
            abort(404)
        cls = db.one("SELECT * FROM classes WHERE id=?", (row["class_id"],))
        if not security.can("owner") and (not cls or cls["form_teacher_id"] != me["id"]):
            abort(403)
        if action == "approve":
            db.execute("UPDATE comm_accounts SET approved=1 WHERE id=?", (aid,))
            thread_id = comm.ensure_class_thread(row["class_id"])
            if thread_id:
                db.execute("INSERT OR IGNORE INTO comm_members(thread_id,member_kind,member_id,can_post) "
                           "VALUES(?,?,?,1)", (thread_id, "account", aid))
            join_general(aid)
            security.audit("Approved a pupil account", row["student_name"])
            flash(f"{row['student_name']} can now use the pupil portal.", "success")
        else:
            db.execute("UPDATE comm_accounts SET approved=0, active=0 WHERE id=?", (aid,))
            security.audit("Refused a pupil account", row["student_name"])
            flash(f"{row['student_name']} was refused. The record is kept.", "success")
        return redirect(url_for("records_signups"))
```

- [ ] **Step 4: Add the form-teacher field to classes**

In `schoolsite/records.py`, change the `records_classes` CRUD fields (currently lines 318-323) to:

```python
                  fields=[{"name": "name", "label": "Class name", "required": True, "maxlength": 80},
                          {"name": "branch_id", "label": "Branch or campus (optional)", "type": "select",
                           "options": lambda: [(row["id"], row["name"]) for row in
                                               db.query("SELECT id, name FROM branches ORDER BY is_main DESC, sort, name")],
                           "help": "Leave as “Not set” if your school has one campus."},
                          {"name": "form_teacher_id", "label": "Form teacher (optional)", "type": "select",
                           "options": _teacher_options,
                           "help": "Only this teacher can approve sign-ups from this class. The owner can approve any class."},
                          {"name": "sort", "label": "Order (1 comes first)", "type": "number", "min": 0, "max": 999, "default": 0}],
                  columns=[("name", "Class"), ("branch_name", "Branch"), ("form_teacher", "Form teacher"), ("sort", "Order")],
                  list_sql="""SELECT c.id, c.name, COALESCE(b.name, '—') AS branch_name,
                              COALESCE(a.username, '—') AS form_teacher, c.sort
                              FROM classes c LEFT JOIN branches b ON b.id=c.branch_id
                              LEFT JOIN admins a ON a.id=c.form_teacher_id
                              ORDER BY c.sort, c.name""")
```

- [ ] **Step 5: Make staff-created pupil accounts approved**

In `schoolsite/comm.py`, replace the insert in `provision_account` with:

```python
    aid = db.execute("""INSERT INTO comm_accounts(username,password_hash,role,student_id,display_name,
                                                  login_name,active,approved,must_change)
                        VALUES(?,?,?,?,?,?,1,?,1)""",
                     (username, security.hash_pw(password), role, student["id"], name,
                      norm_student_name(student["name"]) if role == "student" else None,
                      1 if role == "student" else 0))
```

and add above `provision_account`:

```python
def norm_student_name(text):
    import re
    text = re.sub(r"[^a-z0-9 ]+", "", (text or "").casefold())
    return re.sub(r"\s+", " ", text).strip()
```

- [ ] **Step 6: Add the admin menu item and the queue template**

In `schoolsite/templates/admin/base_admin.html`, after the Students line (line 76), add inside the records group:

```html
      {% if can('records') %}<a href="{{ url_for('records_signups') }}" class="{{ 'on' if path.startswith('/admin/records/signups') }}">Pupil sign-ups{% set sc = student_signup_count() %}{% if sc %}<span class="badge">{{ sc }}</span>{% endif %}</a>{% endif %}
```

`schoolsite/templates/admin/student_signups.html`:

```html
{% extends "admin/base_admin.html" %}
{% block title %}Pupil sign-ups · {{ site.name }}{% endblock %}
{% block admin %}
<h1>Pupil sign-ups</h1>
<p class="lead">Pupils who created an account. Approve only pupils in a class where you are the form teacher.{% if can('owner') %} As owner you can approve every class.{% endif %}</p>
{% if rows %}
<div class="scroll"><table>
  <tr><th>Pupil record</th><th>Class</th><th>Name they typed</th><th>Date of birth</th><th>Asked</th><th></th></tr>
  {% for r in rows %}<tr>
    <td><strong>{{ r.student_name }}</strong><br><span class="meta">{{ r.admission_no }}</span></td>
    <td>{{ r.class_name }}</td>
    <td>{{ r.display_name }}</td>
    <td>{{ r.date_of_birth or '—' }}</td>
    <td>{{ r.created|comm_dt }}</td>
    <td class="actions">
      <form method="post" action="{{ url_for('records_signup_action', aid=r.id, action='approve') }}">{{ csrf_field() }}<button class="btn small inline">Approve</button></form>
      <form method="post" action="{{ url_for('records_signup_action', aid=r.id, action='reject') }}" data-confirm="Refuse {{ r.student_name }}? They will not be able to sign in.">{{ csrf_field() }}<button class="btn small inline outline">Refuse</button></form>
    </td>
  </tr>{% endfor %}
</table></div>
{% else %}<p class="empty">No pupils are waiting. New sign-ups appear here.</p>{% endif %}
{% endblock %}
```

- [ ] **Step 7: Run tests to verify they pass**

Run: `PYTHONPATH="$PWD" python -m unittest tests.test_student_portal -v`
Expected: PASS (12 tests).

- [ ] **Step 8: Run the communication and records suites for regressions**

Run: `PYTHONPATH="$PWD" python -m unittest tests.test_comm tests.test_records -v`
Expected: PASS (all).

- [ ] **Step 9: Commit**

```bash
git add schoolsite/student.py schoolsite/records.py schoolsite/comm.py schoolsite/templates/admin tests/test_student_portal.py
git -c user.name="utsusounds-web" -c user.email="utsusounds-web@users.noreply.github.com" commit -m "feat: form-teacher approval for pupil accounts"
```

---

### Task 5: Portal shell, home, announcements, timetable and profile

**Files:**
- Modify: `schoolsite/student.py` (page routes and helpers inside `register`)
- Modify: `schoolsite/templates/student/layout.html` (full navigation)
- Replace: `schoolsite/templates/student/home.html`
- Create: `schoolsite/templates/student/announcements.html`
- Create: `schoolsite/templates/student/timetable.html`
- Create: `schoolsite/templates/student/profile.html`
- Test: `tests/test_student_portal.py` (append)

**Interfaces:**
- Consumes: `student_portal`, `settings.all`, `comm.unread_total`, `comm_dt` filter.
- Produces: routes `student_announcements`, `student_timetable`, `student_profile`; helpers `approved(acc)`, `latest_news(limit)`, `today_lessons(class_id)`, `peer_count(account_id)`; layout renders approved-only navigation.

- [ ] **Step 1: Append the failing tests**

```python
    def test_pending_pupil_only_sees_announcements_and_timetable(self):
        self.make_student(self.class_a, "A-100", "Ngozi Eze")
        browser, _ = self.signup("Ngozi Eze", self.class_a)
        page = browser.get("/student/timetable").data.decode()
        self.assertIn("SS1", page)
        self.assertNotIn("School common room", page)
        page = browser.get("/student/resources").data.decode()
        self.assertIn("not approved", page)
        self.assertIn("form teacher", page)

    def test_approved_pupil_sees_news_timetable_and_profile(self):
        self.make_student(self.class_a, "A-100", "Ngozi Eze")
        self.signup("Ngozi Eze", self.class_a)
        self.approve(self.account_id("Ngozi Eze"))
        self.execute("INSERT INTO news(title,summary,body,published,created) VALUES(?,?,?,1,?)",
                     ("Sports day", "Friday on the field", "Come in house colours.", "2026-11-20 09:00:00"))
        subject = self.make_subject("Mathematics", "MTH", "1")
        self.execute("INSERT INTO timetable(class_id,day,period,subject_id) VALUES(?,?,?,?)",
                     (self.class_a, "Monday", 1, subject))
        browser = self.pupil("Ngozi Eze")
        home = browser.get("/student").data.decode()
        self.assertIn("Ngozi Eze", home)
        self.assertIn("SS1", home)
        news = browser.get("/student/announcements").data.decode()
        self.assertIn("Sports day", news)
        week = browser.get("/student/timetable").data.decode()
        self.assertIn("Mathematics", week)
        profile = browser.get("/student/profile").data.decode()
        self.assertIn("A-100", profile)

    def test_must_change_password_still_forces_the_password_page(self):
        self.make_student(self.class_a, "A-100", "Ngozi Eze")
        self.signup("Ngozi Eze", self.class_a)
        self.execute("UPDATE comm_accounts SET must_change=1 WHERE display_name='Ngozi Eze'")
        browser = self.pupil("Ngozi Eze")
        page = browser.get("/student/profile").data.decode()
        self.assertIn("Choose a new password", page)
```

`make_subject` helper (add near `make_class`):

```python
    def make_subject(self, name, code, sort):
        self.owner.post("/admin/records/subjects/new", {"name": name, "code": code, "sort": sort})
        return self.scalar("SELECT id FROM subjects WHERE name=?", (name,))
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH="$PWD" python -m unittest tests.test_student_portal -v`
Expected: FAIL (timetable page 404).

- [ ] **Step 3: Add the page helpers and routes**

Insert inside `register(app)` after `records_signup_action`:

```python
    def approved(acc):
        if not acc["approved"]:
            flash("Your form teacher has not approved your account yet, so that page is locked.", "error")
            return False
        return True

    def latest_news(limit):
        return db.query("""SELECT id, title, summary, body, image, is_event, event_date, created
                           FROM news WHERE published=1 ORDER BY created DESC, id DESC LIMIT ?""", (limit,))

    def today_lessons(class_id):
        weekday = datetime.date.today().weekday()
        if weekday > 4:
            return []
        return db.query("""SELECT t.period, s.name AS subject, s.code
                           FROM timetable t JOIN subjects s ON s.id=t.subject_id
                           WHERE t.class_id=? AND t.day=? ORDER BY t.period""",
                        (class_id, DAYS[weekday]))

    def peer_count(account_id):
        return db.one("""SELECT COUNT(*) AS n FROM comm_accounts ca
                         JOIN students s ON s.id=ca.student_id
                         WHERE ca.role='student' AND ca.approved=1 AND ca.active=1
                         AND s.active=1 AND ca.id<>?""", (account_id,))["n"]

    def portal_page(name, **extra):
        acc = student_portal()
        if acc["must_change"] and request.endpoint != "student_password":
            return redirect(url_for("student_password"))
        values = {"acc": acc, "label": settings.all()["student_portal_label"]}
        values.update(extra)
        return render_template(name, **values)

    @app.route("/student/announcements")
    def student_announcements():
        acc = student_portal()
        return portal_page("student/announcements.html", news=latest_news(30))

    @app.route("/student/timetable")
    def student_timetable():
        acc = student_portal()
        rows = db.query("""SELECT t.day, t.period, s.name AS subject, s.code
                           FROM timetable t JOIN subjects s ON s.id=t.subject_id
                           WHERE t.class_id=? ORDER BY t.period""", (acc["class_id"],))
        by_day = {day: [] for day in DAYS}
        for row in rows:
            by_day.setdefault(row["day"], []).append(row)
        return portal_page("student/timetable.html", by_day=by_day, days=DAYS)

    @app.route("/student/profile")
    def student_profile():
        acc = student_portal()
        return portal_page("student/profile.html")
```

Then replace the existing `student_home` route with:

```python
    @app.route("/student")
    def student_home():
        acc = student_portal()
        if acc["must_change"]:
            return redirect(url_for("student_password"))
        return portal_page(
            "student/home.html",
            news=latest_news(3), lessons=today_lessons(acc["class_id"]),
            unread=comm.unread_total("account", acc["id"]), peers=peer_count(acc["id"]))
```

- [ ] **Step 4: Update the layout with the full navigation**

Replace the `<nav class="studnav">…</nav>` block in `student/layout.html` with:

```html
    <nav class="studnav" aria-label="{{ label }}">
      <a href="{{ url_for('student_home') }}" class="{{ 'on' if request.path == '/student' }}">Home</a>
      <a href="{{ url_for('student_announcements') }}" class="{{ 'on' if request.path.startswith('/student/announcements') }}">Announcements</a>
      <a href="{{ url_for('student_timetable') }}" class="{{ 'on' if request.path.startswith('/student/timetable') }}">Timetable</a>
      <a href="{{ url_for('student_profile') }}" class="{{ 'on' if request.path.startswith('/student/profile') }}">Profile</a>
    </nav>
```

- [ ] **Step 5: Replace the home template and create the three pages**

`schoolsite/templates/student/home.html`:

```html
{% extends "student/layout.html" %}
{% block title %}Home · {{ site.name }}{% endblock %}
{% block student %}
{% if not acc.approved %}
<section class="studhero pending">
  <span class="eyebrow">Waiting for approval</span>
  <h1>Welcome, {{ acc.display_name }}</h1>
  <p class="meta">{{ acc.class_name }} · Admission {{ acc.admission_no }}</p>
  <p>Your form teacher will approve your account. Until then, announcements and your timetable are open.</p>
  <p class="meta"><a href="{{ url_for('student_announcements') }}">Read announcements</a> · <a href="{{ url_for('student_timetable') }}">See your timetable</a></p>
</section>
{% else %}
<section class="studhero">
  <span class="eyebrow">{{ acc.class_name }}</span>
  <h1>Good day, {{ acc.display_name }}</h1>
  <p class="meta">{{ peers }} other pupils are approved · {{ unread }} unread messages</p>
</section>
<div class="stat-tiles">
  <a class="tile" href="{{ url_for('student_announcements') }}"><strong>{{ news|length }}</strong><span>Latest announcements</span></a>
  <a class="tile" href="{{ url_for('student_timetable') }}"><strong>{{ lessons|length }}</strong><span>Lessons today</span></a>
  <a class="tile" href="{{ url_for('student_profile') }}"><strong>{{ acc.class_name }}</strong><span>Your class</span></a>
</div>
{% endif %}
<div class="studgrid">
  <section class="card">
    <div class="cardhead"><h2>Announcements</h2><a href="{{ url_for('student_announcements') }}">See all</a></div>
    {% if news %}<div class="minilist">{% for n in news %}
      <div class="minirow"><span class="minimain"><strong>{{ n.title }}</strong><small>{{ n.summary or (n.body or '')[:110] }}</small></span></div>{% endfor %}
    </div>{% else %}<p class="empty">No announcements yet.</p>{% endif %}
  </section>
  <section class="card">
    <div class="cardhead"><h2>Today</h2><a href="{{ url_for('student_timetable') }}">Full timetable</a></div>
    {% if lessons %}<div class="minilist">{% for l in lessons %}
      <div class="minirow"><span class="datebox">{{ l.period }}<small>period</small></span>
        <span class="minimain"><strong>{{ l.subject }}</strong><small>{{ l.code or '' }}</small></span></div>{% endfor %}
    </div>{% else %}<p class="empty">No lessons listed for today.</p>{% endif %}
  </section>
</div>
{% if not acc.approved %}<p class="meta">Pupils cannot message each other until a form teacher approves the account.</p>{% endif %}
{% endblock %}
```

`schoolsite/templates/student/announcements.html`:

```html
{% extends "student/layout.html" %}
{% block title %}Announcements · {{ site.name }}{% endblock %}
{% block student %}
<div class="studpagehead"><h1>Announcements</h1><p class="meta">{{ acc.class_name }}</p></div>
{% for n in news %}
<article class="card">
  {% if n.image %}<img src="{{ url_for('uploads', path=n.image) }}" alt="" style="max-width:100%;border-radius:12px">{% endif %}
  <h2>{{ n.title }}</h2>
  <p class="meta">{{ n.created|comm_dt }}{% if n.is_event and n.event_date %} · {{ n.event_date }}{% endif %}</p>
  {% if n.summary %}<p><strong>{{ n.summary }}</strong></p>{% endif %}
  {% if n.body %}<p>{{ n.body }}</p>{% endif %}
</article>
{% else %}<p class="empty">No announcements yet.</p>{% endfor %}
{% endblock %}
```

`schoolsite/templates/student/timetable.html`:

```html
{% extends "student/layout.html" %}
{% block title %}Timetable · {{ site.name }}{% endblock %}
{% block student %}
<div class="studpagehead"><h1>Your timetable</h1><p class="meta">{{ acc.class_name }}</p></div>
<div class="weekgrid">
  {% for day in days %}<section class="daycol"><h3>{{ day }}</h3>
    {% if by_day[day] %}<ol>{% for l in by_day[day] %}
      <li><strong>{{ l.subject }}</strong>{% if l.code %} <small>{{ l.code }}</small>{% endif %}<br><small>Period {{ l.period }}</small></li>{% endfor %}
    </ol>{% else %}<p class="empty">No lessons.</p>{% endif %}
  </section>{% endfor %}
</div>
{% endblock %}
```

`schoolsite/templates/student/profile.html`:

```html
{% extends "student/layout.html" %}
{% block title %}Profile · {{ site.name }}{% endblock %}
{% block student %}
<div class="studpagehead"><h1>Your profile</h1><a class="btn inline outline" href="{{ url_for('student_password') }}">Change password</a></div>
<section class="card">
  <p><strong>{{ acc.display_name }}</strong><br><span class="meta">{{ acc.class_name }} · Admission {{ acc.admission_no }}</span></p>
  <p>Date of birth: {{ acc.date_of_birth or 'Ask the school office' }}</p>
  <p>Account status: {{ 'Approved' if acc.approved else 'Waiting for your form teacher' }}</p>
  <p class="meta">Your name must match the school record. Ask the school office to correct a misspelling; do not create a second account.</p>
</section>
<section class="card">
  <h2>Privacy</h2>
  <p>Private chats are visible only to the two pupils in them. The common room is visible to every approved pupil. Staff are never added to pupil chats.</p>
</section>
{% endblock %}
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `PYTHONPATH="$PWD" python -m unittest tests.test_student_portal -v`
Expected: PASS (15 tests).

- [ ] **Step 7: Commit**

```bash
git add schoolsite/student.py schoolsite/templates/student tests/test_student_portal.py
git -c user.name="utsusounds-web" -c user.email="utsusounds-web@users.noreply.github.com" commit -m "feat: pupil portal home, announcements, timetable and profile"
```

---

### Task 6: Class resources and protected file access

**Files:**
- Modify: `schoolsite/student.py` (resources route and media route)
- Modify: `schoolsite/templates/student/layout.html` (Resources link)
- Modify: `schoolsite/templates/student/home.html` (Resources tile)
- Create: `schoolsite/templates/student/resources.html`
- Test: `tests/test_student_portal.py` (append)

**Interfaces:**
- Consumes: `comm.visible_media`, `comm.media_visible`, `comm_media.path`, `portal_page`, `approved`.
- Produces: routes `student_resources` and `student_media_file`.

- [ ] **Step 1: Append the failing tests**

```python
    def add_media(self, title, visibility, class_id, filename="files/notes.txt"):
        self.execute("""INSERT INTO comm_media(title,filename,mime,size,kind,visibility,class_id,
                        uploaded_by_kind,uploaded_by_id,created)
                        VALUES(?,?,?,?,?,?,?,'staff',1,?)""",
                     (title, filename, "text/plain", 5, "document", visibility, class_id,
                      "2026-01-01 08:00:00"))
        return self.scalar("SELECT id FROM comm_media WHERE title=?", (title,))

    def test_resources_show_class_and_family_files_only(self):
        self.make_student(self.class_a, "A-100", "Ngozi Eze")
        self.signup("Ngozi Eze", self.class_a)
        self.approve(self.account_id("Ngozi Eze"))
        own = self.add_media("SS1 notes", "class", self.class_a)
        shared = self.add_media("School calendar", "family", None)
        foreign = self.add_media("SS2 notes", "class", self.class_b)
        files = Path(self.data) / "media" / "files"
        files.mkdir(parents=True, exist_ok=True)
        (files / "notes.txt").write_text("hello")
        browser = self.pupil("Ngozi Eze")
        page = browser.get("/student/resources").data.decode()
        self.assertIn("SS1 notes", page)
        self.assertIn("School calendar", page)
        self.assertNotIn("SS2 notes", page)
        self.assertEqual(browser.get(f"/student/media/{own}").data, b"hello")
        self.assertEqual(browser.get(f"/student/media/{foreign}").status_code, 404)

    def test_pending_pupil_cannot_download_resources(self):
        self.make_student(self.class_a, "A-100", "Ngozi Eze")
        browser, _ = self.signup("Ngozi Eze", self.class_a)
        media = self.add_media("SS1 notes", "class", self.class_a)
        page = browser.get(f"/student/media/{media}").data.decode()
        self.assertIn("not approved", page)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH="$PWD" python -m unittest tests.test_student_portal -v`
Expected: FAIL (resources page 404).

- [ ] **Step 3: Add the resources and media routes**

Insert inside `register(app)` after `student_profile`:

```python
    @app.route("/student/resources")
    def student_resources():
        acc = student_portal()
        if not approved(acc):
            return redirect(url_for("student_home"))
        return portal_page("student/resources.html", media=comm.visible_media("account", acc["id"], limit=80))

    @app.route("/student/media/<int:mid>")
    def student_media_file(mid):
        acc = student_portal()
        if not approved(acc):
            flash("Your form teacher has not approved your account yet, so that page is locked.", "error")
            return redirect(url_for("student_home"))
        row = db.one("SELECT * FROM comm_media WHERE id=?", (mid,))
        if not comm.media_visible(row, "account", acc["id"]):
            abort(404)
        target = comm_media.path(row["filename"])
        if not target:
            abort(404)
        return send_file(target, mimetype=row["mime"] or None,
                         as_attachment=request.args.get("download") == "1",
                         download_name=row["title"] + Path(row["filename"]).suffix)
```

`Path` is not imported in `student.py` yet; add `from pathlib import Path` to the imports in Step 3.

- [ ] **Step 4: Add the resources link, tile and page**

In `student/layout.html`, after the Timetable link add:

```html
      <a href="{{ url_for('student_resources') }}" class="{{ 'on' if request.path.startswith('/student/resources') }}">Resources</a>
```

In `student/home.html`, inside the approved `.stat-tiles` block, after the Lessons tile add:

```html
  <a class="tile" href="{{ url_for('student_resources') }}"><strong>Library</strong><span>Class notes and books</span></a>
```

`schoolsite/templates/student/resources.html`:

```html
{% extends "student/layout.html" %}
{% block title %}Resources · {{ site.name }}{% endblock %}
{% block student %}
<div class="studpagehead"><h1>Resources</h1><p class="meta">{{ acc.class_name }} · shared by your teachers</p></div>
{% if media %}
<div class="resgrid">
  {% for m in media %}
  <a class="rescard" href="{{ url_for('student_media_file', mid=m.id) }}" target="_blank" rel="noopener">
    <span class="fileicon">{{ {'photo':'▧','video':'▶','audio':'♪','document':'▤'}.get(m.kind, '▤') }}</span>
    <span><strong>{{ m.title }}</strong><small>{{ m.kind|capitalize }}{% if m.class_name %} · {{ m.class_name }}{% endif %} · {{ m.created|comm_dt }}</small>
      <small>{{ m.description or 'Open or download' }}</small></span>
  </a>
  {% endfor %}
</div>
{% else %}<p class="empty">No resources have been shared with your class yet.</p>{% endif %}
<p class="meta">Class resources open for pupils in your class. Whole-school files open for every family and pupil.</p>
{% endblock %}
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `PYTHONPATH="$PWD" python -m unittest tests.test_student_portal -v`
Expected: PASS (17 tests).

- [ ] **Step 6: Commit**

```bash
git add schoolsite/student.py schoolsite/templates/student tests/test_student_portal.py
git -c user.name="utsusounds-web" -c user.email="utsusounds-web@users.noreply.github.com" commit -m "feat: class resources and protected file downloads for pupils"
```

---

### Task 7: School-wide pupil chat with a common room and private chats

**Files:**
- Modify: `schoolsite/student.py` (chat routes and helpers inside `register`)
- Modify: `schoolsite/templates/student/layout.html` (Chat and People links)
- Modify: `schoolsite/templates/student/home.html` (Chat tile)
- Create: `schoolsite/templates/student/chat.html`
- Create: `schoolsite/templates/student/people.html`
- Create: `schoolsite/templates/student/thread.html`
- Test: `tests/test_student_portal.py` (append)

**Interfaces:**
- Consumes: `approved`, `join_general`, `general_thread`, `comm.thread_rows_for`, `comm.thread_cards`, `comm.thread_members`, `comm.thread_access`, `comm.find_direct`, `comm.create_thread`, `comm.insert_message`, `comm.unread_total`, `comm.mark_read`.
- Produces: routes `student_chat`, `student_people`, `student_chat_start`, `student_thread`, `student_thread_poll`.

- [ ] **Step 1: Append the failing tests**

```python
    def approved_pupil(self, name, class_id, admission, dob="2010-05-06"):
        self.make_student(class_id, admission, name, dob=dob)
        self.signup(name, class_id, dob=dob)
        account = self.account_id(name)
        self.approve(account)
        return account

    def test_approved_pupils_share_the_common_room(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.approved_pupil("Tunde Bello", self.class_b, "B-100")
        general = self.scalar("SELECT id FROM comm_threads WHERE kind='general'")
        browser = self.pupil("Ngozi Eze")
        self.assertIn("School common room", browser.get("/student/chat").data.decode())
        browser.post(f"/student/chat/{general}/send", {"body": "Hello school"})
        other = self.pupil("Tunde Bello")
        self.assertIn("Hello school", other.get(f"/student/chat/{general}").data.decode())
        polled = other.get(f"/student/chat/{general}/poll?after=0").get_json()
        self.assertIn("Hello school", [m["body"] for m in polled["messages"]])

    def test_private_chat_is_invisible_to_other_pupils_and_to_staff(self):
        account_a = self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        account_b = self.approved_pupil("Tunde Bello", self.class_b, "B-100")
        self.approved_pupil("Ada Obi", self.class_b, "B-101")
        browser = self.pupil("Tunde Bello")
        browser.post("/student/chat/start", {"to": str(account_a)})
        with self.app.app_context():
            thread = comm.find_direct("account", account_b, "account", account_a)
        self.assertIsNotNone(thread)
        page = browser.get(f"/student/chat/{thread['id']}").data.decode()
        self.assertIn("Private chat", page)
        self.assertEqual(self.pupil("Ada Obi").get(f"/student/chat/{thread['id']}").status_code, 404)
        self.assertEqual(self.owner.get(f"/admin/comm/messages/{thread['id']}").status_code, 404)
        browser.post("/student/chat/start", {"to": str(account_a)})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM comm_threads WHERE kind='direct'"), 1)

    def test_pending_pupil_cannot_send_messages(self):
        self.approved_pupil("Ngozi Eze", self.class_a, "A-100")
        self.make_student(self.class_b, "B-100", "Tunde Bello")
        pending, _ = self.signup("Tunde Bello", self.class_b)
        general = self.scalar("SELECT id FROM comm_threads WHERE kind='general'")
        page = pending.post(f"/student/chat/{general}/send", {"body": "Let me in"}).data.decode()
        self.assertIn("not approved", page)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM comm_messages WHERE body='Let me in'"), 0)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH="$PWD" python -m unittest tests.test_student_portal -v`
Expected: FAIL (chat page 404).

- [ ] **Step 3: Add the chat helpers and routes**

Insert inside `register(app)` after `student_media_file`:

```python
    def chat_thread(acc, tid):
        thread = comm.thread_access(tid, "account", acc["id"])
        if not thread or thread["kind"] not in ("general", "direct"):
            return None
        members = comm.thread_members(tid)
        if any(m["member_kind"] != "account" for m in members):
            return None
        if thread["kind"] == "direct" and len(members) != 2:
            return None
        return thread

    def approved_peer(account_id):
        return db.one("""SELECT ca.*, s.class_id, s.active AS student_active
                         FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                         WHERE ca.id=? AND ca.role='student' AND ca.active=1 AND ca.approved=1
                         AND s.active=1""", (account_id,))

    def direct_cards(acc):
        rows = [r for r in comm.thread_rows_for("account", acc["id"]) if r["kind"] == "direct"]
        return comm.thread_cards(rows, "account", acc["id"])

    def peers(acc):
        return db.query("""SELECT ca.id, ca.display_name, c.name AS class_name
                           FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                           JOIN classes c ON c.id=s.class_id
                           WHERE ca.role='student' AND ca.approved=1 AND ca.active=1 AND s.active=1
                           AND ca.id<>? ORDER BY c.sort, c.name, ca.display_name""", (acc["id"],))

    @app.route("/student/chat")
    def student_chat():
        acc = student_portal()
        if not approved(acc):
            return redirect(url_for("student_home"))
        return portal_page("student/chat.html", general=general_thread(), cards=direct_cards(acc),
                           people=peers(acc)[:20])

    @app.route("/student/people")
    def student_people():
        acc = student_portal()
        if not approved(acc):
            return redirect(url_for("student_home"))
        return portal_page("student/people.html", people=peers(acc))

    @app.route("/student/chat/start", methods=["POST"])
    def student_chat_start():
        acc = student_portal()
        if not approved(acc):
            flash("Your form teacher has not approved your account yet, so that page is locked.", "error")
            return redirect(url_for("student_home"))
        target = request.form.get("to", type=int)
        if not target or target == acc["id"] or not approved_peer(target):
            flash("Choose an approved pupil from the list.", "error")
            return redirect(url_for("student_chat"))
        found = comm.find_direct("account", acc["id"], "account", target)
        tid = found["id"] if found else comm.create_thread(
            "direct", None, None, [("account", acc["id"], 1), ("account", target, 1)],
            "account", acc["id"])
        return redirect(url_for("student_thread", tid=tid))

    @app.route("/student/chat/<int:tid>", methods=["GET", "POST"])
    def student_thread(tid):
        acc = student_portal()
        if not approved(acc):
            flash("Your form teacher has not approved your account yet, so that page is locked.", "error")
            return redirect(url_for("student_home"))
        thread = chat_thread(acc, tid)
        if not thread:
            abort(404)
        if request.method == "POST":
            body = request.form.get("body", "").replace("\r", "").strip()[:4000]
            if body:
                comm.insert_message(tid, "account", acc["id"], acc["display_name"], body)
            return redirect(url_for("student_thread", tid=tid))
        msgs = db.query("SELECT * FROM comm_messages WHERE thread_id=? AND deleted=0 ORDER BY id", (tid,))
        comm.mark_read(tid, "account", acc["id"])
        title = "School common room" if thread["kind"] == "general" else comm.thread_label(
            thread, comm.thread_members(tid), "account", acc["id"])
        return portal_page("student/thread.html", thread=thread, msgs=msgs, title=title)

    @app.route("/student/chat/<int:tid>/poll")
    def student_thread_poll(tid):
        acc = student_portal()
        if not acc["approved"] or not chat_thread(acc, tid):
            return jsonify({"error": "forbidden"}), 403
        after = request.args.get("after", type=int) or 0
        rows = db.query("""SELECT id, sender_name, sender_kind, sender_id, body, created
                           FROM comm_messages WHERE thread_id=? AND id>? AND deleted=0 ORDER BY id""",
                        (tid, after))
        comm.mark_read(tid, "account", acc["id"])
        return jsonify({"messages": [dict(r) for r in rows]})
```

- [ ] **Step 4: Add the links, tile and templates**

In `student/layout.html`, after the Resources link:

```html
      <a href="{{ url_for('student_chat') }}" class="{{ 'on' if request.path.startswith('/student/chat') }}">Chat</a>
      <a href="{{ url_for('student_people') }}" class="{{ 'on' if request.path.startswith('/student/people') }}">People</a>
```

In `student/home.html`, inside the approved `.stat-tiles` block, after the Library tile add:

```html
  <a class="tile" href="{{ url_for('student_chat') }}"><strong>{{ unread }}</strong><span>Unread chats</span></a>
```

`schoolsite/templates/student/chat.html`:

```html
{% extends "student/layout.html" %}
{% block title %}Chat · {{ site.name }}{% endblock %}
{% block student %}
<div class="studpagehead"><h1>Chat</h1><a class="btn inline outline" href="{{ url_for('student_people') }}">Find a pupil</a></div>
<div class="studchat">
  <section class="card">
    <h2>Your conversations</h2>
    {% if general %}<a class="chatrow" href="{{ url_for('student_thread', tid=general.id) }}">
      <span class="avatar">#</span><span><strong>School common room</strong><small>Every approved pupil</small></span></a>{% endif %}
    {% for c in cards %}<a class="chatrow" href="{{ url_for('student_thread', tid=c.row.id) }}">
      <span class="avatar">{{ c.label[:1]|upper }}</span><span><strong>{{ c.label }}</strong>
        <small>{{ c.last.sender }}: {{ c.last.text }}</small></span>
      {% if c.unread %}<span class="badge">{{ c.unread }}</span>{% endif %}</a>{% endfor %}
    {% if not cards %}<p class="empty">No private chats yet. Start one from People.</p>{% endif %}
  </section>
  <section class="card">
    <h2>Start a chat</h2>
    <form method="post" action="{{ url_for('student_chat_start') }}" class="stack">{{ csrf_field() }}
      <label>Pupil<select name="to" required>
        <option value="">Choose…</option>
        {% for p in people %}<option value="{{ p.id }}">{{ p.display_name }} · {{ p.class_name }}</option>{% endfor %}
      </select></label>
      <button class="btn inline">Open chat</button>
    </form>
    <p class="meta">A private chat is visible only to the two pupils in it. The common room is visible to every approved pupil.</p>
  </section>
</div>
{% endblock %}
```

`schoolsite/templates/student/people.html`:

```html
{% extends "student/layout.html" %}
{% block title %}People · {{ site.name }}{% endblock %}
{% block student %}
<div class="studpagehead"><h1>Pupils</h1><p class="meta">Approved pupils across the school</p></div>
{% if people %}
<div class="peoplegrid">{% for p in people %}
  <div class="personcard"><span class="avatar">{{ p.display_name[:1]|upper }}</span>
    <span><strong>{{ p.display_name }}</strong><small>{{ p.class_name }}</small></span>
    <form method="post" action="{{ url_for('student_chat_start') }}">{{ csrf_field() }}
      <input type="hidden" name="to" value="{{ p.id }}"><button class="btn small inline">Chat</button></form>
  </div>{% endfor %}
</div>
{% else %}<p class="empty">No other approved pupils yet.</p>{% endif %}
<p class="meta">Only approved pupils appear here. Staff are not part of pupil chats.</p>
{% endblock %}
```

`schoolsite/templates/student/thread.html`:

```html
{% extends "student/layout.html" %}
{% block title %}{{ title }} · {{ site.name }}{% endblock %}
{% block student %}
<div class="chathead">
  <a class="backlink" href="{{ url_for('student_chat') }}">← Chats</a>
  <div class="chat-title"><span class="avatar big">{{ title[:1]|upper }}</span><div><h1>{{ title }}</h1>
    <p class="meta">{% if thread.kind == 'general' %}School common room · every approved pupil{% else %}Private chat · only you two can read it{% endif %}</p></div></div>
</div>
<section class="card chat" data-thread="{{ thread.id }}" data-poll="{{ url_for('student_thread_poll', tid=thread.id) }}" data-me="account:{{ acc.id }}">
  <div class="chatlog" id="chatlog">
    {% for m in msgs %}
    <div class="chatmsg {{ 'me' if m.sender_kind == 'account' and m.sender_id == acc.id }}" data-msg-id="{{ m.id }}">
      <span class="avatar">{{ m.sender_name[:1]|upper }}</span>
      <div class="bubble"><span class="who">{{ m.sender_name }}<time>{{ m.created|comm_dt }}</time></span>
        {% if m.body %}<p>{{ m.body }}</p>{% endif %}</div>
    </div>
    {% else %}<p class="empty">No messages yet. Say hello.</p>{% endfor %}
  </div>
  <form method="post" class="composer">{{ csrf_field() }}
    <label class="sr-only" for="msgbody">Message</label>
    <textarea id="msgbody" name="body" rows="2" maxlength="4000" placeholder="Write a message…"></textarea>
    <div class="composerbar"><button class="btn inline">Send</button></div>
  </form>
</section>
<p class="meta">Private chats between pupils are not visible to other pupils or to teachers. Use the school office for anything urgent.</p>
{% endblock %}
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `PYTHONPATH="$PWD" python -m unittest tests.test_student_portal -v`
Expected: PASS (20 tests).

- [ ] **Step 6: Run the communication suite for regressions**

Run: `PYTHONPATH="$PWD" python -m unittest tests.test_comm -v`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add schoolsite/student.py schoolsite/templates/student tests/test_student_portal.py
git -c user.name="utsusounds-web" -c user.email="utsusounds-web@users.noreply.github.com" commit -m "feat: pupil common room and private pupil chats"
```

---

### Task 8: Styling, documentation, full suite and live restart

**Files:**
- Modify: `schoolsite/static/css/site.css` (append the student section)
- Modify: `README.md` (append the student portal section)
- Modify: `schoolsite/templates/admin/guide.html` (append a guide card)
- Test: full suite

**Interfaces:**
- Consumes: all classes emitted by Tasks 2-7.
- Produces: no new interfaces.

- [ ] **Step 1: Append the student styles**

Append to `schoolsite/static/css/site.css`:

```css
/* Student portal ------------------------------------------------------------ */
.authbody, .studbody { background: var(--bg); }
.authwrap { min-height: 100vh; display: grid; place-content: center; padding: 40px 18px; gap: 18px; }
.authbrand { display: flex; align-items: center; gap: 12px; justify-content: center; text-decoration: none; color: var(--primary); font-family: var(--font-head); font-size: 1.4rem; }
.authbrand img { width: 46px; height: 46px; object-fit: contain; }
.authbrand small { display: block; font-family: var(--font); font-size: .72rem; letter-spacing: .12em; text-transform: uppercase; color: var(--accent); }
.authcard { width: min(440px, 94vw); background: var(--surface); border: 1px solid var(--line); border-radius: 22px; padding: 30px; box-shadow: 0 24px 60px -32px rgba(20, 30, 60, .45); }
.authcard h1 { margin: 0 0 6px; font-family: var(--font-head); }
.authcard label { display: block; margin: 14px 0 0; font-weight: 600; font-size: .9rem; }
.authcard input, .authcard select { width: 100%; margin-top: 6px; padding: 11px 12px; border: 1px solid var(--line); border-radius: 12px; background: #fff; font: inherit; }
.authcard .btn { width: 100%; margin-top: 18px; }
.studwrap { min-height: 100vh; display: flex; flex-direction: column; background: linear-gradient(180deg, var(--paper), var(--bg) 320px); }
.studtop { display: flex; align-items: center; gap: 18px; flex-wrap: wrap; padding: 14px clamp(16px, 4vw, 42px); background: var(--primary); color: var(--on-primary); position: sticky; top: 0; z-index: 40; }
.studbrand { display: flex; align-items: center; gap: 10px; color: inherit; text-decoration: none; font-family: var(--font-head); font-size: 1.05rem; }
.studbrand img { width: 38px; height: 38px; object-fit: contain; }
.studbrand small { display: block; font-family: var(--font); font-size: .66rem; letter-spacing: .14em; text-transform: uppercase; opacity: .8; }
.studnav { display: flex; gap: 4px; flex-wrap: wrap; margin-left: auto; }
.studnav a { color: inherit; text-decoration: none; padding: 8px 12px; border-radius: 999px; font-size: .9rem; opacity: .85; }
.studnav a.on, .studnav a:hover { background: rgba(255, 255, 255, .16); opacity: 1; }
.studnav .badge { background: var(--accent); color: var(--on-accent); margin-left: 6px; }
.studtop form { margin: 0; }
.studtop .link { color: inherit; opacity: .85; }
.studmain { width: min(1120px, 100%); margin: 0 auto; padding: 30px clamp(16px, 4vw, 42px) 70px; flex: 1; }
.studfoot { display: flex; justify-content: space-between; gap: 12px; flex-wrap: wrap; padding: 18px clamp(16px, 4vw, 42px); border-top: 1px solid var(--line); color: var(--muted, #5c6370); font-size: .8rem; }
.studhero { background: var(--surface); border: 1px solid var(--line); border-radius: 26px; padding: clamp(24px, 4vw, 40px); margin-bottom: 24px; }
.studhero.pending { border-left: 5px solid var(--accent); }
.studhero h1 { font-family: var(--font-head); margin: 4px 0 8px; font-size: clamp(1.8rem, 4vw, 2.8rem); }
.studhero .meta { margin: 0 0 6px; }
.studgrid { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 18px; margin-bottom: 22px; }
.studpagehead { display: flex; justify-content: space-between; gap: 14px; align-items: flex-end; flex-wrap: wrap; margin-bottom: 18px; }
.studpagehead h1 { font-family: var(--font-head); margin: 0; }
.weekgrid { display: grid; gap: 14px; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); }
.daycol { background: var(--surface); border: 1px solid var(--line); border-radius: 16px; padding: 14px; }
.daycol h3 { margin: 0 0 10px; font-size: .82rem; letter-spacing: .12em; text-transform: uppercase; color: var(--accent); }
.daycol ol { margin: 0; padding-left: 18px; display: grid; gap: 8px; }
.daycol small { color: var(--muted, #5c6370); }
.resgrid { display: grid; gap: 14px; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); }
.rescard { display: flex; gap: 12px; align-items: flex-start; background: var(--surface); border: 1px solid var(--line); border-radius: 16px; padding: 16px; text-decoration: none; color: inherit; }
.rescard:hover { border-color: var(--accent); }
.rescard .fileicon { font-size: 1.5rem; color: var(--accent); }
.rescard small { display: block; color: var(--muted, #5c6370); margin-top: 4px; }
.studchat { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 18px; }
.studchat .chatrow { display: flex; align-items: center; gap: 12px; padding: 12px 4px; border-bottom: 1px solid var(--line); text-decoration: none; color: inherit; }
.studchat .chatrow:last-child { border-bottom: 0; }
.studchat .chatrow strong { display: block; }
.studchat .chatrow small { color: var(--muted, #5c6370); }
.peoplegrid { display: grid; gap: 12px; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); }
.personcard { display: flex; align-items: center; gap: 12px; background: var(--surface); border: 1px solid var(--line); border-radius: 16px; padding: 14px; }
.personcard small { display: block; color: var(--muted, #5c6370); }
.personcard form { margin-left: auto; }
@media (max-width: 760px) { .studchat { grid-template-columns: 1fr; } .studnav { width: 100%; margin-left: 0; } }
```

- [ ] **Step 2: Document the portal**

Append to `README.md`:

```markdown
## Student portal

Pupils create their own accounts at `/student/signup` with their full school name, class and date of birth. The account stays locked to announcements and the timetable until the form teacher approves it.

1. Under **School records → Set up → Classes and subjects**, give every class a form teacher.
2. New sign-ups appear under **School records → Pupil sign-ups**. A form teacher sees only their own classes; the owner sees every class.
3. Approved pupils sign in at `/student/login` with their full name and password. If two pupils share a name, they also choose their class.

Approved pupils get announcements, their weekly timetable, class resources from the media library, a school-wide common room and private pupil chats. Private chats are visible only to the two pupils; staff are never added. Rename the portal under **Site settings → Communication & Media → Student portal name**.
```

In `schoolsite/templates/admin/guide.html`, immediately before the final `{% endblock %}`, add:

```html
<div class="card"><h2>Pupil accounts (form teachers and owners)</h2>
<p>Pupils create their own account from the public <em>Student portal</em> link using their full school name, class and date of birth. Give each class a form teacher under <em>School records → Classes and subjects</em>: only that teacher can approve sign-ups from the class. Owners can approve any class.</p>
<p>Sign-ups wait under <em>School records → Pupil sign-ups</em>. Until approval, a pupil sees only announcements and the timetable. Approval opens the common room, private pupil chats, class resources and the profile. A refused account cannot sign in; the record stays so the office can investigate a wrong match.</p>
<p>Pupil chats are private between pupils. Staff are never added to them, and private chats do not appear in the staff message list.</p>
</div>
```

- [ ] **Step 3: Run the full suite**

Run: `PYTHONPATH="$PWD" python -m unittest discover tests`
Expected: PASS (all tests). Run in the background and wait for completion.

- [ ] **Step 4: Restart the live site and smoke-test**

Find the process on port 5000, stop it, then start the updated server on the same port:

```bash
netstat -ano | grep ":5000" | grep LISTENING
```

```bash
taskkill //F //PID <pid>
```

```bash
python run.py --host 127.0.0.1 --port 5000
```

Then check `curl -I http://127.0.0.1:5000/student/login` and `curl -I http://127.0.0.1:5000/student/signup` return `200`, and `curl -s http://127.0.0.1:5000/student/login | grep -o "Sign in"` prints `Sign in`. The v10 migration runs on the live database on this restart; it only adds columns, backfills pupil login names and seeds the common room.

- [ ] **Step 5: Commit**

```bash
git add schoolsite/static/css/site.css README.md schoolsite/templates/admin/guide.html
git -c user.name="utsusounds-web" -c user.email="utsusounds-web@users.noreply.github.com" commit -m "docs: student portal styling and setup guide"
```

---

## Self-Review

**Spec coverage**

| Spec requirement | Task |
| --- | --- |
| Schema v10: form teacher, login name, approval, general room | 1 |
| Signup identity: full name + class + date of birth, zero-match guidance, duplicate refusal | 2 |
| Pending account can sign in but only sees announcements and timetable | 2, 3, 5 |
| Form teacher approves own class; owner approves all; refusal keeps record | 4 |
| Full-name login, duplicate-name class picker, throttling | 3 |
| Branded portal shell, home, announcements, timetable, profile | 5 |
| Class resources and protected media access | 6 |
| School-wide common room, private pupil chats, no staff/peer visibility | 7 |
| Admin-configurable portal label | 1, 3 |
| Tests 1–11 from the spec | 1–7 |
| Documentation and live restart | 8 |

Build 2 (assignments, teacher workspace, class-targeted delivery) and build 3 (consented reporting, reactions, e-book, live polish) are separate plans per the spec.

**Placeholder scan:** no TBD/TODO steps; every code step contains complete code; commands include expected results.

**Type consistency:** `norm_name`, `student_portal`, `login_rows`, `general_thread`, `join_general`, `create_signup`, `approved`, `latest_news`, `today_lessons`, `peer_count`, `portal_page`, `chat_thread`, `approved_peer`, `signup_rows`, `signup_count` are defined before use and reused with the same signatures in later tasks. Route names match templates and tests.