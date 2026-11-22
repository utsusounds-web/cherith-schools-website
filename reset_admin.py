"""Forgot the admin password?   python reset_admin.py <username>"""
import getpass
import sys

from schoolsite import create_app, db, security

if len(sys.argv) != 2:
    sys.exit("Usage: python reset_admin.py <username>")
app = create_app()
with app.app_context():
    row = db.one("SELECT id FROM admins WHERE username=?", (sys.argv[1].lower(),))
    if not row:
        sys.exit("No admin with that username.")
    pw = getpass.getpass("New password (8+ characters): ")
    if len(pw) < 8:
        sys.exit("Password too short.")
    db.execute("UPDATE admins SET password_hash=?,session_version=session_version+1 WHERE id=?", (security.hash_pw(pw), row["id"]))
    db.execute("INSERT INTO audit_log(actor,action,target) VALUES('local recovery','Password reset; all sessions revoked',?)", (str(row["id"]),))
    print("Password changed.")
