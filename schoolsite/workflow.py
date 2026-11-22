import datetime
import hashlib
import re
import secrets

from . import db, operations, settings

STATUSES = ["new", "contacted", "admitted", "declined"]


def tracking_digest(code):
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def new_tracking_code():
    return secrets.token_urlsafe(24)


def admissions_available():
    s = settings.all()
    today = datetime.date.today().isoformat()
    return (s["accept_applications"] == "1" and
            (not s["admissions_start"] or today >= s["admissions_start"]) and
            (not s["admissions_end"] or today <= s["admissions_end"]))


def validate_contact(values, errors, admission=False):
    phone = values.get("phone") or ""
    if phone and (not re.fullmatch(r"\+?[0-9 ()\-.]+", phone) or not 7 <= len(re.sub(r"\D", "", phone)) <= 15):
        errors["phone"] = "Enter a phone number with 7 to 15 digits, including the country code if needed."
    if not admission and not phone and not values.get("email"):
        errors["_"] = "Please provide a phone number or email so the school can reply."
    dob = values.get("date_of_birth")
    if admission and dob and "date_of_birth" not in errors and datetime.date.fromisoformat(dob) > datetime.date.today():
        errors["date_of_birth"] = "Date of birth cannot be in the future."


def enqueue(c, recipient, subject, body):
    if recipient:
        c.execute("INSERT INTO outbox(recipient,subject,body) VALUES(?,?,?)", (recipient, subject, body))


def submission(c, table, rid, values):
    s = settings.all()
    label = f"APP-{rid:04d}" if table == "applications" else f"MSG-{rid:04d}"
    smtp, _ = operations.smtp_config()
    staff_address = s["notification_email"] or (smtp or {}).get("from", "")
    enqueue(c, staff_address, f"New submission: {label}",
            f"A new submission ({label}) is waiting in the school website admin inbox. Sign in to review it.")
    enqueue(c, values.get("email"), f"Submission received: {label}",
            f"Your submission has been received. Reference: {label}. The school will review it and contact you."
            + (" Keep the private tracking code shown on your confirmation page to check progress." if table == "applications" else ""))


def update_application(rid, actor, status, assigned_to, follow_up, note, parent_update):
    c = db.conn()
    with c:
        row = c.execute("SELECT * FROM applications WHERE id=?", (rid,)).fetchone()
        c.execute("UPDATE applications SET status=?,assigned_to=?,follow_up=?,updated=CURRENT_TIMESTAMP WHERE id=?",
                  (status, assigned_to, follow_up, rid))
        c.execute("INSERT INTO application_history(application_id,actor,status,note,parent_update) VALUES(?,?,?,?,?)",
                  (rid, actor, status, note, parent_update))
        c.execute("INSERT INTO audit_log(actor,action,target) VALUES(?,?,?)", (actor, "Application updated", f"APP-{rid:04d}"))
        if status != row["status"] or parent_update:
            enqueue(c, row["email"], f"Application update: APP-{rid:04d}",
                    f"There is an update for application APP-{rid:04d}. Use the school website's Track application page with your private tracking code to view it.")
