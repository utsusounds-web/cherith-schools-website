"""Everything the admin can change about the site. Add a line to DEFS and it appears in the admin automatically."""
import re

from flask import g

from . import db, forms, media, richtext


def d(key, group, label, type="text", default="", help="", options=None, **extra):
    return {"name": key, "group": group, "label": label, "type": type, "default": default, "help": help,
            "options": options, **extra}


GROUPS = [
    ("identity", "Name and logo", "Your school’s name, motto and logo. They appear on every page."),
    ("look", "Colours and look", "Pick your two brand colours and a font style. The whole site changes at once."),
    ("contact", "Contact and social", "Shown on the contact page and in the footer."),
    ("home", "Home page", "Control what visitors see first. School life pictures are added under Content → School life."),
    ("intros", "Section introductions", "A short welcome under the heading of the News, Events, Gallery, Staff, FAQ, Downloads, Videos and Branches pages. Leave a box empty to hide that introduction."),
    ("admissions", "Admissions", "The admissions page, the online form and the confirmation message."),
    ("announce", "Announcement and maintenance", "A banner across the top of every page, or a “be right back” page."),
    ("records", "Assessment and reports", "Report card wording, what appears on the printed page, timetable length, and signature labels."),
    ("fees", "Fees and invoices", "The money symbol used on fee lists and receipts."),
    ("seo", "Footer, links and search", "Footer text, a link to your results portal, and how the site appears on Google."),
    ("comm", "Communication & Media", "Calling provider, meeting rules, media limits and family portal policy. API keys are entered once on the PIN-protected Server keys page in Admin & help, never in the database."),
]

DEFS = [
    d("school_name", "identity", "School name", required=True, default="Cherith Schools", maxlength=120),
    d("short_name", "identity", "Short name", default="", help="Used where space is small, such as a phone’s home screen."),
    d("motto", "identity", "Motto or tagline", default=""),
    d("logo", "identity", "Logo", "image", help="PNG or JPG, ideally square. It is resized automatically.", folder="branding", max_px=512, png=True),
    d("founded", "identity", "Year founded (optional)", "number", min=1800, max=2100),

    d("color_primary", "look", "Main colour", "color", "#1b3a6b", "Headings, buttons and the footer."),
    d("color_accent", "look", "Accent colour", "color", "#c24d7b", "Highlights and the main call-to-action button."),
    d("color_background", "look", "Page background colour", "color", "#ffe3ee", "The colour behind every page (bright light pink by default). Set #ffffff for plain white."),
    d("color_surface", "look", "Menu bar and card colour", "color", "#fff2f8", "The top menu, cards, forms and boxes that sit on the background."),
    d("font_style", "look", "Font style", "select", "elegant", options=[("elegant", "Elegant (serif headings, clean text)"), ("sans", "Clean sans-serif"), ("serif", "Classic serif"), ("rounded", "Friendly rounded")]),
    d("show_topbar", "look", "Show the thin contact bar above the menu", "bool", "1", "Phone, email and office hours. Hidden on phones."),
    d("btn_shape", "look", "Button shape", "select", "soft",
      options=[("soft", "Soft corners"), ("square", "Square"), ("rounded", "Rounded"), ("pill", "Pill")]),
    d("btn_size", "look", "Button size", "select", "normal",
      options=[("compact", "Compact"), ("normal", "Normal"), ("large", "Large")]),
    d("btn_case", "look", "Button lettering", "select", "normal",
      options=[("normal", "Normal"), ("upper", "Capitals")]),
    d("btn_hover", "look", "Button hover effect", "select", "both",
      options=[("lift", "Lift slightly"), ("darken", "Darken"), ("both", "Lift and darken")]),
    d("gallery_grade", "look", "Give gallery photos a consistent editorial grade", "bool", "1",
      "A subtle brightness, contrast and colour lift, applied in the browser so the original photo is never changed."),

    d("address", "contact", "Address"),
    d("phone", "contact", "Phone"),
    d("phone2", "contact", "Second phone (optional)"),
    d("email", "contact", "Email", "email"),
    d("whatsapp", "contact", "WhatsApp number (optional)", help="With country code, e.g. 2348030000000. Adds a WhatsApp button."),
    d("hours", "contact", "Office hours"),
    d("contact_intro", "contact", "Text above the contact form", "textarea", rich=True),
    d("map_embed", "contact", "Map link (optional)", help="On Google Maps choose Share → Embed a map, then paste the whole code or just the link that starts with https://www.google.com/maps/embed"),
    d("facebook", "contact", "Facebook page link", "url"),
    d("instagram", "contact", "Instagram link", "url"),
    d("x_twitter", "contact", "X (Twitter) link", "url"),
    d("youtube", "contact", "YouTube link", "url"),

    d("hero_title", "home", "Big welcome heading", default="Catch Them Young", help="Leave empty to use “Welcome to” followed by your school name."),
    d("hero_subtitle", "home", "Line under the heading", default="Raising academically excellent, morally upright and spiritually grounded children.",
      help="Leave empty to use your motto."),
    d("hero_btn1_text", "home", "First button text", default="", help="Leave empty to show “Discover” followed by your short name."),
    d("hero_btn1_url", "home", "First button link", "url", "/about"),
    d("hero_btn2_text", "home", "Second button text", default="Begin Admission"),
    d("hero_btn2_url", "home", "Second button link", "url", "/admissions"),
    *[x for i in range(1, 5) for x in (
        d(f"stat{i}_value", "home", f"Number {i} (e.g. 450+)", default=["", "", "", ""][i - 1], maxlength=12, help="Leave empty to hide the numbers strip." if i == 1 else ""),
        d(f"stat{i}_label", "home", f"Number {i} label (e.g. Students)", maxlength=30))],
    d("welcome_title", "home", "Welcome section title"),
    d("welcome_text", "home", "Welcome section text", "textarea", rich=True, help="Leave empty to hide this section."),
    d("academic_levels", "home", "Academic divisions shown beside the welcome", "textarea",
      help="One per line: Nursery | 3–5 years | /admissions. The name, a short line and a link. Leave empty to hide the cards."),
    d("difference_title", "home", "“The difference” section title"),
    d("difference_text", "home", "“The difference” section text", "textarea", rich=True,
      help="Leave empty to hide this section. You can use headings, bullet lists and **bold**."),
    d("show_features", "home", "Show “Why families choose us” cards", "bool", "1", "Edit the cards under Content → Home features."),
    d("features_title", "home", "Cards section title", default="What we stand for"),
    d("head_name", "home", "Principal’s name", help="Fill in to show a message from the principal."),
    d("head_title", "home", "Principal’s title", default="Principal"),
    d("head_photo", "home", "Principal’s photo", "image", folder="people", max_px=600),
    d("head_message", "home", "Message from the principal", "textarea", rich=True),
    d("show_news", "home", "Show latest news and events", "bool", "1"),
    d("news_title", "home", "News section title", default="Latest news and events"),
    d("show_testimonials", "home", "Show parent testimonials", "bool", "1", "Edit them under Content → Testimonials."),
    d("testimonials_title", "home", "Testimonials title", default="What parents say"),
    d("show_cta", "home", "Show the closing “join us” box", "bool", "1"),
    d("cta_title", "home", "Closing box title", default="Give Your Child a Strong Foundation."),
    d("cta_text", "home", "Closing box text", default="Start an application today and our admissions team will walk you through every step."),

    d("news_intro", "intros", "News and events page", "textarea", rich=True, help="You can use headings, bullet lists and **bold**."),
    d("events_intro", "intros", "Events calendar page", "textarea", rich=True, help="You can use headings, bullet lists and **bold**."),
    d("gallery_intro", "intros", "Gallery page", "textarea", rich=True, help="You can use headings, bullet lists and **bold**."),
    d("staff_intro", "intros", "Staff page", "textarea", rich=True, help="You can use headings, bullet lists and **bold**."),
    d("faq_intro", "intros", "FAQ page", "textarea", rich=True, help="You can use headings, bullet lists and **bold**."),
    d("downloads_intro", "intros", "Downloads page", "textarea", rich=True, help="You can use headings, bullet lists and **bold**."),
    d("videos_intro", "intros", "Videos page", "textarea", rich=True, help="You can use headings, bullet lists and **bold**."),
    d("branches_intro", "intros", "Branches page", "textarea", rich=True, help="A welcome above the campus cards. You can use headings, bullet lists and **bold**."),

    d("accept_applications", "admissions", "Accept online applications", "bool", "1", "Untick to close the form. The home-page strip is a separate display setting."),
    d("admissions_start", "admissions", "Opening date (optional)", "date"),
    d("admissions_end", "admissions", "Closing date, inclusive (optional)", "date"),
    d("admissions_closed", "admissions", "Message while applications are closed", default="Online applications are currently closed. Please contact the school for enquiries."),
    d("notification_email", "admissions", "Staff notification email", "email", help="Receives submission alerts when SMTP is configured on the server. Credentials are never stored here."),
    d("admissions_open", "admissions", "Show the “admissions open” strip on the home page", "bool", "0", "Tick it, then write the wording below."),
    d("admissions_banner", "admissions", "Strip text"),
    d("admissions_intro", "admissions", "Admissions page text", "textarea", rich=True, help="Explain how to apply. You can use headings, bullet lists and **bold**."),
    d("admission_classes", "admissions", "Classes shown on the form", "textarea", help="One class per line. Leave empty and parents type the class themselves."),
    d("admissions_thanks", "admissions", "Message after a parent applies", default="Thank you. Your application has been received.", help="Shown on the confirmation page."),
    d("admissions_next", "admissions", "What happens next (shown after applying)", "textarea", "The school will review your application and be in touch. Please wait for feedback from the school and keep your reference number.", "Tell parents what to expect.", rich=True),

    d("announcement_on", "announce", "Show a banner on every page", "bool", "0"),
    d("announcement_text", "announce", "Banner text"),
    d("announcement_link", "announce", "Banner link (optional)", "url"),
    d("maintenance_on", "announce", "Maintenance mode", "bool", "0", "Visitors see a “be right back” page. You can still log in to the admin."),
    d("maintenance_text", "announce", "Maintenance message", default="We’re updating the site. Please check back soon."),

    d("pupil_no_prefix", "records", "Pupil number prefix", maxlength=12,
      help="The letters before each new admission number, for example ABC gives ABC/2026/001. Leave empty to use your short name or school initials."),
    d("report_title", "records", "Report card title", default="Termly report card", maxlength=80),
    d("report_show_breakdown", "records", "Show the CA and exam breakdown", "bool", "1",
      "Untick to print only each subject’s total, grade and remark."),
    d("report_show_subject_position", "records", "Show each subject’s position in the class", "bool", "1"),
    d("report_show_position", "records", "Show the overall class position", "bool", "1"),
    d("report_show_attendance", "records", "Show attendance from the class register", "bool", "1"),
    d("report_next_term", "records", "Next term begins", help="For example: 12 January 2027. Leave empty to hide the line."),
    d("report_teacher_label", "records", "Class teacher signature label", default="Class teacher"),
    d("report_head_label", "records", "Head teacher signature label", default="Head teacher"),
    d("report_footer", "records", "Report card footer note", "textarea",
      "This report is private to the student and family. Please keep it safely."),
    d("timetable_periods", "records", "Periods in the school day", "number", "8", min=1, max=12,
      help="Used by the class timetable. The week runs Monday to Friday."),

    d("fee_currency", "fees", "Currency symbol", default="₦", maxlength=4),
    d("fee_receipt_note", "fees", "Receipt footer note", default="Thank you. Please keep this receipt."),

    d("footer_text", "seo", "Footer message"),
    d("portal_label", "seo", "Results portal button text", default="Results portal", help="Leave the link empty to hide the button."),
    d("portal_url", "seo", "Results portal link", "url", help="The address of your separate results portal."),
    d("meta_description", "seo", "Description for Google", "textarea", maxlength=300, help="One or two sentences about the school."),
    d("privacy_url", "seo", "Privacy policy link (optional)", "url",
      help="Shown in the footer. Use /p/privacy-policy for a page you wrote here, or a link to another site."),

    d("comm_provider", "comm", "Audio and video provider", "select", "jitsi",
      "Jitsi works immediately with no account. LiveKit gives stronger broadcast controls when its server and keys are configured.",
      options=[("jitsi", "Jitsi Meet (no account needed)"), ("livekit", "LiveKit (server and keys required)")]),
    d("comm_video_domain", "comm", "Jitsi server address", default="meet.jit.si",
      help="Keep meet.jit.si, or enter your own Jitsi server (for example meet.yourschool.org)."),
    d("comm_livekit_url", "comm", "LiveKit server URL", help="For example wss://livekit.yourschool.org. The API key and secret are entered on the Server keys page (Admin & help), not here."),
    d("comm_max_upload_mb", "comm", "Largest media file (MB)", "number", "200", min=1, max=2048,
      help="Photos are compressed automatically. Videos and audio are stored as uploaded."),
    d("comm_allow_video_files", "comm", "Allow video uploads", "bool", "1"),
    d("comm_allow_audio_files", "comm", "Allow audio uploads", "bool", "1"),
    d("comm_allow_documents", "comm", "Allow documents and lesson files", "bool", "1"),
    d("social_alumni", "comm", "Let former pupils join as alumni", "bool", "0",
      "Mark former pupils on the Alumni page, then they can create an account with their name and date of birth. "
      "Alumni sign in through the pupil portal and can chat with pupils and staff. A pupil must accept an alumnus’s "
      "first private chat before it opens."),
    d("social_photos", "comm", "Let pupils add one photo to a post", "bool", "0",
      "Off by default to keep hosting light. Photos are resized and re-encoded before they are stored."),
    d("social_stories", "comm", "Turn on 24-hour stories", "bool", "0",
      "A row of photo stories above the home feed. Each story disappears a day after it is posted. "
      "Stories add storage, so turn them on only when your host has room."),
    d("comm_chat_name", "comm", "Name of the chat", default="Chat", maxlength=24,
      help="Shown on the pupil hub, the family portal and staff messages."),
    d("comm_family_join", "comm", "Let parents create their own family account", "bool", "1",
      "Parents of current and former pupils request an account on the website. The school office "
      "checks each request before the account can sign in. Parents can then chat with staff, "
      "other parents, alumni and pupils; a pupil accepts a parent’s first private chat."),
    d("comm_parent_calls", "comm", "Let parents request calls with their child’s teachers", "bool", "1"),
    d("comm_student_messages", "comm", "Let students message their own teachers", "bool", "1",
      "Students can always read their approved class group and lesson materials."),
    d("comm_waiting_room", "comm", "Use a waiting room before a class or meeting starts", "bool", "1"),
    d("comm_live_chat", "comm", "Allow chat during live school events", "bool", "1"),
    d("comm_history_days", "comm", "Keep communication history for (days)", "number", "0", min=0, max=3650,
      help="0 keeps history until an owner archives it. The cleaner runs when the centre is opened."),
    d("comm_recording_note", "comm", "Recording and privacy notice", "textarea",
      "The school does not record audio or video calls by default. If a lesson or event is recorded for an approved school purpose, participants are told before recording starts and the recording is stored in the Media Library with access limited to that class or event."),
    d("comm_access_note", "comm", "Communication rules shown to families", "textarea",
      "Messages and calls are for school work and school communication. Staff reply during school hours. Emergency or safeguarding concerns should be phoned to the school office."),
    d("comm_portal_label", "comm", "Family portal name", default="Family portal", maxlength=40),
    d("student_portal_label", "comm", "Student portal name", default="Student portal", maxlength=40),
]
BY_KEY = {x["name"]: x for x in DEFS}


def all():
    if "settings" not in g:
        rows = {r["key"]: r["value"] for r in db.query("SELECT key, value FROM settings")}
        g.settings = {x["name"]: rows.get(x["name"], x["default"]) for x in DEFS}
    return g.settings


def save_group(group, form, files):
    """Validate the whole group, then write it. Returns (values, errors)."""
    fields = [x for x in DEFS if x["group"] == group]
    current = all()
    values, errors, replaced, created = {}, {}, [], []
    for f in fields:
        n, t = f["name"], f["type"]
        if t == "image":
            up = files.get(n)
            if up and up.filename:
                try:
                    values[n] = media.save_image(up, f["folder"], f["max_px"], f.get("png", False))
                    created.append(values[n])
                    replaced.append(current[n])
                except ValueError as e:
                    errors[n], values[n] = str(e), current[n]
            elif form.get(f"remove_{n}"):
                values[n] = ""
                replaced.append(current[n])
            else:
                values[n] = current[n]
        elif t == "bool":
            values[n] = "1" if form.get(n) in ("1", "on", "true", "yes") else "0"
        else:
            raw = (form.get(n) or "").replace("\r", "").strip()
            if raw == "":
                if f.get("required"):
                    errors[n] = "This field is required."
                values[n] = f["default"] if t == "color" else ""   # an empty colour falls back to the default
            else:
                v, err = forms.clean_value(f, raw)
                if err:
                    errors[n] = err
                if not err and f.get("rich"):
                    v = richtext.clean(v)
                values[n] = "" if v is None else str(v)
    if "map_embed" in values and values["map_embed"]:
        m = re.search(r'src=["\']([^"\']+)["\']', values["map_embed"])
        link = m.group(1) if m else values["map_embed"]
        if link.startswith(("https://www.google.com/maps/embed", "https://www.openstreetmap.org/export/embed")):
            values["map_embed"] = link
        else:
            errors["map_embed"] = "Use the embed link from Google Maps (it starts with https://www.google.com/maps/embed)."
    if group == "admissions" and values.get("admissions_start") and values.get("admissions_end") and values["admissions_start"] > values["admissions_end"]:
        errors["admissions_end"] = "Closing date must be on or after the opening date."
    if not errors:
        c = db.conn()
        for k, v in values.items():
            c.execute("INSERT INTO settings(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
        c.commit()
        for old in replaced:
            media.delete(old)
        g.pop("settings", None)
    else:
        for new in created:
            media.delete(new)
        for f in fields:
            if f["type"] == "image" and values.get(f["name"]) in created:
                values[f["name"]] = current[f["name"]]
    return values, errors


def soften(hex_color, amount=0.9):
    """Mix a colour with white to get a pale tint for backgrounds."""
    h = hex_color.lstrip("#")
    r, gr, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    mix = lambda c: round(c + (255 - c) * amount)
    return "#{:02x}{:02x}{:02x}".format(mix(r), mix(gr), mix(b))


def luminance_text(hex_color):
    """Black or white text, whichever reads better on this colour."""
    h = hex_color.lstrip("#")
    r, gr, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return "#1d2433" if (0.299 * r + 0.587 * gr + 0.114 * b) > 160 else "#ffffff"


def shade(hex_color, factor):
    """Darken a colour (factor < 1)."""
    h = hex_color.lstrip("#")
    return "#{:02x}{:02x}{:02x}".format(*(int(int(h[i:i + 2], 16) * factor) for i in (0, 2, 4)))


def mix(c1, c2, t):
    """Blend colour c1 towards colour c2 by fraction t."""
    a, b = c1.lstrip("#"), c2.lstrip("#")
    return "#{:02x}{:02x}{:02x}".format(*(round(int(a[i:i + 2], 16) * (1 - t) + int(b[i:i + 2], 16) * t) for i in (0, 2, 4)))
