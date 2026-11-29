# Student portal, build 1 — identity, approval and portal shell

Date: 2026-11-29
Status: design approved in conversation; spec awaiting user review before the implementation plan.

## 1. Context and goal

The school wants pupils to join the site themselves instead of the office
creating accounts for them. A pupil signs up with the name they use in school,
their class and their date of birth; the school must have exactly one matching
student record. The pupil's **form teacher** approves the account. Until that
approval, the pupil can sign in but only sees announcements and the timetable.
After approval the pupil gets a modern, branded learning portal: resources,
class chat, live classes, and — in the next build — class-targeted assignments.

This spec covers build 1 only. Builds 2 and 3 are summarised in section 12.

## 2. Decisions taken with the owner

- Approval is the responsibility of the **form teacher** (one per class).
  If a class has no form teacher assigned, the owner can approve.
- Signup identity proof: **full name + class + date of birth** must match one
  active student record exactly. Admission number is not typed by pupils.
- Before approval a pupil may sign in but sees **only announcements and the
  timetable** (plus profile/password). No chat, no resources.
- Chat is **school-wide between approved pupils**: any approved pupil can
  message any other approved pupil. There is also a school **general room**
  every approved pupil can read and post in.
- **Private chats stay private.** A pupil never sees another pupil's direct
  chat. No staff member can read pupil direct chats or the general room in
  this build; consented "share a conversation with my form teacher" reporting
  arrives in build 3.
- Parent accounts keep the existing `/family` portal and username login.

## 3. Scope

In scope (build 1):

1. Schema v10: form teacher per class, login name and approval state per
   portal account, a seeded general room thread.
2. Public signup page with exact student-record matching.
3. Pending signups queue in admin for form teachers (owner fallback).
4. Full-name login for pupils, including duplicate-name handling.
5. `/student` portal shell with branded design: home, announcements,
   timetable, resources, chat (general room + direct messages + pupil
   directory), profile and password.
6. Pending-state gating across all portal pages.
7. Tests, migration of existing accounts, documentation.

Out of scope (build 2): assignments and submissions, teacher workspace,
class-targeted delivery, grading.

Out of scope (build 3): pupil posts/feed, chat reactions and presence, e-book
reader, live-room polish, "report to form teacher" consented sharing.

## 4. Student record matching

The signup form collects: full name, class (select from active classes), date
of birth (`type="date"`, ISO), password and confirmation.

The server normalises the typed name (trim, collapse internal whitespace,
casefold) and looks for a student where:

- `students.active = 1`,
- the normalised `students.name` equals the typed name,
- `students.class_id` equals the chosen class,
- `students.date_of_birth` equals the typed ISO date,
- no approved or pending portal account already references that student.

Rules:

- Zero matches: show "We could not find your record. Check the spelling, your
  class and your date of birth, or ask the school office." Nothing is created.
- The record has no date of birth: signup cannot verify it; ask the pupil to
  contact the school office (office can still provision an account as today).
- The student already has an account: "You already have an account. Sign in,
  or ask the school office to reset your password." No second account.
- Match found: create the account immediately with `approved = 0`,
  `active = 1`, `role = 'student'`, linked `student_id`, hashed password,
  `login_name` = normalised name. Join the class group thread as today's
  provisioning does. The pupil lands on `/student` in the pending state.

## 5. Approval

- `classes.form_teacher_id` (new, nullable, references `admins(id)` on delete
  set null) is edited on the existing Classes screen ("Form teacher" select,
  listing staff accounts; empty allowed).
- Admin page `/admin/students/signups`, shown in the School records menu for
  owners and for teachers who are form teacher of at least one class. Badge
  shows the count of pending signups in their classes.
  - Teacher sees only classes where they are the form teacher.
  - Owner sees all pending signups; owner can approve any, including classes
    without a form teacher.
  - Row shows: pupil name, class, date of birth, admission number, requested
    time, and Approve / Reject buttons.
- Approve: `approved = 1`, `approved_by` = staff username, `approved_at` =
  timestamp, audit "Approved a student signup". Reject: delete the pending
  account, audit "Rejected a student signup".
- Any other staff role cannot approve (403); a form teacher cannot approve a
  class they do not own.

## 6. Login

Route `/student/login` (GET/POST), separate from `/family/login`.

- Fields: Full name, Password. Same rate limiting as the family portal
  (per-name and per-IP throttles).
- Normalise the typed name; select approved, active accounts with that
  `login_name` whose student is active.
- Exactly one candidate: verify password, open session
  `session["student_portal"] = {"id": account_id, "at": time}` (8-hour TTL,
  like the family portal).
- Several candidates: re-render with a class picker (only the classes of the
  candidates). The submitted password is checked against each candidate row
  with the constant-time helper; the matching account signs in. If none
  match, generic failure and throttle.
- Pending accounts may sign in. Disabled (`active = 0`) cannot.
- `must_change = 1` still forces the password screen, as today.
- Logout at `POST /student/logout` clears the session.

## 7. Pending vs approved

| Area            | Pending (approved=0) | Approved |
|-----------------|----------------------|----------|
| Home            | yes, with pending banner | yes |
| Announcements   | yes (published news) | yes |
| Timetable       | yes (own class)      | yes |
| Profile/password| yes                  | yes |
| Resources       | no (403 + message)   | yes |
| Chat, directory | no (403 + message)   | yes |
| Assignments     | build 2: visible, cannot submit | build 2: full |

Pending banner on every portal page: "Your form teacher is checking your
account. You can see announcements and your timetable for now."

## 8. Portal pages (build 1)

Shared shell `student/layout.html`: brand gradient top bar with school name,
pupil name, class and initials avatar; desktop sidebar (Home, Announcements,
Timetable, Resources, Chat, Profile); mobile bottom nav with the same items;
content cards with the school's theme colours (`site.theme`), rounded 16 px,
pill buttons from the existing button system. No new fonts; reuse the site
type scale.

- `/student` — greeting, pending banner when relevant, today's timetable
  lessons, latest 3 announcements, next live class (reused session lookup),
  unread chat count (approved only).
- `/student/announcements` — published news, newest first, read-only.
- `/student/timetable` — own class timetable from the records module.
- `/student/resources` — approved only: class media the media engine already
  marks visible (family/class), shown as a shelf of cards with file-type icon,
  title, subject/folder and open/download.
- `/student/chat` — approved only: sections "General room" and "My chats"
  (direct threads the pupil belongs to), plus "New chat" opening the
  directory.
- `/student/people` — approved only: approved pupils grouped by class, search
  by name, each row opens/continues a direct chat (reuse `find_direct`).
- `/student/chat/<tid>` — thread view with message list, composer, attachment
  via the existing media engine, polling like the family thread.
- `/student/profile` — name, class, admission number, date of birth, password
  change, logout.

## 9. Chat privacy rules

- Thread kinds in use for pupils: `general` (one seeded school room, "School
  common room"), `direct` (exactly two pupil members), `class` (existing class
  groups).
- Access: a pupil may read/post the `general` thread; may read/post a `direct`
  thread only when their account is a member; may read/post their class group
  thread (membership added at signup/approval).
- Staff UI must not list or open pupil-only threads: staff thread access keeps
  requiring a staff membership row, and no staff member is added to `direct`
  pupil threads or the `general` room in this build. A test asserts a staff
  account cannot open a pupil direct thread.
- Pending accounts are refused by every chat route before any thread lookup.
- Creation: `create_thread('direct', ...)` with both pupil accounts as
  members; duplicate conversations reuse the existing thread via
  `find_direct`.
- Safety note recorded in the portal: pupils should talk to their form
  teacher about anything that worries them; reporting/sharing tools come in
  build 3.

## 10. Data model (schema v10)

Migration in `db.init` after v9, using the existing add-column-if-missing
pattern plus SQL for the seed:

```sql
ALTER TABLE classes ADD COLUMN form_teacher_id INTEGER REFERENCES admins(id) ON DELETE SET NULL;
ALTER TABLE comm_accounts ADD COLUMN login_name TEXT;
ALTER TABLE comm_accounts ADD COLUMN approved INTEGER NOT NULL DEFAULT 1;
ALTER TABLE comm_accounts ADD COLUMN approved_by TEXT;
ALTER TABLE comm_accounts ADD COLUMN approved_at TEXT;
CREATE INDEX IF NOT EXISTS comm_accounts_login ON comm_accounts(login_name);
```

Seed (idempotent): one `comm_threads` row `kind='general'`,
`title='School common room'`, `created_by_kind='system'`, `created_by_id=0`.

Backfill (Python step in the migration): for every `role='student'` account,
set `login_name` to the normalised `display_name`. Existing provisioned
accounts keep `approved = 1` via the column default, so nothing breaks.

## 11. Security and testing

Constraints honoured: no real pupil data, passwords, emails or keys in code,
tests, commits or chat; passwords hashed with the existing helper; CSRF on
every form via the existing session token; signup throttled per IP; audit
entries for approval and rejection; white-label colours/name from settings.

Tests (TDD, generated pupils only), new `tests/test_student_portal.py`:

1. Signup matches only on name + class + date of birth; wrong class, wrong
   date or unknown name create nothing and show guidance.
2. Pupil without a date of birth cannot self-signup.
3. Duplicate signup is refused while pending and after approval.
4. Pending pupil can sign in and open home/announcements/timetable, and gets
   403 on resources and chat.
5. Form teacher sees and approves only their form class; another teacher gets
   403; owner approves a class with no form teacher.
6. Approved pupil can sign in with full name; wrong password throttles.
7. Two pupils with the same name sign in with the class picker; wrong
   password fails for both.
8. Approved pupil sees the general room, can post, and can start a direct
   chat from the directory; a third pupil and any staff account cannot open
   that direct thread.
9. Rejected signup is deleted and cannot sign in.
10. Migration: pre-v10 provisioned student accounts still sign in (login
    name backfilled) and are approved.
11. Portal pages render for approved pupils; the student shell shows the
    brand name and colours from settings.

## 12. Later builds

Build 2 — assignments and teaching workspace. Teachers (owner/teacher roles)
get a workspace listing their classes and subjects; they create an assignment
with title, subject, instructions, due date and attachments for one class.
Every active pupil in that class sees it automatically (SS1 work reaches SS1
only). Pupils submit a typed answer and/or files; teachers see submissions and
give a grade and feedback. Pending pupils may read class assignments but
cannot submit.

Build 3 — student experience. Consented "share this conversation with my form
teacher" reporting, chat reactions/presence and a school feed, e-book/book
reader presentation, and live-class improvements.