"""The SS3 leavers' magazine: staff write it, everyone sees the cover, families read the full issue."""
import datetime
import re
import sqlite3

from flask import abort, flash, redirect, render_template, request, url_for

from . import db, forms, looks, media, richtext, security


def _ss3_class(name):
    return re.sub(r"\s+", "", name or "").upper().startswith("SS3")


def register(app):
    app.jinja_env.filters["plain"] = richtext.plain

    def issue(mid):
        row = db.one("SELECT * FROM magazines WHERE id=?", (mid,))
        if not row:
            abort(404)
        return row

    def entry(eid):
        row = db.one("""SELECT e.*, m.year, m.title AS issue_title, m.published AS issue_published,
                        m.cover AS issue_cover FROM magazine_entries e
                        JOIN magazines m ON m.id=e.magazine_id WHERE e.id=?""", (eid,))
        if not row:
            abort(404)
        return row

    def ss3_students(current=None):
        rows = db.query("""SELECT s.id, s.name, s.admission_no, s.active, c.name AS class_name
                           FROM students s JOIN classes c ON c.id=s.class_id
                           WHERE s.active=1 AND REPLACE(UPPER(c.name),' ','') LIKE 'SS3%'
                           ORDER BY s.name""")
        if current and all(r["id"] != current for r in rows):
            extra = db.one("""SELECT s.id, s.name, s.admission_no, s.active, c.name AS class_name
                              FROM students s JOIN classes c ON c.id=s.class_id WHERE s.id=?""", (current,))
            if extra:
                rows = [extra] + rows
        return rows

    # ---------------------------------------------------------------- staff
    @app.route("/admin/magazine")
    @security.admin_required
    def magazine_admin():
        issues = db.query("""SELECT m.*, COUNT(e.id) AS entries,
                             COALESCE(SUM(CASE WHEN e.published=1 THEN 1 ELSE 0 END), 0) AS shown
                             FROM magazines m LEFT JOIN magazine_entries e ON e.magazine_id=m.id
                             GROUP BY m.id ORDER BY m.year DESC""")
        return render_template("admin/magazine_list.html", issues=issues)

    def issue_form(mid=None):
        existing = issue(mid) if mid else None
        fs = forms.resolve([
            {"name": "year", "label": "Year (for example 2026)", "type": "number", "required": True, "min": 2000, "max": 2100},
            {"name": "title", "label": "Issue title", "required": True, "maxlength": 120},
            {"name": "cover", "label": "Cover picture", "type": "image"},
            {"name": "intro", "label": "Short introduction", "type": "textarea", "maxlength": 2000, "rich": True},
            {"name": "published", "label": "Show this issue on the website", "type": "bool"},
        ])
        this_year = datetime.date.today().year
        values = dict(existing) if existing else {"year": this_year, "title": f"SS3 Magazine {this_year}", "published": 1}
        errors = {}
        if request.method == "POST":
            values, errors = forms.clean(fs, request.form)
            old = existing["cover"] if existing else None
            new = None
            up = request.files.get("cover")
            if up and up.filename:
                try:
                    new = media.save_image(up, "magazine", 1600)
                    values["cover"] = new
                except ValueError as e:
                    errors["cover"], values["cover"] = str(e), old
            elif request.form.get("remove_cover"):
                values["cover"] = None
            else:
                values["cover"] = old
            if not errors:
                try:
                    if existing:
                        db.execute("""UPDATE magazines SET year=?,title=?,cover=?,intro=?,published=? WHERE id=?""",
                                   (values["year"], values["title"], values["cover"], values["intro"],
                                    values["published"], existing["id"]))
                        saved = existing["id"]
                    else:
                        saved = db.execute("""INSERT INTO magazines(year,title,cover,intro,published) VALUES(?,?,?,?,?)""",
                                           (values["year"], values["title"], values["cover"], values["intro"],
                                            values["published"]))
                except sqlite3.IntegrityError:
                    errors["_"] = "That year already has an issue. Open it and edit it instead."
                    if new:
                        media.delete(new)
                    values["cover"] = old
                else:
                    if new and old:
                        media.delete(old)
                    security.audit("Magazine issue saved", f"magazines/{saved}")
                    flash("Issue saved.", "success")
                    return redirect(url_for("magazine_admin"))
        return render_template("admin/magazine_form.html", fields=fs, values=values, errors=errors,
                               editing=bool(existing))

    app.add_url_rule("/admin/magazine/new", "magazine_admin_new", security.admin_required(issue_form), methods=["GET", "POST"])
    app.add_url_rule("/admin/magazine/<int:mid>/edit", "magazine_admin_edit",
                     security.admin_required(issue_form), methods=["GET", "POST"])

    @app.route("/admin/magazine/<int:mid>/delete", methods=["POST"])
    @security.admin_required
    def magazine_admin_delete(mid):
        row = issue(mid)
        for e in db.query("SELECT photo, own_photo FROM magazine_entries WHERE magazine_id=?", (mid,)):
            media.delete(e["photo"])
            media.delete(e["own_photo"])
        db.execute("DELETE FROM magazines WHERE id=?", (mid,))
        media.delete(row["cover"])
        security.audit("Magazine issue deleted", f"magazines/{mid}")
        flash("Issue deleted.", "success")
        return redirect(url_for("magazine_admin"))

    @app.route("/admin/magazine/<int:mid>")
    @security.admin_required
    def magazine_entries(mid):
        row = issue(mid)
        entries = db.query("SELECT * FROM magazine_entries WHERE magazine_id=? ORDER BY sort, name", (mid,))
        return render_template("admin/magazine_entries.html", issue=row, entries=entries)

    def entry_form(mid, eid=None):
        row = issue(mid)
        existing = entry(eid) if eid else None
        if existing and existing["magazine_id"] != row["id"]:
            abort(404)
        pupils = ss3_students(existing["student_id"] if existing else None)
        fs = forms.resolve([
            {"name": "student_id", "label": "SS3 pupil", "type": "select", "required": True,
             "options": [(p["id"], f"{p['name']} ({p['admission_no']}) · {p['class_name']}") for p in pupils]},
            {"name": "name", "label": "Name as printed (optional)", "maxlength": 100,
             "help": "Leave empty to use the pupil’s name from School records."},
            {"name": "position", "label": "Position (optional, for example Head Boy)", "maxlength": 60},
            {"name": "article", "label": "Article", "type": "textarea", "required": True, "maxlength": 30000, "rich": True},
            {"name": "photo", "label": "Pupil photo", "type": "image"},
            {"name": "own_photo", "label": "The magazine feature (pupil’s own picture)", "type": "image",
             "help": "The spread or picture the pupil prepared for their magazine page. It appears with the article inside the family portal."},
            {"name": "look", "label": "Portrait look", "type": "select", "default": "",
             "options": [("", "Auto (leave the photo as it is)")] + looks.PRESETS,
             "help": "A preset that colours the portrait on the website. The original file is never changed."},
            {"name": "brightness", "label": "Brightness", "type": "range", "default": 100, "min": 50, "max": 150},
            {"name": "contrast", "label": "Contrast", "type": "range", "default": 100, "min": 50, "max": 150},
            {"name": "saturation", "label": "Colour strength", "type": "range", "default": 100, "min": 50, "max": 150},
            {"name": "sort", "label": "Order (1 comes first)", "type": "number", "min": 0, "max": 999},
            {"name": "published", "label": "Show this entry in the issue", "type": "bool"},
        ])
        values = dict(existing) if existing else {"published": 1, "sort": 0, "look": "", "brightness": 100,
                                                  "contrast": 100, "saturation": 100}
        errors = {}
        if request.method == "POST":
            values, errors = forms.clean(fs, request.form)
            sid = int(values["student_id"]) if values.get("student_id") else None
            pupil = db.one("""SELECT s.*, c.name AS class_name FROM students s JOIN classes c ON c.id=s.class_id
                              WHERE s.id=?""", (sid,)) if sid else None
            if not pupil or (not _ss3_class(pupil["class_name"]) and not (existing and existing["student_id"] == sid)):
                errors["student_id"] = "Choose a pupil in an SS3 class."
            elif not existing or existing["student_id"] != sid:
                if not pupil["active"]:
                    errors["student_id"] = "That pupil is no longer active."
            values["name"] = (values.get("name") or "").strip() or (pupil["name"] if pupil else "")
            old = existing["photo"] if existing else None
            new = None
            up = request.files.get("photo")
            if up and up.filename:
                try:
                    new = media.save_image(up, "magazine", 1200)
                    values["photo"] = new
                except ValueError as e:
                    errors["photo"], values["photo"] = str(e), old
            elif request.form.get("remove_photo"):
                values["photo"] = None
            else:
                values["photo"] = old
            old_own = existing["own_photo"] if existing else None
            new_own = None
            up_own = request.files.get("own_photo")
            if up_own and up_own.filename:
                try:
                    new_own = media.save_image(up_own, "magazine", 1600)
                    values["own_photo"] = new_own
                except ValueError as e:
                    errors["own_photo"], values["own_photo"] = str(e), old_own
            elif request.form.get("remove_own_photo"):
                values["own_photo"] = None
            else:
                values["own_photo"] = old_own
            if not errors:
                try:
                    if existing:
                        db.execute("""UPDATE magazine_entries SET student_id=?,name=?,position=?,article=?,photo=?,own_photo=?,
                                      look=?,brightness=?,contrast=?,saturation=?,
                                      sort=?,published=?,updated=CURRENT_TIMESTAMP WHERE id=?""",
                                   (sid, values["name"], values["position"], values["article"], values["photo"],
                                    values["own_photo"], looks.clean(values.get("look")),
                                    looks.clamp(values.get("brightness")), looks.clamp(values.get("contrast")),
                                    looks.clamp(values.get("saturation")), values["sort"], values["published"], existing["id"]))
                        saved = existing["id"]
                    else:
                        saved = db.execute("""INSERT INTO magazine_entries(magazine_id,student_id,name,position,article,
                                              photo,own_photo,look,brightness,contrast,saturation,sort,published)
                                              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                                           (row["id"], sid, values["name"], values["position"], values["article"],
                                            values["photo"], values["own_photo"], looks.clean(values.get("look")),
                                            looks.clamp(values.get("brightness")), looks.clamp(values.get("contrast")),
                                            looks.clamp(values.get("saturation")), values["sort"], values["published"]))
                except sqlite3.IntegrityError:
                    errors["_"] = "That pupil already has an entry in this issue. Open it and edit it instead."
                    if new:
                        media.delete(new)
                    if new_own:
                        media.delete(new_own)
                    values["photo"], values["own_photo"] = old, old_own
                else:
                    if new and old:
                        media.delete(old)
                    if new_own and old_own:
                        media.delete(old_own)
                    security.audit("Magazine entry saved", f"magazine_entries/{saved}")
                    flash("Entry saved.", "success")
                    return redirect(url_for("magazine_entries", mid=row["id"]))
        return render_template("admin/magazine_entry_form.html", issue=row, fields=fs, values=values,
                               errors=errors, editing=bool(existing))

    app.add_url_rule("/admin/magazine/<int:mid>/entries/new", "magazine_entry_new",
                     security.admin_required(entry_form), methods=["GET", "POST"])
    app.add_url_rule("/admin/magazine/entries/<int:eid>/edit", "magazine_entry_edit",
                     security.admin_required(entry_form), methods=["GET", "POST"])

    @app.route("/admin/magazine/entries/<int:eid>/delete", methods=["POST"])
    @security.admin_required
    def magazine_entry_delete(eid):
        row = entry(eid)
        db.execute("DELETE FROM magazine_entries WHERE id=?", (eid,))
        media.delete(row["photo"])
        media.delete(row["own_photo"])
        security.audit("Magazine entry deleted", f"magazine_entries/{eid}")
        flash("Entry deleted.", "success")
        return redirect(url_for("magazine_entries", mid=row["magazine_id"]))

    # ---------------------------------------------------------------- public
    @app.route("/magazine")
    def magazine():
        issues = db.query("""SELECT m.*, (SELECT COUNT(*) FROM magazine_entries e
                            WHERE e.magazine_id=m.id AND e.published=1) AS entries
                            FROM magazines m WHERE m.published=1 ORDER BY m.year DESC""")
        return render_template("magazine.html", issues=issues, title="SS3 Magazine")

    @app.route("/magazine/<int:year>")
    def magazine_issue(year):
        row = db.one("SELECT * FROM magazines WHERE year=?", (year,))
        if not row:
            abort(404)
        if not row["published"]:
            abort(404)
        entries = db.query("""SELECT * FROM magazine_entries WHERE magazine_id=? AND published=1
                              ORDER BY sort, name""", (row["id"],))
        from .comm import portal_account
        signed_in = bool(portal_account(required=False))
        return render_template("magazine_issue.html", issue=row, entries=entries, title=row["title"],
                               signed_in=signed_in)

    @app.route("/magazine/<int:year>/<int:eid>")
    def magazine_article(year, eid):
        from .comm import portal_account
        acc = portal_account(required=False)
        if not acc:
            return redirect(url_for("family_login", next=request.path))
        row = db.one("""SELECT e.*, m.year, m.title AS issue_title FROM magazine_entries e
                        JOIN magazines m ON m.id=e.magazine_id
                        WHERE e.id=? AND e.published=1 AND m.published=1 AND m.year=?""", (eid, year))
        if not row:
            abort(404)
        return render_template("magazine_article.html", entry=row, acc=acc, title=row["name"])
