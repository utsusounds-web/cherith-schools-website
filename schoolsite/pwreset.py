"""Password reset by emailed 6-digit code (OWASP forgot-password guidance).

- Codes are cryptographically random, stored only as password hashes,
  single-use, expire after 15 minutes, and a new request kills earlier codes.
- Callers must reply with the same generic message whether or not the
  account exists (no enumeration), throttle requests, and never auto-login.
- On success the password is replaced, a confirmation email is queued, and
  existing sessions are invalidated (admins via session_version bump;
  community accounts via their own session_version, checked when present).
"""
import datetime
import secrets

from . import db, security, settings, workflow

MINUTES = 15
MAX_ATTEMPTS = 5


def site_name():
    return settings.all().get("school_name") or "the school"


def issue(kind, account_id, email):
    """Generate a code for kind ('account'|'admin'), store its hash, email it."""
    code = f"{secrets.randbelow(900000) + 100000:06d}"
    expires = (datetime.datetime.now() + datetime.timedelta(minutes=MINUTES)).isoformat(timespec="seconds")
    c = db.conn()
    with c:
        c.execute("DELETE FROM password_resets WHERE account_kind=? AND account_id=? AND used=0",
                  (kind, account_id))
        c.execute("INSERT INTO password_resets(account_kind,account_id,code_hash,expires_at) VALUES(?,?,?,?)",
                  (kind, account_id, security.hash_pw(code), expires))
        workflow.enqueue(c, email, f"Your {site_name()} password reset code: {code}",
                         f"Your password reset code is {code}. It expires in {MINUTES} minutes.\n\n"
                         f"If you did not ask for this, ignore this email — your password will not change.")
    return True


def consume(kind, account_id, code, new_password):
    """Verify the code and set the new password. Returns (ok, error_key)."""
    code = (code or "").strip()
    c = db.conn()
    with c:
        row = c.execute("""SELECT * FROM password_resets WHERE account_kind=? AND account_id=? AND used=0
                           ORDER BY id DESC LIMIT 1""", (kind, account_id)).fetchone()
        if not row:
            return False, "invalid"
        try:
            expired = datetime.datetime.fromisoformat(row["expires_at"]) <= datetime.datetime.now()
        except ValueError:
            expired = True
        if expired or row["attempts"] >= MAX_ATTEMPTS:
            c.execute("UPDATE password_resets SET used=1 WHERE id=?", (row["id"],))
            return False, "invalid"
        if not security.check_pw(row["code_hash"], code):
            c.execute("UPDATE password_resets SET attempts=attempts+1 WHERE id=?", (row["id"],))
            return False, "invalid"
        c.execute("UPDATE password_resets SET used=1 WHERE id=?", (row["id"],))
        hashed = security.hash_pw(new_password)
        if kind == "admin":
            c.execute("""UPDATE admins SET password_hash=?, must_change=0,
                         session_version=session_version+1 WHERE id=?""", (hashed, account_id))
            email_row = c.execute("SELECT email, username FROM admins WHERE id=?", (account_id,)).fetchone()
        else:
            c.execute("""UPDATE comm_accounts SET password_hash=?, must_change=0,
                         session_version=COALESCE(session_version,0)+1 WHERE id=?""", (hashed, account_id))
            email_row = c.execute("SELECT email, display_name FROM comm_accounts WHERE id=?", (account_id,)).fetchone()
        if email_row and email_row["email"]:
            workflow.enqueue(c, email_row["email"], f"Your {site_name()} password was changed",
                             "Your password was changed using a reset code. If this was not you, "
                             "contact the school office straight away.")
    return True, ""
