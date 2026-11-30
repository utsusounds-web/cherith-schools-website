# Cherith Connect Implementation Plan

> **For agentic workers:** execute tasks in order, tests first (TDD), commit after each green task. Run commands from `cherith_website` with `PYTHONPATH="$PWD"`.

**Goal:** Ship the social hub described in `docs/superpowers/specs/2026-11-30-social-hub-design.md`.

**Architecture:** Extend the existing comm engine and pupil portal. New `social.py` holds feed/profile/group/notification helpers and routes; new `presence.py` holds in-memory presence. Schema v11 adds text-only tables and columns; v12 adds alumni.

**Tech Stack:** Flask 3, Jinja2, SQLite (WAL, user_version ladder), vanilla JS, unittest.

**Spec:** `docs/superpowers/specs/2026-11-30-social-hub-design.md`

## Global constraints

- Never add media uploads, stories, voice notes, GIFs, websockets or background jobs.
- `data/`, uploads, `site.db`, keys and real passwords never enter commits or logs.
- Tests create generated pupils/classes only; no real names, emails or numbers.
- Follow existing patterns: `db.query/one/execute`, `security.can`, `admin_required`,
  `Browser` test helper, settings DEFS, CSRF via form token or `X-CSRFToken`.
- Commit identity: `-c user.name="utsusounds-web" -c user.email="utsusounds-web@users.noreply.github.com"`.
- Do not push to GitHub.

---

### Task 1: Schema v11

**Files:** `schoolsite/schema.py`, `schoolsite/db.py`, `tests/test_security.py`

**Interfaces produced:** tables `social_groups`, `social_group_members`, `social_posts`,
`social_post_reactions`, `social_comments`, `social_notifications`, `social_reports`,
`social_stories`, `comm_reactions`, `comm_mentions`; columns listed in the spec;
`PRAGMA user_version=11`.

- [ ] Write the failing test `test_v10_database_upgrades_to_v11` in `tests/test_security.py`:
  create the app, then with raw sqlite3 drop the v11 tables, drop the new columns
  (`comm_accounts.prefs/last_seen/bio/status`, `admins.prefs`, `comm_members.muted`,
  `comm_threads.pinned_msg`, `comm_messages.edited/reply_to`), set `user_version=10`,
  call `create_app(temp)` and assert version 11, each table exists, each column exists.
- [ ] Run it; expect `OperationalError` or missing objects.
- [ ] Add the tables and fresh-install columns to `schema.py`; add the v11 ALTER block to
  `db.py` after v10, ending with `PRAGMA user_version=11`.
- [ ] Run the test and `tests.test_records`, `tests.test_branches` (user_version assertions
  in those files must become 11).
- [ ] Commit: `feat: schema v11 for the social hub`.

### Task 2: Presence module

**Files:** create `schoolsite/presence.py`, `tests/test_presence.py`

**Interfaces:** `touch(key)`, `is_online(key)`, `online_keys()`, `typing(tid, key, name)`,
`typing_names(tid, allowed_keys)`, `forget(key)`, `reset()`, `ONLINE_TTL=90`,
`TYPING_TTL=8`, module clock `now()` that tests can monkeypatch.

- [ ] Tests: online expires after TTL; touch refreshes; typing expires after 8s and only
  returns allowed keys; reset clears both maps.
- [ ] Run and watch fail.
- [ ] Implement the module (dicts, lazy prune on every read).
- [ ] Run until green. Commit: `feat: in-memory presence and typing`.

### Task 3: Shared social helpers, privacy settings, status and typing endpoints

**Files:** create `schoolsite/social.py`, `tests/test_social.py`; register in
`schoolsite/__init__.py`; templates `student/settings.html`, `family/settings.html`,
`admin/privacy.html`; add links in the three layouts.

**Interfaces:**
- `prefs(kind, id)` → dict with defaults `{online: 1, last_seen: 1, receipts: 1, typing: 1,
  chat: 'school', call: 'school'}` merged from `comm_accounts.prefs` / `admins.prefs`.
- `save_prefs(kind, id, form)`; `member_now()` → `(kind, id, name, class_id, role)` from
  whichever session is active; `can_message(a, b)`, `presence_keys_visible(viewer)`.
- Routes: `GET /social/status` JSON `{online: [...], unread, alerts}`, `POST /social/typing`
  `{thread_id}` (CSRF header), both 403 without a session.

- [ ] Tests: preferences save/reload per portal; status hides an offline peer; typing marks
  the thread and is rejected for non-members; classmates-only chat rejects a pupil from
  another class when `chat='class'`.
- [ ] Implement helpers, settings pages and the two routes; add `X-CSRFToken` meta to the
  three layouts; add JS heartbeat (20s) and input typing (2s throttle) in `comm.js`.
- [ ] Commit: `feat: privacy settings, status and typing endpoints`.

### Task 4: Messenger upgrades

**Files:** `schoolsite/comm.py` (helpers + poll fields), `schoolsite/student.py`,
`templates/comm/_message.html` (new partial), the three thread templates,
`schoolsite/static/js/comm.js`, `schoolsite/static/css/site.css`, `tests/test_social.py`.

**Interfaces:** `message_context(tid, viewer_kind, viewer_id)` returns rows with reply
preview, reactions summary, edited flag, pinned; polls add `typing`, `online`, `seen`,
`version`. Shared actions: react, edit, unsend, pin, mute, mention parsing
(`@Display Name` matched against members, creating `comm_mentions` + notification).

- [ ] Tests: seen id advances only with receipts on; reaction toggles; non-author cannot
  edit/unsend; pin refuses non-staff in class threads; mention creates a notification and
  badge; mute stops thread unread from counting on the home badge; version changes after
  another member reacts.
- [ ] Implement server, then the partial/JS: grouped bubbles, hover action bar
  (React, Reply, Edit, Unsend, Pin, Copy), reaction pills, reply quote, seen ticks, typing
  row, pinned banner, in-chat search box, mute toggle.
- [ ] Commit: `feat: messenger reactions, receipts, editing and mentions`.

### Task 5: Hub shell and feed

**Files:** create `templates/student/hub.html` (base), `student/feed.html`,
`student/_post.html`, `student/post.html`; rewrite `student/home.html` to extend the hub;
`social.py` feed helpers/routes; `static/css/site.css` hub section; `student.py` nav.

**Interfaces:** `feed_posts(viewer, offset=0, group=None, author=None)`; routes from the
spec. Reaction POST returns `{counts: {...}, mine: 'like'}`.

- [ ] Tests: school post visible to every pupil; class post only to that class; group post
  only to members; hidden post absent; pinned first; reaction toggles and notifies the
  author; comment; share creates a post with `shared_post`; report reaches `/admin/social`.
- [ ] Implement the shell (top bar, tabs, left menu, right rail, mobile bar, composer),
  feed, permalink page; load more by offset.
- [ ] Commit: `feat: social feed with reactions, comments and shares`.

### Task 6: Profiles, people, search, notifications

**Files:** `social.py`, `student.py`, templates `student/profile.html` (replace),
`student/person.html`, `student/people.html` (upgrade), `student/search.html`,
`student/notifications.html`; nav badge.

- [ ] Tests: profile shows own posts only when allowed; other profile shows Message button
  only when `can_message`; people search by name; global search returns people/groups/posts
  the viewer may see; notifications page marks seen and badge drops; 30-day prune.
- [ ] Implement pages and the notification helper `notify(kind, text, url, member_kind, member_id)`.
- [ ] Commit: `feat: profiles, directory, search and notifications`.

### Task 7: Groups

**Files:** `social.py`, `student.py`, templates `student/groups.html`,
`student/group.html`, `student/group_new.html`; comm integration for group messenger.

- [ ] Tests: create group, join/leave, member cap, non-member 404, creator rename/remove,
  staff can moderate, group post audience, group chat picks up members.
- [ ] Implement; reuse comm group threads for group messaging.
- [ ] Commit: `feat: social groups with feeds and group chat`.

### Task 8: Staff moderation and privacy

**Files:** `schoolsite/admin.py`, `templates/admin/social.html`, `admin/privacy.html`,
`admin/base_admin.html` nav, `schoolsite/security.py` if a capability is needed.

- [ ] Tests: teacher sees reports and can hide/delete; pupil cannot open `/admin/social`;
  staff privacy saves; staff thread page shows staff presence only.
- [ ] Implement desk and links.
- [ ] Commit: `feat: staff social moderation and privacy`.

### Task 9: Alumni (schema v12)

**Files:** `schoolsite/schema.py`, `schoolsite/db.py`, `schoolsite/alumni.py` (new),
`schoolsite/__init__.py`, `templates/alumni/*`, `templates/admin/student_signups.html`
(alumni tab), `settings.py` (owner switch), `tests/test_alumni.py`.

- [ ] Tests: join refuses an active pupil, bad admission number, wrong date of birth;
  owner approval creates the account, joins the alumni group; login works; pupil request
  appears, accept/decline; owner switch blocks new requests; alumni never see pupil
  presence; staff can add alumni to a group; pupil cannot add alumni.
- [ ] Implement schema v12 + migration test, join/approval queue, slim hub and request gate.
- [ ] Commit: `feat: alumni accounts with pupil-approved chats`.

### Task 11: Gated heavy features

**Files:** `schoolsite/settings.py` (group "social" and DEFS), `schoolsite/social.py`,
`schoolsite/comm.py`, `schoolsite/alumni.py` where relevant, templates and `comm.js`,
`tests/test_social.py`.

**Interfaces:** settings keys `social_feed_photos`, `social_feed_videos`,
`social_feed_max_mb`, `social_stories`, `social_story_hours`, `social_voice_notes`,
`social_voice_seconds`, `social_gifs`, `social_gif_provider` (all off/0 by default);
helper `media_allowed(kind)`; story cleaner `expire_stories()` called from hub pages.

- [ ] Tests: with switches off, upload fields are rejected and nothing is stored; with
  `social_feed_photos` on, a small image attaches to a post; stories expire after the
  configured hours and files are deleted; voice note rejects when off and enforces the
  duration/size cap when on; GIF lookup without a provider key explains and stores nothing.
- [ ] Implement: composer upload field and story bar, chat voice recorder, GIF link/insert,
  owner settings group with plain-language help, README notes on storage growth.
- [ ] Commit: `feat: optional feed media, stories, voice notes and GIFs`.

### Task 12: Polish, docs, full suite, live restart

- [ ] Visual pass on all hub pages at 1280px and 390px widths; check contrast and tab hues.
- [ ] README: social hub section, single-process presence note, moderation, alumni.
- [ ] Run the full suite; fix regressions.
- [ ] Restart `python run.py --host 127.0.0.1 --port 5000`; smoke `/student/home`,
  `/student/people`, `/student/groups`, `/student/chat`, `/admin/social`.
- [ ] Commit: `docs: social hub guide`.

## Self-review notes

- Every spec feature maps to a task.
- Poll additions are backward compatible: missing fields are ignored by the current JS.
- No task adds media, jobs or websocket code.
- Version numbers in existing tests change at Task 1 (v11) and Task 9 (v12).
