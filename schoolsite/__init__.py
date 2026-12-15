"""The school website and admin panel."""
import os
import re
from pathlib import Path

from flask import Flask, abort, render_template, send_from_directory, url_for

from . import db, looks, media, richtext, security, seed, settings
from .schema import SCHEMA

SANS = "system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', sans-serif"
SERIF = "'Iowan Old Style', 'Palatino Linotype', Palatino, Georgia, 'Times New Roman', serif"
ROUND = "'Trebuchet MS', 'Segoe UI', system-ui, sans-serif"
FONTS = {"elegant": (SANS, SERIF), "sans": (SANS, SANS), "serif": (SERIF, SERIF), "rounded": (ROUND, ROUND)}
BTN_SHAPES = {"square": "2px", "soft": "10px", "rounded": "14px", "pill": "999px"}
BTN_SIZES = {"compact": ("0.8rem", "12px 18px"), "normal": ("0.9rem", "14px 25px"), "large": ("1rem", "17px 32px")}
BTN_CASES = {"normal": "none", "upper": "uppercase"}
BTN_HOVERS = {"lift": ("translateY(-2px)", "1"), "darken": ("none", "0.88"), "both": ("translateY(-2px)", "0.88")}
# Menu addresses that belong together in one elegant dropdown. Labels stay admin-controlled.
NAV_GROUPS = {"/about": "About", "/staff": "About", "/faq": "About", "/downloads": "About",
              "/academics": "Academics",
              "/gallery": "School Life", "/videos": "School Life", "/magazine": "School Life",
              "/news": "News & Events", "/events": "News & Events"}


def nav_groups(items):
    """Group the admin's menu into top-level links and a few dropdowns, keeping its order."""
    groups, seen = [], {}
    for m in items:
        url = (m["url"] or "").strip()
        key = NAV_GROUPS.get(url.rstrip("/") or "/") if not url.startswith("http") else None
        if not key:
            groups.append({"label": m["label"], "url": url, "children": [], "key": None})
            continue
        if key not in seen:
            seen[key] = {"label": key, "url": url, "children": [], "key": key}
            groups.append(seen[key])
        seen[key]["children"].append({"label": m["label"], "url": url})
    return groups


def create_app(data_dir=None):
    app = Flask(__name__)
    root = Path(__file__).resolve().parent.parent
    data = Path(data_dir or os.environ.get("SCHOOL_DATA") or root / "data")
    app.config.update(DATA_DIR=str(data), DB_PATH=str(data / "site.db"), UPLOAD_DIR=str(data / "uploads"))
    domain = (os.environ.get("SCHOOL_VIDEO_DOMAIN") or "meet.jit.si").strip().lower()
    domain = domain.removeprefix("https://").removeprefix("http://").strip("/")
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", domain):
        domain = "meet.jit.si"
    app.config["VIDEO_DOMAIN"] = domain
    hops = os.environ.get("SCHOOL_TRUST_PROXY", "").strip()
    if hops.isdigit() and int(hops) > 0:
        from werkzeug.middleware.proxy_fix import ProxyFix
        n = int(hops)
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=n, x_proto=n, x_host=n, x_port=n, x_prefix=n)
    security.init_app(app)
    app.teardown_appcontext(db.close)
    with app.app_context():
        db.init(SCHEMA)
        seed.run()
        # banners added before sizes were stored still need their real shape on the home page
        for row in db.query("SELECT id, image FROM banners WHERE width=0 OR height=0"):
            size = media.read_size(data / "uploads" / row["image"])
            if size:
                db.execute("UPDATE banners SET width=?, height=? WHERE id=?", (size[0], size[1], row["id"]))
    app.jinja_env.filters["rich"] = richtext.render
    app.jinja_env.globals["upload_url"] = lambda p: url_for("uploads", path=p) if p else None
    app.jinja_env.globals["photo_style"] = looks.style

    @app.context_processor
    def _site():
        s = settings.all()
        me = security.current_admin()
        up = lambda p: url_for("uploads", path=p) if p else None
        col = lambda k: s[k] if re.match(r"^#[0-9a-fA-F]{6}$", s[k] or "") else settings.BY_KEY[k]["default"]
        s = {**s, **{k: col(k) for k in ("color_primary", "color_accent", "color_background", "color_surface")}}
        primary, accent = s["color_primary"], s["color_accent"]
        social = [(label, s[k]) for label, k in (("Facebook", "facebook"), ("Instagram", "instagram"),
                                                  ("X", "x_twitter"), ("YouTube", "youtube")) if s[k]]
        digits = "".join(ch for ch in s["whatsapp"] if ch.isdigit())
        items = db.query("SELECT label, url, visible FROM menu_items ORDER BY sort, id")
        menu = [m for m in items if m["visible"]]
        videos_in_menu = any((m["url"] or "").rstrip("/") == "/videos" for m in items)
        magazine_in_menu = any((m["url"] or "").rstrip("/") == "/magazine" for m in items)
        has_videos = bool(db.one("SELECT 1 FROM videos WHERE published=1 LIMIT 1"))
        has_magazine = bool(db.one("SELECT 1 FROM magazines WHERE published=1 LIMIT 1"))
        nav_items = list(menu)
        if has_videos and not videos_in_menu:
            nav_items.append({"label": "Videos", "url": "/videos", "visible": 1})
        if has_magazine and not magazine_in_menu:
            nav_items.append({"label": "Magazine", "url": "/magazine", "visible": 1})
        branches = db.query("SELECT * FROM branches WHERE published=1 ORDER BY is_main DESC, sort, name")
        branches_in_menu = any((m["url"] or "").rstrip("/") == "/branches" for m in items)
        if len(branches) >= 2 and not branches_in_menu:
            nav_items.append({"label": "Branches", "url": "/branches", "visible": 1})
        main_branch = next((b for b in branches if b["is_main"]), None)
        radius = BTN_SHAPES.get(s["btn_shape"], BTN_SHAPES["soft"])
        btn_font, btn_pad = BTN_SIZES.get(s["btn_size"], BTN_SIZES["normal"])
        lift, shade = BTN_HOVERS.get(s["btn_hover"], BTN_HOVERS["both"])
        site = {
            "name": s["school_name"], "short": s["short_name"] or s["school_name"],
            "logo_url": up(s["logo"]), "head_photo_url": up(s["head_photo"]),
            "theme": (f":root{{--primary:{primary};--on-primary:{settings.luminance_text(primary)};"
                      f"--accent:{accent};--on-accent:{settings.luminance_text(accent)};"
                      f"--bg:{s['color_background']};--surface:{s['color_surface']};--paper:{settings.mix('#ffffff', accent, .07)};--line:{settings.mix('#ffffff', accent, .22)};--accent-soft:{settings.mix('#ffffff', accent, .16)};--primary-soft:{settings.mix('#ffffff', primary, .30)};--primary-deep:{settings.shade(primary, .62)};--font:{FONTS.get(s['font_style'], FONTS['elegant'])[0]};--font-head:{FONTS.get(s['font_style'], FONTS['elegant'])[1]};"
                      f"--btn-radius:{radius};--btn-font:{btn_font};--btn-pad:{btn_pad};--btn-caps:{BTN_CASES.get(s['btn_case'], 'none')};--btn-lift:{lift};--btn-shade:{shade}}}"),
            "menu": menu,
            "nav": nav_groups(nav_items),
            "videos_in_menu": videos_in_menu,
            "has_videos": has_videos,
            "has_magazine": has_magazine,
            "magazine_in_menu": magazine_in_menu,
            "branches": branches, "has_branches": bool(branches), "main_branch": main_branch,
            "branches_in_menu": branches_in_menu,
            "social": social, "whatsapp_url": f"https://wa.me/{digits}" if digits else "",
            "stats": [(s[f"stat{i}_value"], s[f"stat{i}_label"]) for i in range(1, 5) if s[f"stat{i}_value"]],
            "is_admin": bool(me),
            "is_form_teacher": bool(me and me["role"] == "teacher"
                                     and db.one("SELECT 1 FROM classes WHERE form_teacher_id=? LIMIT 1", (me["id"],))),
        }
        import datetime
        return {"s": s, "site": site, "now_year": datetime.date.today().year}

    @app.route("/uploads/<path:path>")
    def uploads(path):
        return send_from_directory(media.root(), path, as_attachment=path.startswith("documents/"),
                                   max_age=86400, conditional=True)

    @app.route("/favicon.ico")
    def favicon():
        from flask import redirect
        logo = settings.all()["logo"]
        return redirect(url_for("uploads", path=logo)) if logo else ("", 204)

    from . import admin, alumni, comm, family_admin, magazine, public, records, serverkeys, social, student, teacher
    public.register(app)
    admin.register(app)
    records.register(app)
    comm.register(app)
    student.register(app)
    teacher.register(app)
    serverkeys.register(app)
    social.register(app)
    alumni.register(app)
    family_admin.register(app)
    magazine.register(app)

    @app.errorhandler(403)
    def forbidden(e):
        return render_template("error.html", title="Access denied", text="This action is not available for your account or from this device."), 403

    @app.errorhandler(404)
    def not_found(_):
        return render_template("error.html", title="Page not found", text="We couldn’t find that page."), 404

    @app.errorhandler(400)
    def bad_request(e):
        return render_template("error.html", title="Something went wrong", text=getattr(e, "description", "Bad request.")), 400

    @app.errorhandler(413)
    def too_big(_):
        return render_template("error.html", title="File too large", text="The upload was too large."), 413

    @app.errorhandler(429)
    def too_many(_):
        return render_template("error.html", title="Please wait a moment",
                               text="Too many attempts from this device. Try again in a few minutes."), 429

    return app
