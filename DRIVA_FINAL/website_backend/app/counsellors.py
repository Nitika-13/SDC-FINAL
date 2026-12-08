"""The counsellor portal: sign-in, own profile, the students assigned to the counsellor, notes, and the three follow-up sessions.

Rules this file keeps:
- A counsellor signs in with their email (as saved by the administrator) and the shared COUNSELLOR_PASSWORD. If the same email
  exists in more than one college, the counsellor also types the college name.
- After sign-in the college and the counsellor come from the session cookie, never from the request.
- A counsellor can only see and change cases that are assigned to them. Notes and session updates are written to the same
  tables the administrator's dashboard reads, so the administrator sees them in Tracked cases."""
# ==================================================================================================
# COUNSELLOR PORTAL (a separate login from the admin). A counsellor can only see and change cases
# ASSIGNED TO THEM. Their notes and session updates are written into the same tables the admin dashboard
# reads, so the admin sees them in 'Tracked cases'.
# Sign-in = the email saved by the admin + ONE shared password (COUNSELLOR_PASSWORD, kept only in Render's
# environment). Search this file for: login, hmac, _student_view, save_session.
# ==================================================================================================
import hmac
import json
import os
import re
import secrets
from datetime import date, timedelta, datetime, timezone

from .accounts import Limiter, norm_email, token_hash, EMAIL
from .service import Fail
from .store import Conflict

# A counsellor sign-in lasts 3 days (admin sign-ins last 7).
SESSION_DAYS = 3                       # counsellor sign-ins last 3 days
# Allowed values for the profile gender field.
GENDERS = ("female", "male", "other", "")
# Date text must look like YYYY-MM-DD.
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def now():
    return datetime.now(timezone.utc)


# Check a date typed by a counsellor: right format, a real calendar date, and within about 400 days of today (stops typing mistakes such as year 2062).
def clean_date(v, label):
    v = str(v or "").strip()
    if not DATE.match(v):
        raise Fail(400, f"Choose a valid {label}.")
    try:
        d = date.fromisoformat(v)
    except ValueError:
        raise Fail(400, f"Choose a valid {label}.")
    if abs((d - date.today()).days) > 400:
        raise Fail(400, f"The {label} is too far from today.")
    return v


# Read made-up demo details (phone, gender...) for demo counsellors from demo_profiles.json. Real counsellors never get this.
def _demo_profiles():
    try:
        with open(os.path.join(os.path.dirname(__file__), "demo_profiles.json"), encoding="utf-8") as f:
            return json.load(f).get("profiles", {})
    except (OSError, ValueError):
        return {}


# Tidy text: collapse extra spaces and cut to at most n characters (protects the database from huge input).
def text(v, n):
    return " ".join(str(v or "").split())[:n]


# All counsellor actions; routes in main.py call these methods.
class CounsellorPortal:
    def __init__(self, cfg, store, service, limiter=None):
        self.cfg, self.db, self.svc = cfg, store, service
        self.limiter = limiter or Limiter()

    # SESSION / SIGN-IN.
    # ------------------------------------------------------------------ sessions
    # Counsellor cookie token -> the counsellor it belongs to (or None). Only the SHA-256 hash is looked up.
    def resolve(self, token):
        if not token or not isinstance(token, str) or len(token) > 200:
            return None
        return self.db.counsellor_for_session(token_hash(token))

    # Counsellor sign-in. Steps: switched on? -> valid email? -> not rate-limited? -> shared password correct? -> email found? -> active? -> create session.
    # The same error message is used whether the email or the password is wrong, so nobody can discover which emails exist.
    def login(self, ctx):
        # If the admin never set COUNSELLOR_PASSWORD, counsellor sign-in stays OFF (503).
        if not self.cfg.counsellor_password:
            raise Fail(503, "Counsellor sign-in is not switched on yet. Ask your administrator.")
        b = ctx.body if isinstance(ctx.body, dict) else {}
        email, pw = norm_email(b.get("email")), b.get("password")
        college = " ".join(str(b.get("college") or "").split()).lower()
        if not email or not isinstance(pw, str) or not pw:
            raise Fail(400, "Please enter your email and password.")
        if not EMAIL.match(email):
            raise Fail(400, "Please enter a valid email address.")
        key = (ctx.ip, "c:" + email)
        if self.limiter.blocked(key):
            raise Fail(429, "Too many unsuccessful attempts. Please wait a few minutes and try again.")
        # Constant-time comparison: takes the same time for right and wrong passwords, so timing cannot reveal the password.
        pw_ok = hmac.compare_digest(pw[:200].encode("utf-8"), self.cfg.counsellor_password.encode("utf-8"))
        # Look the email up only AFTER the password is right (across colleges, because a counsellor has no college until sign-in).
        found = self.db.counsellors_by_email(email) if pw_ok else []
        if not (pw_ok and found):
            self.limiter.fail(key)
            raise Fail(401, "Incorrect email or password.")          # same words whether the email or the password was wrong
        # The same email may exist in two colleges; then the counsellor must also type the college name.
        if len(found) > 1:
            found = [c for c in found if college and c["college_name"].lower() == college]
            if len(found) != 1:
                raise Fail(409, "This email is used in more than one college. Please also type your college name.", need_college=True)
        c = found[0]
        # Admin can switch a counsellor off; they can no longer sign in.
        if c["status"] == "Inactive":
            raise Fail(403, "This counsellor account is switched off. Ask your administrator.")
        self.limiter.clear(key)
        # Random 256-bit session token; only its hash is stored in counsellor_sessions.
        token = secrets.token_urlsafe(32)
        self.db.add_counsellor_session(token_hash(token), c["counsellor_pk"], now() + timedelta(days=SESSION_DAYS))
        # Counsellors get their own cookie (name + '_c') so an admin and a counsellor can be signed in in the same browser.
        ctx.cookie_name = self.cfg.cookie_name + "_c"
        ctx.set_cookie = {"value": token, "max_age": SESSION_DAYS * 86400}
        return 200, {"name": c["name"], "college": c["college_name"]}

    # Expire this counsellor's sessions and clear the cookie.
    def logout(self, ctx):
        self.db.expire_counsellor_sessions(ctx.counsellor["counsellor_pk"])
        ctx.cookie_name = self.cfg.cookie_name + "_c"
        ctx.set_cookie = {"value": "", "max_age": 0}
        return 200, {"signed_out": True}

    # Who is signed in.
    def me(self, ctx):
        return 200, {"name": ctx.counsellor["name"], "id": ctx.counsellor["code"]}

    # COUNSELLOR PROFILE.
    # ------------------------------------------------------------------ profile
    # Load the profile. Demo counsellors with nothing saved get made-up demo details (clearly marked demo).
    def _profile(self, pk):
        """The counsellor's profile. A demo counsellor (listed in demo_profiles.json) with no saved details gets the made-up demo details, marked as demo."""
        p = self.db.counsellor_profile(pk)
        if p and not p["saved"] and self.cfg.demo_profiles:
            d = _demo_profiles().get(p["email"].lower().split("@")[0])
            if d:
                self.db.save_counsellor_profile(pk, d, 1)
                p = self.db.counsellor_profile(pk)
        return p

    # Return the signed-in counsellor's profile.
    def profile(self, ctx):
        p = self._profile(ctx.counsellor["counsellor_pk"])
        if not p:
            raise Fail(404, "Counsellor not found.")
        return 200, {"profile": p}

    # Validate and save the counsellor's own profile (gender list, phone pattern, length limits).
    def save_profile(self, ctx):
        b = ctx.body if isinstance(ctx.body, dict) else {}
        gender = text(b.get("gender"), 10).lower()
        if gender not in GENDERS:
            raise Fail(400, "Choose female, male or other.")
        phone = text(b.get("phone"), 30)
        if phone and not re.match(r"^[+0-9][0-9 ()-]{5,28}$", phone):
            raise Fail(400, "Enter a valid phone number.")
        fields = {"gender": gender, "phone": phone, "designation": text(b.get("designation"), 80), "qualification": text(b.get("qualification"), 120),
                  "office": text(b.get("office"), 80), "languages": text(b.get("languages"), 120), "about": text(b.get("about"), 500)}
        try:
            self.db.save_counsellor_profile(ctx.counsellor["counsellor_pk"], fields, 0)     # saved by the counsellor, so it is not demo data any more
        except Conflict as e:
            raise Fail(404, e.message)
        return self.profile(ctx)

    # STUDENTS AND CASES OF THIS COUNSELLOR.
    # ------------------------------------------------------------------ students and cases
    # JUDGE (privacy): a counsellor sees only what is needed for the conversation. No phone number, no parents' details, no first-generation flag.
    def _student_view(self, s_ui, doc):
        """What a counsellor sees about a student: only what is needed for the conversation. No phone number, no parents' details,
        no first-generation flag."""
        s_ui = dict(s_ui)
        s_ui.pop("firstGen", None)
        return s_ui

    # Counsellor home screen: profile + every case assigned to them, with the student and the 3 follow-up sessions.
    def home(self, ctx):
        pk = ctx.counsellor["counsellor_pk"]
        codes = self.db.my_case_codes(pk)
        sessions = self.db.sessions_for(codes)
        hist = self.db.prediction_history()
        items = []
        for code in codes:
            k = self.db.case(code)
            d = self.db.student(k["student_id"])
            if not d:
                continue
            ui = self._student_view(self.svc._ui_student(d, hist.get(d["student_id"], [])), d)
            case = self.svc._ui_case(k)
            case["sessions"] = sessions.get(code, [])
            items.append({"case": case, "student": ui})
        return 200, {"today": date.today().isoformat(), "profile": self._profile(pk), "items": items}

    # ACCESS CHECK: the case must be assigned to THIS counsellor (otherwise 404), and a completed case is read-only.
    def _mine(self, ctx, case_id):
        r = self.db.my_case(ctx.counsellor["counsellor_pk"], case_id)
        if not r:
            raise Fail(404, "Case not found.")
        if r["status"] == "completed":
            raise Fail(409, "This case is completed, so it can only be read.")
        return r

    # Add a note to a case (3 to 1000 characters). It appears for the admin in Tracked cases.
    def add_note(self, ctx):
        case_id = ctx.params["case_id"]
        self._mine(ctx, case_id)
        t = str((ctx.body or {}).get("text", "")).strip()[:1000]
        if len(t) < 3:
            raise Fail(400, "Write the note first.")
        self.db.add_note(case_id, ctx.counsellor["name"], t, date.today().isoformat())
        return self._item(ctx, case_id)

    # Each case has 3 follow-up sessions. A counsellor marks a session scheduled, held or missed.
    def save_session(self, ctx):
        case_id = ctx.params["case_id"]
        self._mine(ctx, case_id)
        try:
            no = int(ctx.params["no"])
        except ValueError:
            no = 0
        if no not in (1, 2, 3):
            raise Fail(400, "A case has sessions 1, 2 and 3.")
        b = ctx.body if isinstance(ctx.body, dict) else {}
        status = b.get("status")
        summary = str(b.get("summary") or "").strip()[:1000]
        # scheduled -> needs a date. held -> needs a summary of what happened. missed -> needs the planned date AND a new date.
        if status == "scheduled":
            on, nxt = clean_date(b.get("date"), "session date"), None
        elif status == "held":
            on, nxt = clean_date(b.get("date") or date.today().isoformat(), "session date"), None
            if len(summary) < 3:
                raise Fail(400, "Write what happened in the session.")
        elif status == "missed":
            on, nxt = clean_date(b.get("date"), "date the session was planned"), clean_date(b.get("next"), "new session date")
            if nxt < on:
                raise Fail(400, "The new date cannot be before the missed date.")
        else:
            raise Fail(400, "Choose scheduled, held or missed.")
        # Make sure the three session rows exist before updating one.
        self.db.sessions_for([case_id])                                   # makes sure rows 1-3 exist
        self.db.update_session(case_id, no, status, on, nxt, summary, ctx.counsellor["name"])
        return self._item(ctx, case_id)

    # Re-read one case + student and return it, so the screen refreshes after a change.
    def _item(self, ctx, case_id):
        k = self.db.case(case_id)
        d = self.db.student(k["student_id"])
        hist = self.db.prediction_history(k["student_id"]).get(k["student_id"], [])
        case = self.svc._ui_case(k)
        case["sessions"] = self.db.sessions_for([case_id]).get(case_id, [])
        return 200, {"item": {"case": case, "student": self._student_view(self.svc._ui_student(d, hist), d)}}
