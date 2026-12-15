"""Server keys drop-in page (owner only, PIN 5515).

Every key the site needs that used to require editing files on the server —
LiveKit, 8x8 JaaS and the SMTP mail settings — can be pasted here instead.
Values are written to the private ``data/school.env`` file (the same file the
providers and mail code already read as a fallback). They are **never**
stored in the database and secret values are **never** shown back on a page:
the form only ever reports whether a key is set, and where from. Real server
environment variables still win over this file. Unlocks last 15 minutes.
"""
import hmac
import os
import time
from pathlib import Path

from flask import abort, current_app, flash, g, redirect, render_template, request, session, url_for

from . import db, security, settings

PIN = "5515"
UNLOCK_SECONDS = 15 * 60

# name, label, section, secret, multiline, help
FIELDS = [
    ("LIVEKIT_URL", "LiveKit server URL", "Video — LiveKit", False, False,
     "For example wss://livekit.yourschool.org"),
    ("LIVEKIT_API_KEY", "LiveKit API key", "Video — LiveKit", True, False, ""),
    ("LIVEKIT_API_SECRET", "LiveKit API secret", "Video — LiveKit", True, False, ""),
    ("JAAS_APP_ID", "JaaS app ID", "Video — 8x8 JaaS (optional)", False, False, ""),
    ("JAAS_KID", "JaaS key ID (kid)", "Video — 8x8 JaaS (optional)", False, False, ""),
    ("JAAS_DOMAIN", "JaaS domain", "Video — 8x8 JaaS (optional)", False, False,
     "Leave blank for the default 8x8.vc"),
    ("JAAS_PRIVATE_KEY_FILE", "JaaS private key file (path on server)", "Video — 8x8 JaaS (optional)", False, False,
     "Only if the key file already exists on the server; otherwise paste the key below"),
    ("JAAS_PRIVATE_KEY", "JaaS private key (PEM)", "Video — 8x8 JaaS (optional)", True, True,
     "Paste the whole private key block. It is stored on one line in school.env and never shown again"),
    ("SCHOOL_SMTP_HOST", "Mail server (SMTP host)", "Email (SMTP)", False, False,
     "For example smtp.gmail.com or mail.yourschool.org"),
    ("SCHOOL_SMTP_PORT", "Mail port", "Email (SMTP)", False, False, "587 for STARTTLS, 465 for SSL"),
    ("SCHOOL_SMTP_SECURITY", "Mail security", "Email (SMTP)", False, False, "starttls or ssl"),
    ("SCHOOL_SMTP_USER", "Mail username", "Email (SMTP)", False, False, ""),
    ("SCHOOL_SMTP_PASSWORD", "Mail password / app password", "Email (SMTP)", True, False, ""),
    ("SCHOOL_SMTP_FROM", "Sending address (From)", "Email (SMTP)", False, False,
     "One valid email address, for example office@yourschool.org"),
]
SECTIONS = []
for _name, _label, section, _secret, _multi, _help in FIELDS:
    if section not in SECTIONS:
        SECTIONS.append(section)


def env_path():
    return Path(current_app.config["DATA_DIR"]) / "school.env"


def read_env():
    values = {}
    try:
        lines = env_path().read_text(encoding="utf-8").splitlines()
    except OSError:
        return values
    for line in lines:
        text = line.strip()
        if not text or text.startswith("#") or "=" not in text:
            continue
        name, _, value = text.partition("=")
        name = name.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[name] = value
    return values


def source_of(name, file_values):
    if os.environ.get(name):
        return "env"
    if file_values.get(name):
        return "file"
    return ""


def write_env(updates, removals):
    """Update school.env in place, preserving every other line and comment."""
    path = env_path()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    out, seen = [], set()
    for line in lines:
        text = line.strip()
        name = ""
        if text and not text.startswith("#") and "=" in text:
            name = text.partition("=")[0].strip().removeprefix("export ").strip()
        if name and name in removals:
            continue
        if name and name in updates:
            out.append(f"{name}={updates[name]}")
            seen.add(name)
        else:
            out.append(line)
    for name, value in updates.items():
        if name not in seen:
            out.append(f"{name}={value}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".env.tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _unlocked():
    at = session.get("keys_pin_at") or 0
    return bool(at and time.time() - at < UNLOCK_SECONDS)


def register(app):
    @app.route("/admin/server-keys", methods=["GET", "POST"])
    @security.admin_required
    def admin_server_keys():
        me = security.current_admin()
        if not me or me["role"] != "owner":
            abort(403)
        # Unlock / lock handling
        if request.method == "POST" and request.form.get("action") == "unlock":
            pin = (request.form.get("pin") or "").strip()
            if hmac.compare_digest(pin, PIN):
                session["keys_pin_at"] = time.time()
                security.audit("Unlocked the server keys page", "")
                return redirect(url_for("admin_server_keys"))
            security.audit("Wrong PIN on the server keys page", "")
            flash("That PIN is not correct.", "error")
            return redirect(url_for("admin_server_keys"))
        if request.method == "POST" and request.form.get("action") == "lock":
            session.pop("keys_pin_at", None)
            return redirect(url_for("admin_server_keys"))
        if not _unlocked():
            return render_template("admin/server_keys.html", unlocked=False, fields=FIELDS,
                                   sections=SECTIONS, sources={}, values={}, me=me)
        file_values = read_env()
        sources = {name: source_of(name, file_values) for name, *_ in FIELDS}
        # Save handling: blank secret = keep current; ticking “clear” removes it.
        if request.method == "POST" and request.form.get("action") == "save":
            updates, removals, changed = {}, set(), []
            for name, label, _section, secret, multiline, _help in FIELDS:
                if request.form.get(f"clear_{name}"):
                    removals.add(name)
                    changed.append(name)
                    continue
                raw = request.form.get(name) or ""
                if multiline:
                    value = raw.strip().replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n")
                else:
                    value = raw.replace("\r", " ").replace("\n", " ").strip()
                if value:
                    updates[name] = value
                    changed.append(name)
            if updates or removals:
                write_env(updates, removals)
                if "LIVEKIT_URL" in updates:
                    c = db.conn()
                    c.execute("""INSERT INTO settings(key, value) VALUES('comm_livekit_url', ?)
                                 ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
                              (updates["LIVEKIT_URL"],))
                    c.commit()
                    g.pop("settings", None)
                security.audit("Updated server keys", ", ".join(sorted(changed)))
                flash("Keys saved. They take effect immediately — no restart needed — "
                      "unless the same key is also set in the real server environment, which always wins.", "success")
            else:
                flash("Nothing changed: leave a box blank to keep its current key.", "error")
            return redirect(url_for("admin_server_keys"))
        values = {}
        for name, _label, _section, secret, _multi, _help in FIELDS:
            if secret:
                values[name] = ""
            elif name == "LIVEKIT_URL":
                values[name] = settings.all().get("comm_livekit_url") or file_values.get(name, "")
            else:
                values[name] = os.environ.get(name) or file_values.get(name, "")
        return render_template("admin/server_keys.html", unlocked=True, fields=FIELDS,
                               sections=SECTIONS, sources=sources, values=values, me=me)
