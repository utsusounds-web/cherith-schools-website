# Cherith Schools — website and admin

A complete school website for Cherith Schools with a role-based admin panel. Python (Flask) and SQLite; no database server.

A new installation is completely empty. Nothing is pre-filled: no page text, pictures, news, staff, numbers or contact details.
Every section of the website appears only after the admin adds its content. The school name starts as “Cherith Schools”;
change it under **Name and logo** and the whole site follows.

## Run it
```bash
pip install -r requirements.txt
python run.py                      # http://127.0.0.1:5000   admin: /admin
```
The first visit to `/admin` on the computer running the site asks for the owner's username and password (created once).
To open it from a phone on the same network: `python run.py --host 0.0.0.0`.

## What visitors see
Home page, About, Academics, any extra pages you create, Branches (a campus directory with its own address, phone, email and
map link, shown once you publish branches), Admissions with an online form and a confirmation page (reference number
and "what happens next" text), News and Events, Events calendar, Gallery with albums and a full-screen photo viewer (keyboard,
swipe and captions), Videos (uploaded files or YouTube/Vimeo), Staff, FAQ, Downloads, Contact (form, map, WhatsApp button, office
hours), a phone-friendly menu, the school logo centred while every page loads (and again when a link takes a moment), an
automatic sitemap and search-engine tags. After a term is published, families check the report card at `/results` with the
pupil’s admission number and date of birth.

## What the admin controls
| Area | Controls |
|---|---|
| Name and logo | School name, short name, motto, logo (also the browser tab icon), year founded |
| Colours and look | Main, accent, page-background and card colours, font style, thin contact bar, one button design (shape, size, lettering, hover) used site-wide, automatic gallery grade |
| Contact and social | Address, phones, email, WhatsApp, office hours, map, social links |
| Home page | Heading, subheading, buttons, numbers strip, welcome text and academic divisions, "the difference" section, principal's message, section titles, show/hide each section |
| Section introductions | Short welcome text under the heading of News, Events, Gallery, Staff, FAQ, Downloads, Videos and Branches (hidden when empty) |
| Branches and campuses | Each branch's name, address, phone, email, hours, map link, photo and description; mark the main campus (its address takes over the thin top bar); classes can be attached to a branch and the admissions form asks for a campus. Two or more published branches add a Branches link to the menu automatically |
| Image books | Gallery albums open as a book on a shelf: choose a look (Natural, Warm, Classic, Cool, Monochrome, Vivid) and fine-tune brightness, contrast and colour per page. The website shows the look; original files are never changed |
| School life | Photos for the home page. Tick one to be the big hero and set its heading, line, button, alignment, height, photo focus, phone picture and photo sliders; the rest form the strip, each keeping its own shape |
| Admissions | Accepting on/off, opening and closing dates, closed message, staff alert email, open-strip, page text, classes, confirmation messages |
| Announcement and maintenance | A banner across every page; a "be right back" page for visitors |
| Footer, links and search | Footer message, results-portal button and link, search-engine description |
| Pages, News and events, Gallery, Videos, Staff, FAQ, Downloads, Home cards, Testimonials, Menu | Add, edit, reorder, hide, delete |
| School records | Classes, subjects and teacher assignments; pupils and guardian contacts; bulk CSV import and export of pupils; daily class register; assessment weights and grade scale; terms; a weekly class timetable with teacher-clash warnings; printable report cards with comments, and publishing |
| Fees and invoices | Fee items per class and term, invoices for a whole class, part payments with method and reference, balances and printable receipts; currency symbol and receipt note |
| Calls | Private parent or staff video rooms with expiring invitation links, join, replace the link, close the room |
| Inbox | Search, filters and pages; each application has a review screen (status, assigned staff member, follow-up date, private notes, update for the parent) and a full history; spreadsheet export |
| Staff access | Owner, Content editor, Admissions staff and Teacher roles; changing a role or password signs that person out everywhere |
| Activity log | Who signed in, changed settings or content, reviewed applications or downloaded backups |
| Backups and delivery | Automatic daily backups (newest 7 kept), the email queue, and retry for failed messages |

## Admissions tracking
After applying, a parent receives a reference number (for example `APP-0012`) and a private tracking code, shown once. At
`/admissions/track` they see the status and only the updates staff chose to share with parents. The code is stored only as a
fingerprint, so if a parent loses it, staff issue a new one from the application screen after confirming who they are.

## Registers, scores and report cards
Under **School records**, an owner creates classes and subjects, assigns each class subject to a teacher, adds pupils and opens a term.
Teachers then mark the daily register, enter assessment marks and print report cards. An owner can do all of this too.

- A teacher only sees the classes and subjects assigned to them; an owner sees everything.
- Each mark is checked against its component maximum (the default is CA 1 20 + CA 2 20 + Exam 60). Totals, subject grades,
  class positions and attendance are calculated automatically; tied scores share a position.
- Reports open as drafts and can be commented on. Every expected mark must be present before an owner can publish a term.
  Publishing locks the scores and comments and keeps the assessment weights, grade scale and subject list used at that moment,
  so a later change to the weights never alters an already-published report. Reopening allows corrections.
- The report card title, visible sections, next-term line, signature labels and footer note are under
  **Site settings → Assessment and reports**. Reports are staff-only, are not indexed, and print on A4 through the browser.

## Parents, import, fees and timetable

- **Parents check published results** at `/results`. The pupil’s admission number and date of birth must both match; the
  session lasts 30 minutes and attempts are rate-limited. Only published terms appear, and only the staff-written report
  (never private notes or other pupils). The footer links to the checker on every page.
- **Add pupils** under **Students**. The admission number is optional: leave it empty and the school assigns the next number
  (for example `CS/2026/001`, set the prefix under **Site settings → Assessment and reports**). A form teacher can add, edit
  and remove pupils in the classes where they are the form teacher; owners can work across every class.
- **Add many pupils at once** under **Students → Add many pupils at once**. Paste one name per line and choose the class, or
  import a CSV with a heading row containing at least **Full name** (class can come from the chosen class or a **Class**
  column); admission numbers are filled in automatically. The preview marks each row Ready or Not imported before anything is
  saved. **Export the pupil list** as CSV from the same screen (form teachers see their own classes). Names that start with
  `=`, `+`, `-` or `@` are stored as plain text.
- **Fees** (owner only): add fee items to a class and term, **generate invoices** for every active pupil, then record full or
  part payments against a pupil. Each payment prints a receipt carrying the school header, the balance and the “received by”
  staff name. Payments cannot exceed the outstanding balance. The currency symbol and receipt note are under
  **Site settings → Fees and invoices**.
- **Timetable**: owners fill Monday to Friday for each class and are warned when the same teacher is placed in two classes at
  the same time. The number of periods is a setting; teachers see and print the timetable for their classes but cannot edit it.

## Email
Applications and messages are always saved in the inbox. Email alerts and parent updates are sent only when these are set.

Put them in `data/school.env` (private, never committed and never included in backups). Real environment variables with the
same names override the file:

| Variable | Meaning |
|---|---|
| `SCHOOL_SMTP_HOST`, `SCHOOL_SMTP_FROM` | Mail server and the sending address (both required) |
| `SCHOOL_SMTP_USER`, `SCHOOL_SMTP_PASSWORD` | Login; with Gmail use a 16-character app password |
| `SCHOOL_SMTP_PORT`, `SCHOOL_SMTP_SECURITY` | `starttls` (default, port 587) or `ssl` (port 465) |

A template ships as `school.env.example`; copy it to `data/school.env`. For Gmail: turn on 2-Step Verification, create an app
password at `myaccount.google.com/apppasswords`, and paste it into `SCHOOL_SMTP_PASSWORD`. After saving, restart and send one
test with `python maintenance.py email-test you@example.com`.

Staff alerts go to the Admissions notification address; if that setting is empty they go to `SCHOOL_SMTP_FROM`. Messages never
contain children's details; failed messages are retried up to five times and shown in Backups and delivery.

## Videos
Add a video under **Content → Videos**. Paste a YouTube or Vimeo watch link, or upload an MP4 or WebM file up to 150 MB. YouTube
links use the privacy-friendly `youtube-nocookie.com` player. Published videos appear at `/videos`; a **Videos** menu link is added
automatically unless the Menu already contains one.

Uploaded videos are checked for a real MP4/WebM signature before they are stored, are served with byte-range support (so viewers
can seek), and are included in backups. Embed links are not downloaded or copied.

## Private video calls
The **Calls** area creates a Jitsi Meet room for one meeting. Room names are random, the invitation token is stored only as a
fingerprint, and the link stops working when it expires or when staff press **Close**. **New link** cancels a link that was shared
by mistake. Teachers can use Calls without seeing the website, inbox or staff settings; admissions staff and owners can also create
rooms. Each person sees the rooms they created; owners see every room.

The school does not enable call recording. Anyone who has the link can join while the room is open, so send it to one family at a
time. For the Jitsi screen to use a camera and microphone, the site must be opened over **HTTPS** (browsers treat `localhost` as
secure for testing).

By default rooms are hosted on `https://meet.jit.si`. To use your own Jitsi Meet server, set `SCHOOL_VIDEO_DOMAIN=meet.your-school.org`
before starting the site; the app adds that host to its Content-Security-Policy and Permissions-Policy. A self-hosted server also
needs a TURN service (for example coturn) so calls work on strict school or mobile networks. The public `meet.jit.si` service may
ask the first person into a room to sign in with a Google, GitHub or Facebook account; a self-hosted server avoids that prompt.

## Communication & Media Centre
The admin sidebar is folded into five groups — **Communication & Media**, **School records**, **Website content**,
**Admissions & fees** and **Admin & help** — and only one opens at a time, so the list stays short. The group for the
page you are on opens by itself, and the sidebar remembers your scroll position between pages. The two longest groups fold
again into small sections: **Website content** into *Pages and pictures*, *People and home* and *Site settings*, and
**School records** into *Every day* and *Set up*. **Communication & Media** contains
**Overview**, **Brooke** (the chat), **Calls & meetings**, **Virtual classrooms**, **Live events**, **Media library**,
**Communication history**, **Social moderation** and owner-only **Alumni**, **Family accounts** and **Media settings**.
Each area checks the signed-in role before it loads.

- **Brooke** — the chat, named *Brooke* by default and renameable under *Site settings → Communication & Media →
  Name of the chat*. Private one-to-one chats, approved groups and class groups, plus attachments and unread badges.
  Staff can write to colleagues and to families in their own classes. Parents write to the school office, teachers,
  other parents, alumni and pupils; a pupil accepts a parent's first private chat before it opens. Students can be
  limited to class groups and lesson materials only by the *Let students message their own teachers* setting. Class
  groups are created automatically when a class is scheduled or a class message is sent.
- **Calls & meetings** — ringing notifications, answer/decline, missed-call cleanup after two minutes, meeting
  scheduling, presenter/participant invitations, a private one-use guest link and call history with duration.
- **Virtual classrooms** — a teacher opens a room for a class they actually teach (checked against class subjects),
  with waiting room, participant list, screen sharing and teacher-controlled join. Materials attached to the class
  appear beside the session.
- **Live events** — assembly, graduation or parent-meeting broadcasts are restricted to owners and admissions staff.
  Families join as viewers: start muted, without camera or microphone controls, and the toolbar is limited; presenters
  keep full controls. Viewer counts and event history are recorded.
- **Media library** — folders, albums, titles, search and filters; uploads are checked by real file signature, photos
  are re-encoded with a thumbnail, and every download goes through an access check. Staff see the school library;
  families see files marked for all families or for their own class. Uploaders or owners can archive and delete.
- **Family portal** — owners create parent and student accounts under *Media settings → Family portal accounts*.
  Temporary passwords are shown once and must be changed at first sign-in. With *Let parents create their own
  family account* on (the default), a parent can request an account from `/family/join` using their child's admission
  number and date of birth; the owner approves it under **Family accounts**. Parents sign in with their username or simply
  their child's admission number; waiting, switched-off and left-school accounts get a clear message instead of a generic
  error. One parent and one pupil account are allowed per child, and the office screens flag any duplicate. The home
  page shows a “Visit the chat” band with links to the family and pupil sign-ins; its name follows the chat setting. Parents of
  former pupils keep access once the child is marked alumni. Visitors who are not part of the school use the public `/contact` page instead — no
  account is needed. The portal has Brooke, sessions, calls, media, history and the recording/privacy notice.
- **Media settings** — provider, room rules, upload limits and types, history retention, the recording policy text and
  the family portal label. API keys are never stored in the database or rendered into a page.

Files are not stored in SQLite: metadata lives in the database and the files live under `data/media/`. Recording is
never started automatically. If the school records a class or event, staff must announce it, obtain consent, upload the
recording to the Media Library and set its access and deletion date; the policy note shown in the admin is editable.

### Jitsi as a Service (8x8 JaaS)
Rooms use public Jitsi with no account by default. To use the school's JaaS application, put these values in the
server environment (or in the private `data/school.env`, which is never committed or included in backups):

```
JAAS_APP_ID=vpaas-magic-cookie-…
JAAS_KID=vpaas-magic-cookie-…/<key-id>
JAAS_PRIVATE_KEY_FILE=C:/schools/private/jaas-private-key.pem
```

`JAAS_KID` and the private key come from the JaaS dashboard's API-keys page — an app id on its own is not enough to
join. The server signs a short-lived RS256 room token (`aud=jitsi`, `iss=chat`, `sub=<app id>`, moderator for hosts)
and appends it to `https://8x8.vc/<app-id>/<room>`. The app id, kid and private key are never written to the database,
templates, logs or release archives. *Media settings → Provider status* shows which of the three values the server has
found, and warns when a partial setup is falling back to public Jitsi. Restart the site after changing the values.

## Cherith Connect (pupil and alumni social hub)
Pupils sign up at `/student/signup` with their full name, class and date of birth; their form teacher approves the
account and they sign in at `/student/login`. Inside `/student` the hub has seven colour-coded tabs: a school news
feed, People, Groups, **Brooke** (the chat), Alerts, Profile and Settings.

- **Feed** — posts to the whole school or the writer's own class, Like and Love reactions, comments, sharing and
  reporting, with a Load older link instead of endless scrolling.
- **People** — approved pupils and alumni with a search box; a profile page shows presence only when both sides allow it.
- **Groups** — pupils create groups (up to 250 members), join open groups, rename or leave them. Each group has its own
  chat that stays in step with membership.
- **Brooke** — the chat, named *Brooke* by default and renameable in the admin. Private one-to-one chats, the school
  common room and group chats, with typing indicators, read marks and a per-pupil switch to hide typing. Each pupil
  chooses whether new private chats come from everyone or classmates only.
- **Alerts** — reactions, comments, shares, chat requests and reports arrive in one inbox, pruned after 30 days.
- **Privacy** — each pupil controls whether classmates see them online, when they were last seen, typing and read marks.

**Alumni.** Owners mark former pupils under *Communication & Media → Alumni* (admission number and the year they left)
and turn on *Let former pupils join as alumni*. A former pupil then requests an account at `/alumni/join` with the name
and date of birth the school holds, and the office approves it. Alumni sign in through the pupil portal, appear in
People labelled "Alumni", join groups and the common room, and can chat with pupils and staff. An alumnus's first
private chat with a pupil waits as a chat request until the pupil accepts; declining removes it.

**Owner switches for heavier features.** *Media settings* also holds *Let pupils add one photo to a post* and *Turn on
24-hour stories*, both off by default. When on, photos are resized and re-encoded before storage, and an expired story
and its file are deleted the next time the feed is opened, so a small host is not surprised by storage growth.
Voice notes and a GIF picker are not built.

**Single-process note.** Online dots and typing indicators are kept in the memory of the running process. They work
with one worker (the default) and reset when the site restarts; messaging itself is stored in the database.

## SS3 leavers' magazine
*School life → SS3 Magazine* keeps one issue per year (for example **SS3 Magazine 2026**). Each issue has a cover,
a short introduction and one entry per SS3 pupil: photo, printed name, an optional position such as Head Boy or Head Girl,
and the pupil's article.

- Only pupils in an **SS3** class can be added, and a pupil appears only once per issue (the database enforces this).
- The public page `/magazine` lists published issues. `/magazine/<year>` shows the cover and each pupil's photo, name and
  position; the article text stays private.
- A reader who opens an article is sent to the family portal sign-in first, then returned to that article. Unpublished
  issues and draft entries are never shown on the public pages — preview them from the admin entries screen.
- Deleting an issue or entry removes its uploaded pictures from `data/media/`.

## Writing styles and pictures
Every long text box (pages, news, events, staff biographies, FAQs, testimonials, section introductions, the magazine
introduction and article) has a formatting toolbar: bold, italic, underline, strike-through, headings, quotes, text size,
text colour, highlight colour, lists, alignment, links, undo and clear formatting. Formatting is cleaned by an allowlist
sanitiser before it is saved, so pasted scripts, event handlers and unsafe links are removed. Older text written with
`##`, `-` and `**` still renders as before.

The public site follows a fixed institutional sequence: a slim contact bar, a menu with **Apply Now**, the hero, the five
school values, about and academic divisions, The Cherith Difference, the four admissions steps, School life, latest news,
testimonials and the closing "strong foundation" box. Each section hides itself while its content is empty.

The hero uses the **School life** picture that is ticked as the big home-page hero: its own heading, line and button over
the photo, with text alignment, height, photo focus and an optional phone picture set on the same form. Without a flagged
photo the page opens with a designed navy brand hero — accent glow, school name, motto and crest — so it looks finished
before any photo is uploaded. Every other published picture appears in the School life strip. Pictures are never cropped:
each keeps its own shape (its stored width and height), so the whole photo shows. Sliders for **brightness**, **contrast**
and **colour strength** update the admin preview live and the same filters are applied on the home page. The stored size of
each upload is shown in the list.

All buttons — hero, sections, forms, the Apply Now tab — are drawn from one design set under **Colours and look**: shape,
size, lettering and hover, with colours taken from the school's theme. Gallery photos receive a gentle automatic grade in
the browser (original file untouched, switchable). Under **Gallery → Image books**, each album opens as a book and every
page gets its own look: a preset (Natural, Warm, Classic, Cool, Monochrome, Vivid) plus brightness, contrast and colour
sliders, previewed live and shown on the public gallery and photo viewer without ever altering the file. Each SS3
magazine entry keeps the pupil's own picture while the issue cover stays separate, and the same look presets colour
pupil portraits in the issue.

## First-time admin guide
Every admin account has **Help → How to use the admin**: a role-aware walkthrough of what each menu area does, a live owner
checklist (identity, contact, content, videos, calls, admissions dates, email delivery, staff roles, backups), and step-by-step
routines for content editors, admissions staff and teachers. The dashboard shows the same checklist with a progress count.

The dashboard shows live counts only: new applications, new messages, and page visits (counts only, no personal data). They start at
zero and change as real people use the site. Pictures appear only where the admin uploads them.
Text boxes with the formatting toolbar accept headings, bold, italic, underline, colour, size, lists, quotes,
alignment and links. The older shorthand (`## Heading`, `- bullet`, `**bold**`, `*italic*`, `[link](https://…)`)
still works and is converted when the text is shown.

## Putting it online
1. Install Python on the server, then `pip install waitress` and run `waitress-serve --port=8000 wsgi:app`.
2. Put HTTPS in front (Caddy or nginx), set `SCHOOL_TRUST_PROXY=1` so the app sees real visitor IPs and https links,
   and set `SCHOOL_HTTPS=1` so login cookies are HTTPS-only. HTTPS is also required for video-call camera and microphone access.
   A minimal Caddy site is just `school.example.org { reverse_proxy 127.0.0.1:8000 }`; Caddy obtains the certificate automatically.
3. `SCHOOL_DATA` sets where data is kept (default: the `data/` folder). `SCHOOL_VIDEO_DOMAIN` optionally changes the Jitsi Meet
   host used by Calls (default `meet.jit.si`).
4. Run a single process (SQLite, plus the built-in backup and email worker; set `SCHOOL_WORKER=0` to switch it off and run
   `python maintenance.py run` from a scheduled task instead). Backups go to `data/backups/`; copy them off the server too,
   because they are not encrypted.
5. Restore: `python maintenance.py restore data/backups/school-backup-….zip C:\path\to\new-data-folder`, then start the site
   with `SCHOOL_DATA` pointing at the new folder. The backup is checked first, existing data is never overwritten, everyone
   must sign in again, and unsent email is held for review.
6. Forgotten admin password: `python reset_admin.py <username>`. Lost phone and recovery codes: `python maintenance.py two-step-off <username>`
   turns off two-step sign-in for that account (server access is required, and every session for the account is signed out).
7. Upgrading an older copy: the first start backs up `site.db` to `data/backups/before-upgrade-….sqlite3`, then adds the new
   tables. Existing admins become Owners. Applications made before the upgrade have no tracking code until staff issue one.

## Loading this copy's written content
The public page text, section introductions, menu order and FAQ answers for this copy live in
`seed_cherith_content.py`. A fresh copy starts empty, so after the first start run:

```bash
python seed_cherith_content.py
```

It fills the database only with public website text; it never creates or changes admins, passwords,
pupils, applications or backups. Do not run it on a copy that belongs to another school.

## Tests
`python -m unittest discover tests` (the end-to-end suite: the premium public shell and home sequence, photo hero, button
design, editorial gallery grade, admin screens, branding changes,
validation, uploads, forms, inbox search and pages, School life pictures, videos and byte-range delivery, private expiring calls, teacher access,
backup and restore, upgrade from an older database, roles, parent tracking, email queue with a stand-in mail server, school.env
settings, staff delivery fallback, the role-aware admin guide, an empty-install check, restart safety, photo rotation, the gallery
viewer, proxy headers, the logo loading splash, records setup and defaults, the class register, score validation, report
calculations, publishing and snapshots, teacher scoping, the parent results checker, pupil CSV import and export, the fees
ledger with part payments and receipts, the class timetable with teacher clashes, the records upgrade path, and security: CSRF,
access control, upload safety, rate limits, headers, two-step sign-in, one-use recovery codes, code replay rejection,
failed-sign-in auditing, sign-out-everywhere and HSTS, plus the Communication & Media Centre: role separation,
private messaging and polling, class groups, family portal login and forced password change, student messaging
policy, call answer/decline/missed handling, meeting and live-event access, broadcast viewer restrictions, media
access by class, refused uploads and guest tokens, and JaaS token signing with fallback, plus the SS3 magazine: one
entry per pupil, SS3-only entries, public covers with private articles, family sign-in return and draft privacy, and
the writing toolbar and picture filters: HTML sanitising, range clamping, stored picture size and uncropped display,
plus branches and the image book: the published-campus directory, menu and footer links only when branches exist, the
main-campus address in the top bar, campuses on admission forms and the branch link on classes, and per-photo looks
(presets and sliders) on gallery and magazine portraits with look-name and slider sanitising), plus Cherith Connect:
the school feed with reactions, comments and shares, people search and profiles, pupil alerts, groups with linked
group chats, moderation actions and staff presence, alumni marking, joining and approval, pupil-approved alumni chat
requests, owner-gated photo posts and expiring stories, and parent self-signup with owner approval, parent-to-parent
and parent-to-pupil Brooke chats, pupil acceptance, the visitor contact page, and the duplicate-account guards with
admission-number sign-in and clearer waiting or blocked messages.

## Security
Passwords are hashed; all forms carry CSRF tokens; uploaded images are re-encoded and documents/videos limited by type and checked
for real file signatures; spreadsheet exports neutralise formula injection; formatted text is escaped; a strict
Content-Security-Policy is sent, plus HSTS once the site is served over HTTPS; login, tracking, call joins, results checks and public
forms are rate-limited per process; admin sessions end after 8 hours; admin, tracking, results and call pages are never cached or
indexed. Call
tokens are stored as fingerprints, expire, can be replaced, and the call page sends a no-referrer policy so the token is not
passed to the video provider. The first admin account can only be created from the server itself. Only set
`SCHOOL_TRUST_PROXY=1` behind a proxy you control.

Every admin can turn on **two-step sign-in** from *My security*: password, then a 6-digit code from an authenticator app (no phone
number or SMS). Ten one-time recovery codes are shown once for a lost phone; they are stored hashed and stop working when used.
The same page replaces the codes, turns two-step off (password plus a current code), signs out every other device, and shows the
last 12 sign-in events for the account. Two-step codes cannot be replayed. Sign-in timing and error messages are the same whether
or not a username exists, and every failed sign-in is written to the activity log. Backups are **not encrypted** — treat a backup
ZIP as sensitive as the live database and keep it off shared drives.

Student records are staff-only: teachers can reach only the classes and subjects assigned to them, report pages are never cached
or indexed, and changes to pupils, scores, comments and publishing are written to the activity log.

## Student portal

Pupils create their own accounts at `/student/signup` with their full school name, class and date of birth. The account stays locked to announcements and the timetable until the form teacher approves it.

1. Under **School records → Set up → Classes and subjects**, give every class a form teacher.
2. New sign-ups appear under **School records → Pupil sign-ups**. A form teacher sees only their own classes; the owner sees every class.
3. Approved pupils sign in at `/student/login` with their full name and password. If two pupils share a name, they also choose their class.

Approved pupils get announcements, their weekly timetable, class resources from the media library, a school-wide common room and private pupil chats. Private chats are visible only to the two pupils; staff are never added. Rename the portal under **Site settings → Communication & Media → Student portal name**.
