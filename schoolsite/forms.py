import datetime
import re

from . import richtext

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
URL = re.compile(r"^(https?://|mailto:|tel:|/|#)", re.I)


def resolve(fields):
    out = []
    for f in fields:
        f = dict(f)
        o = f.get("options")
        if callable(o):
            o = o()
        if o is not None:
            f["options"] = [(str(v), l) for v, l in o]
        out.append(f)
    return out


def clean_value(f, raw):
    """Validate one text-like value. Returns (value, error)."""
    t = f.get("type", "text")
    limit = f.get("maxlength", 20000 if t == "textarea" else 300)
    if len(raw) > limit:
        return None, f"Please use at most {limit} characters."
    if t in ("number", "range"):
        try:
            n = float(raw) if f.get("decimal") else int(float(raw))
        except ValueError:
            return None, "Enter a number."
        if t == "range":
            if "min" in f:
                n = max(n, f["min"])
            if "max" in f:
                n = min(n, f["max"])
            return n, None
        if "min" in f and n < f["min"]:
            return None, f"Must be at least {f['min']}."
        if "max" in f and n > f["max"]:
            return None, f"Must be at most {f['max']}."
        return n, None
    if t == "date":
        try:
            raw = datetime.date.fromisoformat(raw).isoformat()
        except ValueError:
            return None, "Enter a valid date."
    elif t == "email" and not EMAIL.match(raw):
        return None, "Enter a valid email address."
    elif t == "color" and not COLOR.match(raw):
        return None, "Choose a colour."
    elif t == "url" and not URL.match(raw):
        return None, "Start the link with https:// (or / for a page on this site)."
    elif t == "slug" and not re.match(r"^[a-z0-9][a-z0-9-]{1,59}$", raw):
        return None, "Use lowercase letters, numbers and dashes only (for example: our-history)."
    elif t == "select" and raw not in {v for v, _ in f.get("options", [])}:
        return None, "Choose one of the options."
    return raw, None


def clean(fields, form):
    """Validate a submitted form (text-like fields only). Returns (values, errors)."""
    values, errors = {}, {}
    for f in fields:
        n, t = f["name"], f.get("type", "text")
        if t in ("image", "file"):
            continue
        if t == "bool":
            values[n] = 1 if form.get(n) in ("1", "on", "true", "yes") else 0
            continue
        raw = (form.get(n) or "").strip() if t != "textarea" else (form.get(n) or "").replace("\r", "").strip()
        if raw == "":
            values[n] = f.get("default")
            if f.get("required") and values[n] in (None, ""):
                errors[n] = "This field is required."
            continue
        values[n], err = clean_value(f, raw)
        if not err and f.get("rich"):
            values[n] = richtext.clean(values[n])
            if f.get("required") and not values[n]:
                err = "This field is required."
        if err:
            errors[n] = err
    return values, errors
