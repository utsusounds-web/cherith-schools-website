"""Private video rooms. Room names are random; invitation tokens are stored only as digests and expire."""
import hashlib
import secrets
import time

from flask import url_for

DEFAULT_HOURS = 24
MAX_HOURS = 168


def new_room():
    return "cherith-" + secrets.token_hex(10)


def new_token():
    token = secrets.token_urlsafe(24)
    return token, digest(token)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def active(row, now=None):
    return bool(row and row["state"] == "open" and row["expires"] > (now or time.time()))


def invite_url(token):
    return url_for("call_join", token=token, _external=True)


def room_url(domain, room):
    flags = ("config.prejoinPageEnabled=true&config.startWithAudioMuted=true&config.startWithVideoMuted=false"
             "&config.disableInviteFunctions=true&config.disableDeepLinking=true&config.enableWelcomePage=false")
    return f"https://{domain}/{room}#{flags}"
