import base64
import hashlib
import hmac
import os
import secrets
import struct
import time
import threading
import datetime
from functools import wraps
from pathlib import Path
from urllib.parse import quote

from flask import abort, current_app, g, redirect, request, session, url_for
from markupsafe import Markup
from werkzeug.security import check_password_hash, generate_password_hash

from . import db

HITS = {}  # recent attempts per key (login, public forms). Per process, in memory.
HITS_MAX = 5000
HITS_TTL = 3600
HITS_LOCK = threading.RLock()
ROLES = {"owner": "Owner", "editor": "Content editor", "admissions": "Admissions staff", "teacher": "Teacher"}
CONTENT = ("pages", "news", "staff", "banners", "faqs", "downloads", "features", "testimonials", "menu", "gallery")


def can(area):
    me = current_admin()
    return bool(me and (me["role"] == "owner" or
                       area == "magazine" or
                       area == "content" and me["role"] == "editor" or
                       area == "admissions" and me["role"] == "admissions" or
                       area == "calls" and me["role"] in ("admissions", "teacher") or
                       area == "records" and me["role"] == "teacher" or
                       area == "comm" and me["role"] in ("admissions", "teacher")))


def allowed_endpoint():
    if can("owner"):
        return True
    ep = request.endpoint or ""
    me = current_admin()
    if me and me["role"] == "teacher":
        # Teachers live in the Teacher Portal. From the shared staff session
        # they may only reach portal pages plus the specific classroom/call
        # pages and file downloads the portal links to — never the management
        # panel (settings, content, fees, admissions, records admin screens).
        if ep.startswith("teacher_"):
            return True
        return ep in ("admin_logout", "admin_home", "media_file",
                      "records_assignments_manage", "records_assignment_detail",
                      "records_assignment_file", "records_submission_file", "records_assignment_mark",
                      "comm_thread", "comm_thread_poll",
                      "comm_session", "comm_session_start", "comm_session_end", "comm_session_join",
                      "comm_classes", "comm_class_new", "comm_class_new_post",
                      "comm_calls", "comm_call", "comm_call_answer", "comm_call_decline",
                      "comm_call_end", "comm_call_status", "comm_meeting_new")
    if ep in ("admin_home", "admin_password", "admin_security", "admin_privacy",
              "admin_guide", "staff_alerts", "social_admin", "social_report_action") \
            or ep.startswith("admin_security_"):
        return True
    if ep == "settings_group":
        group = request.view_args.get("group")
        if group == "comm":
            return can("owner")
        return can("admissions") if group == "admissions" else can("content") and group in ("identity", "look", "contact", "home", "seo")
    if ep in ("inbox", "application_status", "application_detail", "tracking_reset", "inbox_action", "export_csv"):
        return can("admissions")
    if ep in ("calls_admin", "call_link", "call_close", "call_staff_join"):
        return can("calls")
    if ep in ("videos_admin", "videos_new", "videos_edit", "videos_delete"):
        return can("content")
    if ep.startswith("magazine_"):
        return can("magazine")
    if ep == "admin_server_keys":
        me = current_admin()
        return bool(me and me["role"] == "owner")
    if ep.startswith("teacher_"):
        me = current_admin()
        return bool(me and me["role"] in ("teacher", "owner"))
    if ep.startswith("records_"):
        return can("records")
    if ep.startswith("comm_"):
        return can("comm")
    return can("content") and any(ep.startswith(prefix + "_") for prefix in CONTENT)


def audit(action, target=""):
    me = current_admin()
    db.execute("INSERT INTO audit_log(actor,action,target) VALUES(?,?,?)",
               (me["username"] if me else "system", action, str(target)))


def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(24)
    return session["_csrf"]


def csrf_field():
    return Markup(f'<input type="hidden" name="csrf_token" value="{csrf_token()}">')


def _prune(now):
    for k in [k for k, v in HITS.items() if not v or now - v[-1] > HITS_TTL]:
        HITS.pop(k, None)


def throttled(key, limit, window):
    """True if `key` has already made `limit` attempts in the last `window` seconds."""
    with HITS_LOCK:
        now = time.time()
        recent = [t for t in HITS.get(key, []) if now - t < window]
        if recent:
            HITS[key] = recent
        else:
            HITS.pop(key, None)
        return len(recent) >= limit


def record(key):
    with HITS_LOCK:
        _prune(time.time())
        if key not in HITS and len(HITS) >= HITS_MAX:
            HITS.pop(next(iter(HITS)))
        HITS[key] = (HITS.get(key, []) + [time.time()])[-100:]


def current_admin():
    """The signed-in staff row, from either session door.

    Management signs in at /admin (``admin_id`` session). Teachers sign in at
    the Teacher Portal (``teacher_portal`` session, 12 hours). Both resolve to
    the same admins row so existing role checks keep working; endpoint rules
    in allowed_endpoint() still keep teachers out of the management panel.
    """
    if "admin" not in g:
        aid = session.get("admin_id")
        version = session.get("session_version")
        if not aid:
            tp = session.get("teacher_portal") or {}
            if tp.get("id") and time.time() - tp.get("at", 0) < 12 * 3600:
                aid = tp["id"]
                version = tp.get("v")
        g.admin = db.one("SELECT * FROM admins WHERE id=?", (aid,)) if aid else None
        if g.admin and version != g.admin["session_version"]:
            session.pop("admin_id", None)
            session.pop("teacher_portal", None)
            session.pop("session_version", None)
            g.admin = None
    return g.admin


def admin_required(view):
    @wraps(view)
    def wrapper(*a, **kw):
        if not current_admin():
            return redirect(url_for("admin_login", next=request.path))
        if not allowed_endpoint():
            abort(403)
        return view(*a, **kw)
    return wrapper


def hash_pw(p):
    return generate_password_hash(p)


def check_pw(h, p):
    return check_password_hash(h, p)


TOTP_STEP = 30
TOTP_DIGITS = 6


def new_totp_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _totp_at(secret, counter):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    return str((struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 10 ** TOTP_DIGITS).zfill(TOTP_DIGITS)


def totp_now(secret, offset=0):
    return _totp_at(secret, int(time.time()) // TOTP_STEP + offset)


def totp_counter(secret, code):
    """The step number a valid code belongs to, or None. Accepts one step of clock drift."""
    code = (code or "").strip().replace(" ", "")
    if not secret or len(code) != TOTP_DIGITS or not code.isdigit():
        return None
    current = int(time.time()) // TOTP_STEP
    for step in (current, current - 1, current + 1):
        if secrets.compare_digest(_totp_at(secret, step), code):
            return max(step, 1)
    return None


def totp_uri(secret, account, issuer):
    label = quote(f"{issuer}:{account}", safe="")
    return (f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer, safe='')}"
            f"&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_STEP}")


RECOVERY_COUNT = 10


def new_recovery_codes():
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return ["".join(secrets.choice(alphabet) for _ in range(5)) + "-" +
            "".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(RECOVERY_COUNT)]


def hash_recovery(code):
    return generate_password_hash(code.strip().lower().replace(" ", ""))


def recovery_join(codes):
    return ",".join(hash_recovery(c) for c in codes)


def recovery_use(stored, code):
    """Return the hash list with the matching code removed, or None if it doesn't match."""
    candidate = (code or "").strip().lower().replace(" ", "")
    if not candidate:
        return None
    for i, h in enumerate([x for x in (stored or "").split(",") if x]):
        if check_password_hash(h, candidate):
            rest = [x for x in stored.split(",") if x]
            del rest[i]
            return ",".join(rest)
    return None


def init_app(app):
    data = Path(app.config["DATA_DIR"])
    data.mkdir(parents=True, exist_ok=True)
    key = data / "secret.key"
    if not key.exists():
        key.write_text(secrets.token_hex(32))
    app.secret_key = key.read_text().strip()
    app.config.update(SESSION_COOKIE_NAME="school_site", SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SECURE=os.environ.get("SCHOOL_HTTPS") == "1",
                      MAX_CONTENT_LENGTH=220 * 1024 * 1024,
                      PERMANENT_SESSION_LIFETIME=datetime.timedelta(hours=8))
    app.jinja_env.globals.update(csrf_token=csrf_token, csrf_field=csrf_field, can=can, roles=ROLES)

    @app.before_request
    def _request_size():
        if request.content_length and request.content_length > 60 * 1024 * 1024:
            big = {"videos_new", "videos_edit", "comm_media_upload", "comm_send"}
            if request.endpoint not in big or not (can("content") or can("comm")):
                abort(413)

    @app.before_request
    def _csrf():
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            sent = request.form.get("csrf_token") or request.headers.get("X-CSRFToken") or ""
            expected = session.get("_csrf") or ""
            if not expected or not sent or not secrets.compare_digest(sent, expected):
                abort(400, "Your session expired. Go back, refresh the page and try again.")

    @app.after_request
    def _headers(resp):
        resp.headers["Server"] = "web"
        private = (request.path.startswith(("/admin", "/call/", "/results", "/family", "/session/", "/join/", "/media/")) or
                   request.path in ("/admissions/track", "/admissions/thanks", "/contact/thanks"))
        if private:
            resp.headers["Cache-Control"] = "no-store, private"
            resp.headers["Referrer-Policy"] = "no-referrer"
            resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        if request.is_secure:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=15552000; includeSubDomains")
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        video = current_app.config.get("VIDEO_DOMAIN", "meet.jit.si")
        try:
            from . import providers
            room = providers.config()
        except Exception:
            room = {"provider": "jitsi", "video_domain": video, "livekit_url": "", "livekit_ready": False}
        script = "'self'"
        connect = "'self'"
        frame_extra = ""
        if room["provider"] == "livekit" and room["livekit_ready"]:
            host = room["livekit_url"].split("://", 1)[-1].split("/", 1)[0]
            script += " https://cdn.jsdelivr.net"
            connect += f" https://{host} wss://{host}"
        else:
            video = room.get("jaas_domain") if room.get("jaas_ready") else video
            frame_extra = f" https://{video}"
        resp.headers.setdefault("Content-Security-Policy",
                                f"default-src 'self'; img-src 'self' data:; media-src 'self' blob:; "
                                f"style-src 'self' 'unsafe-inline'; script-src {script}; connect-src {connect}; "
                                "frame-src https://www.google.com https://www.openstreetmap.org "
                                "https://www.youtube.com https://www.youtube-nocookie.com https://player.vimeo.com"
                                f"{frame_extra}; worker-src 'self' blob:; "
                                "object-src 'none'; base-uri 'self'; form-action 'self'")
        if request.path.startswith(("/call/", "/admin/comm/", "/family/", "/session/", "/join/")):
            resp.headers["Permissions-Policy"] = (f'camera=(self "https://{video}"), microphone=(self "https://{video}"), '
                                                  f'display-capture=(self "https://{video}"), fullscreen=(self "https://{video}"), '
                                                  f'autoplay=(self "https://{video}"), screen-wake-lock=(self "https://{video}")')
        return resp
