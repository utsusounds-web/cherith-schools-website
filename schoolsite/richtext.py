"""Safe text for the website.

Writers may use a small toolbar (safe HTML) or the older plain format:
   ## Heading   ### Smaller heading   - bullet   **bold**   *italic*   [link text](https://...)

HTML is kept only when it uses the allowed tags and inline styles; everything else is removed.
"""
import html
import re
from html.parser import HTMLParser

from markupsafe import Markup, escape

LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
BOLD = re.compile(r"\*\*(.+?)\*\*")
ITALIC = re.compile(r"(?<![\*\w])\*(?!\*)(.+?)(?<!\*)\*(?![\*\w])")
SAFE_URL = re.compile(r"^(https?://|mailto:|tel:|/|#)", re.I)
HTML_TAG = re.compile(r"</?(p|br|strong|b|em|i|u|s|strike|h2|h3|h4|ul|ol|li|blockquote|a|span|div)\b", re.I)

ALLOWED = {"p", "br", "strong", "em", "u", "s", "h2", "h3", "h4", "ul", "ol", "li", "blockquote", "a", "span", "div"}
RENAMED = {"b": "strong", "i": "em", "strike": "s"}
VOID = {"br"}
DROP_CONTENT = {"script", "style", "iframe", "object", "embed", "svg", "math", "template"}
COLOR = re.compile(r"^(#(?:[0-9a-f]{3}|[0-9a-f]{6})|rgb\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}\s*\))$", re.I)
SIZE = re.compile(r"^\d{1,2}(?:\.\d+)?(?:px|em|rem|%)$", re.I)
ALIGN = {"left", "right", "center", "justify"}
STYLE_PROPS = {"color", "background-color", "font-size", "text-align", "font-weight", "font-style", "text-decoration"}


def _inline(text):
    t = str(escape(text))
    t = LINK.sub(lambda m: f'<a href="{m.group(2)}" rel="noopener">{m.group(1)}</a>' if SAFE_URL.match(m.group(2)) else m.group(1), t)
    return ITALIC.sub(r"<em>\1</em>", BOLD.sub(r"<strong>\1</strong>", t))


def _legacy(text):
    out, para, items = [], [], []

    def flush_para():
        if para:
            out.append("<p>" + "<br>".join(_inline(line) for line in para) + "</p>")
            para.clear()

    def flush_items():
        if items:
            out.append("<ul>" + "".join(f"<li>{_inline(item)}</li>" for item in items) + "</ul>")
            items.clear()

    for raw in (text or "").replace("\r", "").strip().split("\n"):
        line = raw.strip()
        if not line:
            flush_para()
            flush_items()
        elif line.startswith("### "):
            flush_para()
            flush_items()
            out.append(f"<h3>{_inline(line[4:])}</h3>")
        elif line.startswith("## "):
            flush_para()
            flush_items()
            out.append(f"<h2>{_inline(line[3:])}</h2>")
        elif re.match(r"^[-*] ", line):
            flush_para()
            items.append(re.sub(r"^[-*] ", "", line))
        else:
            flush_items()
            para.append(line)
    flush_para()
    flush_items()
    return "".join(out)


def _style(value):
    kept = []
    for part in (value or "").split(";"):
        if ":" not in part:
            continue
        prop, val = (x.strip().lower() for x in part.split(":", 1))
        if prop not in STYLE_PROPS or not val:
            continue
        if prop in ("color", "background-color") and not COLOR.match(val):
            continue
        if prop == "font-size" and not SIZE.match(val):
            continue
        if prop == "text-align" and val not in ALIGN:
            continue
        if prop == "font-weight" and val not in ("normal", "bold", "100", "200", "300", "400", "500", "600", "700", "800", "900"):
            continue
        if prop == "font-style" and val not in ("normal", "italic"):
            continue
        if prop == "text-decoration" and val not in ("none", "underline", "line-through", "underline line-through"):
            continue
        kept.append(f"{prop}:{val}")
    return ";".join(kept)


class _Cleaner(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self.skip = 0
        self.anchors = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in DROP_CONTENT:
            self.skip += 1
            return
        if self.skip:
            return
        tag = RENAMED.get(tag, tag)
        if tag not in ALLOWED:
            return
        attrs = dict(attrs)
        if tag == "br":
            self.out.append("<br>")
            return
        kept = []
        style = _style(attrs.get("style", ""))
        if style:
            kept.append(f'style="{escape(style)}"')
        if tag == "a":
            href = (attrs.get("href") or "").strip()
            if not SAFE_URL.match(href):
                self.anchors.append(False)
                return
            self.anchors.append(True)
            kept.append(f'href="{escape(href)}"')
            if attrs.get("title"):
                kept.append(f'title="{escape(attrs["title"])}"')
            kept.append('rel="noopener"')
        elif (attrs.get("align") or "").lower() in ALIGN:
            kept.append(f'align="{attrs["align"].lower()}"')
        self.out.append(f"<{tag}{(' ' + ' '.join(kept)) if kept else ''}>")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in DROP_CONTENT:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        tag = RENAMED.get(tag, tag)
        if tag == "a":
            if self.anchors and self.anchors.pop():
                self.out.append("</a>")
            return
        if tag in ALLOWED and tag not in VOID:
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(str(escape(data)))

    def handle_comment(self, data):
        pass


def _sanitize(text):
    parser = _Cleaner()
    parser.feed(text or "")
    parser.close()
    return "".join(parser.out)


def looks_html(text):
    return bool(HTML_TAG.search(text or ""))


def clean(text):
    """Clean an editor submission before it is stored. Older plain text is left alone."""
    text = (text or "").strip()
    return _sanitize(text) if looks_html(text) else text


def plain(text):
    """A short, tag-free version for teasers and search results."""
    raw = _sanitize(text) if looks_html(text) else _legacy(text)
    text = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def render(text):
    return Markup(_sanitize(text) if looks_html(text) else _legacy(text))
