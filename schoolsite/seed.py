"""First-run structure: the menu links and the two built-in pages (empty). No content is created."""
from . import db

MENU = [("Home", "/", 1, 1), ("About", "/about", 2, 1), ("Academics", "/academics", 3, 1), ("Admissions", "/admissions", 4, 1),
        ("News", "/news", 5, 1), ("Gallery", "/gallery", 6, 1), ("Staff", "/staff", 7, 1), ("Contact", "/contact", 8, 1),
        ("Events", "/events", 9, 0), ("FAQ", "/faq", 10, 0), ("Downloads", "/downloads", 11, 0)]
PAGES = [("about", "About us"), ("academics", "Academics")]


def run():
    c = db.conn()
    if not db.one("SELECT 1 FROM menu_items"):
        c.executemany("INSERT INTO menu_items(label, url, sort, visible) VALUES(?,?,?,?)", MENU)
    for slug, title in PAGES:
        c.execute("INSERT OR IGNORE INTO pages(slug, title, body, builtin) VALUES(?,?,'',1)", (slug, title))
    c.commit()
