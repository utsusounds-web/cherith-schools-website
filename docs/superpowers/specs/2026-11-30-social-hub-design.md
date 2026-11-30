# Cherith Connect: Social Hub Design

**Date:** 2026-11-30
**Status:** Approved by the product owner in conversation.
**Builds on:** student portal build 1 (schema v10), comm engine (schema v6), admins/roles.

## Goal

A Facebook-standard social space for the school that a small SQLite host can run
without strain: feed, profiles, people directory, groups, notifications, messenger
with presence and typing, privacy controls, alumni, and staff moderation.

## Non-goals by default, built behind owner switches

Heavy features exist in the code but ship switched off. The owner turns each one on
from Site settings when the server has room. With everything off, the hosting budget
below holds exactly.

- Feed photos, feed video, stories, voice notes in chat and GIF lookup are all gated
  by `social_*` settings (default off). Each has its own size or duration cap and
  storage lives in the existing uploads folder with the Media Library pipeline.
- Stories expire and their files are deleted by the same request-time cleaner pattern
  used for communication history.
- GIF lookup needs a provider key in `data/school.env`; without it the feature shows
  a "not configured" note and stores nothing.
- Still never: tracking pixels, ads, algorithmic ranking, websockets, background
  workers.

## People and roles

| Who | Hub access |
|---|---|
| Pupil (`comm_accounts.role='student'`, approved) | Full hub: feed, profiles, people, groups, chat, alerts, privacy |
| Alumni (build phase 2, `role='alumni'`) | Slim hub: home, chat, people (staff/alumni/pupils with request rule), alumni group, privacy |
| Family (`role='parent'`) | Messenger only, with the new conversation features |
| Staff (`admins`) | Comm Centre chat features, privacy page, moderation desk, school feed oversight |

## Experience and visual standard

Facebook-standard three-column layout on desktop, bottom tab bar on phones.

- Top bar: school mark, search box, tab strip (Home, Classmates, Groups, Chat, Alerts),
  profile chip. Each tab carries its own hue; active tab gets a colored underline/pill.
- Left menu: feed shortcuts plus school tools (Announcements, Timetable, Resources, Settings).
- Centre: composer and post cards, or the page the tab opens. Cards are white on the
  pale page background, 16px radius, soft shadow, generous spacing.
- Right rail: Active now (presence), Birthdays this week (existing date of birth), Classmates.
- Mobile: sticky bottom bar with Home, Classmates, Groups, Chat, Alerts; composer becomes
  a floating action button on the feed.
- Colours: fixed section hues (blue, cyan, green, purple, orange, teal) mixed with white
  for pastels; school brand colours still drive buttons and the header accent.
- Typography follows the admin font setting. Icons are inline SVG, not emoji.
- Chat is a real messenger page: conversation list with avatars, unread pills, presence
  dots, and a thread pane with grouped bubbles, seen ticks, typing rows and a composer bar.

## Features

### Feed
- Text posts up to 2,000 characters, audience `school` or `class` (pupils in one class).
- Optional single Media Library link. Optional share of an earlier post (quote card).
- When the owner enables `social_feed_photos` or `social_feed_videos`, the composer also
  accepts one upload, capped by size, stored through the Media Library pipeline. While
  off, the composer offers only the library link.
- Reactions: like, love, care, haha, wow, sad, angry; one per person per post; counts and
  a "who reacted" hover list.
- Comments inline (first two) with a permalink for the full thread.
- Pin one post per feed/group (creator or staff). Report a post or comment to staff.
- Pages: 20 posts per page with a Load more link (offset, no infinite scroll machinery).

### Profiles
- Own profile: gradient cover, initials avatar (gradient by account id), bio (200 chars),
  status line (80 chars), class or alumni year, counts (posts, classmates, groups), feed.
- Other profiles: same minus privacy settings, with Message button when allowed.

### People and search
- Classmates first, then the approved school directory; search by name.
- One search page covers people, groups and post text.

### Groups
- Public open groups: cover gradient, description, members, own feed.
- Any pupil/alumni can create a group (max 200 members) and controls it: rename,
  description, remove member, close. Staff can moderate any group.
- Pupil-created groups may contain approved pupils and alumni; alumni may only be added
  to groups by staff. Staff may add anyone. Class groups in Messenger stay teacher-managed.

### Notifications
- Rows for: reaction to your post, comment on your post, mention in chat, group invite,
  chat request. Text plus URL only; seen flag; badge in the tab bar; opened rows stay
  for 30 days then are pruned on the next visit.

### Messenger (upgrade of the existing comm threads)
- Presence dot and "Active now"; typing row ("Ada is typing…"); seen ticks on your last
  message in one-to-one chats and "Seen by N" in groups.
- Reactions on messages; reply with quote; forward; edit own message (marked "edited");
  unsend own message; pin one message per thread (staff/creator); @mentions with member
  suggestions and an alert; search inside a conversation; mute a conversation.
- Group chats for pupils and alumni (max 50 members), leave, creator add/remove/rename.
- Gated extras, each behind its own owner switch: voice notes (duration and size caps),
  story-style photo/video posts that expire, and GIF lookup through a provider key in
  `data/school.env`. Off by default; nothing is stored while off.
- Pupil↔pupil, pupil↔staff, family↔staff behave as today; alumni↔pupil needs the pupil
  to accept the first message (build phase 2).

### Privacy (per account)
- Show online (default: classmates), show last seen, show read receipts, show typing,
  who can start a chat (school/classmates), who can call (school/classmates/no one).
- Visibility matrix: pupil↔pupil classmates only; staff↔staff; staff↔alumni;
  alumni↔alumni. Pupils never see alumni or staff presence; staff never see pupil presence.
  Family accounts share no presence.
- Switching online off hides typing and last seen as well.

### Staff moderation
- `/admin/social`: latest posts, reports queue, hide/delete post, hide/delete comment,
  clear report. Capability: owner and teachers (`security.can('records')`).
- `/admin/privacy`: staff presence preferences.

## Data model (schema v11)

New tables (in `schema.py`, all text/integer only):

```sql
social_groups(id, name, description, cover, join_mode='open', created_by_kind,
              created_by_id, closed=0, created)
social_group_members(group_id, member_kind, member_id, role='member', joined,
                     UNIQUE(group_id, member_kind, member_id))
social_posts(id, author_kind, author_id, body, group_id, audience='school',
             media_id, shared_post, pinned=0, hidden=0, created)
social_post_reactions(post_id, member_kind, member_id, reaction, created,
                      UNIQUE(post_id, member_kind, member_id))
social_comments(id, post_id, author_kind, author_id, body, hidden=0, created)
social_notifications(id, member_kind, member_id, kind, text, url, seen=0, created)
social_reports(id, kind='post', target_id, reporter_kind, reporter_id, reason,
               handled=0, created)
comm_reactions(id, message_id, member_kind, member_id, reaction, created,
               UNIQUE(message_id, member_kind, member_id))
comm_mentions(id, message_id, member_kind, member_id, seen=0, created,
              UNIQUE(message_id, member_kind, member_id))
social_stories(id, author_kind, author_id, media_id, caption, created, expires)
```

New columns on existing tables (ALTERs in the v11 migration, and in the CREATE TABLE
definitions for fresh installs):

- `comm_accounts`: `prefs TEXT`, `last_seen TEXT`, `bio TEXT`, `status TEXT`
- `admins`: `prefs TEXT`
- `comm_members`: `muted INTEGER NOT NULL DEFAULT 0`
- `comm_threads`: `pinned_msg INTEGER`
- `comm_messages`: `edited TEXT`, `reply_to INTEGER`

Indexes: `social_posts(hidden, group_id, created)`, `social_comments(post_id, id)`,
`social_notifications(member_kind, member_id, seen, id)`, `comm_reactions(message_id)`,
`comm_mentions(member_kind, member_id, seen)`, `social_stories(expires)`. Index creation
lives in `schema.py` only for the new tables; no index may reference an altered column
before the migration.

Owner switches (Site settings, group "School social", all default off):
`social_feed_photos`, `social_feed_videos`, `social_feed_max_mb`, `social_stories`,
`social_story_hours`, `social_voice_notes`, `social_voice_seconds`, `social_gifs`,
`social_gif_provider`. Provider API keys stay in `data/school.env`.

Schema v12 (alumni phase): `students.alumni_year TEXT`,
`comm_members.accepted INTEGER NOT NULL DEFAULT 1`.

## Presence and typing

`schoolsite/presence.py`, module-level maps, no persistence:

- `ONLINE_TTL = 90` seconds, `TYPING_TTL = 8` seconds.
- `touch(key)`, `is_online(key)`, `online_keys()`, `typing(thread_id, key, name)`,
  `typing_names(thread_id, allowed)`, `forget(key)`, `reset()` for tests.
- Keys: `account:<id>` or `staff:<id>`.
- Heartbeats: every open thread poll, the portal status poll (20s), login, and any hub
  page render. A sweep runs on access; expired entries are dropped.
- Single-process assumption is documented in the README (presence is per process).

## Routes

Shared (any signed-in portal member; membership-checked):

```
GET  /social/status              online keys visible to me + alert counts
POST /social/typing              {thread_id}            heartbeat while composing
POST /social/messages/<id>/react {reaction}
POST /social/messages/<id>/edit  {body}
POST /social/messages/<id>/unsend
POST /social/messages/<id>/pin
POST /social/threads/<id>/mute
GET  /social/search?q=           people, groups, my posts
GET  /social/post/<id>           post permalink with all comments
```

Pupil hub (pupil session):

```
GET  /student/home               feed (also supports ?offset= and ?group=)
POST /student/posts              create post
POST /student/posts/<id>/react   {reaction}
POST /student/posts/<id>/comment
POST /student/posts/<id>/delete
POST /student/posts/<id>/share
POST /student/posts/<id>/pin
POST /student/posts/<id>/report
GET  /student/u/<account_id>     profile + timeline
GET  /student/people             directory, ?q=
GET  /student/groups             my groups + suggested
GET  /student/groups/new         create
GET  /student/groups/<gid>       group home + feed
POST /student/groups/<gid>/join|leave|post|rename|remove
GET  /student/notifications
POST /student/notifications/read
GET  /student/settings           privacy form
POST /student/settings
GET  /student/chat               conversation list (redesigned)
GET  /student/chat/<tid>         messenger thread (redesigned)
```

Family and staff settings: `/family/settings`, `/admin/privacy`.
Admin moderation: `/admin/social` with hide/delete/clear actions.
Alumni phase adds `/alumni/*` mirroring the slim hub.

Existing thread polls (staff, family, pupil) gain `typing`, `online`, `seen` and
`version` fields. When `version` changes without new messages, the client refetches the
thread HTML and replaces the message list, so edits, unsends and reactions appear.

## Data and hosting budget

- Busiest write: a reaction (one row, about 50 bytes). A post with 2,000 characters is
  about 2 KB; a school year of 10,000 posts is roughly 20 MB.
- Presence/typing: zero database writes, about 100 bytes per active person in memory.
- Polls: thread 5s while visible, status 20s while a hub page is open. No new media.
- Feed queries are indexed (`social_posts`), pages of 20, no unbounded scans.

## Safeguarding rules

- Pupils and alumni never see each other's presence.
- Alumni↔pupil one-to-one chat requires pupil acceptance (phase 2); owner can disable
  alumni-to-pupil chat entirely.
- Reports reach staff; staff can hide or delete any pupil post or comment.
- No public profile discovery outside the school; the hub requires a portal session.

## Testing

- Presence TTL with an injectable clock; visibility matrix per role.
- Schema v10→v11 (and v11→v12) upgrade on a real old-shaped database.
- Feed visibility: class posts invisible to other classes; group posts members only;
  hidden posts gone; pinned first.
- Reactions toggle and counts; comments; share; report visible to staff only.
- Privacy: online hidden when off; classmates-only chat enforced server-side.
- Chat: seen ticks, edit/unsend/pin permissions, mentions create alerts, mute filters.
- Groups: creator controls, member caps, join/leave, non-members 404.
- Alumni: join validation, owner approval, request accept/decline, owner toggle.
- Full suite plus live smoke of the new pages.

## Build order

1. Schema v11, presence, privacy settings (all portals).
2. Shared social helpers, status/typing endpoints, thread poll extensions, messenger UI.
3. Hub shell, feed, composer, reactions, comments, share, report.
4. Profiles, people, search, notifications.
5. Groups.
6. Admin moderation desk and staff privacy.
7. Alumni (schema v12) and the request gate.
8. Gated heavy features: feed photo/video upload, stories with expiry, voice notes, GIF
   lookup, each with its owner switch and caps.
9. Visual polish pass, docs, full suite, live restart.
