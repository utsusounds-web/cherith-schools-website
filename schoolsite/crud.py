"""One reusable admin editor (list / add / edit / delete) with image and document upload support."""
import sqlite3

from flask import abort, flash, redirect, render_template, request, url_for

from . import db, forms, media, security


def register(app, guard, *, slug, title, singular, table, fields, columns, list_sql, note="",
             after_save=None, protect=None, path=None, before_delete=None):
    ep = f"{slug}_list"
    base = path or f"/admin/{slug}"
    uploads = [f for f in fields if f.get("type") in ("image", "file")]

    def lst():
        return render_template("admin/crud_list.html", title=title, slug=slug, singular=singular,
                               columns=columns, rows=db.query(list_sql), note=note)

    def form_view(row_id=None):
        fs = forms.resolve(fields)
        existing = db.one(f"SELECT * FROM {table} WHERE id=?", (row_id,)) if row_id else None
        if row_id and not existing:
            abort(404)
        values, errors = dict(existing) if existing else {
            f["name"]: f["default"] for f in fs if f.get("default") is not None}, {}
        if request.method == "POST":
            values, errors = forms.clean(fs, request.form)
            replaced, created = [], []
            for f in uploads:
                n = f["name"]
                old = existing[n] if existing else None
                up = request.files.get(n)
                dims = f.get("dimensions")
                if up and up.filename:
                    try:
                        values[n] = (media.save_doc(up) if f["type"] == "file"
                                     else media.save_image(up, f.get("folder", "images"), f.get("max_px", 1600)))
                        created.append(values[n])
                        replaced.append(old)
                        if dims:
                            values[dims[0]], values[dims[1]] = media.image_size(values[n])
                    except ValueError as e:
                        errors[n], values[n] = str(e), old
                elif request.form.get(f"remove_{n}") and not f.get("required"):
                    values[n] = None
                    replaced.append(old)
                    if dims:
                        values[dims[0]] = values[dims[1]] = 0
                else:
                    values[n] = old
                    if dims:
                        values[dims[0]] = existing[dims[0]] if existing else 0
                        values[dims[1]] = existing[dims[1]] if existing else 0
                    if f.get("required") and not old:
                        errors[n] = "Please choose a file."
            if errors:
                for new in created:
                    media.delete(new)
                for f in uploads:
                    values[f["name"]] = existing[f["name"]] if existing else None
            else:
                names = [f["name"] for f in fs if not f.get("virtual") or f.get("column")]
                try:
                    if row_id:
                        db.execute(f"UPDATE {table} SET {', '.join(n + '=?' for n in names)} WHERE id=?",
                                   [values[n] for n in names] + [row_id])
                        saved = row_id
                    else:
                        saved = db.execute(f"INSERT INTO {table} ({', '.join(names)}) VALUES ({', '.join('?' for _ in names)})",
                                           [values[n] for n in names])
                except sqlite3.IntegrityError:
                    errors["_"] = "That already exists, or it conflicts with another record."
                    for new in created:
                        media.delete(new)
                    for f in uploads:
                        values[f["name"]] = existing[f["name"]] if existing else None
                else:
                    for old in replaced:
                        media.delete(old)
                    if after_save:
                        after_save(saved, values, bool(row_id))
                    security.audit("Content updated" if row_id else "Content created", f"{table}/{saved}")
                    flash("Saved.", "success")
                    return redirect(url_for(ep))
        return render_template("admin/crud_form.html", title=title, slug=slug, singular=singular,
                               fields=fs, values=values, errors=errors, editing=bool(row_id))

    def delete(row_id):
        row = db.one(f"SELECT * FROM {table} WHERE id=?", (row_id,))
        if not row:
            abort(404)
        if protect and row[protect]:
            flash("This built-in item cannot be deleted. You can edit it or hide it instead.", "error")
            return redirect(url_for(ep))
        if before_delete:
            message = before_delete(row)
            if message:
                flash(message, "error")
                return redirect(url_for(ep))
        try:
            db.execute(f"DELETE FROM {table} WHERE id=?", (row_id,))
        except sqlite3.IntegrityError:
            flash("This item is in use elsewhere. Remove the linked records first, or hide it instead.", "error")
            return redirect(url_for(ep))
        for f in uploads:
            media.delete(row[f["name"]])
        security.audit("Content deleted", f"{table}/{row_id}")
        flash("Deleted.", "success")
        return redirect(url_for(ep))

    app.add_url_rule(base, ep, guard(lst))
    app.add_url_rule(f"{base}/new", f"{slug}_new", guard(form_view), methods=["GET", "POST"])
    app.add_url_rule(f"{base}/<int:row_id>/edit", f"{slug}_edit", guard(form_view), methods=["GET", "POST"])
    app.add_url_rule(f"{base}/<int:row_id>/delete", f"{slug}_delete", guard(delete), methods=["POST"])
