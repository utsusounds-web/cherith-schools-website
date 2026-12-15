SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS admins(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP,
  totp_secret TEXT, totp_enabled INTEGER NOT NULL DEFAULT 0, totp_last_counter INTEGER NOT NULL DEFAULT 0, recovery_hashes TEXT, prefs TEXT,
  email TEXT, phone TEXT, declared_subjects TEXT, pending INTEGER NOT NULL DEFAULT 0, must_change INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS menu_items(id INTEGER PRIMARY KEY, label TEXT NOT NULL, url TEXT NOT NULL, sort INTEGER DEFAULT 0, visible INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS pages(id INTEGER PRIMARY KEY, slug TEXT UNIQUE NOT NULL, title TEXT NOT NULL, body TEXT, published INTEGER DEFAULT 1, builtin INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS news(id INTEGER PRIMARY KEY, title TEXT NOT NULL, summary TEXT, body TEXT, image TEXT, is_event INTEGER DEFAULT 0,
  event_date TEXT, event_time TEXT, location TEXT, published INTEGER DEFAULT 1, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS gallery(id INTEGER PRIMARY KEY, title TEXT, album TEXT, filename TEXT NOT NULL,
  brightness INTEGER NOT NULL DEFAULT 102, contrast INTEGER NOT NULL DEFAULT 104, saturation INTEGER NOT NULL DEFAULT 106,
  look TEXT NOT NULL DEFAULT '', created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS staff(id INTEGER PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL, bio TEXT, photo TEXT, sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS banners(id INTEGER PRIMARY KEY, image TEXT NOT NULL, title TEXT, subtitle TEXT, button_text TEXT, button_url TEXT,
  sort INTEGER DEFAULT 0, published INTEGER DEFAULT 1, is_hero INTEGER NOT NULL DEFAULT 0,
  text_align TEXT NOT NULL DEFAULT 'left', hero_height TEXT NOT NULL DEFAULT 'medium', overlay INTEGER NOT NULL DEFAULT 35,
  focus TEXT NOT NULL DEFAULT 'center', mobile_image TEXT);
CREATE TABLE IF NOT EXISTS faqs(id INTEGER PRIMARY KEY, question TEXT NOT NULL, answer TEXT NOT NULL, sort INTEGER DEFAULT 0, published INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS downloads(id INTEGER PRIMARY KEY, title TEXT NOT NULL, description TEXT, filename TEXT NOT NULL, sort INTEGER DEFAULT 0,
  published INTEGER DEFAULT 1, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS features(id INTEGER PRIMARY KEY, icon TEXT, title TEXT NOT NULL, text TEXT, sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS testimonials(id INTEGER PRIMARY KEY, name TEXT NOT NULL, role TEXT, quote TEXT NOT NULL, sort INTEGER DEFAULT 0, published INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS applications(id INTEGER PRIMARY KEY, child_name TEXT, date_of_birth TEXT, class_applying TEXT, parent_name TEXT,
  phone TEXT, email TEXT, notes TEXT, campus TEXT, status TEXT DEFAULT 'new', created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, name TEXT, phone TEXT, email TEXT, message TEXT, handled INTEGER DEFAULT 0,
  created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS visits(day TEXT PRIMARY KEY, count INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS application_history(id INTEGER PRIMARY KEY, application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
  actor TEXT NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', parent_update TEXT NOT NULL DEFAULT '', created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS audit_log(id INTEGER PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL DEFAULT '', created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS outbox(id INTEGER PRIMARY KEY, recipient TEXT NOT NULL, subject TEXT NOT NULL, body TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0, next_attempt REAL NOT NULL DEFAULT 0,
  last_error TEXT NOT NULL DEFAULT '', created TEXT DEFAULT CURRENT_TIMESTAMP, sent TEXT);
CREATE TABLE IF NOT EXISTS calls(id INTEGER PRIMARY KEY, title TEXT NOT NULL, room TEXT UNIQUE NOT NULL, token_hash TEXT NOT NULL,
  host TEXT NOT NULL, audience TEXT NOT NULL DEFAULT 'parent', state TEXT NOT NULL DEFAULT 'open',
  expires REAL NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS videos(id INTEGER PRIMARY KEY, title TEXT NOT NULL, description TEXT,
  kind TEXT NOT NULL DEFAULT 'embed', source TEXT NOT NULL, sort INTEGER DEFAULT 0, published INTEGER DEFAULT 1,
  created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS branches(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, short_name TEXT,
  address TEXT, phone TEXT, email TEXT, hours TEXT, map_url TEXT, note TEXT, photo TEXT,
  sort INTEGER DEFAULT 0, is_main INTEGER NOT NULL DEFAULT 0, published INTEGER NOT NULL DEFAULT 1,
  created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS classes(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, sort INTEGER DEFAULT 0,
  branch_id INTEGER REFERENCES branches(id) ON DELETE SET NULL,
  form_teacher_id INTEGER REFERENCES admins(id) ON DELETE SET NULL);
CREATE TABLE IF NOT EXISTS subjects(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, code TEXT, sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS students(id INTEGER PRIMARY KEY, admission_no TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
  gender TEXT, date_of_birth TEXT, class_id INTEGER NOT NULL REFERENCES classes(id),
  guardian_name TEXT, guardian_phone TEXT, guardian_email TEXT, active INTEGER DEFAULT 1, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS class_subjects(id INTEGER PRIMARY KEY, class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
  subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
  teacher_id INTEGER REFERENCES admins(id) ON DELETE SET NULL, UNIQUE(class_id, subject_id));
CREATE TABLE IF NOT EXISTS terms(id INTEGER PRIMARY KEY, session TEXT NOT NULL, name TEXT NOT NULL,
  start_date TEXT, end_date TEXT, is_current INTEGER DEFAULT 0, published INTEGER DEFAULT 0,
  published_at TEXT, published_by TEXT, components_snapshot TEXT, grades_snapshot TEXT, subjects_snapshot TEXT,
  created TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(session, name));
CREATE TABLE IF NOT EXISTS assessment_components(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
  max_score REAL NOT NULL, sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS scores(id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
  subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
  term_id INTEGER NOT NULL REFERENCES terms(id) ON DELETE CASCADE,
  component_id INTEGER NOT NULL REFERENCES assessment_components(id) ON DELETE RESTRICT,
  score REAL NOT NULL DEFAULT 0, entered_by TEXT, updated TEXT DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(student_id, subject_id, term_id, component_id));
CREATE TABLE IF NOT EXISTS grade_bands(id INTEGER PRIMARY KEY, min_percent REAL NOT NULL, grade TEXT NOT NULL,
  remark TEXT, sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS attendance(id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
  day TEXT NOT NULL, state TEXT NOT NULL, recorded_by TEXT, updated TEXT DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(student_id, day));
CREATE TABLE IF NOT EXISTS report_notes(id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
  term_id INTEGER NOT NULL REFERENCES terms(id) ON DELETE CASCADE, teacher_comment TEXT, head_comment TEXT,
  updated TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(student_id, term_id));
CREATE TABLE IF NOT EXISTS fee_items(id INTEGER PRIMARY KEY, term_id INTEGER NOT NULL REFERENCES terms(id) ON DELETE CASCADE,
  class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE, title TEXT NOT NULL, amount REAL NOT NULL,
  sort INTEGER DEFAULT 0, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS invoices(id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
  term_id INTEGER NOT NULL REFERENCES terms(id) ON DELETE CASCADE, amount REAL NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(student_id, term_id));
CREATE TABLE IF NOT EXISTS payments(id INTEGER PRIMARY KEY, invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
  amount REAL NOT NULL, method TEXT NOT NULL DEFAULT 'cash', reference TEXT, note TEXT,
  received_by TEXT, received TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS timetable(id INTEGER PRIMARY KEY, class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
  day INTEGER NOT NULL, period INTEGER NOT NULL, subject_id INTEGER REFERENCES subjects(id) ON DELETE SET NULL,
  UNIQUE(class_id, day, period));
CREATE INDEX IF NOT EXISTS students_class ON students(class_id, active, name);
CREATE INDEX IF NOT EXISTS assignments_class ON class_subjects(class_id, subject_id);
CREATE INDEX IF NOT EXISTS assignments_teacher ON class_subjects(teacher_id);
CREATE INDEX IF NOT EXISTS scores_term ON scores(term_id, student_id, subject_id);
CREATE INDEX IF NOT EXISTS attendance_day ON attendance(day, student_id);
CREATE INDEX IF NOT EXISTS notes_term ON report_notes(term_id, student_id);
CREATE INDEX IF NOT EXISTS calls_token ON calls(token_hash);
CREATE INDEX IF NOT EXISTS calls_state ON calls(state, expires);
CREATE INDEX IF NOT EXISTS history_application ON application_history(application_id, id);
CREATE INDEX IF NOT EXISTS applications_status ON applications(status, id);
CREATE INDEX IF NOT EXISTS messages_handled ON messages(handled, id);
CREATE INDEX IF NOT EXISTS outbox_pending ON outbox(state, next_attempt);
CREATE INDEX IF NOT EXISTS fee_items_term ON fee_items(term_id, class_id);
CREATE INDEX IF NOT EXISTS invoices_term ON invoices(term_id, student_id);
CREATE INDEX IF NOT EXISTS payments_invoice ON payments(invoice_id, id);
CREATE INDEX IF NOT EXISTS timetable_class ON timetable(class_id, day, period);

-- Communication & Media Centre (schema v6) ---------------------------------
CREATE TABLE IF NOT EXISTS comm_accounts(id INTEGER PRIMARY KEY,
  username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'parent',
  student_id INTEGER REFERENCES students(id) ON DELETE SET NULL, display_name TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1, must_change INTEGER NOT NULL DEFAULT 0,
  login_name TEXT, approved INTEGER NOT NULL DEFAULT 0,
  prefs TEXT, last_seen TEXT, bio TEXT, status TEXT,
  date_of_birth TEXT, phone TEXT, gender TEXT, email TEXT, session_version INTEGER NOT NULL DEFAULT 0,
  created TEXT DEFAULT CURRENT_TIMESTAMP, last_login TEXT);
CREATE TABLE IF NOT EXISTS comm_folders(id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'album',
  class_id INTEGER REFERENCES classes(id) ON DELETE SET NULL, created_by TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS comm_media(id INTEGER PRIMARY KEY, title TEXT NOT NULL, description TEXT,
  filename TEXT NOT NULL, thumb TEXT, mime TEXT NOT NULL DEFAULT '', size INTEGER NOT NULL DEFAULT 0,
  kind TEXT NOT NULL DEFAULT 'document', folder_id INTEGER REFERENCES comm_folders(id) ON DELETE SET NULL,
  class_id INTEGER REFERENCES classes(id) ON DELETE SET NULL, event_date TEXT,
  subject_id INTEGER REFERENCES subjects(id) ON DELETE SET NULL,
  visibility TEXT NOT NULL DEFAULT 'staff', uploaded_by_kind TEXT NOT NULL DEFAULT 'staff',
  uploaded_by_id INTEGER, created TEXT DEFAULT CURRENT_TIMESTAMP, archived INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS class_term_results(class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
  term_id INTEGER NOT NULL REFERENCES terms(id) ON DELETE CASCADE,
  published_by INTEGER REFERENCES admins(id) ON DELETE SET NULL,
  published_at TEXT, PRIMARY KEY(class_id, term_id));
CREATE TABLE IF NOT EXISTS password_resets(id INTEGER PRIMARY KEY,
  account_kind TEXT NOT NULL, account_id INTEGER NOT NULL, code_hash TEXT NOT NULL,
  expires_at TEXT NOT NULL, used INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
  created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS pwresets_account ON password_resets(account_kind, account_id, used);
CREATE TABLE IF NOT EXISTS social_blocks(blocker_kind TEXT NOT NULL, blocker_id INTEGER NOT NULL,
  blocked_kind TEXT NOT NULL, blocked_id INTEGER NOT NULL,
  created TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(blocker_kind, blocker_id, blocked_kind, blocked_id));
CREATE TABLE IF NOT EXISTS social_saves(saver_kind TEXT NOT NULL, saver_id INTEGER NOT NULL,
  post_id INTEGER NOT NULL REFERENCES social_posts(id) ON DELETE CASCADE,
  created TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(saver_kind, saver_id, post_id));
CREATE TABLE IF NOT EXISTS comm_threads(id INTEGER PRIMARY KEY, kind TEXT NOT NULL DEFAULT 'direct',
  title TEXT, class_id INTEGER REFERENCES classes(id) ON DELETE SET NULL,
  created_by_kind TEXT NOT NULL DEFAULT 'staff', created_by_id INTEGER, created TEXT DEFAULT CURRENT_TIMESTAMP,
  last_at TEXT DEFAULT CURRENT_TIMESTAMP, archived INTEGER NOT NULL DEFAULT 0, pinned_msg INTEGER);
CREATE TABLE IF NOT EXISTS comm_members(thread_id INTEGER NOT NULL REFERENCES comm_threads(id) ON DELETE CASCADE,
  member_kind TEXT NOT NULL, member_id INTEGER NOT NULL, can_post INTEGER NOT NULL DEFAULT 1,
  muted INTEGER NOT NULL DEFAULT 0,
  added TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(thread_id, member_kind, member_id));
CREATE TABLE IF NOT EXISTS comm_messages(id INTEGER PRIMARY KEY, thread_id INTEGER NOT NULL REFERENCES comm_threads(id) ON DELETE CASCADE,
  sender_kind TEXT NOT NULL, sender_id INTEGER NOT NULL, sender_name TEXT NOT NULL,
  body TEXT NOT NULL DEFAULT '', media_id INTEGER REFERENCES comm_media(id) ON DELETE SET NULL,
  reply_to INTEGER REFERENCES comm_messages(id) ON DELETE SET NULL, edited TEXT,
  created TEXT DEFAULT CURRENT_TIMESTAMP, deleted INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS comm_reads(thread_id INTEGER NOT NULL REFERENCES comm_threads(id) ON DELETE CASCADE,
  member_kind TEXT NOT NULL, member_id INTEGER NOT NULL, last_id INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(thread_id, member_kind, member_id));
CREATE TABLE IF NOT EXISTS comm_sessions(id INTEGER PRIMARY KEY, kind TEXT NOT NULL DEFAULT 'meeting',
  title TEXT NOT NULL, description TEXT, host_kind TEXT NOT NULL, host_id INTEGER NOT NULL, host_name TEXT NOT NULL,
  room TEXT UNIQUE NOT NULL, class_id INTEGER REFERENCES classes(id) ON DELETE SET NULL,
  starts_at TEXT, duration_min INTEGER NOT NULL DEFAULT 60, status TEXT NOT NULL DEFAULT 'scheduled',
  access TEXT NOT NULL DEFAULT 'invite', waiting_room INTEGER NOT NULL DEFAULT 1,
  allow_chat INTEGER NOT NULL DEFAULT 1, allow_screen INTEGER NOT NULL DEFAULT 1,
  invite_hash TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP, started_at TEXT, ended_at TEXT);
CREATE TABLE IF NOT EXISTS comm_attendance(id INTEGER PRIMARY KEY,
  session_id INTEGER NOT NULL REFERENCES comm_sessions(id) ON DELETE CASCADE,
  role TEXT NOT NULL DEFAULT 'participant', member_kind TEXT NOT NULL, member_id INTEGER NOT NULL DEFAULT 0,
  display_name TEXT NOT NULL, token_hash TEXT, status TEXT NOT NULL DEFAULT 'invited',
  invited_by TEXT, joined TEXT, left TEXT, last_seen TEXT);
CREATE TABLE IF NOT EXISTS comm_calls(id INTEGER PRIMARY KEY,
  session_id INTEGER NOT NULL REFERENCES comm_sessions(id) ON DELETE CASCADE,
  caller_kind TEXT NOT NULL, caller_id INTEGER NOT NULL, caller_name TEXT NOT NULL,
  callee_kind TEXT NOT NULL, callee_id INTEGER NOT NULL, callee_name TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'ringing', created TEXT DEFAULT CURRENT_TIMESTAMP, answered TEXT, ended TEXT);
CREATE INDEX IF NOT EXISTS comm_members_person ON comm_members(member_kind, member_id);
CREATE INDEX IF NOT EXISTS comm_messages_thread ON comm_messages(thread_id, id);
CREATE INDEX IF NOT EXISTS comm_sessions_kind ON comm_sessions(kind, status, starts_at);
CREATE INDEX IF NOT EXISTS comm_attendance_session ON comm_attendance(session_id, member_kind, member_id);
CREATE INDEX IF NOT EXISTS comm_calls_callee ON comm_calls(callee_kind, callee_id, status);
CREATE INDEX IF NOT EXISTS comm_media_library ON comm_media(archived, visibility, class_id, created);
CREATE INDEX IF NOT EXISTS comm_accounts_student ON comm_accounts(student_id, role);
-- comm_accounts_login is created by the v10 upgrade, after login_name is added to older databases.

-- School social hub (schema v11) ---------------------------------------------
CREATE TABLE IF NOT EXISTS social_groups(id INTEGER PRIMARY KEY, name TEXT NOT NULL,
  description TEXT, cover TEXT NOT NULL DEFAULT '', join_mode TEXT NOT NULL DEFAULT 'open',
  created_by_kind TEXT NOT NULL, created_by_id INTEGER NOT NULL, closed INTEGER NOT NULL DEFAULT 0,
  created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS social_group_members(group_id INTEGER NOT NULL REFERENCES social_groups(id) ON DELETE CASCADE,
  member_kind TEXT NOT NULL, member_id INTEGER NOT NULL, role TEXT NOT NULL DEFAULT 'member',
  joined TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(group_id, member_kind, member_id));
CREATE TABLE IF NOT EXISTS social_posts(id INTEGER PRIMARY KEY, author_kind TEXT NOT NULL, author_id INTEGER NOT NULL,
  body TEXT NOT NULL DEFAULT '', group_id INTEGER REFERENCES social_groups(id) ON DELETE CASCADE,
  audience TEXT NOT NULL DEFAULT 'school', media_id INTEGER REFERENCES comm_media(id) ON DELETE SET NULL,
  shared_post INTEGER REFERENCES social_posts(id) ON DELETE SET NULL,
  pinned INTEGER NOT NULL DEFAULT 0, hidden INTEGER NOT NULL DEFAULT 0, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS social_posts_feed ON social_posts(hidden, group_id, created);
CREATE TABLE IF NOT EXISTS social_post_reactions(post_id INTEGER NOT NULL REFERENCES social_posts(id) ON DELETE CASCADE,
  member_kind TEXT NOT NULL, member_id INTEGER NOT NULL, reaction TEXT NOT NULL,
  created TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(post_id, member_kind, member_id));
CREATE TABLE IF NOT EXISTS social_comments(id INTEGER PRIMARY KEY,
  post_id INTEGER NOT NULL REFERENCES social_posts(id) ON DELETE CASCADE,
  author_kind TEXT NOT NULL, author_id INTEGER NOT NULL, body TEXT NOT NULL,
  hidden INTEGER NOT NULL DEFAULT 0, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS social_comments_post ON social_comments(post_id, id);
CREATE TABLE IF NOT EXISTS social_notifications(id INTEGER PRIMARY KEY,
  member_kind TEXT NOT NULL, member_id INTEGER NOT NULL, kind TEXT NOT NULL,
  text TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '', seen INTEGER NOT NULL DEFAULT 0,
  created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS social_notifications_member ON social_notifications(member_kind, member_id, seen, id);
CREATE TABLE IF NOT EXISTS social_reports(id INTEGER PRIMARY KEY, kind TEXT NOT NULL DEFAULT 'post',
  target_id INTEGER NOT NULL, reporter_kind TEXT NOT NULL, reporter_id INTEGER NOT NULL,
  reason TEXT NOT NULL DEFAULT '', handled INTEGER NOT NULL DEFAULT 0, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS social_stories(id INTEGER PRIMARY KEY, author_kind TEXT NOT NULL, author_id INTEGER NOT NULL,
  media_id INTEGER NOT NULL REFERENCES comm_media(id) ON DELETE CASCADE, caption TEXT NOT NULL DEFAULT '',
  created TEXT DEFAULT CURRENT_TIMESTAMP, expires TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS social_stories_expiry ON social_stories(expires);
CREATE TABLE IF NOT EXISTS comm_reactions(id INTEGER PRIMARY KEY,
  message_id INTEGER NOT NULL REFERENCES comm_messages(id) ON DELETE CASCADE,
  member_kind TEXT NOT NULL, member_id INTEGER NOT NULL, reaction TEXT NOT NULL,
  created TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(message_id, member_kind, member_id));
CREATE INDEX IF NOT EXISTS comm_reactions_msg ON comm_reactions(message_id);
CREATE TABLE IF NOT EXISTS comm_mentions(id INTEGER PRIMARY KEY,
  message_id INTEGER NOT NULL REFERENCES comm_messages(id) ON DELETE CASCADE,
  member_kind TEXT NOT NULL, member_id INTEGER NOT NULL, seen INTEGER NOT NULL DEFAULT 0,
  created TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(message_id, member_kind, member_id));
CREATE INDEX IF NOT EXISTS comm_mentions_member ON comm_mentions(member_kind, member_id, seen);

-- SS3 magazine (schema v7) ---------------------------------------------------
CREATE TABLE IF NOT EXISTS magazines(id INTEGER PRIMARY KEY, year INTEGER UNIQUE NOT NULL,
  title TEXT NOT NULL, cover TEXT, intro TEXT, published INTEGER NOT NULL DEFAULT 0,
  created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS magazine_entries(id INTEGER PRIMARY KEY,
  magazine_id INTEGER NOT NULL REFERENCES magazines(id) ON DELETE CASCADE,
  student_id INTEGER REFERENCES students(id) ON DELETE SET NULL,
  name TEXT NOT NULL, position TEXT, photo TEXT, own_photo TEXT, article TEXT NOT NULL DEFAULT '',
  look TEXT NOT NULL DEFAULT '', brightness INTEGER NOT NULL DEFAULT 100,
  contrast INTEGER NOT NULL DEFAULT 100, saturation INTEGER NOT NULL DEFAULT 100,
  sort INTEGER DEFAULT 0, published INTEGER NOT NULL DEFAULT 1,
  updated TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(magazine_id, student_id));
CREATE INDEX IF NOT EXISTS magazine_entries_issue ON magazine_entries(magazine_id, published, sort);

-- Assignments (schema v16) ---------------------------------------------------
CREATE TABLE IF NOT EXISTS assignments(id INTEGER PRIMARY KEY,
  class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
  subject_id INTEGER REFERENCES subjects(id) ON DELETE SET NULL,
  title TEXT NOT NULL, instructions TEXT NOT NULL DEFAULT '',
  due_at TEXT, attachment_id INTEGER REFERENCES comm_media(id) ON DELETE SET NULL,
  created_by INTEGER REFERENCES admins(id) ON DELETE SET NULL,
  created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS assignment_submissions(id INTEGER PRIMARY KEY,
  assignment_id INTEGER NOT NULL REFERENCES assignments(id) ON DELETE CASCADE,
  student_account_id INTEGER NOT NULL REFERENCES comm_accounts(id) ON DELETE CASCADE,
  body TEXT NOT NULL DEFAULT '', attachment_id INTEGER REFERENCES comm_media(id) ON DELETE SET NULL,
  submitted TEXT DEFAULT CURRENT_TIMESTAMP, grade TEXT, feedback TEXT,
  marked_by INTEGER REFERENCES admins(id) ON DELETE SET NULL, marked_at TEXT,
  UNIQUE(assignment_id, student_account_id));
CREATE INDEX IF NOT EXISTS assignments_class ON assignments(class_id, created);
CREATE INDEX IF NOT EXISTS submissions_assignment ON assignment_submissions(assignment_id, submitted);
"""
