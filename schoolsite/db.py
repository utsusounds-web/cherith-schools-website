import sqlite3
import datetime
from pathlib import Path

from flask import current_app, g


def conn():
    if "db" not in g:
        c = sqlite3.connect(current_app.config["DB_PATH"], timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA busy_timeout=10000")
        g.db = c
    return g.db


def query(sql, args=()):
    return conn().execute(sql, args).fetchall()


def one(sql, args=()):
    return conn().execute(sql, args).fetchone()


def execute(sql, args=()):
    c = conn()
    cur = c.execute(sql, args)
    c.commit()
    return cur.lastrowid


def close(_=None):
    c = g.pop("db", None)
    if c is not None:
        c.close()


def init(schema):
    c = sqlite3.connect(current_app.config["DB_PATH"], timeout=10)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    c.execute("PRAGMA busy_timeout=10000")
    try:
        version = c.execute("PRAGMA user_version").fetchone()[0]
        existing = c.execute("SELECT 1 FROM sqlite_master WHERE name='admins'").fetchone()
        if existing and version < 1:
            folder = Path(current_app.config["DATA_DIR"]) / "backups"
            folder.mkdir(mode=0o700, exist_ok=True)
            target = folder / f"before-upgrade-{datetime.datetime.now():%Y%m%d-%H%M%S-%f}.sqlite3"
            dest = sqlite3.connect(target)
            try:
                c.backup(dest)
            finally:
                dest.close()
            target.chmod(0o600)
        c.executescript(schema)
        if version < 1:
            with c:
                for table, columns in {
                    "admins": {"role": "TEXT NOT NULL DEFAULT 'owner'", "session_version": "INTEGER NOT NULL DEFAULT 1"},
                    "applications": {"tracking_hash": "TEXT", "assigned_to": "INTEGER REFERENCES admins(id) ON DELETE SET NULL",
                                     "updated": "TEXT", "follow_up": "TEXT"},
                }.items():
                    present = {row[1] for row in c.execute(f"PRAGMA table_info({table})")}
                    for name, definition in columns.items():
                        if name not in present:
                            c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
                c.execute("PRAGMA user_version=1")
        if version < 2:
            with c:
                c.execute("PRAGMA user_version=2")
        if version < 3:
            with c:
                if not c.execute("SELECT COUNT(*) FROM assessment_components").fetchone()[0]:
                    c.executemany("INSERT INTO assessment_components(name,max_score,sort) VALUES(?,?,?)",
                                  [("CA 1", 20, 1), ("CA 2", 20, 2), ("Exam", 60, 3)])
                if not c.execute("SELECT COUNT(*) FROM grade_bands").fetchone()[0]:
                    c.executemany("INSERT INTO grade_bands(min_percent,grade,remark,sort) VALUES(?,?,?,?)",
                                  [(70, "A", "Excellent", 1), (60, "B", "Very good", 2), (50, "C", "Good", 3),
                                   (40, "D", "Fair", 4), (30, "E", "Needs improvement", 5), (0, "F", "Fail", 6)])
                c.execute("PRAGMA user_version=3")
        if version < 4:
            with c:
                present = {row[1] for row in c.execute("PRAGMA table_info(admins)")}
                for name, definition in {"totp_secret": "TEXT", "totp_enabled": "INTEGER NOT NULL DEFAULT 0",
                                         "totp_last_counter": "INTEGER NOT NULL DEFAULT 0",
                                         "recovery_hashes": "TEXT"}.items():
                    if name not in present:
                        c.execute(f"ALTER TABLE admins ADD COLUMN {name} {definition}")
                c.execute("PRAGMA user_version=4")
        if version < 5:
            with c:
                c.execute("PRAGMA user_version=5")
        if version < 6:
            with c:
                c.execute("PRAGMA user_version=6")
        if version < 7:
            with c:
                present = {row[1] for row in c.execute("PRAGMA table_info(banners)")}
                for name, definition in {"width": "INTEGER NOT NULL DEFAULT 0", "height": "INTEGER NOT NULL DEFAULT 0",
                                         "brightness": "INTEGER NOT NULL DEFAULT 100",
                                         "contrast": "INTEGER NOT NULL DEFAULT 100",
                                         "saturation": "INTEGER NOT NULL DEFAULT 100"}.items():
                    if name not in present:
                        c.execute(f"ALTER TABLE banners ADD COLUMN {name} {definition}")
                c.execute("PRAGMA user_version=7")
        if version < 8:
            with c:
                for table, columns in {
                    "banners": {"is_hero": "INTEGER NOT NULL DEFAULT 0", "text_align": "TEXT NOT NULL DEFAULT 'left'",
                                "hero_height": "TEXT NOT NULL DEFAULT 'medium'", "overlay": "INTEGER NOT NULL DEFAULT 35",
                                "focus": "TEXT NOT NULL DEFAULT 'center'", "mobile_image": "TEXT"},
                    "gallery": {"brightness": "INTEGER NOT NULL DEFAULT 102", "contrast": "INTEGER NOT NULL DEFAULT 104",
                                "saturation": "INTEGER NOT NULL DEFAULT 106"},
                    "magazine_entries": {"own_photo": "TEXT"},
                }.items():
                    present = {row[1] for row in c.execute(f"PRAGMA table_info({table})")}
                    for name, definition in columns.items():
                        if name not in present:
                            c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
                c.execute("PRAGMA user_version=8")
        if version < 9:
            with c:
                c.execute("""CREATE TABLE IF NOT EXISTS branches(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
                    short_name TEXT, address TEXT, phone TEXT, email TEXT, hours TEXT, map_url TEXT, note TEXT,
                    photo TEXT, sort INTEGER DEFAULT 0, is_main INTEGER NOT NULL DEFAULT 0,
                    published INTEGER NOT NULL DEFAULT 1, created TEXT DEFAULT CURRENT_TIMESTAMP)""")
                for table, columns in {
                    "classes": {"branch_id": "INTEGER REFERENCES branches(id) ON DELETE SET NULL"},
                    "applications": {"campus": "TEXT"},
                    "gallery": {"look": "TEXT NOT NULL DEFAULT ''"},
                    "magazine_entries": {"look": "TEXT NOT NULL DEFAULT ''",
                                         "brightness": "INTEGER NOT NULL DEFAULT 100",
                                         "contrast": "INTEGER NOT NULL DEFAULT 100",
                                         "saturation": "INTEGER NOT NULL DEFAULT 100"},
                }.items():
                    present = {row[1] for row in c.execute(f"PRAGMA table_info({table})")}
                    for name, definition in columns.items():
                        if name not in present:
                            c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
                c.execute("PRAGMA user_version=9")
        if version < 10:
            with c:
                for table, columns in {
                    "classes": {"form_teacher_id": "INTEGER REFERENCES admins(id) ON DELETE SET NULL"},
                    "comm_accounts": {"login_name": "TEXT", "approved": "INTEGER NOT NULL DEFAULT 0"},
                }.items():
                    present = {row[1] for row in c.execute(f"PRAGMA table_info({table})")}
                    for name, definition in columns.items():
                        if name not in present:
                            c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
                c.execute("CREATE INDEX IF NOT EXISTS comm_accounts_login ON comm_accounts(login_name)")
                c.execute("UPDATE comm_accounts SET approved=1 WHERE role='student'")
                c.execute("""UPDATE comm_accounts SET login_name=lower(trim((
                                  SELECT name FROM students WHERE students.id=comm_accounts.student_id)))
                             WHERE role='student' AND (login_name IS NULL OR login_name='')""")
                c.execute("""INSERT INTO comm_threads(kind,title,created_by_kind,created_by_id,last_at)
                             SELECT 'general','School common room','staff',0,?
                             WHERE NOT EXISTS (SELECT 1 FROM comm_threads WHERE kind='general')""",
                          (datetime.datetime.now().isoformat(" ", "seconds"),))
                c.execute("PRAGMA user_version=10")
        if version < 11:
            with c:
                for table, columns in {
                    "comm_accounts": {"prefs": "TEXT", "last_seen": "TEXT", "bio": "TEXT", "status": "TEXT"},
                    "admins": {"prefs": "TEXT"},
                    "comm_members": {"muted": "INTEGER NOT NULL DEFAULT 0"},
                    "comm_threads": {"pinned_msg": "INTEGER"},
                    "comm_messages": {"edited": "TEXT",
                                      "reply_to": "INTEGER REFERENCES comm_messages(id) ON DELETE SET NULL"},
                }.items():
                    present = {row[1] for row in c.execute(f"PRAGMA table_info({table})")}
                    for name, definition in columns.items():
                        if name not in present:
                            c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
                c.execute("PRAGMA user_version=11")
        if version < 12:
            with c:
                present = {row[1] for row in c.execute("PRAGMA table_info(social_groups)")}
                if "thread_id" not in present:
                    c.execute("ALTER TABLE social_groups ADD COLUMN thread_id INTEGER REFERENCES comm_threads(id) ON DELETE SET NULL")
                c.execute("PRAGMA user_version=12")
        if version < 13:
            with c:
                present = {row[1] for row in c.execute("PRAGMA table_info(students)")}
                if "alumni_year" not in present:
                    c.execute("ALTER TABLE students ADD COLUMN alumni_year TEXT")
                present = {row[1] for row in c.execute("PRAGMA table_info(comm_members)")}
                if "accepted" not in present:
                    c.execute("ALTER TABLE comm_members ADD COLUMN accepted INTEGER NOT NULL DEFAULT 1")
                c.execute("PRAGMA user_version=13")
        if version < 14:
            with c:
                present = {row[1] for row in c.execute("PRAGMA table_info(social_posts)")}
                if "photo" not in present:
                    c.execute("ALTER TABLE social_posts ADD COLUMN photo TEXT")
                c.execute("PRAGMA user_version=14")
        if version < 15:
            with c:
                present = {row[1] for row in c.execute("PRAGMA table_info(comm_accounts)")}
                for name, definition in {
                    "date_of_birth": "TEXT",
                    "phone": "TEXT",
                    "gender": "TEXT",
                    "email": "TEXT",
                }.items():
                    if name not in present:
                        c.execute(f"ALTER TABLE comm_accounts ADD COLUMN {name} {definition}")
                c.execute("PRAGMA user_version=15")
        if version < 16:
            with c:
                c.execute("""CREATE TABLE IF NOT EXISTS assignments(id INTEGER PRIMARY KEY,
                  class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
                  subject_id INTEGER REFERENCES subjects(id) ON DELETE SET NULL,
                  title TEXT NOT NULL, instructions TEXT NOT NULL DEFAULT '',
                  due_at TEXT, attachment_id INTEGER REFERENCES comm_media(id) ON DELETE SET NULL,
                  created_by INTEGER REFERENCES admins(id) ON DELETE SET NULL,
                  created TEXT DEFAULT CURRENT_TIMESTAMP)""")
                c.execute("""CREATE TABLE IF NOT EXISTS assignment_submissions(id INTEGER PRIMARY KEY,
                  assignment_id INTEGER NOT NULL REFERENCES assignments(id) ON DELETE CASCADE,
                  student_account_id INTEGER NOT NULL REFERENCES comm_accounts(id) ON DELETE CASCADE,
                  body TEXT NOT NULL DEFAULT '', attachment_id INTEGER REFERENCES comm_media(id) ON DELETE SET NULL,
                  submitted TEXT DEFAULT CURRENT_TIMESTAMP, grade TEXT, feedback TEXT,
                  marked_by INTEGER REFERENCES admins(id) ON DELETE SET NULL, marked_at TEXT,
                  UNIQUE(assignment_id, student_account_id))""")
                c.execute("CREATE INDEX IF NOT EXISTS assignments_class ON assignments(class_id, created)")
                c.execute("CREATE INDEX IF NOT EXISTS submissions_assignment ON assignment_submissions(assignment_id, submitted)")
                c.execute("PRAGMA user_version=16")
        if version < 17:
            with c:
                present = {row[1] for row in c.execute("PRAGMA table_info(admins)")}
                for name, definition in {
                    "email": "TEXT", "phone": "TEXT", "declared_subjects": "TEXT",
                    "pending": "INTEGER NOT NULL DEFAULT 0", "must_change": "INTEGER NOT NULL DEFAULT 0",
                }.items():
                    if name not in present:
                        c.execute(f"ALTER TABLE admins ADD COLUMN {name} {definition}")
                media_cols = {row[1] for row in c.execute("PRAGMA table_info(comm_media)")}
                if "subject_id" not in media_cols:
                    c.execute("ALTER TABLE comm_media ADD COLUMN subject_id INTEGER REFERENCES subjects(id) ON DELETE SET NULL")
                c.execute("""CREATE TABLE IF NOT EXISTS class_term_results(
                  class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
                  term_id INTEGER NOT NULL REFERENCES terms(id) ON DELETE CASCADE,
                  published_by INTEGER REFERENCES admins(id) ON DELETE SET NULL,
                  published_at TEXT, PRIMARY KEY(class_id, term_id))""")
                c.execute("PRAGMA user_version=17")
        if version < 18:
            with c:
                # The stored surface colour was a neutral grey, which made every
                # soft tint on the site render grey instead of pink/blue.
                c.execute("UPDATE settings SET value='#fff2f8' WHERE key='color_surface' AND value='#d7d6d6'")
                c.execute("PRAGMA user_version=18")
        if version < 19:
            with c:
                c.execute("""CREATE TABLE IF NOT EXISTS password_resets(id INTEGER PRIMARY KEY,
                  account_kind TEXT NOT NULL, account_id INTEGER NOT NULL, code_hash TEXT NOT NULL,
                  expires_at TEXT NOT NULL, used INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
                  created TEXT DEFAULT CURRENT_TIMESTAMP)""")
                c.execute("CREATE INDEX IF NOT EXISTS pwresets_account ON password_resets(account_kind, account_id, used)")
                c.execute("""CREATE TABLE IF NOT EXISTS social_blocks(blocker_kind TEXT NOT NULL, blocker_id INTEGER NOT NULL,
                  blocked_kind TEXT NOT NULL, blocked_id INTEGER NOT NULL,
                  created TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(blocker_kind, blocker_id, blocked_kind, blocked_id))""")
                c.execute("""CREATE TABLE IF NOT EXISTS social_saves(saver_kind TEXT NOT NULL, saver_id INTEGER NOT NULL,
                  post_id INTEGER NOT NULL REFERENCES social_posts(id) ON DELETE CASCADE,
                  created TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(saver_kind, saver_id, post_id))""")
                present = {row[1] for row in c.execute("PRAGMA table_info(comm_accounts)")}
                if "session_version" not in present:
                    c.execute("ALTER TABLE comm_accounts ADD COLUMN session_version INTEGER NOT NULL DEFAULT 0")
                c.execute("PRAGMA user_version=19")
        c.commit()
    finally:
        c.close()
