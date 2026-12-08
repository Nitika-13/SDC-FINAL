"""OPTIONAL. Fills the counsellor profile page with MADE-UP demo details so the page looks complete in a demo.
- Only counsellors who have no profile yet are touched. Nobody's saved profile is overwritten.
- Every row is marked is_demo=1, and the counsellor's profile page shows a banner saying the details are made up.
  When the counsellor saves their own profile, the mark is removed.
- The phone numbers are obviously fake (+91 90000 000NN). Genders are assigned in a fixed rotation, NOT guessed from names.
Run from the website_backend folder, with the same environment variables as the website (MYSQL_* ...):
    python tools/add_demo_counsellor_profiles.py"""
# OPTIONAL HELPER (not part of the website). Adds clearly-marked MADE-UP profile details to counsellors that have none, only so the profile page looks complete in a demo.
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.config import Config
from app.store import CURRENT_COLLEGE, make_store

# The made-up details used in rotation: gender, designation, qualification, office, languages, about. Every 'about' says 'Demo profile'.
DEMO = [
    ("female", "Senior Counsellor", "M.A. Psychology", "Block A, Room 12", "English, Hindi", "Demo profile: enjoys helping first-year students settle in."),
    ("male", "Student Welfare Officer", "M.Sc. Counselling", "Block B, Room 4", "English, Telugu", "Demo profile: focuses on exam stress and study habits."),
    ("female", "Academic Mentor", "M.Ed.", "Library annex, Room 2", "English, Tamil, Hindi", "Demo profile: runs a weekly study circle."),
    ("male", "Career and Wellbeing Counsellor", "M.A. Social Work", "Block C, Room 7", "English, Marathi", "Demo profile: helps students plan their next steps."),
]

# Connect to the same database as the website.
store = make_store(Config())
n = 0
with store._tx() as t:
    # Find counsellors with NO profile yet (so nobody's saved profile is overwritten).
    cols = t.q("SELECT c.counsellor_pk, c.college_id FROM counsellors c LEFT JOIN counsellor_profiles p ON p.counsellor_pk=c.counsellor_pk "
               "WHERE p.counsellor_pk IS NULL ORDER BY c.college_id, c.counsellor_pk")
# Save a demo profile for each. The last argument 1 = is_demo, so the website shows a banner saying the details are made up; the phone numbers are obviously fake.
for i, c in enumerate(cols):
    g, d, q, o, lang, about = DEMO[i % len(DEMO)]
    tok = CURRENT_COLLEGE.set(c["college_id"])
    try:
        store.save_counsellor_profile(c["counsellor_pk"], {"gender": g, "phone": f"+91 90000 {i + 1:05d}", "designation": d, "qualification": q,
                                                           "office": o, "languages": lang, "about": about}, 1)
        n += 1
    finally:
        CURRENT_COLLEGE.reset(tok)
print(f"Added made-up demo profiles for {n} counsellor(s). They are marked as demo on the profile page.")
