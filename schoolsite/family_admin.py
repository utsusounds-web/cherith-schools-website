from flask import abort, flash, redirect, render_template, url_for

from . import db, security, settings


def register(app):
    def owner():
        me = security.current_admin()
        if me["role"] != "owner":
            abort(403)
        return me

    def pending_count():
        me = security.current_admin()
        if not me or me["role"] != "owner":
            return 0
        return db.one("SELECT COUNT(*) FROM comm_accounts WHERE role='parent' AND active=0 AND approved=0")[0]

    app.jinja_env.globals["family_pending"] = pending_count

    @app.route("/admin/family")
    @security.admin_required
    def admin_family():
        owner()
        duplicates = """(SELECT COUNT(*) FROM comm_accounts d
                         WHERE d.student_id=ca.student_id AND d.role=ca.role) AS same_role"""
        waiting = db.query(f"""SELECT ca.id, ca.display_name, ca.username, ca.created, {duplicates},
                                      s.name AS child, s.admission_no, c.name AS class_name
                               FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                               LEFT JOIN classes c ON c.id=s.class_id
                               WHERE ca.role='parent' AND ca.active=0 AND ca.approved=0
                               ORDER BY ca.created, ca.id""")
        people = db.query(f"""SELECT ca.id, ca.display_name, ca.username, ca.active, ca.approved,
                                     ca.last_login, {duplicates},
                                     s.name AS child, s.admission_no, s.alumni_year, c.name AS class_name
                              FROM comm_accounts ca JOIN students s ON s.id=ca.student_id
                              LEFT JOIN classes c ON c.id=s.class_id
                              WHERE ca.role='parent' AND (ca.active=1 OR ca.approved=1)
                              ORDER BY s.name, ca.display_name, ca.id""")
        return render_template("admin/family.html", waiting=waiting, people=people,
                               open=settings.all().get("comm_family_join") == "1")

    def parent_account(account_id):
        return db.one("""SELECT ca.*, s.name AS child FROM comm_accounts ca
                         JOIN students s ON s.id=ca.student_id
                         WHERE ca.id=? AND ca.role='parent'""", (account_id,))

    @app.route("/admin/family/<int:account_id>/approve", methods=["POST"])
    @security.admin_required
    def admin_family_approve(account_id):
        owner()
        row = parent_account(account_id)
        if not row:
            abort(404)
        db.execute("UPDATE comm_accounts SET active=1, approved=1 WHERE id=?", (account_id,))
        security.audit("Approved a family account", f"{row['display_name']} ({row['child']})")
        flash(f"{row['display_name']} can now sign in to the family portal.", "success")
        return redirect(url_for("admin_family"))

    @app.route("/admin/family/<int:account_id>/reject", methods=["POST"])
    @security.admin_required
    def admin_family_reject(account_id):
        owner()
        row = parent_account(account_id)
        if not row:
            abort(404)
        if row["approved"]:
            db.execute("UPDATE comm_accounts SET active=0 WHERE id=?", (account_id,))
            flash(f"{row['display_name']} can no longer sign in. Past chats are kept.", "success")
        else:
            db.execute("DELETE FROM comm_accounts WHERE id=?", (account_id,))
            flash(f"The family request from {row['display_name']} was removed.", "success")
        security.audit("Removed a family account", f"{row['display_name']} ({row['child']})")
        return redirect(url_for("admin_family"))

    @app.route("/admin/family/<int:account_id>/restore", methods=["POST"])
    @security.admin_required
    def admin_family_restore(account_id):
        owner()
        row = parent_account(account_id)
        if not row:
            abort(404)
        db.execute("UPDATE comm_accounts SET active=1 WHERE id=?", (account_id,))
        security.audit("Restored a family account", f"{row['display_name']} ({row['child']})")
        flash(f"{row['display_name']} can sign in again.", "success")
        return redirect(url_for("admin_family"))
