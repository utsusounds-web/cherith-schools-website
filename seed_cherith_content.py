"""Fill this copy of the site with Cherith Schools' written content.

Run once after the site has started for the first time:

    python seed_cherith_content.py

It writes the public page text, settings, menu order and FAQ answers to
data/site.db (or the folder named by SCHOOL_DATA). It never creates or changes
admins, passwords, pupils, applications, messages or backups.

The content uses only details confirmed by the school. Anything still missing
is marked in square brackets so the school can complete it under
Content → Pages (or Settings).
"""
import os
import sqlite3
import sys
from pathlib import Path

SETTINGS = {
    "school_name": "Cherith Schools",
    "motto": "Catch Them Young",
    "founded": "2001",
    "address": "No. 14 Agric Quarters",
    "hours": "8am to 4pm, Monday to Thursday",
    "hero_title": "Welcome to Cherith Schools",
    "hero_subtitle": "Building knowledge, character and faith since 2001.",
    "stat1_value": "2001",
    "stat1_label": "Established",
    "stat2_value": "3",
    "stat2_label": "School levels",
    "stat3_value": "N1–SS3",
    "stat3_label": "Nursery to Senior Secondary",
    "stat4_value": "",
    "stat4_label": "",
    "welcome_title": "A school that builds the whole child",
    "welcome_text": (
        "Cherith Schools has been catching children young since 2001 — building strong foundations "
        "in knowledge, character and faith during the years that shape a life.\n\n"
        "From Nursery 1 to Senior Secondary, our pupils learn in an orderly, caring environment where "
        "learning is taken seriously, effort is praised, and doing the right thing matters as much as "
        "passing the test. We work closely with parents, because a child thrives when home and school "
        "pull in the same direction."
    ),
    "academic_levels": (
        "Nursery | Nursery 1 to Nursery 2 | /academics\n"
        "Primary | Primary 1 to Primary 6 | /academics\n"
        "Junior Secondary | JSS 1 to JSS 3 | /academics\n"
        "Senior Secondary | SS 1 to SS 3 | /academics"
    ),
    "difference_title": "The Cherith Difference",
    "difference_text": (
        "<p><strong>Academic excellence, moral clarity and spiritual grounding</strong> held together in one "
        "purposeful school day.</p><ul><li>High expectations, explained and upheld</li>"
        "<li>Discipline that builds self-respect</li><li>A community that knows every family</li></ul>"
    ),
    "features_title": "Why families choose us",
    "head_name": "Mrs Chinelu Adeleke",
    "head_title": "Principal",
    "head_message": (
        "Welcome to Cherith Schools. Every child who comes through our gates carries something precious: "
        "potential. Our work is to see it early, nurture it patiently and protect it carefully.\n\n"
        "We believe that a true education develops the mind, shapes the character and feeds the spirit. "
        "That is why, alongside strong teaching, we insist on honesty, respect and discipline — and why "
        "we work closely with parents at every stage of a child’s journey.\n\n"
        "Whether your child is starting in Nursery 1 or preparing for the final years of Secondary school, "
        "our promise is the same: we will catch them young, teach them well and help them grow into young "
        "people of competence and character.\n\n"
        "You are warmly invited to visit the school and see us for yourself."
    ),
    "show_cta": "1",
    "cta_title": "Begin your child’s journey with us",
    "cta_text": (
        "Start an application online in a few minutes, or speak to the school office — we will guide you "
        "through the steps and answer your questions."
    ),
    "contact_intro": (
        "Thank you for visiting our website. Whether you are asking about admissions, your child’s progress "
        "or a visit to the school, please send a message below. You can also call, use WhatsApp, or visit "
        "the office during opening hours."
    ),
    "admissions_intro": (
        "## Joining the Cherith family\n"
        "Thank you for considering Cherith Schools for your child. We welcome applications for Nursery 1 and "
        "Nursery 2, Primary 1 to Primary 6, Junior Secondary (JSS 1 to JSS 3) and Senior Secondary (SS 1 to SS 3).\n\n"
        "## How to apply\n"
        "- **Apply online.** Fill in the form below with your child’s details and your contact information.\n"
        "- **Keep your codes.** After submitting, you will receive a reference number and a private tracking "
        "code. The tracking code is shown only once, so keep it somewhere safe.\n"
        "- **Wait for the school.** We will review your application and contact you using the phone number or "
        "email you provided.\n"
        "- **Check progress.** Use the Track an application page at any time with your reference number and "
        "tracking code.\n\n"
        "## What happens next\n"
        "The school may ask for more information or invite you to discuss your child’s placement. Please "
        "contact the office if your details change.\n\n"
        "## Fees and enquiries\n"
        "Fee details for each class are available from the school office. For anything else, use the contact "
        "details on the Contact page."
    ),
    "admission_classes": "\n".join([
        "Nursery 1", "Nursery 2", "Primary 1", "Primary 2", "Primary 3", "Primary 4", "Primary 5",
        "Primary 6", "JSS 1", "JSS 2", "JSS 3", "SS 1", "SS 2", "SS 3"]),
    "admissions_next": (
        "Your application is now with the school. We will review it and contact you using the phone number or "
        "email you provided. Keep your reference number and private tracking code safe — you need both to check "
        "progress on the Track an application page. If you need an update, please contact the school office."
    ),
    "news_intro": (
        "School news and announcements appear here as they are published. For urgent matters, please contact "
        "the school office directly."
    ),
    "events_intro": (
        "Dates for the school calendar — meetings, activities and other events families should know about. "
        "Upcoming events appear first, with past events kept below."
    ),
    "gallery_intro": (
        "A window into life at Cherith Schools. Select any photograph to view it full screen."
    ),
    "staff_intro": (
        "Our teachers and staff are chosen for competence, patience and a genuine care for children. They work "
        "as one team with parents, because a child thrives when the adults around them agree."
    ),
    "faq_intro": (
        "Answers to the questions families ask most. If your question is not answered here, the school office "
        "will be glad to help — see the Contact page."
    ),
    "downloads_intro": (
        "Forms, letters and information sheets for families. Contact the school office if something you need "
        "is not here."
    ),
    "videos_intro": (
        "Watch school life in motion — messages, highlights and moments from Cherith Schools."
    ),
    "footer_text": (
        "Nursery, Primary and Secondary education built on knowledge, character and faith."
    ),
    "meta_description": (
        "Cherith Schools is a mission-based Nursery, Primary and Secondary school established in 2001, raising "
        "academically excellent, morally upright and spiritually grounded children."
    ),
}

ABOUT = """## Who we are
Cherith Schools is an educational institution established in 2001 with a commitment to giving children a strong foundation for lifelong learning, good character and responsible living.

We provide quality education at the Nursery, Primary and Secondary levels, believing that every child has unique potential that deserves to be discovered, nurtured and developed.

Education goes far beyond academic performance. While we strive for intellectual excellence, we also recognise the importance of moral discipline, positive values, spiritual awareness and personal development.

Guided by our motto, **Catch Them Young**, we believe that childhood is the crucial stage that shapes the attitudes, values and character a person carries for life. We therefore create an environment where children are encouraged to learn, grow, discover their abilities, respect others and develop a strong sense of responsibility.

**We don’t just prepare children for examinations; we prepare them for life.**

## Our vision
To raise academically excellent, morally upright and spiritually grounded children.

## Our mission
To provide quality education that nurtures intellectual ability, develops good character, encourages spiritual growth, and equips every child with the knowledge, discipline and values needed to fulfil their potential.

## Our motto
**Catch Them Young** — building the right foundation today for a brighter tomorrow.

## Our educational philosophy
We believe that every child deserves an education that develops more than intelligence. Our philosophy rests on three pillars.

### 1. Academic excellence
We provide quality education that develops knowledge, creativity, confidence, critical thinking and the intellectual abilities of every child.

### 2. Moral development
Good character is an essential part of true education. We encourage honesty, respect, discipline, kindness, integrity and responsibility in our pupils and students.

### 3. Spiritual growth
As a mission-based school, we recognise the importance of spiritual development and seek to nurture Christian values, faith, godly principles and spiritual awareness in the lives of our children.

## Our commitment
We are committed to nurturing children who are prepared not only for academic success but also for the responsibilities and opportunities of life. The lessons, values and experiences children receive today help shape the leaders, professionals, parents and responsible citizens they become tomorrow.

**Cherith Schools — catch them young, build them for the future.**"""

ACADEMICS = """## Learning that builds the whole child
At Cherith Schools, academic work is taken seriously — but it is never the whole picture. From the first day of Nursery to the final year of Secondary school, our teaching aims at three things at once: a strong mind, a good character and a grounded spirit.

## Nursery 1 and Nursery 2
The early years are where confidence begins. Our Nursery classes give young children a warm, orderly start: listening and speaking, early reading and number work, songs, play and the simple routines of sharing, waiting and trying again. Children are encouraged to be curious and to enjoy learning before they are asked to perform.

## Primary 1 to Primary 6
In the Primary school, pupils build the foundations that carry them through secondary education: fluent reading, clear writing, confident number work and the habit of asking good questions. Teachers explain carefully, practise patiently and give regular feedback, so that gaps are noticed early and progress is steady.

## Junior Secondary: JSS 1 to JSS 3
Junior Secondary widens the curriculum and the child’s independence. Pupils learn to organise their work, study with purpose and take responsibility for their own progress, while subject teaching gives them a broad base for the choices ahead.

## Senior Secondary: SS 1 to SS 3
In the Senior Secondary school, pupils are treated as young adults. The work becomes deeper and more demanding, and the expectation rises: manage your time well, think independently and finish what you begin. Our aim is that every leaver moves on with results they can be proud of and habits that will serve them for life.

## How we teach
- **Clear teaching.** Lessons are explained step by step, with time for questions.
- **Regular practice.** Pupils practise what they have learned until it is secure.
- **Honest feedback.** Marking and reports tell families plainly how a child is doing and what to work on next.
- **Character alongside academics.** Respect, honesty, discipline and responsibility are taught and expected every day.

## How families follow progress
Teachers record attendance and assessment marks through the school’s records system. Each pupil receives a termly report card showing marks, grades, class position and attendance. After a term’s results are published, families can check the report card online from the **Check results** link in the footer, using the pupil’s admission number and date of birth.

## Choosing the right class
Not sure where your child should start? The school office will advise on placement and explain what is needed for entry. See the **Admissions** page for how to apply."""

FACILITIES = """## Our learning environment
Children learn best in surroundings that are calm, orderly and cared for. At Cherith Schools, the school day is built around clear routines and respectful relationships, so that every child knows what is expected and feels safe enough to take part.

This page is being completed. The school office can answer specific questions in the meantime, and confirmed details will be added here as they are provided.

### Classrooms
[INSERT A SHORT DESCRIPTION OF THE CLASSROOMS — FOR EXAMPLE HOW THEY ARE ARRANGED AND HOW MANY PUPILS THEY HOLD.]

### Early years rooms
[INSERT A SHORT DESCRIPTION OF THE NURSERY 1 AND NURSERY 2 LEARNING SPACES.]

### Outdoor and play areas
[INSERT A SHORT DESCRIPTION OF THE PLAYGROUND AND OUTDOOR SPACES.]

### Library and reading
[INSERT A SHORT DESCRIPTION OF ANY LIBRARY, READING CORNER OR BOOK COLLECTION.]

### Safety and supervision
[INSERT A SHORT DESCRIPTION OF HOW PUPILS ARE SUPERVISED AND KEPT SAFE ON SITE.]

If you would like to know more about our learning spaces, please contact the school office using the details on the Contact page."""

FEATURES = [
    ("Academic excellence",
     "High expectations, clear teaching and regular feedback help every pupil build strong foundations and steadily improve."),
    ("Character and discipline",
     "Honesty, respect, responsibility and self-control are taught, modelled and expected every day — in class and beyond."),
    ("Spiritual grounding",
     "As a mission-based school, we nurture faith and godly values alongside academic work."),
    ("Nursery to Senior Secondary",
     "One continuous journey from Nursery 1 through Primary and Secondary to SS 3, with the same care at every stage."),
]

NEWS_POST = (
    "Welcome to our new website",
    "Our website has a new look — with online applications, school news, the gallery and published results all in one place.",
    """We are pleased to welcome families, pupils and friends of Cherith Schools to our new website.

From here you can:
- apply for admission online and track your application with your private code
- read the latest school news and events
- browse photographs from school life
- find the school’s address, phone numbers and office hours
- check a published report card using the pupil’s admission number and date of birth

Our motto, **Catch Them Young**, reminds us that the early years shape a life. We hope this site helps you see who we are and how we work with families.

Thank you for visiting — and welcome to the Cherith family.""",
)

FAQS = [
    ("Which classes does Cherith Schools offer?",
     "We offer Nursery 1 and Nursery 2, Primary 1 to Primary 6, Junior Secondary (JSS 1 to JSS 3) and Senior Secondary (SS 1 to SS 3)."),
    ("How do I apply for admission?",
     "Complete the online form on the Admissions page. After submitting, you will receive a reference number and a private tracking code. The school reviews every application and contacts the family using the details provided."),
    ("How can I check my application?",
     "Open the Track an application page and enter your reference number and private tracking code. You will see your current status and any update the school has chosen to share. Keep the code private, because anyone who has it can view those updates."),
    ("I have lost my tracking code. What should I do?",
     "Contact the school office. After confirming who you are, staff can issue a new code for your application. For your protection, a code is never read out without verification."),
    ("What documents will I need?",
     "The school office will tell you exactly what to bring for your child’s class. Please contact them before your visit so that you can come prepared."),
    ("What are the school fees?",
     "Fees are set for each class and term. Please contact the school office for the current fee schedule for your child’s class."),
    ("What are the office hours?",
     "The office is open from 8am to 4pm, Monday to Thursday. Please contact the school about Friday arrangements and public holidays."),
    ("Can I check my child’s results online?",
     "Yes. After a term’s results have been published, open Check results from the footer and enter your child’s admission number and date of birth. Only published report cards are shown."),
    ("Where is the school?",
     "Our address, phone numbers and email are on the Contact page. Please call the office if you need directions."),
    ("What is the school’s motto and vision?",
     "Our motto is Catch Them Young. Our vision is to raise academically excellent, morally upright and spiritually grounded children."),
]

MENU = [
    ("/", "Home", 1, 1),
    ("/about", "About", 2, 1),
    ("/academics", "Academics", 3, 1),
    ("/admissions", "Admissions", 4, 1),
    ("/news", "News", 5, 1),
    ("/events", "Events", 6, 1),
    ("/gallery", "Gallery", 7, 1),
    ("/staff", "Staff", 8, 1),
    ("/p/facilities", "Facilities", 9, 1),
    ("/faq", "FAQ", 10, 1),
    ("/contact", "Contact", 11, 1),
    ("/downloads", "Downloads", 12, 0),
]


def main():
    root = Path(__file__).resolve().parent
    data = Path(os.environ.get("SCHOOL_DATA") or root / "data")
    target = data / "site.db"
    if not target.exists():
        sys.exit(f"No database at {target}. Start the site once (python run.py), then run this again.")
    c = sqlite3.connect(target)
    try:
        with c:
            for key, value in SETTINGS.items():
                c.execute("INSERT INTO settings(key, value) VALUES(?, ?) "
                          "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
            for slug, title, body in (("about", "About us", ABOUT), ("academics", "Academics", ACADEMICS)):
                c.execute("UPDATE pages SET body=?, published=1 WHERE slug=?", (body, slug))
            c.execute("INSERT INTO pages(slug, title, body, published, builtin) VALUES('facilities','Facilities',?,1,0) "
                      "ON CONFLICT(slug) DO UPDATE SET body=excluded.body, published=1", (FACILITIES,))
            for url, label, sort, visible in MENU:
                if c.execute("SELECT 1 FROM menu_items WHERE url=?", (url,)).fetchone():
                    c.execute("UPDATE menu_items SET label=?, sort=?, visible=? WHERE url=?",
                              (label, sort, visible, url))
                else:
                    c.execute("INSERT INTO menu_items(label, url, sort, visible) VALUES(?,?,?,?)",
                              (label, url, sort, visible))
            for i, (title, text) in enumerate(FEATURES, 1):
                if c.execute("SELECT 1 FROM features WHERE title=?", (title,)).fetchone():
                    c.execute("UPDATE features SET text=?, sort=? WHERE title=?", (text, i, title))
                else:
                    c.execute("INSERT INTO features(icon, title, text, sort) VALUES('',?,?,?)", (title, text, i))
            for i, (question, answer) in enumerate(FAQS, 1):
                if c.execute("SELECT 1 FROM faqs WHERE question=?", (question,)).fetchone():
                    c.execute("UPDATE faqs SET answer=?, sort=?, published=1 WHERE question=?",
                              (answer, i, question))
                else:
                    c.execute("INSERT INTO faqs(question, answer, sort, published) VALUES(?,?,?,1)",
                              (question, answer, i))
            title, summary, body = NEWS_POST
            if c.execute("SELECT 1 FROM news WHERE title=?", (title,)).fetchone():
                c.execute("UPDATE news SET summary=?, body=?, published=1 WHERE title=?", (summary, body, title))
            else:
                c.execute("INSERT INTO news(title, summary, body, published) VALUES(?,?,?,1)", (title, summary, body))
    finally:
        c.close()
    print(f"Content written to {target}.")
    print(f"  settings: {len(SETTINGS)}, pages: 3, menu links: {len(MENU)}, feature cards: {len(FEATURES)}, FAQs: {len(FAQS)}, news: 1")


if __name__ == "__main__":
    main()
