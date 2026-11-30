from flask import abort, flash, redirect, render_template, request, url_for

from . import db, security, settings


def register(app):
    def owner():
        me = security.current_admin()
        if me["role"] != "owner":
            abort(403)
        return me

    @app.route("/admin/alumni")
    @security.admin_required
    def admin_alumni():
        owner()
        waiting = db.query("""SELECT ca.id, ca.display_name, ca.created, s.name AS student_name,
                                     s.admission_no, s.alumni_year
                              FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                              WHERE ca.role='alumni' AND ca.approved=0 ORDER BY ca.created, ca.id""")
        people = db.query("""SELECT s.id AS student_id, s.name, s.admission_no, s.alumni_year,
                                    ca.id AS account_id, ca.approved, ca.active
                             FROM students s
                             LEFT JOIN comm_accounts ca ON ca.student_id=s.id AND ca.role='alumni'
                             WHERE s.alumni_year IS NOT NULL AND s.alumni_year<>''
                             ORDER BY s.alumni_year DESC, s.name, s.id""")
        return render_template("admin/alumni.html", waiting=waiting, people=people,
                               open=settings.all().get("social_alumni") == "1")

    @app.route("/admin/alumni/mark", methods=["POST"])
    @security.admin_required
    def admin_alumni_mark():
        owner()
        admission = (request.form.get("admission_no") or "").strip()[:40]
        year = (request.form.get("alumni_year") or "").strip()[:20]
        student = db.one("SELECT * FROM students WHERE admission_no=?", (admission,))
        if not student:
            flash("No pupil has that admission number.", "error")
            return redirect(url_for("admin_alumni"))
        db.execute("UPDATE students SET alumni_year=? WHERE id=?", (year or None, student["id"]))
        if year:
            flash(f"{student['name']} is now on the alumni list (class of {year}).", "success")
        else:
            flash(f"{student['name']} is no longer on the alumni list.", "success")
        security.audit("Changed alumni mark", f"{student['name']} {year}".strip())
        return redirect(url_for("admin_alumni"))

    def alumni_account(account_id):
        return db.one("""SELECT ca.*, s.name AS student_name FROM comm_accounts ca
                         JOIN students s ON s.id=ca.student_id
                         WHERE ca.id=? AND ca.role='alumni'""", (account_id,))

    @app.route("/admin/alumni/<int:account_id>/approve", methods=["POST"])
    @security.admin_required
    def admin_alumni_approve(account_id):
        owner()
        row = alumni_account(account_id)
        if not row:
            abort(404)
        from . import student
        db.execute("UPDATE comm_accounts SET approved=1, active=1 WHERE id=?", (account_id,))
        student.join_general(account_id)
        security.audit("Approved an alumni account", row["student_name"])
        flash(f"{row['student_name']} can now sign in as an alumnus.", "success")
        return redirect(url_for("admin_alumni"))

    @app.route("/admin/alumni/<int:account_id>/reject", methods=["POST"])
    @security.admin_required
    def admin_alumni_reject(account_id):
        owner()
        row = alumni_account(account_id)
        if not row:
            abort(404)
        if row["approved"]:
            db.execute("UPDATE comm_accounts SET active=0 WHERE id=?", (account_id,))
            flash(f"{row['student_name']} can no longer sign in. Past chats are kept.", "success")
        else:
            db.execute("DELETE FROM comm_accounts WHERE id=?", (account_id,))
            flash(f"The alumni request from {row['student_name']} was removed.", "success")
        security.audit("Removed an alumni account", row["student_name"])
        return redirect(url_for("admin_alumni"))

    @app.route("/admin/alumni/<int:account_id>/restore", methods=["POST"])
    @security.admin_required
    def admin_alumni_restore(account_id):
        owner()
        row = alumni_account(account_id)
        if not row:
            abort(404)
        db.execute("UPDATE comm_accounts SET active=1 WHERE id=?", (account_id,))
        flash(f"{row['student_name']} can sign in again.", "success")
        return redirect(url_for("admin_alumni"))
