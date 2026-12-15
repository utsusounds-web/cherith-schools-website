"""Audio and video providers.

Jitsi works out of the box. Jitsi as a Service (8x8 JaaS) is used when
JAAS_APP_ID, JAAS_KID and JAAS_PRIVATE_KEY are set in the server environment.
LiveKit is optional and only becomes active when LIVEKIT_URL,
LIVEKIT_API_KEY and LIVEKIT_API_SECRET are set. Keys are never written to the
database or to a page.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from functools import lru_cache

from . import settings

JITSI_DOMAIN = re.compile(r"^[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$")


def clean_domain(value):
    value = (value or "").strip().lower().removeprefix("https://").removeprefix("http://").strip("/")
    return value.split("/", 1)[0] if JITSI_DOMAIN.fullmatch(value.split("/", 1)[0] or "") else "meet.jit.si"


def clean_url(value):
    value = (value or "").strip()
    if not re.match(r"^wss?://[A-Za-z0-9.-]+(?::\d+)?(?:/.*)?$", value):
        return ""
    return value.rstrip("/")


JAAS_KEYS = ("JAAS_APP_ID", "JAAS_KID", "JAAS_PRIVATE_KEY", "JAAS_PRIVATE_KEY_FILE", "JAAS_DOMAIN")


def _file_env(keys):
    """Values from the private data/school.env file for the given key names."""
    values = {}
    try:
        from pathlib import Path

        from flask import current_app, has_app_context
        if has_app_context():
            path = Path(current_app.config["DATA_DIR"]) / "school.env"
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                name, _, value = line.partition("=")
                name = name.strip().removeprefix("export ").strip()
                if name not in keys:
                    continue
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                    value = value[1:-1]
                values[name] = value
    except (OSError, KeyError, RuntimeError):
        pass
    return values


def _server_env():
    """Real environment variables win; data/school.env is the private fallback."""
    values = _file_env(JAAS_KEYS)
    for name in JAAS_KEYS:
        if os.environ.get(name):
            values[name] = os.environ[name]
    return values


LIVEKIT_KEYS = ("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET")


def _livekit_env():
    """LiveKit keys: real environment wins, then the private school.env file
    (which the owner-only PIN page in the admin panel maintains)."""
    values = _file_env(LIVEKIT_KEYS)
    for name in LIVEKIT_KEYS:
        if os.environ.get(name):
            values[name] = os.environ[name]
    return values


def _jaas_env():
    values = _server_env()
    key = values.get("JAAS_PRIVATE_KEY", "").strip()
    if not key:
        path = values.get("JAAS_PRIVATE_KEY_FILE", "").strip()
        if path:
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    key = handle.read().strip()
            except OSError:
                key = ""
    return {"app": values.get("JAAS_APP_ID", "").strip(),
            "kid": values.get("JAAS_KID", "").strip(),
            "key": key.replace("\\n", "\n"),
            "domain": clean_domain(values.get("JAAS_DOMAIN") or "8x8.vc")}


@lru_cache(maxsize=4)
def _load_private_key(pem):
    if not pem:
        return None
    try:
        from cryptography.hazmat.primitives import serialization
        return serialization.load_pem_private_key(pem.encode(), password=None)
    except Exception:
        return None


def _jaas_ready(env):
    return bool(env["app"] and env["kid"] and _load_private_key(env["key"]))


def jaas_token(cfg, room, identity, name, presenter):
    """A short-lived RS256 JWT for 8x8 JaaS. The private key stays in the environment."""
    env = _jaas_env()
    key = _load_private_key(env["key"])
    if not (key and cfg.get("jaas_app") and cfg.get("jaas_kid")):
        return ""
    now = int(time.time())
    header = {"alg": "RS256", "typ": "JWT", "kid": cfg["jaas_kid"]}
    payload = {"aud": "jitsi", "iss": "chat", "sub": cfg["jaas_app"], "room": "*",
               "iat": now, "nbf": now - 10, "exp": now + 6 * 3600,
               "context": {"user": {"id": identity or "guest", "name": name or "Guest",
                                    "moderator": bool(presenter)}}}
    signing = (_b64(json.dumps(header, separators=(",", ":")).encode()) + b"." +
               _b64(json.dumps(payload, separators=(",", ":")).encode()))
    try:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        signature = key.sign(signing, padding.PKCS1v15(), hashes.SHA256())
    except Exception:
        return ""
    return (signing + b"." + _b64(signature)).decode()


def config():
    s = settings.all()
    provider = "livekit" if s.get("comm_provider") == "livekit" else "jitsi"
    domain = clean_domain(s.get("comm_video_domain") or os.environ.get("SCHOOL_VIDEO_DOMAIN") or "meet.jit.si")
    lk = _livekit_env()
    url = clean_url(s.get("comm_livekit_url") or lk.get("LIVEKIT_URL", ""))
    key = (lk.get("LIVEKIT_API_KEY") or "").strip()
    secret = (lk.get("LIVEKIT_API_SECRET") or "").strip()
    ready = bool(url and key and secret)
    jaas = _jaas_env()
    jaas_ready = _jaas_ready(jaas)
    return {"provider": provider if (provider != "livekit" or ready) else "jitsi",
            "requested": provider, "video_domain": domain, "livekit_url": url,
            "livekit_ready": ready, "livekit_key_set": bool(key), "livekit_secret_set": bool(secret),
            "fallback": provider == "livekit" and not ready,
            "jaas_app": jaas["app"], "jaas_kid": jaas["kid"], "jaas_domain": jaas["domain"],
            "jaas_ready": jaas_ready, "jaas_app_set": bool(jaas["app"]),
            "jaas_kid_set": bool(jaas["kid"]), "jaas_key_set": bool(jaas["key"]),
            "jaas_fallback": bool(jaas["app"]) and not jaas_ready}


def new_room(prefix="cherith"):
    return f"{prefix}-{secrets.token_hex(10)}"


def _query(params):
    return "&".join(f"{k}={str(v).lower() if isinstance(v, bool) else v}" for k, v in params)


def jitsi_url(cfg, room, *, presenter=True, allow_chat=True, allow_screen=True, broadcast=False,
              identity="", name=""):
    """A Jitsi room URL. Broadcast viewers start muted with no microphone or camera button."""
    buttons = ["hangup", "chat", "raisehand", "tileview", "fullscreen", "participants-pane", "settings"]
    params = [
        ("config.prejoinPageEnabled", "false"),
        ("config.disableInviteFunctions", "true"),
        ("config.disableDeepLinking", "true"),
        ("config.enableWelcomePage", "false"),
        ("config.startWithAudioMuted", "true" if (broadcast and not presenter) else "false"),
        ("config.startWithVideoMuted", "true" if (broadcast and not presenter) else "false"),
        ("config.disableInitialGUM", "true" if (broadcast and not presenter) else "false"),
        ("config.disableChat", "false" if allow_chat else "true"),
        ("config.disableScreenSharing", "false" if allow_screen else "true"),
    ]
    if broadcast and not presenter:
        params.append(("config.toolbarButtons", "[" + ",".join(json.dumps(b) for b in buttons) + "]"))
    if cfg.get("jaas_ready"):
        token = jaas_token(cfg, room, identity, name, presenter)
        if token:
            return (f"https://{cfg['jaas_domain']}/{cfg['jaas_app']}/{room}"
                    f"?jwt={token}#{_query(params)}")
    return f"https://{cfg['video_domain']}/{room}#{_query(params)}"


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=")


def livekit_token(cfg, room, identity, name, *, presenter=True, allow_chat=True):
    lk = _livekit_env()
    key = (lk.get("LIVEKIT_API_KEY") or "").strip()
    secret = (lk.get("LIVEKIT_API_SECRET") or "").strip()
    if not (cfg.get("livekit_ready") and key and secret):
        return ""
    now = int(time.time())
    grants = {"room": room, "roomJoin": True, "canSubscribe": True,
              "canPublish": bool(presenter), "canPublishData": bool(allow_chat)}
    if presenter:
        grants["canPublishSources"] = ["camera", "microphone", "screen_share", "screen_share_audio"]
    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64(json.dumps({"iss": key, "sub": identity, "name": name, "iat": now,
                               "nbf": now - 10, "exp": now + 6 * 3600, "video": grants,
                               "metadata": json.dumps({"role": "presenter" if presenter else "viewer"})},
                              separators=(",", ":")).encode())
    signed = header + b"." + payload
    signature = _b64(hmac.new(secret.encode(), signed, hashlib.sha256).digest())
    return (signed + b"." + signature).decode()


def room_details(cfg, session, *, presenter, allow_chat, allow_screen, broadcast, identity, name):
    """Everything a room template needs, regardless of provider."""
    if cfg["provider"] == "livekit" and cfg["livekit_ready"]:
        token = livekit_token(cfg, session["room"], identity, name, presenter=presenter, allow_chat=allow_chat)
        return {"provider": "livekit", "server": cfg["livekit_url"], "token": token,
                "url": "", "presenter": presenter, "broadcast": broadcast}
    server = cfg["jaas_domain"] if cfg.get("jaas_ready") else cfg["video_domain"]
    return {"provider": "jitsi", "server": server,
            "url": jitsi_url(cfg, session["room"], presenter=presenter, allow_chat=allow_chat,
                             allow_screen=allow_screen, broadcast=broadcast,
                             identity=identity, name=name),
            "token": "", "presenter": presenter, "broadcast": broadcast}
