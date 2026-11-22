"""Storage for Communication & Media files.

Files live on disk under data/media. SQLite keeps only metadata. Photos are
re-encoded and compressed, thumbnails are generated, and every download goes
through an access check.
"""
import datetime
import io
import re
import secrets
from pathlib import Path

from flask import current_app
from PIL import Image, ImageOps

from . import settings

Image.MAX_IMAGE_PIXELS = 40_000_000
PHOTO_EXT = {"jpg", "jpeg", "png", "webp"}
VIDEO_EXT = {"mp4", "webm"}
AUDIO_EXT = {"mp3", "m4a", "aac", "wav", "ogg", "webm"}
DOC_EXT = {"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "csv"}
MIME = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp",
        "mp4": "video/mp4", "webm": "video/webm", "mp3": "audio/mpeg", "m4a": "audio/mp4",
        "aac": "audio/aac", "wav": "audio/wav", "ogg": "audio/ogg", "pdf": "application/pdf",
        "doc": "application/msword", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "xls": "application/vnd.ms-excel", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "ppt": "application/vnd.ms-powerpoint", "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "txt": "text/plain", "csv": "text/csv"}


def root():
    p = Path(current_app.config["DATA_DIR"]) / "media"
    p.mkdir(parents=True, exist_ok=True)
    return p


def limit_bytes():
    s = settings.all()
    try:
        mb = max(1, min(2048, int(s.get("comm_max_upload_mb") or 200)))
    except (TypeError, ValueError):
        mb = 200
    return mb * 1024 * 1024


def allowed_kind(ext):
    s = settings.all()
    if ext in PHOTO_EXT:
        return "photo"
    if ext in VIDEO_EXT or ext == "m4v":
        return "video" if s.get("comm_allow_video_files") != "0" else None
    if ext in AUDIO_EXT:
        return "audio" if s.get("comm_allow_audio_files") != "0" else None
    if ext in DOC_EXT:
        return "document" if s.get("comm_allow_documents") != "0" else None
    return None


def save(file):
    """Validate and store an upload. Returns metadata dict. Raises ValueError."""
    original = (file.filename or "").strip()
    ext = original.rsplit(".", 1)[-1].lower() if "." in original else ""
    kind = allowed_kind(ext)
    if not kind:
        raise ValueError("That file type is not allowed here. Use photos, PDF, Office files, MP4/WebM video or audio.")
    limit = limit_bytes()
    folder = root() / "files" / datetime.date.today().strftime("%Y/%m")
    folder.mkdir(parents=True, exist_ok=True)
    name = secrets.token_hex(12) + "." + ("jpg" if kind == "photo" else ext)
    target = folder / name
    total = 0
    head = b""
    try:
        with target.open("wb") as out:
            while True:
                chunk = file.stream.read(1024 * 1024)
                if not chunk:
                    break
                if not head:
                    head = chunk[:32]
                total += len(chunk)
                if total > limit:
                    raise ValueError(f"That file is too large. The limit is {limit // (1024 * 1024)} MB.")
                out.write(chunk)
        if total == 0:
            raise ValueError("That file is empty.")
        _verify(kind, ext, head, target)
        thumb = _thumbnail(kind, target) if kind == "photo" else ""
    except Exception:
        target.unlink(missing_ok=True)
        raise
    rel = target.relative_to(root()).as_posix()
    return {"filename": rel, "thumb": thumb, "size": total, "mime": MIME.get(ext, "application/octet-stream"),
            "kind": kind, "original": original}


def _verify(kind, ext, head, target):
    if kind == "photo":
        try:
            img = Image.open(target)
            img.verify()
        except Exception:
            raise ValueError("That file is not a valid photo. Use JPG, PNG or WebP.")
        return
    if ext == "mp4" and head[4:8] != b"ftyp":
        raise ValueError("That file is not a valid MP4 video.")
    if ext == "webm" and not head.startswith(b"\x1aE\xdf\xa3"):
        raise ValueError("That file is not a valid WebM file.")
    if ext == "mp3" and not (head.startswith(b"ID3") or head[:1] == b"\xff"):
        raise ValueError("That file is not a valid MP3 recording.")
    if ext == "m4a" and head[4:8] != b"ftyp":
        raise ValueError("That file is not a valid M4A recording.")
    if ext == "wav" and not (head.startswith(b"RIFF") and head[8:12] == b"WAVE"):
        raise ValueError("That file is not a valid WAV recording.")
    if ext == "ogg" and not head.startswith(b"OggS"):
        raise ValueError("That file is not a valid OGG recording.")
    if ext == "pdf" and not head.startswith(b"%PDF"):
        raise ValueError("That file is not a valid PDF.")
    if ext in ("docx", "xlsx", "pptx") and not head.startswith(b"PK"):
        raise ValueError("That Office file appears to be damaged.")


def _thumbnail(kind, target):
    try:
        img = Image.open(target)
        img.load()
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA", "P"):
            rgba = img.convert("RGBA")
            img = Image.new("RGB", rgba.size, "white")
            img.paste(rgba, mask=rgba.split()[-1])
        else:
            img = img.convert("RGB")
        img.thumbnail((1600, 1600))
        target.unlink(missing_ok=True)
        img.save(target, "JPEG", quality=84, optimize=True, progressive=True)
        thumb = target.with_name(target.stem + "-thumb.jpg")
        small = img.copy()
        small.thumbnail((420, 420))
        small.save(thumb, "JPEG", quality=76, optimize=True)
        return thumb.relative_to(root()).as_posix()
    except Exception:
        raise ValueError("That photo could not be processed.")


def path(rel):
    p = (root() / rel).resolve()
    r = root().resolve()
    if r not in p.parents or not p.is_file():
        return None
    return p


def remove(*rels):
    for rel in rels:
        if not rel:
            continue
        p = path(rel)
        if p:
            p.unlink(missing_ok=True)


def usage():
    total = 0
    for p in root().rglob("*"):
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def human_size(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return "0 B"
