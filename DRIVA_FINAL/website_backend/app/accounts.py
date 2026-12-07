"""Accounts: sign up, sign in, who am I, and the one-time college setup (onboarding).

- Passwords are stored only as bcrypt hashes. The password itself is never saved or logged.
- A session is a random token. The browser gets it in an httpOnly cookie; the database keeps only its SHA-256 hash.
- The college of a request always comes from the session, never from anything the browser sends.
- Onboarding writes the college, students and counsellors in ONE database transaction. The admin's
  onboarded flag is part of the same transaction, so it can only become true if everything was saved."""
import hashlib
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone

from . import onboarding
from .service import Fail
from .store import CURRENT_COLLEGE, Conflict

EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
MIN_PW, MAX_PW_BYTES = 8, 72          # bcrypt only reads the first 72 bytes, so longer passwords are refused, not cut
FAIL_LIMIT, FAIL_WINDOW = 10, 15 * 60


def now():
    return datetime.now(timezone.utc)


def aware(d):
    return d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)


class BcryptHasher:
    """The real password hasher. bcrypt is imported when first used, so tests can run with a stand-in."""
    def __init__(self, rounds=12):
        self.rounds = rounds

    def hash(self, password):
        import bcrypt
        return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(self.rounds)).decode("ascii")

    def verify(self, password, hashed):
        import bcrypt
        try:
            return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("ascii"))
        except (ValueError, TypeError):
            return False


class Limiter:
    """Slows down password guessing: too many wrong sign-ins for one email from one place -> wait. Per server process."""
    def __init__(self, limit=FAIL_LIMIT, window=FAIL_WINDOW, clock=time.time):
        self.limit, self.window, self.clock, self.hits, self.lock = limit, window, clock, {}, threading.Lock()

    def _recent(self, key):
        t = self.clock()
        v = [x for x in self.hits.get(key, []) if t - x < self.window]
        self.hits[key] = v
        return v

    def blocked(self, key):
        with self.lock:
            return len(self._recent(key)) >= self.limit

    def fail(self, key):
        with self.lock:
            self._recent(key).append(self.clock())

    def clear(self, key):
        with self.lock:
            self.hits.pop(key, None)


def norm_email(v):
    return v.strip().lower() if isinstance(v, str) else ""


def token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class Accounts:
    def __init__(self, cfg, store, hasher=None, limiter=None):
        self.cfg, self.db = cfg, store
        self.hasher = hasher or BcryptHasher()
        self.limiter = limiter or Limiter()
        self._dummy = None

    # ------------------------------------------------------------------ sessions
    def _dummy_hash(self):
        if self._dummy is None:       # lets a wrong email take as long as a wrong password
            self._dummy = self.hasher.hash(secrets.token_urlsafe(12))
        return self._dummy

    def _start_session(self, ctx, admin):
        token = secrets.token_urlsafe(32)
        self.db.add_session(token_hash(token), admin["admin_id"], now() + timedelta(days=self.cfg.session_days))
        ctx.set_cookie = {"value": token, "max_age": self.cfg.session_days * 86400}

    def resolve(self, token):
        """The admin behind a session cookie, or None."""
        if not token or not isinstance(token, str) or len(token) > 200:
            return None
        return self.db.admin_for_session(token_hash(token))

    # ------------------------------------------------------------------ endpoints
    def signup(self, ctx):
        b = ctx.body if isinstance(ctx.body, dict) else {}
        email, pw = norm_email(b.get("email")), b.get("password")
        if not email or len(email) > 254 or not EMAIL.match(email):
            raise Fail(400, "Please enter a valid email address.")
        if not isinstance(pw, str) or len(pw) < MIN_PW:
            raise Fail(400, f"Password must be at least {MIN_PW} characters.")
        if len(pw.encode("utf-8")) > MAX_PW_BYTES:
            raise Fail(400, f"Password must be at most {MAX_PW_BYTES} bytes (about {MAX_PW_BYTES} letters).")
        taken = Fail(409, "An account with this email already exists. Please sign in.")
        if self.db.admin_by_email(email):
            raise taken
        admin = {"admin_id": "ADM-" + secrets.token_hex(6).upper(), "email": b["email"].strip(), "email_lower": email,
                 "password_hash": self.hasher.hash(pw), "college_id": "COL-" + secrets.token_hex(5).upper()}
        try:
            self.db.create_admin(admin)
        except Conflict:                          # the UNIQUE rule caught two sign-ups with the same email at once
            raise taken
        self._start_session(ctx, admin)
        return 201, {"email": admin["email"], "onboarded": False}

    def login(self, ctx):
        b = ctx.body if isinstance(ctx.body, dict) else {}
        email, pw = norm_email(b.get("email")), b.get("password")
        if not email or not isinstance(pw, str) or not pw:
            raise Fail(400, "Please enter your email and password.")
        key = (ctx.ip, email)
        if self.limiter.blocked(key):
            raise Fail(429, "Too many unsuccessful attempts. Please wait a few minutes and try again.")
        admin = self.db.admin_by_email(email)
        ok = self.hasher.verify(pw[:200], admin["password_hash"] if admin else self._dummy_hash())
        if not (admin and ok):
            self.limiter.fail(key)
            raise Fail(401, "Incorrect email or password.")
        self.limiter.clear(key)
        self._start_session(ctx, admin)
        return 200, {"email": admin["email"], "onboarded": bool(admin.get("onboarded"))}

    def logout(self, ctx):
        """End this admin's sessions and clear the cookie. (Signing out signs the admin out everywhere.)"""
        self.db.expire_sessions_of(ctx.admin["admin_id"])
        ctx.set_cookie = {"value": "", "max_age": 0}
        return 200, {"signed_out": True}

    def me(self, ctx):
        return 200, {"email": ctx.admin["email"], "onboarded": bool(ctx.admin.get("onboarded"))}

    # ------------------------------------------------------------------ onboarding
    def onboard(self, ctx):
        admin = ctx.admin
        if admin.get("onboarded"):
            raise Fail(409, "This college has already been set up.")
        problems, clean = onboarding.validate(ctx.body)
        if clean and clean["students"]:
            self._other_college_emails(clean["students"], admin["college_id"], problems)
        if problems:
            raise Fail(400, "Some of your details need fixing. Nothing was saved.", errors=problems.items)
        c = clean["college"]
        college = {"name": c["name"], "year": c["year"], "state": c["state"], "days": c["days"], "start": c["start"], "end": c["end"], "branches": c["branches"]}
        students = []
        for s in clean["students"]:
            students.append({"student_id": s["id"], "name": s["name"], "email": s["email"], "branch": s["branch"], "section": s["section"],
                             "semesters": s["sems"], "age_at_enrollment": s["age"], "gender": s["gender"], "hostel": s["hostel"],
                             "first_generation": s["firstGen"], "scholarship": s["scholarship"], "fee_status": s["fee"],
                             "previous_qualification_percent": s["prevQ"], "admission_percent": s["adm"],
                             "failed_subjects": s["failedSubjects"] or None})
        counsellors = []
        for k in clean["counsellors"]:
            a, b = k["hours"].split("-")
            counsellors.append({"id": k["id"], "name": k["name"], "email": k["email"], "dept": k["dept"], "max": k["max"],
                                "days": k["workingDays"], "start": a, "end": b, "status": k["status"]})
        tok = CURRENT_COLLEGE.set(admin["college_id"])       # every save below belongs to this admin's college only
        try:
            self.db.onboard(admin["admin_id"], college, students, counsellors)
        except Conflict as e:
            raise Fail(409, e.message)
        finally:
            CURRENT_COLLEGE.reset(tok)
        return 200, {"onboarded": True, "students": len(students), "counsellors": len(counsellors)}

    def _other_college_emails(self, students, college_id, problems):
        want = {}
        for s in students:
            if s.get("email") and onboarding.EMAIL.match(s["email"]):
                want.setdefault(s["email"].lower(), []).append(s["_row"])
        for e in sorted(self.db.emails_used_by_other_colleges(want, college_id)):
            for row in want[e]:
                problems.add("students", "Email already registered to another college.", row, "email")
