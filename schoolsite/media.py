"""Safe handling of uploads: images are re-encoded (this strips hidden data); documents are limited by type."""
import io
import re
import secrets
from pathlib import Path

from flask import current_app
from PIL import Image, ImageEnhance, ImageOps

Image.MAX_IMAGE_PIXELS = 40_000_000
DOC_TYPES = {"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "csv", "jpg", "jpeg", "png"}
MAX_IMAGE = 8 * 1024 * 1024
MAX_DOC = 15 * 1024 * 1024
MAX_VIDEO = 150 * 1024 * 1024


def root():
    p = Path(current_app.config["UPLOAD_DIR"])
    p.mkdir(parents=True, exist_ok=True)
    return p


def save_image(file, folder, max_px=1600, png=False, grade=False):
    raw = file.read(MAX_IMAGE + 1)
    if len(raw) > MAX_IMAGE:
        raise ValueError("That image is too large (limit 8 MB).")
    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
        img = ImageOps.exif_transpose(img)
    except Exception:
        raise ValueError("That file is not a valid image. Use JPG or PNG.")
    if grade:
        # a gentle editorial lift for school galleries: even light, slightly richer colour
        img = ImageOps.autocontrast(img.convert("RGB"), cutoff=1)
        img = ImageEnhance.Color(img).enhance(1.06)
    img.thumbnail((max_px, max_px))
    d = root() / folder
    d.mkdir(parents=True, exist_ok=True)
    name = secrets.token_hex(8) + (".png" if png else ".jpg")
    if png:
        img.convert("RGBA").save(d / name, "PNG")
    else:
        if img.mode in ("RGBA", "LA", "P"):
            rgba = img.convert("RGBA")
            img = Image.new("RGB", rgba.size, "white")
            img.paste(rgba, mask=rgba.split()[-1])
        img.convert("RGB").save(d / name, "JPEG", quality=85)
    return f"{folder}/{name}"


def read_size(path):
    try:
        with Image.open(path) as img:
            return img.size
    except Exception:
        return None


def save_doc(file):
    original = file.filename or ""
    ext = original.rsplit(".", 1)[-1].lower() if "." in original else ""
    if ext not in DOC_TYPES:
        raise ValueError("Allowed documents: PDF, Word, Excel, PowerPoint, text, CSV, JPG, PNG.")
    raw = file.read(MAX_DOC + 1)
    if len(raw) > MAX_DOC:
        raise ValueError("That file is too large (limit 15 MB).")
    stem = re.sub(r"[^A-Za-z0-9_-]+", "-", original.rsplit(".", 1)[0]).strip("-")[:40] or "file"
    d = root() / "documents"
    d.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_hex(4)}-{stem}.{ext}"
    (d / name).write_bytes(raw)
    return f"documents/{name}"


def save_video(file):
    original = file.filename or ""
    ext = original.rsplit(".", 1)[-1].lower() if "." in original else ""
    if ext not in ("mp4", "webm"):
        raise ValueError("Use an MP4 or WebM video.")
    head = file.stream.read(12)
    file.stream.seek(0)
    if ext == "mp4" and head[4:8] != b"ftyp":
        raise ValueError("That file is not a valid MP4 video.")
    if ext == "webm" and not head.startswith(b"\x1aE\xdf\xa3"):
        raise ValueError("That file is not a valid WebM video.")
    d = root() / "videos"
    d.mkdir(parents=True, exist_ok=True)
    name = secrets.token_hex(10) + "." + ext
    target = d / name
    total = 0
    try:
        with target.open("wb") as out:
            while True:
                chunk = file.stream.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_VIDEO:
                    raise ValueError("That video is too large (limit 150 MB).")
                out.write(chunk)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    target.chmod(0o600)
    return f"videos/{name}"


def image_size(rel):
    try:
        with Image.open(root() / rel) as img:
            return img.size
    except Exception:
        return 0, 0


def delete(rel):
    if not rel:
        return
    p = (root() / rel).resolve()
    if root().resolve() in p.parents and p.is_file():
        p.unlink()
