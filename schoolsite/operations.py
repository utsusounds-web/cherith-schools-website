import datetime
import hashlib
import io
import json
import os
import shutil
import smtplib
import sqlite3
import ssl
import stat
import tempfile
import threading
import time
import zipfile
from email.message import EmailMessage
from pathlib import Path, PurePosixPath

from flask import current_app

from . import db, forms, settings

BACKUP_LOCK = threading.Lock()
ENV_KEYS = ("host", "port", "user", "password", "from", "security")


def data_env():
    """Optional SCHOOL_SMTP_* settings from DATA_DIR/school.env. Real environment variables win."""
    path = Path(current_app.config["DATA_DIR"]) / "school.env"
    values = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return values
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[7:].strip()
        if key not in {"SCHOOL_SMTP_" + name.upper() for name in ENV_KEYS}:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key] = value
    return values


def smtp_config():
    file_values = data_env()
    config = {key: (os.environ.get("SCHOOL_SMTP_" + key.upper()) or file_values.get("SCHOOL_SMTP_" + key.upper(), "")).strip()
              for key in ENV_KEYS}
    if not config["host"] or not config["from"]:
        return None, ("Email delivery is not configured. Put the mail provider settings in data/school.env "
                      "(host and from address are required). Submissions remain saved in the inbox.")
    if not forms.EMAIL.fullmatch(config["from"]) or "\r" in config["from"] or "\n" in config["from"]:
        return None, "SCHOOL_SMTP_FROM must be one valid email address."
    config["security"] = config["security"] or "starttls"
    if config["security"] not in ("starttls", "ssl"):
        return None, "SMTP security must be starttls or ssl."
    try:
        config["port"] = int(config["port"] or (465 if config["security"] == "ssl" else 587))
        if not 1 <= config["port"] <= 65535:
            raise ValueError
    except ValueError:
        return None, "SMTP port must be between 1 and 65535."
    if config["user"] and not config["password"]:
        return None, ("Email delivery is waiting for the app password. Add SCHOOL_SMTP_PASSWORD to data/school.env, "
                      "restart the site and send a test email.")
    return config, "SMTP configured. Delivery still depends on the mail provider; check the queue below."


def _deliver(config, recipient, subject, body):
    message = EmailMessage()
    message["From"] = config["from"]
    message["To"] = recipient
    message["Subject"] = subject
    message["Message-ID"] = f"<school-{secrets_id()}-{hashlib.sha256(current_app.secret_key.encode()).hexdigest()[:16]}@{config['from'].split('@')[-1]}>"
    message.set_content(body)
    context = ssl.create_default_context()
    if config["security"] == "ssl":
        server = smtplib.SMTP_SSL(config["host"], config["port"], timeout=20, context=context)
    else:
        server = smtplib.SMTP(config["host"], config["port"], timeout=20)
    with server:
        if config["security"] == "starttls":
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
        if config["user"]:
            server.login(config["user"], config["password"])
        server.send_message(message)


def secrets_id():
    return hashlib.sha256(os.urandom(16)).hexdigest()[:12]


def save_smtp_password(password):
    password = (password or "").strip()
    if not password:
        raise ValueError("No password entered.")
    if "\r" in password or "\n" in password:
        raise ValueError("The app password must be one line.")
    path = Path(current_app.config["DATA_DIR"]) / "school.env"
    if not path.is_file():
        raise ValueError("data/school.env is missing. Copy school.env.example to data/school.env first.")
    lines = path.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if line.startswith("SCHOOL_SMTP_PASSWORD="):
            lines[index] = "SCHOOL_SMTP_PASSWORD=" + password
            break
    else:
        lines.append("SCHOOL_SMTP_PASSWORD=" + password)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return "Saved in data/school.env. The email worker will use it on its next cycle."


def send_test_email(recipient):
    recipient = (recipient or "").strip()
    config, status = smtp_config()
    if not config:
        raise ValueError(status)
    if not forms.EMAIL.fullmatch(recipient) or "\r" in recipient or "\n" in recipient:
        raise ValueError("Enter one valid email address for the test.")
    try:
        school = settings.all().get("school_name") or "your school"
        _deliver(config, recipient, "Email delivery test",
                 f"This is a test message from the {school} website. If you can read it, "
                 "admissions and contact notifications can now be delivered.")
    except smtplib.SMTPAuthenticationError:
        raise ValueError("The mail server rejected the username or app password. For Gmail, create a 16-character "
                         "app password and use that instead of the normal password.")
    except (OSError, smtplib.SMTPException) as error:
        raise ValueError(f"Could not send the test email ({type(error).__name__}). Check internet access, host, "
                         "port and the starttls/ssl setting.")
    return f"Test email accepted by {config['host']} for {recipient}. Check the inbox and spam folder."


def send_pending(limit=20):
    config, _ = smtp_config()
    if not config:
        return 0
    c = db.conn()
    delivered = 0
    for _ in range(limit):
        now = time.time()
        with c:
            c.execute("UPDATE outbox SET state='pending' WHERE state='sending' AND next_attempt<?", (now - 600,))
            row = c.execute("SELECT * FROM outbox WHERE state='pending' AND next_attempt<=? ORDER BY id LIMIT 1", (now,)).fetchone()
            if not row:
                break
            claimed = c.execute("UPDATE outbox SET state='sending',attempts=attempts+1,next_attempt=? WHERE id=? AND state='pending'", (now, row["id"]))
            if not claimed.rowcount:
                continue
        try:
            _deliver(config, row["recipient"], row["subject"], row["body"])
            db.execute("UPDATE outbox SET state='sent',sent=CURRENT_TIMESTAMP,last_error='' WHERE id=?", (row["id"],))
            delivered += 1
        except (OSError, smtplib.SMTPException, ValueError) as error:
            attempts = row["attempts"] + 1
            db.execute("UPDATE outbox SET state=?,next_attempt=?,last_error=? WHERE id=?",
                       ("failed" if attempts >= 5 else "pending", now + min(3600, 60 * 2 ** attempts), type(error).__name__, row["id"]))
    return delivered


def upload_references(connection):
    refs = []
    tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table, column in (("gallery", "filename"), ("staff", "photo"), ("news", "image"), ("banners", "image"),
                          ("downloads", "filename")):
        if table in tables:
            refs.extend(r[0] for r in connection.execute(f"SELECT {column} FROM {table} WHERE {column} IS NOT NULL AND {column}!=''"))
    if "videos" in tables:
        refs.extend(r[0] for r in connection.execute("SELECT source FROM videos WHERE kind='upload' AND source!=''"))
    if "settings" in tables:
        refs.extend(r[0] for r in connection.execute("SELECT value FROM settings WHERE key IN ('logo','head_photo') AND value!=''"))
    return {"uploads/" + ref for ref in refs}


def backup_bytes():
    buf = io.BytesIO()
    with tempfile.TemporaryDirectory() as tmp:
        snapshot = Path(tmp) / "site.db"
        src, dst = sqlite3.connect(current_app.config["DB_PATH"]), sqlite3.connect(snapshot)
        try:
            src.backup(dst)
            required = upload_references(dst)
        finally:
            src.close()
            dst.close()
        files = {"site.db": snapshot}
        root = Path(current_app.config["UPLOAD_DIR"]).resolve()
        if root.exists():
            for file in root.rglob("*"):
                if file.is_file() and not file.is_symlink() and file.resolve().is_relative_to(root):
                    files["uploads/" + file.relative_to(root).as_posix()] = file
        if not required.issubset(files):
            raise ValueError("An uploaded file referenced by the database is missing. Backup was not completed.")
        manifest = {}
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, file in files.items():
                content = file.read_bytes()
                archive.writestr(name, content)
                manifest[name] = hashlib.sha256(content).hexdigest()
            archive.writestr("manifest.json", json.dumps({"version": 1, "sha256": manifest}))
    return buf.getvalue()


def backup_folder():
    folder = Path(current_app.config["DATA_DIR"]) / "backups"
    folder.mkdir(mode=0o700, exist_ok=True)
    return folder


def scheduled_backup(force=False):
    with BACKUP_LOCK:
        folder = backup_folder()
        archives = sorted(folder.glob("school-backup-*.zip"), key=lambda p: p.stat().st_mtime)
        if not force and archives and time.time() - archives[-1].stat().st_mtime < 86400:
            return archives[-1]
        content = backup_bytes()
        path = folder / f"school-backup-{datetime.datetime.now():%Y%m%d-%H%M%S-%f}.zip"
        partial = path.with_suffix(".partial")
        try:
            with partial.open("xb") as output:
                partial.chmod(0o600)
                output.write(content)
            partial.replace(path)
        finally:
            partial.unlink(missing_ok=True)
        for old in archives[:-6]:
            old.unlink()
        return path


def restore_backup(archive_path, target):
    target = Path(target).resolve()
    if target.exists():
        raise ValueError("Restore destination must not exist. Choose a new data folder; existing data will not be overwritten.")
    if not target.parent.is_dir():
        raise ValueError("The destination's parent directory must exist.")
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        staging = Path(temp) / "restore"
        staging.mkdir(mode=0o700)
        with zipfile.ZipFile(archive_path) as archive:
            entries = archive.infolist()
            names = [info.filename for info in entries]
            if len(names) != len(set(name.casefold() for name in names)) or len(names) > 20000 or sum(i.file_size for i in entries) > 2 * 1024 ** 3:
                raise ValueError("Archive has duplicate paths or exceeds restore limits.")
            for entry in entries:
                name = entry.filename
                parts = PurePosixPath(name).parts
                if (not parts or name.startswith("/") or "\\" in name or ":" in name or any(p in (".", "..") for p in parts)
                        or stat.S_ISLNK(entry.external_attr >> 16)
                        or not (name in ("site.db", "manifest.json") or name.startswith("uploads/"))):
                    raise ValueError("Archive contains an unsafe or unexpected path.")
                dest = staging.joinpath(*parts)
                if entry.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(entry) as source, dest.open("xb") as output:
                        shutil.copyfileobj(source, output)
                    dest.chmod(0o600)
        if not (staging / "site.db").is_file():
            raise ValueError("Backup does not contain site.db.")
        manifest_path = staging / "manifest.json"
        if manifest_path.exists():
            manifest = json.loads(manifest_path.read_text())
            files = {p.relative_to(staging).as_posix(): p for p in staging.rglob("*") if p.is_file() and p != manifest_path}
            if manifest.get("version") != 1 or set(manifest.get("sha256", {})) != set(files):
                raise ValueError("Backup manifest does not match its contents.")
            for name, path in files.items():
                if hashlib.sha256(path.read_bytes()).hexdigest() != manifest["sha256"][name]:
                    raise ValueError("Backup checksum verification failed.")
            manifest_path.unlink()
        c = sqlite3.connect(staging / "site.db")
        try:
            if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or c.execute("PRAGMA foreign_key_check").fetchall():
                raise ValueError("Database integrity check failed.")
            required_tables = {"settings", "admins", "applications", "messages", "pages", "menu_items", "gallery", "staff", "news", "banners", "downloads", "visits"}
            tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not required_tables.issubset(tables):
                raise ValueError("This is not a school website backup.")
            for ref in upload_references(c):
                path = (staging / ref).resolve()
                if not path.is_relative_to(staging / "uploads") or not path.is_file():
                    raise ValueError("Backup is missing a referenced upload.")
            if "session_version" in {r[1] for r in c.execute("PRAGMA table_info(admins)")}:
                c.execute("UPDATE admins SET session_version=session_version+1")
            if "outbox" in tables:
                c.execute("UPDATE outbox SET state='held',last_error='Held after restore; review before retrying' WHERE state!='sent'")
            c.commit()
        finally:
            c.close()
        staging.rename(target)
    return target


def run_maintenance():
    status = current_app.extensions.setdefault("maintenance_status", {})
    try:
        status["last_backup"] = str(scheduled_backup())
        status["backup_error"] = ""
    except (OSError, ValueError, sqlite3.Error, zipfile.BadZipFile) as error:
        status["backup_error"] = type(error).__name__ + ": backup failed; inspect storage and referenced uploads."
        current_app.logger.error("Scheduled backup failed: %s", type(error).__name__)
    send_pending()
    status["checked"] = datetime.datetime.now().isoformat(timespec="seconds")


def start_worker(app):
    if os.environ.get("SCHOOL_WORKER", "1") == "0" or app.extensions.get("maintenance_worker"):
        return
    def loop():
        while True:
            try:
                with app.app_context():
                    run_maintenance()
            except Exception as error:
                app.logger.error("Maintenance worker failed: %s", type(error).__name__)
                app.extensions.setdefault("maintenance_status", {})["worker_error"] = type(error).__name__
            time.sleep(60)
    thread = threading.Thread(target=loop, name="school-maintenance", daemon=True)
    app.extensions["maintenance_worker"] = thread
    thread.start()
