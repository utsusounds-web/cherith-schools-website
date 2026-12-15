import datetime
import re
import secrets
import time
from xml.sax.saxutils import escape

from flask import abort, current_app, flash, redirect, render_template, request, Response, session, url_for

from . import calls, db, forms, security, settings, workflow

PUBLIC = {"home", "about", "academics", "custom_page", "admissions", "news_page", "news_detail", "events",
          "gallery_page", "staff_page", "faq", "downloads", "contact", "videos_page", "magazine", "magazine_issue",
          "branches_page"}

ADMISSION_FIELDS = lambda classes, campuses=(): [
    {"name": "child_name", "label": "Child’s full name", "required": True},
    {"name": "date_of_birth", "label": "Date of birth", "type": "date", "required": True},
    ({"name": "class_applying", "label": "Class applying for", "type": "select", "required": True, "options": [(c, c) for c in classes]}
     if classes else {"name": "class_applying", "label": "Class applying for", "required": True, "maxlength": 40}),
    *([{"name": "campus", "label": "Campus you are applying to", "type": "select", "options": [(c, c) for c in campuses],
        "help": "Choose the campus closest to you. You can change this later."}] if campuses else []),
    {"name": "parent_name", "label": "Parent or guardian name", "required": True},
    {"name": "phone", "label": "Phone number", "required": True, "maxlength": 25},
    {"name": "email", "label": "Email (optional)", "type": "email"},
    {"name": "notes", "label": "Anything else we should know?", "type": "textarea", "maxlength": 2000},
]
CONTACT_FIELDS = [
    {"name": "name", "label": "Your name", "required": True},
    {"name": "phone", "label": "Phone (optional)", "maxlength": 25},
    {"name": "email", "label": "Email (optional)", "type": "email"},
    {"name": "message", "label": "Message", "type": "textarea", "required": True, "maxlength": 3000},
]


def register(app):
    @app.before_request
    def maintenance():
        p = request.path
        if p == "/admin" or p.startswith(("/admin/", "/uploads/", "/static/", "/call/")) or security.current_admin():
            return None
        s = settings.all()
        if s["maintenance_on"] == "1":
            return render_template("maintenance.html", text=s["maintenance_text"]), 503

    @app.after_request
    def count_visit(resp):
        if request.method == "GET" and resp.status_code == 200 and request.endpoint in PUBLIC and not security.current_admin():
            c = db.conn()
            c.execute("INSERT INTO visits(day, count) VALUES(?,1) ON CONFLICT(day) DO UPDATE SET count=count+1",
                      (datetime.date.today().isoformat(),))
            c.commit()
        return resp

    @app.route("/")
    def home():
        s = settings.all()
        levels = []
        for line in (s["academic_levels"] or "").splitlines():
            parts = [p.strip() for p in line.split("|")]
            if parts and parts[0]:
                levels.append({"name": parts[0], "note": parts[1] if len(parts) > 1 else "",
                               "url": parts[2] if len(parts) > 2 else ""})
        return render_template(
            "home.html",
            news=db.query("SELECT * FROM news WHERE published=1 ORDER BY created DESC, id DESC LIMIT 3"),
            hero=db.one("SELECT * FROM banners WHERE published=1 AND is_hero=1 ORDER BY sort, id"),
            banners=db.query("SELECT * FROM banners WHERE published=1 AND is_hero=0 ORDER BY sort, id"),
            features=db.query("SELECT * FROM features ORDER BY sort, id"),
            levels=levels,
            testimonials=db.query("SELECT * FROM testimonials WHERE published=1 ORDER BY sort, id"))

    def show_page(slug):
        page = db.one("SELECT * FROM pages WHERE slug=? AND published=1", (slug,))
        if not page:
            abort(404)
        return render_template("page.html", page=page, title=page["title"])

    app.add_url_rule("/about", "about", lambda: show_page("about"))
    app.add_url_rule("/academics", "academics", lambda: show_page("academics"))
    app.add_url_rule("/p/<slug>", "custom_page", show_page)

    def public_form(fields, table, template, thanks_endpoint, kind, **ctx):
        fs = forms.resolve(fields)
        values, errors = {}, {}
        if request.method == "POST":
            key = f"{kind}:{request.remote_addr}"
            if request.form.get("website"):  # honeypot: real people never fill this in
                return redirect(request.path)
            if security.throttled(key, 6, 3600):
                flash("Too many submissions from this device. Please try again later.", "error")
            else:
                values, errors = forms.clean(fs, request.form)
                workflow.validate_contact(values, errors, admission=kind == "apply")
                if not errors:
                    security.record(key)
                    names = [f["name"] for f in fs]
                    c = db.conn()
                    code = workflow.new_tracking_code() if kind == "apply" else None
                    with c:
                        rid = c.execute(f"INSERT INTO {table}({', '.join(names)}) VALUES({', '.join('?' for _ in names)})",
                                        [values[n] for n in names]).lastrowid
                        if code:
                            c.execute("UPDATE applications SET tracking_hash=?,updated=CURRENT_TIMESTAMP WHERE id=?", (workflow.tracking_digest(code), rid))
                            c.execute("INSERT INTO application_history(application_id,actor,status,parent_update) VALUES(?,'system','new','Application received.')", (rid,))
                        workflow.submission(c, table, rid, values)
                    session["thanks"] = {"kind": kind, "ref": rid, "code": code}
                    return redirect(url_for(thanks_endpoint))
        return render_template(template, fields=fs, values=values, errors=errors, **ctx)

    @app.route("/admissions", methods=["GET", "POST"])
    def admissions():
        s = settings.all()
        if not workflow.admissions_available():
            return render_template("admissions.html", title="Admissions", accepting=False), (403 if request.method == "POST" else 200)
        classes = [c.strip() for c in s["admission_classes"].splitlines() if c.strip()]
        campuses = [r["name"] for r in
                    db.query("SELECT name FROM branches WHERE published=1 ORDER BY is_main DESC, sort, name")]
        return public_form(ADMISSION_FIELDS(classes, campuses), "applications", "admissions.html", "admissions_thanks", "apply", title="Admissions", accepting=True)

    @app.route("/branches")
    def branches_page():
        return render_template("branches.html", title="Branches",
                               branches=db.query("SELECT * FROM branches WHERE published=1 ORDER BY is_main DESC, sort, name"),
                               intro=settings.all()["branches_intro"])

    @app.route("/contact", methods=["GET", "POST"])
    def contact():
        m = settings.all()["map_embed"]
        return public_form(CONTACT_FIELDS, "messages", "contact.html", "contact_thanks", "msg", title="Contact", map_src=m)

    @app.route("/admissions/thanks")
    def admissions_thanks():
        t = session.get("thanks")
        if not t or t["kind"] != "apply":
            return redirect(url_for("admissions"))
        s = settings.all()
        return render_template("thanks.html", title="Application received", heading=s["admissions_thanks"], next_steps=s["admissions_next"],
                               ref=f"APP-{t['ref']:04d}", tracking_code=t.get("code"), again=url_for("admissions"), again_label="Submit another application")

    @app.route("/admissions/track", methods=["GET", "POST"])
    def track_application():
        application, history, error = None, [], ""
        if request.method == "POST":
            key = f"track:{request.remote_addr}"
            if security.throttled(key, 10, 900):
                error = "Too many attempts. Please wait 15 minutes."
            else:
                security.record(key)
                ref = request.form.get("reference", "").strip().upper()
                code = request.form.get("code", "").strip()[:128]
                match = re.fullmatch(r"APP-([0-9]{1,12})", ref)
                row = db.one("SELECT id,status,tracking_hash,updated FROM applications WHERE id=?", (int(match[1]),)) if match else None
                expected = row["tracking_hash"] if row and row["tracking_hash"] else "0" * 64
                if secrets.compare_digest(workflow.tracking_digest(code), expected):
                    application = row
                    history = db.query("SELECT status,parent_update,created FROM application_history WHERE application_id=? ORDER BY id DESC", (row["id"],))
                else:
                    error = "Reference or tracking code not recognised. Check both, or contact the school."
        return render_template("tracking.html", title="Track application", application=application, history=history, error=error)

    # ---------------- parents check published results ----------------
    @app.route("/results", methods=["GET", "POST"])
    def results_check():
        from .records import _class_results
        seen = session.get("results")
        pupil = None
        if seen and time.time() - seen.get("at", 0) <= 30 * 60:
            pupil = db.one("""SELECT s.*, c.name AS class_name FROM students s JOIN classes c ON c.id=s.class_id
                              WHERE s.id=? AND s.active=1""", (seen.get("student_id"),))
        if pupil is None and seen:
            session.pop("results", None)

        error = ""
        if request.method == "POST" and request.form.get("leave"):
            session.pop("results", None)
            return redirect(url_for("results_check"))
        if request.method == "POST" and not pupil:
            admission = request.form.get("admission_no", "").strip()[:40]
            dob = request.form.get("date_of_birth", "").strip()
            ip_key, pupil_key = f"results:{request.remote_addr}", f"results-no:{admission.lower()}"
            if security.throttled(ip_key, 10, 900) or security.throttled(pupil_key, 6, 900):
                error = "Too many attempts. Please wait 15 minutes."
            else:
                security.record(ip_key)
                security.record(pupil_key)
                row = db.one("""SELECT s.*, c.name AS class_name FROM students s JOIN classes c ON c.id=s.class_id
                                WHERE s.admission_no=? COLLATE NOCASE AND s.active=1""", (admission,))
                if row and row["date_of_birth"] and secrets.compare_digest(str(row["date_of_birth"]), dob):
                    session["results"] = {"student_id": row["id"], "at": time.time()}
                    return redirect(url_for("results_check"))
                error = ("Admission number and date of birth do not match a pupil on our list. "
                         "Check both, or contact the school office.")

        if not pupil:
            return render_template("results.html", title="Check results", error=error)
        published = db.query("""SELECT * FROM terms WHERE published=1 OR EXISTS(
            SELECT 1 FROM class_term_results r WHERE r.term_id=terms.id AND r.class_id=?)
            ORDER BY is_current DESC, session DESC, id DESC""", (pupil["class_id"],))
        term = next((t for t in published if t["id"] == request.args.get("term_id", type=int)),
                    published[0] if published else None)
        data = report = None
        if term:
            data = _class_results(term, pupil["class_id"])
            report = next((row for row in data["students"] if row["student"]["id"] == pupil["id"]), None)
        if not report:
            return render_template("results.html", title="Check results", pupil=pupil, published=published,
                                   note="No published report card is available yet. Please check again after the school publishes results.")
        return render_template("results_report.html", term=term, student=pupil, report=report, data=data,
                               published=published)

    @app.route("/results/leave", methods=["POST"])
    def results_leave():
        session.pop("results", None)
        return redirect(url_for("results_check"))

    @app.route("/contact/thanks")
    def contact_thanks():
        t = session.get("thanks")
        if not t or t["kind"] != "msg":
            return redirect(url_for("contact"))
        return render_template("thanks.html", title="Message sent", heading="Thank you. Your message has been sent.",
                               next_steps="Your message is saved in the school’s inbox. The school will use the contact details you provided to reply.",
                               ref=None, again=url_for("contact"), again_label="Send another message")

    @app.route("/news")
    def news_page():
        return render_template("news_list.html", title="News and events",
                               posts=db.query("SELECT * FROM news WHERE published=1 ORDER BY created DESC, id DESC"))

    @app.route("/news/<int:nid>")
    def news_detail(nid):
        post = db.one("SELECT * FROM news WHERE id=? AND published=1", (nid,))
        if not post:
            abort(404)
        return render_template("news_detail.html", post=post, title=post["title"])

    @app.route("/events")
    def events():
        today = datetime.date.today().isoformat()
        rows = db.query("SELECT * FROM news WHERE published=1 AND is_event=1 ORDER BY event_date")
        return render_template("events.html", title="Events",
                               upcoming=[r for r in rows if (r["event_date"] or "9999") >= today],
                               past=[r for r in reversed(rows) if r["event_date"] and r["event_date"] < today])

    @app.route("/gallery")
    def gallery_page():
        album = request.args.get("album", "")
        albums = [r[0] for r in db.query("SELECT DISTINCT album FROM gallery WHERE album IS NOT NULL AND album != '' ORDER BY album")]
        photos = db.query("SELECT * FROM gallery WHERE album=? ORDER BY id DESC", (album,)) if album else db.query("SELECT * FROM gallery ORDER BY id DESC")
        return render_template("gallery.html", title="Gallery", photos=photos, albums=albums, album=album)

    @app.route("/videos")
    def videos_page():
        return render_template("videos.html", title="Videos",
                               videos=db.query("SELECT * FROM videos WHERE published=1 ORDER BY sort, id"))

    @app.route("/call/<token>")
    def call_join(token):
        key = f"call-join:{request.remote_addr}"
        if security.throttled(key, 60, 600):
            abort(429)
        security.record(key)
        row = db.one("SELECT * FROM calls WHERE token_hash=?", (calls.digest(token[:200]),))
        if not calls.active(row):
            return render_template("error.html", title="This invitation has ended",
                                   text="The link may have expired or the meeting may be closed. Ask the school to send a new invitation."), 404
        return render_template("call.html", title=row["title"], audience=row["audience"],
                               room_url=calls.room_url(current_app.config["VIDEO_DOMAIN"], row["room"]),
                               is_staff=bool(security.current_admin()), expires=row["expires"])

    @app.route("/staff")
    def staff_page():
        return render_template("staff.html", title="Our staff", staff=db.query("SELECT * FROM staff ORDER BY sort, name"))

    @app.route("/faq")
    def faq():
        return render_template("faq.html", title="Frequently asked questions",
                               faqs=db.query("SELECT * FROM faqs WHERE published=1 ORDER BY sort, id"))

    @app.route("/downloads")
    def downloads():
        return render_template("downloads.html", title="Downloads",
                               items=db.query("SELECT * FROM downloads WHERE published=1 ORDER BY sort, id"))

    @app.route("/robots.txt")
    def robots():
        return Response(f"User-agent: *\nDisallow: /admin\nDisallow: /call/\nDisallow: /results\nDisallow: /admissions/track\nSitemap: {request.url_root}sitemap.xml\n",
                        mimetype="text/plain")

    @app.route("/sitemap.xml")
    def sitemap():
        urls = [m["url"] for m in db.query("SELECT url FROM menu_items WHERE visible=1") if m["url"].startswith("/")]
        urls += [f"/p/{r['slug']}" for r in db.query("SELECT slug FROM pages WHERE published=1 AND builtin=0")]
        urls += [f"/news/{r['id']}" for r in db.query("SELECT id FROM news WHERE published=1")]
        if db.one("SELECT 1 FROM videos WHERE published=1 LIMIT 1"):
            urls.append("/videos")
        if db.one("SELECT 1 FROM branches WHERE published=1 LIMIT 1"):
            urls.append("/branches")
        magazines = db.query("SELECT year FROM magazines WHERE published=1 ORDER BY year DESC")
        if magazines:
            urls.append("/magazine")
            urls += [f"/magazine/{m['year']}" for m in magazines]
        body = "".join(f"<url><loc>{escape(request.url_root.rstrip('/') + u)}</loc></url>" for u in dict.fromkeys(urls))
        return Response(f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>', mimetype="application/xml")
