import csv
import datetime
import io
import re
import sqlite3
import time
from urllib.parse import parse_qs, urlparse

from flask import (Response, abort, current_app, flash, redirect, render_template, request, send_file,
                   session, url_for)

from . import calls, crud, db, forms, looks, media, security, settings, workflow, operations
from .security import admin_required

APP_STATUSES = ["new", "contacted", "admitted", "declined"]
VIDEO_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "www.youtu.be",
               "youtube-nocookie.com", "www.youtube-nocookie.com", "vimeo.com", "www.vimeo.com", "player.vimeo.com"}
PENDING_SECONDS = 10 * 60
TIMING_HASH = security.hash_pw("not-a-real-password, used to equalise sign-in timing")
def embed_source(raw):
    """Turn a YouTube or Vimeo watch link into a privacy-friendly embed URL. Returns None for anything else."""
    raw = (raw or "").strip()
    if not raw.lower().startswith(("https://", "http://")) or len(raw) > 500:
        return None
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    if host not in VIDEO_HOSTS:
        return None
    path = parsed.path
    if host.endswith("vimeo.com"):
        found = re.search(r"/(?:video/)?([0-9]{5,15})(?:/|$)", path)
        return f"https://player.vimeo.com/video/{found.group(1)}" if found else None
    if host.endswith("youtu.be"):
        found = re.fullmatch(r"/([A-Za-z0-9_-]{11})/?", path)
        return f"https://www.youtube-nocookie.com/embed/{found.group(1)}" if found else None
    found = re.search(r"^/(?:embed|shorts|live)/([A-Za-z0-9_-]{11})(?:/|$)", path)
    if found:
        return f"https://www.youtube-nocookie.com/embed/{found.group(1)}"
    video_id = parse_qs(parsed.query).get("v", [""])[0]
    return f"https://www.youtube-nocookie.com/embed/{video_id}" if re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id) else None




def register(app):
    def counts():
        if not security.can("admissions"):
            return 0, 0
        return (db.one("SELECT COUNT(*) FROM applications WHERE status='new'")[0], db.one("SELECT COUNT(*) FROM messages WHERE handled=0")[0])
    app.jinja_env.globals["admin_counts"] = counts

    # ---------------- sign-in ----------------
    @app.route("/admin/setup", methods=["GET", "POST"])
    def admin_setup():
        if db.one("SELECT 1 FROM admins"):
            return redirect(url_for("admin_login"))
        if request.remote_addr not in ("127.0.0.1", "::1"):
            abort(403, "Create the first owner account locally before exposing the website.")
        if request.method == "POST":
            u, p = request.form.get("username", "").strip().lower(), request.form.get("password", "")
            if not 3 <= len(u) <= 80 or not 8 <= len(p) <= 256:
                flash("Use 3–80 characters for the username and 8–256 for the password.", "error")
            else:
                db.execute("INSERT INTO admins(username, password_hash) VALUES(?,?)", (u, security.hash_pw(p)))
                flash("Admin account created. Please log in.", "success")
                return redirect(url_for("admin_login"))
        return render_template("admin/setup.html")

    def log_event(actor, action, target=""):
        db.execute("INSERT INTO audit_log(actor,action,target) VALUES(?,?,?)", (actor, action, str(target)[:200]))

    def finish_sign_in(row, nxt=""):
        session.clear()
        session["admin_id"] = row["id"]
        session["session_version"] = row["session_version"]
        session.permanent = True
        log_event(row["username"], "Signed in")
        if not nxt == "/admin" and not nxt.startswith("/admin/"):
            nxt = url_for("admin_home")
        return redirect(nxt)

    @app.route("/admin/login", methods=["GET", "POST"])
    def admin_login():
        if not db.one("SELECT 1 FROM admins"):
            return redirect(url_for("admin_setup"))
        if request.method == "POST":
            name = request.form.get("username", "").strip().lower()[:80]
            key = f"login:{name}"
            ip_key = f"login-ip:{request.remote_addr}"
            row = db.one("SELECT * FROM admins WHERE username=?", (name,))
            password_ok = security.check_pw(row["password_hash"] if row else TIMING_HASH, request.form.get("password", ""))
            if security.throttled(key, 6, 300) or security.throttled(ip_key, 30, 300):
                flash("Too many wrong attempts. Please wait 5 minutes.", "error")
            elif row and password_ok:
                nxt = request.args.get("next", "")
                if row["totp_enabled"]:
                    session.clear()
                    session["pending_2fa"] = {"id": row["id"], "at": time.time(), "next": nxt}
                    log_event(row["username"], "Password correct, waiting for code")
                    return redirect(url_for("admin_verify"))
                return finish_sign_in(row, nxt)
            else:
                security.record(key)
                security.record(ip_key)
                log_event(name or "unknown", "Wrong password", request.remote_addr or "")
                flash("Wrong username or password.", "error")
        return render_template("admin/login.html")

    @app.route("/admin/verify", methods=["GET", "POST"])
    def admin_verify():
        pending = session.get("pending_2fa") or {}
        row = db.one("SELECT * FROM admins WHERE id=?", (pending.get("id"),)) if pending.get("id") else None
        if not row or not row["totp_enabled"] or time.time() - pending.get("at", 0) > PENDING_SECONDS:
            session.pop("pending_2fa", None)
            if request.method == "POST" or pending:
                flash("Please sign in again.", "error")
            return redirect(url_for("admin_login"))
        key, ip_key = f"verify:{row['id']}", f"verify-ip:{request.remote_addr}"

        def rejected(message, why):
            security.record(key)
            security.record(ip_key)
            log_event(row["username"], "Wrong sign-in code", why)
            flash(message, "error")

        if request.method == "POST":
            code = request.form.get("code", "").strip()
            recovery = request.form.get("recovery", "").strip()
            if security.throttled(key, 6, 300) or security.throttled(ip_key, 30, 300):
                flash("Too many wrong codes. Please wait 5 minutes.", "error")
            elif code:
                counter = security.totp_counter(row["totp_secret"], code)
                if counter and counter > row["totp_last_counter"]:
                    db.execute("UPDATE admins SET totp_last_counter=? WHERE id=?", (counter, row["id"]))
                    return finish_sign_in(row, pending.get("next", ""))
                rejected("That code has already been used. Wait for the next one." if counter else
                         "That code is not right. Check the clock on your phone and try again.", "totp")
            elif recovery:
                rest = security.recovery_use(row["recovery_hashes"], recovery)
                if rest is None:
                    rejected("That recovery code is not valid. It may already have been used.", "recovery")
                else:
                    db.execute("UPDATE admins SET recovery_hashes=? WHERE id=?", (rest, row["id"]))
                    log_event(row["username"], "Used a recovery code")
                    return finish_sign_in(row, pending.get("next", ""))
            else:
                flash("Enter the 6-digit code from your authenticator app.", "error")
        return render_template("admin/verify.html", username=row["username"])

    @app.route("/admin/verify/cancel", methods=["POST"])
    def admin_verify_cancel():
        session.pop("pending_2fa", None)
        return redirect(url_for("admin_login"))

    @app.route("/admin/logout", methods=["POST"])
    def admin_logout():
        if security.current_admin():
            security.audit("Signed out")
        session.clear()
        return redirect(url_for("home"))

    # ---------------- dashboard ----------------
    @app.route("/admin")
    @admin_required
    def admin_home():
        role = security.current_admin()["role"]
        if role == "admissions":
            return redirect(url_for("inbox"))
        if role == "teacher":
            return redirect(url_for("records_home"))
        n = lambda sql: db.one(sql)[0]
        s = settings.all()
        today = datetime.date.today()
        days = [(today - datetime.timedelta(days=i)).isoformat() for i in range(13, -1, -1)]
        counts = {r["day"]: r["count"] for r in db.query("SELECT * FROM visits")}
        series = [(d[5:], counts.get(d, 0)) for d in days]
        checklist = [
            ("Add your school logo", bool(s["logo"]), url_for("settings_group", group="identity")),
            ("Add your address and phone number", bool(s["address"] and s["phone"]), url_for("settings_group", group="contact")),
            ("Write something on the home page welcome", bool(s["welcome_text"]), url_for("settings_group", group="home")),
            ("Add School life pictures", n("SELECT COUNT(*) FROM banners") > 0, url_for("banners_new")),
            ("Post your first news item", n("SELECT COUNT(*) FROM news") > 0, url_for("news_new")),
            ("Add your staff", n("SELECT COUNT(*) FROM staff") > 0, url_for("staff_new")),
            ("Add photos to the gallery", n("SELECT COUNT(*) FROM gallery") > 0, url_for("gallery_admin")),
        ]
        if security.can("content"):
            checklist.append(("Add a video", n("SELECT COUNT(*) FROM videos") > 0, url_for("videos_new")))
        if security.can("calls"):
            checklist.append(("Try a private video call", n("SELECT COUNT(*) FROM calls") > 0, url_for("calls_admin")))
        if security.can("records"):
            checklist.append(("Set up classes and pupils", n("SELECT COUNT(*) FROM classes") > 0 and n("SELECT COUNT(*) FROM students") > 0,
                              url_for("records_home")))
            checklist.append(("Record assessment scores", n("SELECT COUNT(*) FROM scores") > 0, url_for("records_scores")))
        if security.can("owner"):
            checklist += [
                ("Set class fees", n("SELECT COUNT(*) FROM fee_items") > 0, url_for("fees_home")),
                ("Build the timetable", n("SELECT COUNT(*) FROM timetable") > 0, url_for("records_timetable")),
                ("Open or schedule admissions", bool(s["accept_applications"] == "1" or s["admissions_start"] or s["admissions_end"]),
                 url_for("settings_group", group="admissions")),
                ("Turn on email delivery", operations.smtp_config()[0] is not None, url_for("operations_page")),
                ("Invite staff with a role", n("SELECT COUNT(*) FROM admins") > 1, url_for("admins")),
                ("Check that backups run", bool(list(operations.backup_folder().glob("school-backup-*.zip"))), url_for("operations_page")),
            ]
        return render_template("admin/home.html", checklist=checklist, done=sum(1 for _, ok, _ in checklist if ok),
                               series=series, peak=max([c for _, c in series] + [1]),
                               today=counts.get(today.isoformat(), 0), week=sum(c for _, c in series[-7:]),
                               total=n("SELECT COALESCE(SUM(count),0) FROM visits"),
                               new_apps=n("SELECT COUNT(*) FROM applications WHERE status='new'"),
                               new_msgs=n("SELECT COUNT(*) FROM messages WHERE handled=0"),
                               recent_apps=db.query("SELECT * FROM applications ORDER BY id DESC LIMIT 4") if security.can("admissions") else [],
                               recent_msgs=db.query("SELECT * FROM messages ORDER BY id DESC LIMIT 4") if security.can("admissions") else [],
                               pupils=n("SELECT COUNT(*) FROM students WHERE active=1") if security.can("records") else 0,
                               current_term=db.one("SELECT * FROM terms ORDER BY is_current DESC, session DESC, id DESC LIMIT 1")
                               if security.can("records") else None)

    @app.route("/admin/guide")
    @admin_required
    def admin_guide():
        me = security.current_admin()
        s = settings.all()
        n = lambda sql: db.one(sql)[0]
        steps = []
        if me["role"] == "owner":
            steps = [
                ("Add the school name, motto and logo", bool(s["school_name"] and s["logo"]),
                 url_for("settings_group", group="identity"),
                 "Shown in the menu, the browser tab and the first-visit loading screen."),
                ("Add contact details and WhatsApp", bool(s["phone"] and (s["email"] or s["address"])),
                 url_for("settings_group", group="contact"),
                 "Parents use these to reach the school; the WhatsApp button is built from the number."),
                ("Write the home page welcome", bool(s["welcome_text"]),
                 url_for("settings_group", group="home"),
                 "Empty home sections stay hidden, so add a short welcome and some School life pictures."),
                ("Publish your pages", n("SELECT COUNT(*) FROM pages WHERE published=1") > 0,
                 url_for("pages_list"),
                 "Pages appear in the menu only after they are published."),
                ("Post news, staff or photos", n("SELECT COUNT(*) FROM news") + n("SELECT COUNT(*) FROM staff") + n("SELECT COUNT(*) FROM gallery") > 0,
                 url_for("news_list"),
                 "These sections stay hidden until they have content."),
                ("Open or schedule admissions", bool(s["accept_applications"] == "1" or s["admissions_start"] or s["admissions_end"]),
                 url_for("settings_group", group="admissions"),
                 "The form closes automatically outside the dates you set."),
                ("Choose a separate staff notification email (optional)", bool(s["notification_email"]),
                 url_for("settings_group", group="admissions"),
                 "Alerts go here; if empty, they go to the sending address."),
                ("Turn on email delivery", operations.smtp_config()[0] is not None,
                 url_for("operations_page"),
                 "Add the mail provider app password to data/school.env, restart, then send a test email."),
                ("Turn on two-step sign-in", db.one("SELECT totp_enabled FROM admins WHERE id=?", (me["id"],))[0] == 1,
                 url_for("admin_security"),
                 "Your password plus a 6-digit code from your phone, with 10 one-time recovery codes if the phone is lost."),
                ("Invite other staff with a role", n("SELECT COUNT(*) FROM admins") > 1,
                 url_for("admins"),
                 "Owners manage everything; editors change content; admissions staff see the inbox; teachers get records for their classes and private calls."),
                ("Add a video", n("SELECT COUNT(*) FROM videos") > 0,
                 url_for("videos_new"),
                 "Upload an MP4 or WebM, or paste a YouTube or Vimeo link. The Videos menu link appears automatically."),
                ("Try a private video call", n("SELECT COUNT(*) FROM calls") > 0,
                 url_for("calls_admin"),
                 "Create a room, copy the private link and send it to one parent or colleague. Links expire."),
                ("Set up classes, subjects and pupils", n("SELECT COUNT(*) FROM students") > 0
                 and n("SELECT COUNT(*) FROM class_subjects") > 0, url_for("records_home"),
                 "Add classes and subjects, then assign a teacher to each class subject. Teachers only see their own classes."),
                ("Create a term and record scores", n("SELECT COUNT(*) FROM terms") > 0
                 and n("SELECT COUNT(*) FROM scores") > 0, url_for("records_scores"),
                 "Choose assessment weights and grades first. Scores are checked against each maximum."),
                ("Print and publish a report card", n("SELECT COUNT(*) FROM terms WHERE published=1") > 0,
                 url_for("records_reports"),
                 "Open a report to add comments and print it. Publishing locks scores and comments for the term."),
                ("Let parents check results", n("SELECT COUNT(*) FROM terms WHERE published=1") > 0,
                 url_for("results_check"),
                 "After publishing, families use the admission number and date of birth at /results."),
                ("Set class fees and record payments", n("SELECT COUNT(*) FROM fee_items") > 0,
                 url_for("fees_home"),
                 "Add what each class pays for the term, generate invoices, then record full or part payments and print receipts."),
                ("Build a class timetable", n("SELECT COUNT(*) FROM timetable") > 0,
                 url_for("records_timetable"),
                 "Fill the week and print it. You are warned if a teacher is put in two classes at once."),
                ("Check that backups run", bool(list(operations.backup_folder().glob("school-backup-*.zip"))),
                 url_for("operations_page"),
                 "A backup is taken every 24 hours while the site runs; keep an off-device copy."),
            ]
        smtp_ready = operations.smtp_config()[0] is not None
        return render_template("admin/guide.html", steps=steps, done=sum(1 for _, ok, _, _ in steps if ok),
                               role=me["role"], smtp_ready=smtp_ready)

    @app.route("/admin/reset-visits", methods=["POST"])
    @admin_required
    def reset_visits():
        """Zero the visit counter (for example after testing the site before launch). Applications and messages are not touched."""
        db.execute("DELETE FROM visits")
        flash("The visit counter has been set back to zero.", "success")
        return redirect(url_for("admin_home"))

    # ---------------- settings (generated from settings.DEFS) ----------------
    @app.route("/admin/settings/<group>", methods=["GET", "POST"])
    @admin_required
    def settings_group(group):
        info = next((g for g in settings.GROUPS if g[0] == group), None)
        if not info:
            abort(404)
        fields = forms.resolve([x for x in settings.DEFS if x["group"] == group])
        values, errors = dict(settings.all()), {}
        if request.method == "POST":
            new, errors = settings.save_group(group, request.form, request.files)
            if not errors:
                security.audit("Settings updated", group)
                flash("Saved. Your changes are live on the website now.", "success")
                return redirect(request.path)
            values.update(new)
        return render_template("admin/settings.html", group=group, title=info[1], blurb=info[2], fields=fields, values=values, errors=errors)

    # ---------------- simple content lists ----------------
    def page_saved(row_id, v, was_edit):
        if not was_edit and v.get("add_to_menu"):
            url = f"/p/{v['slug']}"
            if not db.one("SELECT 1 FROM menu_items WHERE url=?", (url,)):
                db.execute("INSERT INTO menu_items(label, url, sort, visible) VALUES(?,?,(SELECT COALESCE(MAX(sort),0)+1 FROM menu_items),1)", (v["title"], url))

    yn = lambda col: f"CASE {col} WHEN 1 THEN 'Yes' ELSE 'No' END"
    c = lambda **kw: crud.register(app, admin_required, **kw)
    c(slug="pages", title="Pages", singular="Page", table="pages", after_save=page_saved, protect="builtin",
      note="About and Academics are built in. Add any other page you like (History, Facilities, Careers…).",
      fields=[{"name": "title", "label": "Page title", "required": True, "maxlength": 120},
              {"name": "slug", "label": "Web address ending", "type": "slug", "required": True, "help": "For example: our-history. The page will be at /p/our-history"},
              {"name": "body", "label": "Page text", "type": "textarea", "maxlength": 50000, "rich": True,
               "help": "Use the toolbar for headings, bold, colour, lists, links and alignment."},
              {"name": "published", "label": "Show this page on the website", "type": "bool"},
              {"name": "add_to_menu", "label": "Also add it to the menu (new pages only)", "type": "bool", "virtual": True}],
      columns=[("title", "Title"), ("slug", "Address"), ("shown", "Shown")],
      list_sql=f"SELECT id, title, '/p/' || slug AS slug, {yn('published')} AS shown FROM pages ORDER BY builtin DESC, title")
    c(slug="news", title="News and events", singular="Post",
      table="news", note="Tick “This is an event” to show it on the Events page with its date.",
      fields=[{"name": "title", "label": "Title", "required": True, "maxlength": 160},
              {"name": "summary", "label": "Short summary (shown in lists)", "maxlength": 300},
              {"name": "body", "label": "Full text", "type": "textarea", "maxlength": 30000, "rich": True},
              {"name": "image", "label": "Photo (optional)", "type": "image", "folder": "news", "max_px": 1400},
              {"name": "is_event", "label": "This is an event", "type": "bool"},
              {"name": "event_date", "label": "Event date", "type": "date"},
              {"name": "event_time", "label": "Event time (e.g. 10:00 am)", "maxlength": 30},
              {"name": "location", "label": "Event location", "maxlength": 120},
              {"name": "published", "label": "Show on the website", "type": "bool"}],
      columns=[("title", "Title"), ("kind", "Type"), ("event_date", "Event date"), ("shown", "Shown")],
      list_sql=f"SELECT id, title, CASE is_event WHEN 1 THEN 'Event' ELSE 'News' END AS kind, event_date, {yn('published')} AS shown FROM news ORDER BY id DESC")
    c(slug="staff", title="Staff", singular="Staff member", table="staff",
      fields=[{"name": "name", "label": "Name", "required": True, "maxlength": 100},
              {"name": "role", "label": "Role (e.g. Mathematics teacher)", "required": True, "maxlength": 100},
              {"name": "bio", "label": "Short bio", "type": "textarea", "maxlength": 1000, "rich": True},
              {"name": "photo", "label": "Photo", "type": "image", "folder": "people", "max_px": 600},
              {"name": "sort", "label": "Order on the page (1 comes first)", "type": "number", "min": 0, "max": 999}],
      columns=[("name", "Name"), ("role", "Role"), ("sort", "Order")], list_sql="SELECT id, name, role, sort FROM staff ORDER BY sort, name")
    c(slug="banners", title="School life pictures", singular="Picture", table="banners",
      note="Add real photos of pupils, lessons and events. One picture can be the big hero at the top of the home page; every other published picture appears in the School life strip, shown whole and uncropped. Nothing appears until you add one.",
      fields=[{"name": "image", "label": "Picture", "type": "image", "folder": "banners", "max_px": 2000,
               "required": True, "dimensions": ("width", "height"),
               "help": "A wide photo works best for the hero. Every picture keeps its own shape and is shown whole."},
              {"name": "width", "type": "number", "virtual": True, "column": True, "default": 0},
              {"name": "height", "type": "number", "virtual": True, "column": True, "default": 0},
              {"name": "is_hero", "label": "Use as the big home-page hero", "type": "bool",
               "help": "Only one picture can be the hero. If several are ticked, the first in order is used."},
              {"name": "title", "label": "Heading on the picture (optional)", "maxlength": 120},
              {"name": "subtitle", "label": "Short line under the heading (optional)", "maxlength": 250},
              {"name": "button_text", "label": "Button text (optional)", "maxlength": 30},
              {"name": "button_url", "label": "Button link", "type": "url", "help": "/admissions for a page on this site, or https://… for another site."},
              {"name": "text_align", "label": "Hero text alignment", "type": "select", "default": "left",
               "options": [("left", "Left"), ("center", "Centred"), ("right", "Right")]},
              {"name": "hero_height", "label": "Hero height", "type": "select", "default": "medium",
               "options": [("compact", "Compact"), ("medium", "Medium"), ("tall", "Tall")]},
              {"name": "overlay", "label": "Dark overlay over the hero", "type": "range", "default": 35, "min": 0, "max": 80,
               "help": "Helps white text stay readable on a bright photo."},
              {"name": "focus", "label": "Which part of the hero photo to keep in view", "type": "select", "default": "center",
               "options": [("center", "Centre"), ("top center", "Top"), ("bottom center", "Bottom"),
                           ("left center", "Left"), ("right center", "Right")]},
              {"name": "mobile_image", "label": "Picture for phones (optional)", "type": "image", "folder": "banners", "max_px": 1400,
               "help": "A tall or tightly framed version of the hero photo for small screens. Leave empty to use the main picture."},
              {"name": "brightness", "label": "Brightness", "type": "range", "default": 100, "min": 50, "max": 150,
               "help": "The whole picture is always shown; adjust how bright or rich it looks."},
              {"name": "contrast", "label": "Contrast", "type": "range", "default": 100, "min": 50, "max": 150},
              {"name": "saturation", "label": "Colour strength", "type": "range", "default": 100, "min": 50, "max": 150},
              {"name": "sort", "label": "Order (1 comes first)", "type": "number", "min": 0, "max": 999},
              {"name": "published", "label": "Show on the website", "type": "bool"}],
      columns=[("title", "Heading"), ("sort", "Order"), ("shown", "Shown")],
      list_sql=f"SELECT id, COALESCE(NULLIF(title, ''), '(no heading)') AS title, sort, {yn('published')} AS shown FROM banners ORDER BY sort, id")
    c(slug="faqs", title="FAQ", singular="Question", table="faqs",
      fields=[{"name": "question", "label": "Question", "required": True, "maxlength": 250},
              {"name": "answer", "label": "Answer", "type": "textarea", "required": True, "maxlength": 5000, "rich": True},
              {"name": "sort", "label": "Order (1 comes first)", "type": "number", "min": 0, "max": 999},
              {"name": "published", "label": "Show on the website", "type": "bool"}],
      columns=[("question", "Question"), ("sort", "Order"), ("shown", "Shown")],
      list_sql=f"SELECT id, question, sort, {yn('published')} AS shown FROM faqs ORDER BY sort, id")
    c(slug="downloads", title="Downloads", singular="Download", table="downloads",
      note="Upload the prospectus, school calendar, application forms and so on. Add “Downloads” to the menu under Menu if you want a link.",
      fields=[{"name": "title", "label": "Title", "required": True, "maxlength": 120},
              {"name": "description", "label": "Description", "maxlength": 300},
              {"name": "filename", "label": "File", "type": "file", "required": True},
              {"name": "sort", "label": "Order (1 comes first)", "type": "number", "min": 0, "max": 999},
              {"name": "published", "label": "Show on the website", "type": "bool"}],
      columns=[("title", "Title"), ("file", "File"), ("shown", "Shown")],
      list_sql=f"SELECT id, title, filename AS file, {yn('published')} AS shown FROM downloads ORDER BY sort, id")
    c(slug="features", title="Home features", singular="Feature card", table="features",
      note="The “Why families choose us” cards on the home page.",
      fields=[{"name": "icon", "label": "Icon (an emoji, e.g. 📚)", "maxlength": 8},
              {"name": "title", "label": "Title", "required": True, "maxlength": 60},
              {"name": "text", "label": "Text", "maxlength": 250},
              {"name": "sort", "label": "Order (1 comes first)", "type": "number", "min": 0, "max": 999}],
      columns=[("icon", "Icon"), ("title", "Title"), ("sort", "Order")], list_sql="SELECT id, icon, title, sort FROM features ORDER BY sort, id")
    c(slug="testimonials", title="Testimonials", singular="Testimonial", table="testimonials",
      fields=[{"name": "name", "label": "Name", "required": True, "maxlength": 80},
              {"name": "role", "label": "Who they are (e.g. Parent of a JSS 2 student)", "maxlength": 100},
              {"name": "quote", "label": "What they said", "type": "textarea", "required": True, "maxlength": 600, "rich": True},
              {"name": "sort", "label": "Order (1 comes first)", "type": "number", "min": 0, "max": 999},
              {"name": "published", "label": "Show on the website", "type": "bool"}],
      columns=[("name", "Name"), ("quote", "Quote"), ("shown", "Shown")],
      list_sql=f"SELECT id, name, quote, {yn('published')} AS shown FROM testimonials ORDER BY sort, id")
    def branches_saved(row_id, v, was_edit):
        if v.get("is_main"):
            db.execute("UPDATE branches SET is_main=0 WHERE id<>?", (row_id,))

    c(slug="branches", title="Branches", singular="Branch", table="branches", after_save=branches_saved,
      note="Publish a campus to show it on the Branches page with its own address and contacts. Classes can belong to a branch, and families choose a campus on the admissions form. Once two or more branches are published, a Branches link is added to the menu automatically.",
      fields=[{"name": "name", "label": "Branch name", "required": True, "maxlength": 80,
               "help": "For example “Main Campus” or “Ajah Campus”."},
              {"name": "short_name", "label": "Short name (optional)", "maxlength": 30},
              {"name": "address", "label": "Address", "type": "textarea", "maxlength": 300},
              {"name": "phone", "label": "Phone", "maxlength": 40},
              {"name": "email", "label": "Email", "type": "email"},
              {"name": "hours", "label": "Opening hours", "maxlength": 120, "help": "For example Mon–Fri, 8am–4pm."},
              {"name": "map_url", "label": "Map link (optional)", "type": "url"},
              {"name": "note", "label": "Short description", "type": "textarea", "maxlength": 600, "rich": True},
              {"name": "photo", "label": "Campus photo (optional)", "type": "image", "folder": "branches", "max_px": 1600},
              {"name": "is_main", "label": "This is the main campus", "type": "bool",
               "help": "The main campus address replaces the school address in the thin bar at the top of the site."},
              {"name": "sort", "label": "Order (1 comes first)", "type": "number", "min": 0, "max": 999},
              {"name": "published", "label": "Show on the website", "type": "bool"}],
      columns=[("name", "Branch"), ("place", "Address"), ("main", "Main"), ("shown", "Shown")],
      list_sql=f"SELECT id, name, COALESCE(address,'') AS place, CASE is_main WHEN 1 THEN 'Yes' ELSE '' END AS main, {yn('published')} AS shown FROM branches ORDER BY is_main DESC, sort, name")
    c(slug="menu", title="Menu", singular="Menu item", table="menu_items",
      note="The links across the top of the website. Change the order with the number (1 comes first), hide items, or add your own links.",
      fields=[{"name": "label", "label": "Text", "required": True, "maxlength": 30},
              {"name": "url", "label": "Link", "type": "url", "required": True, "help": "/about for a page on this site, or https://… for another site."},
              {"name": "sort", "label": "Order (1 comes first)", "type": "number", "min": 0, "max": 999},
              {"name": "visible", "label": "Show in the menu", "type": "bool"}],
      columns=[("label", "Text"), ("url", "Link"), ("sort", "Order"), ("shown", "Shown")],
      list_sql=f"SELECT id, label, url, sort, {yn('visible')} AS shown FROM menu_items ORDER BY sort, id")

    # ---------------- parent and staff video calls ----------------
    def staff_call(cid):
        row = db.one("SELECT * FROM calls WHERE id=?", (cid,))
        me = security.current_admin()
        if not row or (me["role"] != "owner" and row["host"] != me["username"]):
            abort(404)
        return row

    @app.route("/admin/calls", methods=["GET", "POST"])
    @admin_required
    def calls_admin():
        if request.method == "POST":
            title = request.form.get("title", "").strip()[:100]
            audience = request.form.get("audience", "parent")
            try:
                hours = int(request.form.get("hours", calls.DEFAULT_HOURS))
            except (TypeError, ValueError):
                hours = calls.DEFAULT_HOURS
            hours = max(1, min(hours, calls.MAX_HOURS))
            if not title:
                flash("Give the meeting a short name, for example “JSS 2 parent meeting”.", "error")
            elif audience not in ("parent", "staff"):
                flash("Choose who the meeting is for.", "error")
            else:
                token, token_hash = calls.new_token()
                cid = db.execute("INSERT INTO calls(title,room,token_hash,host,audience,expires) VALUES(?,?,?,?,?,?)",
                                 (title, calls.new_room(), token_hash, security.current_admin()["username"],
                                  audience, time.time() + hours * 3600))
                session["call_invite"] = calls.invite_url(token)
                security.audit("Call room created", f"call/{cid}")
                flash("Room created. Copy the private link and send it to the other person.", "success")
                return redirect(url_for("calls_admin"))
        me = security.current_admin()
        if me["role"] == "owner":
            rows = db.query("SELECT * FROM calls ORDER BY id DESC LIMIT 100")
        else:
            rows = db.query("SELECT * FROM calls WHERE host=? ORDER BY id DESC LIMIT 100", (me["username"],))
        now = time.time()
        rooms = []
        for row in rows:
            room = dict(row)
            room["open"] = calls.active(row, now)
            room["status"] = "Open" if room["open"] else ("Closed" if row["state"] == "closed" else "Expired")
            room["expires_text"] = datetime.datetime.fromtimestamp(row["expires"]).strftime("%d %b %Y, %H:%M")
            rooms.append(room)
        return render_template("admin/calls.html", rooms=rooms, invite=session.pop("call_invite", ""),
                               video_domain=current_app.config["VIDEO_DOMAIN"], max_hours=calls.MAX_HOURS)

    @app.route("/admin/calls/<int:cid>/link", methods=["POST"])
    @admin_required
    def call_link(cid):
        row = staff_call(cid)
        if not calls.active(row):
            flash("That room has ended. Create a new room to invite someone.", "error")
        else:
            token, token_hash = calls.new_token()
            db.execute("UPDATE calls SET token_hash=? WHERE id=?", (token_hash, cid))
            session["call_invite"] = calls.invite_url(token)
            security.audit("Call link replaced", f"call/{cid}")
            flash("New link created. The previous link has stopped working.", "success")
        return redirect(url_for("calls_admin"))

    @app.route("/admin/calls/<int:cid>/close", methods=["POST"])
    @admin_required
    def call_close(cid):
        staff_call(cid)
        db.execute("UPDATE calls SET state='closed' WHERE id=?", (cid,))
        security.audit("Call room closed", f"call/{cid}")
        flash("Room closed. Anyone using the old link will be turned away.", "success")
        return redirect(url_for("calls_admin"))

    @app.route("/admin/calls/<int:cid>/join")
    @admin_required
    def call_staff_join(cid):
        row = staff_call(cid)
        if not calls.active(row):
            flash("That room has ended. Create a new room to invite someone.", "error")
            return redirect(url_for("calls_admin"))
        return render_template("call.html", title=row["title"], audience=row["audience"],
                               room_url=calls.room_url(current_app.config["VIDEO_DOMAIN"], row["room"]),
                               is_staff=True, expires=row["expires"])

    # ---------------- videos ----------------
    def video_form(existing=None):
        values = dict(existing) if existing else {"sort": 0, "published": 1}
        errors = {}
        if request.method == "POST":
            title = request.form.get("title", "").strip()[:120]
            description = request.form.get("description", "").strip()[:2000]
            try:
                sort = max(0, min(999, int(request.form.get("sort", "0") or 0)))
            except ValueError:
                sort = 0
            published = 1 if request.form.get("published") else 0
            link = request.form.get("url", "").strip()[:500]
            upload = request.files.get("video")
            has_file = bool(upload and upload.filename)
            values.update(title=title, description=description, sort=sort, published=published, url=link)
            if not title:
                errors["title"] = "Give the video a title."
            if has_file and link:
                errors["source"] = "Choose either a link or a file, not both."
            elif not has_file and not link and not existing:
                errors["source"] = "Paste a YouTube or Vimeo link, or upload an MP4 or WebM file."
            if not errors:
                source = kind = None
                if has_file:
                    try:
                        source = media.save_video(upload)
                        kind = "upload"
                    except ValueError as e:
                        errors["source"] = str(e)
                elif link:
                    source = embed_source(link)
                    if source:
                        kind = "embed"
                    else:
                        errors["source"] = "Paste a YouTube or Vimeo video link, or upload a file."
                if not errors:
                    old = dict(existing) if existing else None
                    try:
                        if existing:
                            db.execute("UPDATE videos SET title=?,description=?,kind=?,source=?,sort=?,published=? WHERE id=?",
                                       (title, description, kind or old["kind"], source or old["source"], sort, published, existing["id"]))
                            saved = existing["id"]
                        else:
                            saved = db.execute("INSERT INTO videos(title,description,kind,source,sort,published) VALUES(?,?,?,?,?,?)",
                                               (title, description, kind, source, sort, published))
                    except Exception:
                        if source and kind == "upload":
                            media.delete(source)
                        raise
                    if source and old and old["kind"] == "upload" and old["source"] != source:
                        media.delete(old["source"])
                    security.audit("Video updated" if existing else "Video added", f"videos/{saved}")
                    flash("Saved.", "success")
                    return redirect(url_for("videos_admin"))
        return render_template("admin/video_form.html", values=values, errors=errors, editing=bool(existing),
                               current=dict(existing) if existing else None)

    @app.route("/admin/videos")
    @admin_required
    def videos_admin():
        return render_template("admin/videos.html", videos=db.query("SELECT * FROM videos ORDER BY sort, id"))

    @app.route("/admin/videos/new", methods=["GET", "POST"])
    @admin_required
    def videos_new():
        return video_form()

    @app.route("/admin/videos/<int:vid>/edit", methods=["GET", "POST"])
    @admin_required
    def videos_edit(vid):
        row = db.one("SELECT * FROM videos WHERE id=?", (vid,))
        if not row:
            abort(404)
        return video_form(row)

    @app.route("/admin/videos/<int:vid>/delete", methods=["POST"])
    @admin_required
    def videos_delete(vid):
        row = db.one("SELECT * FROM videos WHERE id=?", (vid,))
        if not row:
            abort(404)
        if row["kind"] == "upload":
            media.delete(row["source"])
        db.execute("DELETE FROM videos WHERE id=?", (vid,))
        security.audit("Video deleted", f"videos/{vid}")
        flash("Deleted.", "success")
        return redirect(url_for("videos_admin"))

    # ---------------- gallery ----------------
    @app.route("/admin/gallery", methods=["GET", "POST"])
    @admin_required
    def gallery_admin():
        if request.method == "POST":
            files = [f for f in request.files.getlist("photos") if f.filename]
            album = request.form.get("album", "").strip()[:60]
            title = request.form.get("title", "").strip()[:120] if len(files) == 1 else ""
            done = 0
            try:
                for f in files:
                    db.execute("INSERT INTO gallery(title, album, filename) VALUES(?,?,?)", (title, album, media.save_image(f, "gallery", 1600, grade=True)))
                    done += 1
            except ValueError as e:
                flash(str(e), "error")
            if done:
                flash(f"{done} photo{'s' if done != 1 else ''} added.", "success")
            elif not files:
                flash("Choose at least one photo.", "error")
            return redirect(request.path)
        return render_template("admin/gallery.html", photos=db.query("SELECT * FROM gallery ORDER BY id DESC"))

    @app.route("/admin/gallery/<int:pid>/edit", methods=["POST"])
    @admin_required
    def gallery_edit(pid):
        def level(name, default):
            try:
                return max(50, min(150, int(request.form.get(name, default))))
            except ValueError:
                return default
        db.execute("UPDATE gallery SET title=?, album=?, brightness=?, contrast=?, saturation=? WHERE id=?",
                   (request.form.get("title", "").strip()[:120], request.form.get("album", "").strip()[:60],
                    level("brightness", 102), level("contrast", 104), level("saturation", 106), pid))
        flash("Saved.", "success")
        return redirect(url_for("gallery_admin"))

    @app.route("/admin/gallery/<int:pid>/delete", methods=["POST"])
    @admin_required
    def gallery_delete(pid):
        row = db.one("SELECT filename FROM gallery WHERE id=?", (pid,))
        if row:
            media.delete(row["filename"])
            db.execute("DELETE FROM gallery WHERE id=?", (pid,))
        return redirect(url_for("gallery_admin"))

    # ---------------- image books ----------------
    @app.route("/admin/gallery/books")
    @admin_required
    def gallery_books():
        books = db.query("""SELECT g.album AS album, COUNT(*) AS photos,
                                   (SELECT filename FROM gallery c
                                     WHERE COALESCE(c.album,'')=COALESCE(g.album,'')
                                     ORDER BY c.id DESC LIMIT 1) AS cover
                            FROM gallery g GROUP BY COALESCE(g.album,'')
                            ORDER BY (COALESCE(g.album,'') = ''), g.album""")
        return render_template("admin/gallery_books.html", books=books)

    @app.route("/admin/gallery/book")
    @admin_required
    def gallery_book():
        album = request.args.get("album", "").strip()[:60]
        photos = db.query("SELECT * FROM gallery WHERE COALESCE(album,'')=? ORDER BY id DESC", (album,))
        return render_template("admin/gallery_book.html", album=album, photos=photos,
                               presets=looks.PRESETS, extras=looks.EXTRA)

    @app.route("/admin/gallery/<int:pid>/look", methods=["POST"])
    @admin_required
    def gallery_look(pid):
        if not db.one("SELECT 1 FROM gallery WHERE id=?", (pid,)):
            abort(404)
        db.execute("UPDATE gallery SET look=?, brightness=?, contrast=?, saturation=? WHERE id=?",
                   (looks.clean(request.form.get("look")), looks.clamp(request.form.get("brightness")),
                    looks.clamp(request.form.get("contrast")), looks.clamp(request.form.get("saturation")), pid))
        security.audit("Gallery look updated", f"gallery/{pid}")
        flash("Look saved. The website shows it; the original photo is unchanged.", "success")
        return redirect(url_for("gallery_book", album=request.form.get("album", "").strip()[:60]))

    # ---------------- inbox ----------------
    @app.route("/admin/inbox")
    @admin_required
    def inbox():
        q = request.args.get("q", "").strip()[:120]
        status = request.args.get("status", "")
        owner = request.args.get("owner", "")
        handled = request.args.get("handled", "")
        ap = max(1, min(request.args.get("ap", 1, type=int), 100000))
        mp = max(1, min(request.args.get("mp", 1, type=int), 100000))
        conditions, params = ["1=1"], []
        if q:
            conditions.append("(child_name LIKE ? OR parent_name LIKE ? OR email LIKE ? OR phone LIKE ? OR CAST(a.id AS TEXT)=?)")
            params.extend([f"%{q}%"] * 4 + [q.upper().removeprefix("APP-").lstrip("0")])
        if status in APP_STATUSES:
            conditions.append("status=?")
            params.append(status)
        if owner == "unassigned":
            conditions.append("assigned_to IS NULL")
        elif owner.isdigit():
            conditions.append("assigned_to=?")
            params.append(int(owner))
        where = " AND ".join(conditions)
        total_apps = db.one(f"SELECT COUNT(*) FROM applications a WHERE {where}", params)[0]
        app_pages = max(1, (total_apps + 19) // 20)
        ap = min(ap, app_pages)
        apps = db.query(f"SELECT a.*,u.username AS assignee FROM applications a LEFT JOIN admins u ON u.id=a.assigned_to WHERE {where} ORDER BY a.id DESC LIMIT 20 OFFSET ?", params + [(ap - 1) * 20])
        msg_where, msg_params = "1=1", []
        if q:
            msg_where += " AND (name LIKE ? OR email LIKE ? OR phone LIKE ? OR message LIKE ?)"
            msg_params.extend([f"%{q}%"] * 4)
        if handled in ("0", "1"):
            msg_where += " AND handled=?"
            msg_params.append(int(handled))
        total_msgs = db.one(f"SELECT COUNT(*) FROM messages WHERE {msg_where}", msg_params)[0]
        msg_pages = max(1, (total_msgs + 19) // 20)
        mp = min(mp, msg_pages)
        msgs = db.query(f"SELECT * FROM messages WHERE {msg_where} ORDER BY handled,id DESC LIMIT 20 OFFSET ?", msg_params + [(mp - 1) * 20])
        links = lambda **kw: url_for("inbox", **dict(q=q, status=status, owner=owner, handled=handled, ap=kw.get("ap", ap), mp=kw.get("mp", mp)))
        return render_template("admin/inbox.html", statuses=APP_STATUSES, apps=apps, msgs=msgs,
                               q=q, status=status, owner=owner, handled=handled, ap=ap, mp=mp,
                               total_apps=total_apps, total_msgs=total_msgs, app_pages=app_pages, msg_pages=msg_pages,
                               page_link=links, staff=admissions_staff(), today=datetime.date.today().isoformat())

    def admissions_staff():
        return db.query("SELECT id,username FROM admins WHERE role IN ('owner','admissions') ORDER BY username")

    @app.route("/admin/applications/<int:rid>", methods=["GET", "POST"])
    @admin_required
    def application_detail(rid):
        row = db.one("SELECT * FROM applications WHERE id=?", (rid,))
        if not row:
            abort(404)
        if request.method == "POST":
            st = request.form.get("status", "")
            assigned = request.form.get("assigned_to", "")
            follow_up = request.form.get("follow_up", "")
            note = request.form.get("note", "").strip()
            update = request.form.get("parent_update", "").strip()
            error = ""
            if st not in APP_STATUSES:
                error = "Choose a valid status."
            elif assigned and (not assigned.isdigit() or not db.one("SELECT id FROM admins WHERE id=? AND role IN ('owner','admissions')", (assigned,))):
                error = "Choose an admissions staff member."
            elif len(note) > 4000 or len(update) > 2000:
                error = "Keep internal notes under 4000 characters and parent updates under 2000."
            elif follow_up:
                try:
                    follow_up = datetime.date.fromisoformat(follow_up).isoformat()
                except ValueError:
                    error = "Enter a valid follow-up date."
            if error:
                flash(error, "error")
                row = {**dict(row), **request.form.to_dict()}
            else:
                workflow.update_application(rid, security.current_admin()["username"], st, int(assigned) if assigned else None, follow_up or None, note, update)
                flash("Application updated. Parent-visible updates appear on the tracking page.", "success")
                return redirect(request.path)
        return render_template("admin/application.html", a=row, statuses=APP_STATUSES, staff=admissions_staff(),
                               history=db.query("SELECT * FROM application_history WHERE application_id=? ORDER BY id DESC", (rid,)))

    @app.route("/admin/applications/<int:rid>/tracking-reset", methods=["POST"])
    @admin_required
    def tracking_reset(rid):
        if not db.one("SELECT id FROM applications WHERE id=?", (rid,)):
            abort(404)
        if request.form.get("verified") != "1":
            abort(400, "Verify the parent’s identity before issuing a replacement code.")
        code = workflow.new_tracking_code()
        db.execute("UPDATE applications SET tracking_hash=? WHERE id=?", (workflow.tracking_digest(code), rid))
        security.audit("Tracking code replaced", f"APP-{rid:04d}")
        return render_template("admin/tracking_code.html", code=code, rid=rid)

    @app.route("/admin/applications/<int:rid>/status", methods=["POST"])
    @admin_required
    def application_status(rid):
        row = db.one("SELECT * FROM applications WHERE id=?", (rid,))
        if not row:
            abort(404)
        st = request.form.get("status")
        if st not in APP_STATUSES:
            abort(400, "Choose a valid status.")
        if st != row["status"]:
            workflow.update_application(rid, security.current_admin()["username"], st, row["assigned_to"], row["follow_up"], "", "")
        return redirect(url_for("inbox"))

    @app.route("/admin/inbox/<kind>/<int:rid>/<action>", methods=["POST"])
    @admin_required
    def inbox_action(kind, rid, action):
        if kind not in ("applications", "messages") or action not in ("done", "delete"):
            abort(404)
        if action == "delete":
            if not security.can("owner"):
                abort(403)
            db.execute(f"DELETE FROM {kind} WHERE id=?", (rid,))
        elif kind == "messages":
            db.execute("UPDATE messages SET handled = 1 - handled WHERE id=?", (rid,))
        security.audit(f"Inbox {action}", f"{kind}/{rid}")
        return redirect(url_for("inbox"))

    def safe_cell(v):
        v = "" if v is None else str(v)
        return "'" + v if v.lstrip()[:1] in ("=", "+", "-", "@") or v[:1] in ("\t", "\r", "\n") else v

    @app.route("/admin/export/<kind>.csv")
    @admin_required
    def export_csv(kind):
        if kind not in ("applications", "messages"):
            abort(404)
        columns = ("id,child_name,date_of_birth,class_applying,campus,parent_name,phone,email,notes,status,created,assigned_to,follow_up" if kind == "applications"
                   else "id,name,phone,email,message,handled,created")
        rows = db.query(f"SELECT {columns} FROM {kind} ORDER BY id")
        security.audit("CSV exported", kind)
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(columns.split(","))
        for r in rows:
            w.writerow([safe_cell(x) for x in tuple(r)])
        return Response(buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": f'attachment; filename="{kind}.csv"'})

    # ---------------- admins, password, backup ----------------
    @app.route("/admin/admins", methods=["GET", "POST"])
    @admin_required
    def admins():
        if request.method == "POST":
            u, p = request.form.get("username", "").strip().lower(), request.form.get("password", "")
            role = request.form.get("role", "editor")
            if not 3 <= len(u) <= 80 or not 8 <= len(p) <= 256 or role not in security.ROLES:
                flash("Choose a role, a 3–80 character username and an 8–256 character password.", "error")
            else:
                try:
                    db.execute("INSERT INTO admins(username, password_hash,role) VALUES(?,?,?)", (u, security.hash_pw(p), role))
                    security.audit("Account added", u)
                    flash(f"Admin “{u}” added.", "success")
                except sqlite3.IntegrityError:
                    flash("That username is already taken.", "error")
            return redirect(request.path)
        return render_template("admin/admins.html", rows=db.query("SELECT * FROM admins ORDER BY id"), me=security.current_admin())

    @app.route("/admin/admins/<int:aid>/access", methods=["POST"])
    @admin_required
    def admin_access(aid):
        row = db.one("SELECT * FROM admins WHERE id=?", (aid,))
        if not row:
            abort(404)
        role = request.form.get("role", row["role"])
        if role not in security.ROLES:
            abort(400)
        c = db.conn()
        with c:
            c.execute("BEGIN IMMEDIATE")
            if row["role"] == "owner" and role != "owner" and c.execute("SELECT COUNT(*) FROM admins WHERE role='owner'").fetchone()[0] <= 1:
                flash("There must be at least one owner.", "error")
                return redirect(url_for("admins"))
            c.execute("UPDATE admins SET role=?,session_version=session_version+1 WHERE id=?", (role, aid))
            if role == "editor":
                c.execute("UPDATE applications SET assigned_to=NULL WHERE assigned_to=?", (aid,))
        security.audit("Access changed; sessions revoked", row["username"])
        flash("Access saved. All sessions for this account have been signed out.", "success")
        return redirect(url_for("admins"))

    @app.route("/admin/admins/<int:aid>/delete", methods=["POST"])
    @admin_required
    def admin_delete(aid):
        if aid == security.current_admin()["id"]:
            flash("You can’t delete the account you are using.", "error")
        else:
            c = db.conn()
            with c:
                c.execute("BEGIN IMMEDIATE")
                row = c.execute("SELECT * FROM admins WHERE id=?", (aid,)).fetchone()
                if not row:
                    abort(404)
                if row["role"] == "owner" and c.execute("SELECT COUNT(*) FROM admins WHERE role='owner'").fetchone()[0] <= 1:
                    flash("There must be at least one owner.", "error")
                    return redirect(url_for("admins"))
                c.execute("DELETE FROM admins WHERE id=?", (aid,))
            security.audit("Account removed", row["username"])
            flash("Admin removed.", "success")
        return redirect(url_for("admins"))

    @app.route("/admin/password", methods=["GET", "POST"])
    @admin_required
    def admin_password():
        me = security.current_admin()
        if request.method == "POST":
            new = request.form.get("new", "")
            if not security.check_pw(me["password_hash"], request.form.get("old", "")):
                flash("Your current password is not correct.", "error")
            elif not 8 <= len(new) <= 256 or new != request.form.get("new2"):
                flash("Use at least 8 characters, typed the same twice.", "error")
            else:
                db.execute("UPDATE admins SET password_hash=?,session_version=session_version+1 WHERE id=?", (security.hash_pw(new), me["id"]))
                session["session_version"] = me["session_version"] + 1
                security.audit("Password changed; other sessions revoked")
                flash("Password changed. Other sessions have been signed out.", "success")
                return redirect(url_for("admin_home"))
        return render_template("admin/password.html")

    # ---------------- my security ----------------
    @app.route("/admin/security")
    @admin_required
    def admin_security():
        me = security.current_admin()
        setup = session.get("totp_setup")
        if setup and time.time() - setup.get("at", 0) > 15 * 60:
            session.pop("totp_setup", None)
            setup = None
        if me["totp_enabled"]:
            setup = None
        secret = setup["secret"] if setup else ""
        return render_template("admin/security.html", me=me, secret=secret,
                               grouped=" ".join(secret[i:i + 4] for i in range(0, len(secret), 4)),
                               uri=security.totp_uri(secret, me["username"], settings.all()["school_name"] or "School admin") if secret else "",
                               codes=session.pop("recovery_show", None),
                               remaining=len([x for x in (me["recovery_hashes"] or "").split(",") if x]),
                               recent=db.query("SELECT action,target,created FROM audit_log WHERE actor=? "
                                               "AND (action LIKE '%ign%' OR action IN ('Used a recovery code','Password changed; other sessions revoked')) "
                                               "ORDER BY id DESC LIMIT 12", (me["username"],)))

    @app.route("/admin/security/totp/start", methods=["POST"])
    @admin_required
    def admin_security_start():
        if security.current_admin()["totp_enabled"]:
            flash("Two-step sign-in is already on.", "error")
        else:
            session["totp_setup"] = {"secret": security.new_totp_secret(), "at": time.time()}
        return redirect(url_for("admin_security"))

    @app.route("/admin/security/totp/enable", methods=["POST"])
    @admin_required
    def admin_security_enable():
        me = security.current_admin()
        setup = session.get("totp_setup")
        if me["totp_enabled"]:
            flash("Two-step sign-in is already on.", "error")
        elif not setup or time.time() - setup["at"] > 15 * 60:
            session.pop("totp_setup", None)
            flash("That setup expired. Start again.", "error")
        elif not security.totp_counter(setup["secret"], request.form.get("code", "")):
            flash("That code is not right. Check the clock on your phone and enter the current 6-digit code.", "error")
        else:
            codes = security.new_recovery_codes()
            db.execute("UPDATE admins SET totp_secret=?,totp_enabled=1,totp_last_counter=?,recovery_hashes=? WHERE id=?",
                       (setup["secret"], int(time.time()) // security.TOTP_STEP, security.recovery_join(codes), me["id"]))
            session.pop("totp_setup", None)
            session["recovery_show"] = codes
            security.audit("Turned on two-step sign-in")
            flash("Two-step sign-in is on. Save the recovery codes below — they are shown only once.", "success")
        return redirect(url_for("admin_security"))

    @app.route("/admin/security/recovery", methods=["POST"])
    @admin_required
    def admin_security_recovery():
        me = security.current_admin()
        counter = security.totp_counter(me["totp_secret"], request.form.get("code", ""))
        if not me["totp_enabled"]:
            flash("Two-step sign-in is off, so there are no recovery codes.", "error")
        elif not counter or counter <= me["totp_last_counter"]:
            flash("Enter the current 6-digit code from your app to replace your recovery codes.", "error")
        else:
            codes = security.new_recovery_codes()
            db.execute("UPDATE admins SET recovery_hashes=?,totp_last_counter=? WHERE id=?",
                       (security.recovery_join(codes), counter, me["id"]))
            session["recovery_show"] = codes
            security.audit("Recovery codes replaced")
            flash("New recovery codes below. The old ones no longer work.", "success")
        return redirect(url_for("admin_security"))

    @app.route("/admin/security/totp/disable", methods=["POST"])
    @admin_required
    def admin_security_disable():
        me = security.current_admin()
        if not me["totp_enabled"]:
            flash("Two-step sign-in is already off.", "error")
        elif not security.check_pw(me["password_hash"], request.form.get("password", "")):
            flash("Your password is not correct.", "error")
        elif not security.totp_counter(me["totp_secret"], request.form.get("code", "")):
            flash("Enter the current code from your app to turn two-step sign-in off.", "error")
        else:
            db.execute("UPDATE admins SET totp_enabled=0,totp_secret=NULL,recovery_hashes=NULL,totp_last_counter=0,"
                       "session_version=session_version+1 WHERE id=?", (me["id"],))
            session["session_version"] = me["session_version"] + 1
            security.audit("Turned off two-step sign-in", "all other sessions revoked")
            flash("Two-step sign-in is off. Other devices using this account have been signed out.", "success")
        return redirect(url_for("admin_security"))

    @app.route("/admin/security/signout", methods=["POST"])
    @admin_required
    def admin_security_signout():
        me = security.current_admin()
        db.execute("UPDATE admins SET session_version=session_version+1 WHERE id=?", (me["id"],))
        session["session_version"] = me["session_version"] + 1
        security.audit("Signed out everywhere")
        flash("Every other device is signed out. This browser stays signed in.", "success")
        return redirect(url_for("admin_security"))

    @app.route("/admin/backup")
    @admin_required
    def backup():
        try:
            content = operations.backup_bytes()
        except (OSError, ValueError, sqlite3.Error):
            flash("Backup failed. Check storage and missing uploaded files before trying again.", "error")
            return redirect(url_for("operations_page"))
        security.audit("Backup downloaded")
        return send_file(io.BytesIO(content), mimetype="application/zip", as_attachment=True,
                         download_name=f"school-site-backup-{datetime.date.today().isoformat()}.zip")

    @app.route("/admin/operations", methods=["GET", "POST"])
    @admin_required
    def operations_page():
        if request.method == "POST":
            action = request.form.get("action")
            if action == "backup":
                try:
                    operations.scheduled_backup(force=True)
                    security.audit("Protected backup created")
                    flash("Backup saved in the private data/backups folder.", "success")
                except (OSError, ValueError, sqlite3.Error):
                    flash("Backup failed. Check storage and referenced uploads.", "error")
            elif action == "retry":
                rid = request.form.get("id", type=int)
                db.execute("UPDATE outbox SET state='pending',attempts=0,next_attempt=0,last_error='' WHERE id=? AND state IN ('failed','held')", (rid,))
                security.audit("Notification queued for retry", rid)
                flash("Queued for the next worker cycle. SMTP must be configured.", "success")
            else:
                abort(400)
            return redirect(request.path)
        _, smtp_status = operations.smtp_config()
        folder = operations.backup_folder()
        backups = sorted(folder.glob("school-backup-*.zip"), reverse=True)
        return render_template("admin/operations.html", smtp_status=smtp_status,
                               worker=bool(current_app.extensions.get("maintenance_worker")),
                               health=current_app.extensions.get("maintenance_status", {}),
                               backups=[p.name for p in backups],
                               queue=db.query("SELECT id,subject,state,attempts,last_error,created,sent FROM outbox ORDER BY id DESC LIMIT 100"))

    @app.route("/admin/activity")
    @admin_required
    def activity():
        page = max(1, min(request.args.get("page", 1, type=int), 100000))
        total = db.one("SELECT COUNT(*) FROM audit_log")[0]
        pages = max(1, (total + 49) // 50)
        page = min(page, pages)
        return render_template("admin/activity.html", page=page, pages=pages,
                               rows=db.query("SELECT * FROM audit_log ORDER BY id DESC LIMIT 50 OFFSET ?", ((page - 1) * 50,)))
