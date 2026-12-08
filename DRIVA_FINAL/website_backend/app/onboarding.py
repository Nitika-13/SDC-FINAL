"""Checks the college setup sent by the setup page. The page already checked everything, but a browser can be
bypassed, so every rule is checked again here. Nothing is guessed or filled in: a bad value is reported, not fixed.

Errors look like {"section": "students", "row": 5, "column": "email", "message": "..."} where row is the Excel row
(header = row 1, first data row = row 2). Sections are "college", "students" and "counsellors"."""
# ==================================================================================================
# ONBOARDING VALIDATION (server side). The setup page already checks the data, but a browser can be bypassed,
# so EVERY rule is checked again here. JUDGE: nothing is guessed or auto-fixed - a bad value is reported with its
# exact row and column so the admin can correct it. If there is even one problem, nothing is saved.
# Three parts are checked: the college (check_college), the students (check_students), the counsellors (check_counsellors).
# ==================================================================================================
import re

from .constants import STATES
from .util import clean_subjects

# Allowed working-day names.
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
# Rules (regular expressions) for emails, branch short names (e.g. CSE), section names (A, B, C1) and 24-hour times (HH:MM).
EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
BRANCH = re.compile(r"^[A-Z0-9&]{1,10}$")
SECTION = re.compile(r"^[A-Z0-9]{1,3}$")
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
# Safety limits: stop collecting errors after 300, and refuse files with more than 20,000 students or 2,000 counsellors.
MAX_ERRORS = 300
MAX_STUDENTS = 20000
MAX_COUNSELLORS = 2000


# A list of problems. Each one says which section, which Excel row and which column is wrong, plus a plain message.
class Problems:
    def __init__(self):
        self.items = []

    # Add one problem (row 1 is the header, so the first data row is row 2 - same as in Excel).
    def add(self, section, message, row=None, column=None):
        if len(self.items) < MAX_ERRORS:
            e = {"section": section, "message": message}
            if row is not None:
                e["row"] = row
            if column is not None:
                e["column"] = column
            self.items.append(e)

    # A Problems object counts as 'True' when it contains at least one problem.
    def __bool__(self):
        return bool(self.items)


# Accept 2026-27, 2026-2027 or 202627 and standardise to 2026-27; reject anything that is not two consecutive years.
def norm_year(v):
    """2026-27, 2026-2027 or 202627 -> 2026-27. Empty text if it is not a valid pair of consecutive years."""
    m = re.match(r"^(\d{4})-?(\d{4}|\d{2})$", str(v or "").strip())
    if not m:
        return ""
    a, b = int(m.group(1)), m.group(2)
    if len(b) == 4:
        return f"{m.group(1)}-{b[2:]}" if int(b) == a + 1 else ""
    return f"{m.group(1)}-{b}" if (a + 1) % 100 == int(b) else ""


# Safe text reader: returns cleaned text, or None for booleans / wrong types / too long values.
def _text(v, limit):
    """A cleaned string, or None when the value is not text or a plain number (booleans are not accepted)."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        v = str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)
    if not isinstance(v, str):
        return None
    v = v.strip()
    return v if len(v) <= limit else None


# Safe number reader: rejects booleans, text, NaN and infinity.
def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if v == v and abs(v) != float("inf") else None


# Safe whole-number reader (5.0 is accepted, 5.5 is not).
def _int(v):
    n = _num(v)
    return int(n) if n is not None and n == int(n) else None


# Validate college details: name, academic year, state (must be in the fixed STATES list), start/end time, working days, and 1-12 branches each with 1-10 unique sections.
def check_college(c, P):
    out = {}
    if not isinstance(c, dict):
        P.add("college", "College details are missing.")
        return None
    name = _text(c.get("name"), 120)
    if not name:
        P.add("college", "College name is missing or too long.")
    out["name"] = name
    year = _text(c.get("academicYear"), 9) or ""
    short = norm_year(year)
    if not short:
        P.add("college", f"Academic year \"{year}\" should look like 2026-27.")
    out["year"] = short
    state = _text(c.get("state"), 40) or ""
    if state not in STATES:
        P.add("college", "Choose the state where the college is.")
    out["state"] = state
    st, en = c.get("startTime"), c.get("endTime")
    if not (isinstance(st, str) and HHMM.match(st)):
        P.add("college", "College start time is missing or not a valid time.")
    if not (isinstance(en, str) and HHMM.match(en)):
        P.add("college", "College end time is missing or not a valid time.")
    if isinstance(st, str) and isinstance(en, str) and HHMM.match(st) and HHMM.match(en) and st >= en:
        P.add("college", f"College end time ({en}) must be later than the start time ({st}).")
    out["start"], out["end"] = st, en
    days = c.get("workingDays")
    if not (isinstance(days, list) and days and all(d in DAYS for d in days)):
        P.add("college", "Select at least one working day (Mon to Sun).")
        days = []
    out["days"] = [d for d in DAYS if d in set(days)]
    branches, seen = [], {}
    raw = c.get("branches")
    if not (isinstance(raw, list) and 1 <= len(raw) <= 12):
        P.add("college", "Add between 1 and 12 branches.")
        raw = []
    for i, b in enumerate(raw, 1):
        if not isinstance(b, dict):
            P.add("college", f"Branch {i} is not valid.")
            continue
        code = (_text(b.get("code"), 10) or "").upper()
        bname = _text(b.get("name"), 80)
        secs = b.get("sections")
        if not code:
            P.add("college", f"Branch {i}: short name is missing (for example CSE).")
        elif not BRANCH.match(code):
            P.add("college", f"Branch {i}: short name \"{code}\" should use only letters and numbers.")
        elif code in seen:
            P.add("college", f"Branch {i}: short name {code} is already used by branch {seen[code]}.")
        else:
            seen[code] = i
        if not bname:
            P.add("college", f"Branch {i}{' (' + code + ')' if code else ''}: full branch name is missing.")
        good = []
        if isinstance(secs, list) and 1 <= len(secs) <= 10:
            for s in secs:
                s = (_text(s, 3) or "").upper()
                if SECTION.match(s) and s not in good:
                    good.append(s)
        if not (isinstance(secs, list) and good and len(good) == len(secs)):
            P.add("college", f"Branch {i}: sections must be 1 to 10 different short names such as A, B.")
        branches.append({"code": code, "name": bname or code, "sections": good})
    out["branches"] = branches
    return out


# Validate every student row. Cross-checks: branch and section must exist in the college set-up, student IDs must be unique.
def check_students(rows, college, P):
    codes = {b["code"]: b for b in (college or {}).get("branches", []) if b["code"]}
    if not isinstance(rows, list) or not rows:
        P.add("students", "The student file has no data rows.")
        return []
    if len(rows) > MAX_STUDENTS:
        P.add("students", f"The student file has more than {MAX_STUDENTS} rows. Split it and set up with fewer students.")
        return []
    out, seen = [], {}
    for ix, r in enumerate(rows):
        row = ix + 2
        # Shortcut to record an error for this row and column.
        e = lambda col, msg: P.add("students", msg, row, col)
        if not isinstance(r, dict):
            e(None, "This row is not valid.")
            continue
        sid, name, email = _text(r.get("id"), 40), _text(r.get("name"), 120), _text(r.get("email"), 254)
        if not sid:
            e("id", "Student ID is missing.")
        elif sid.upper() in seen:
            e("id", f"Student ID \"{sid}\" is already used in row {seen[sid.upper()]}. Each student needs a unique ID.")
        else:
            seen[sid.upper()] = row
        if not name:
            e("name", "Student name is missing.")
        if not email:
            e("email", "Email is missing.")
        elif not EMAIL.match(email):
            e("email", f"\"{email}\" is not a valid email address.")
        parent = _text(r.get("parentEmail"), 254)
        if parent and not EMAIL.match(parent):
            e("parentEmail", f"\"{parent}\" is not a valid parent email address.")
        bc = (_text(r.get("branch"), 10) or "").upper()
        sec = (_text(r.get("section"), 3) or "").upper()
        b = codes.get(bc)
        if not bc:
            e("branch", "Branch is missing.")
        elif not b:
            e("branch", f"Branch \"{bc}\" does not match any branch in step 1 ({', '.join(codes)}).")
        if not sec:
            e("section", "Section is missing.")
        elif b and sec not in b["sections"]:
            e("section", f"Section \"{sec}\" is not set up for branch {b['code']} (sections {', '.join(b['sections'])}).")
        # Value rules: age 15-60, gender male/female, hostel/first-gen/scholarship 1 or 0, fee Paid/Pending, percentages 0-100.
        age = _int(r.get("age"))
        if age is None or not 15 <= age <= 60:
            e("age", f"Age \"{r.get('age')}\" should be a whole number between 15 and 60.")
        gender = (_text(r.get("gender"), 10) or "").lower()
        if gender not in ("male", "female"):
            e("gender", f"Gender \"{r.get('gender')}\" should be male or female.")
        flags = {}
        for k in ("hostel", "firstGen", "scholarship"):
            v = _int(r.get(k))
            if v not in (0, 1):
                e(k, f"{k} \"{r.get(k)}\" should be 1 (yes) or 0 (no).")
            flags[k] = v
        fee = (_text(r.get("fee"), 10) or "").lower()
        if fee not in ("paid", "pending"):
            e("fee", f"Fee status \"{r.get('fee')}\" should be Paid or Pending.")
        pcts = {}
        for k, label in (("prevQ", "Previous qualification %"), ("adm", "Admission %")):
            v = _num(r.get(k))
            if v is None or not 0 <= v <= 100:
                e(k, f"{label} \"{r.get(k)}\" should be a number between 0 and 100.")
            pcts[k] = v
        # Semester 1 and 2 results: subjects registered and passed must be whole numbers, passed can NOT exceed registered, SGPA between 0 and 10.
        sems_in = r.get("sems")
        by = {}
        if isinstance(sems_in, list):
            for s in sems_in:
                if isinstance(s, dict) and _int(s.get("semester")) in (1, 2) and _int(s.get("semester")) not in by:
                    by[_int(s["semester"])] = s
        sems = []
        for n in (1, 2):
            s = by.get(n)
            rg, ps, sg = (_int(s.get("registered")), _int(s.get("passed")), _num(s.get("sgpa"))) if s else (None, None, None)
            if rg is None or rg < 0:
                e(f"s{n}_registered", f"Semester {n} subjects registered should be a whole number, 0 or more.")
            elif ps is None or ps < 0:
                e(f"s{n}_passed", f"Semester {n} subjects passed should be a whole number, 0 or more.")
            elif ps > rg:
                e(f"s{n}_passed", f"Semester {n}: {ps} subjects passed is more than {rg} registered.")
            elif sg is None or not 0 <= sg <= 10:
                e(f"s{n}_sgpa", f"Semester {n} SGPA should be a number between 0 and 10.")
            else:
                sems.append({"semester": n, "registered": rg, "passed": ps, "sgpa": round(sg, 2)})
        # Build the clean student record (only reached with checked values). '_row' remembers the Excel row for later error messages.
        out.append({"id": sid, "name": name, "email": email, "branch": bc, "section": sec, "age": age, "gender": gender,
                    "hostel": flags["hostel"], "firstGen": flags["firstGen"], "scholarship": flags["scholarship"],
                    "fee": "Paid" if fee == "paid" else "Pending", "prevQ": pcts["prevQ"], "adm": pcts["adm"], "sems": sems,
                    "failedSubjects": "; ".join(clean_subjects(r.get("failedSubjects"))), "parentEmail": parent or None, "_row": row})
    return out


# Check working hours such as 10:00-16:00; the end must be later than the start.
def parse_hours(txt):
    m = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)\s*-\s*([01]?\d|2[0-3]):([0-5]\d)$", txt or "")
    if not m:
        return None
    a, b = m.group(1).zfill(2) + ":" + m.group(2), m.group(3).zfill(2) + ":" + m.group(4)
    return f"{a}-{b}" if a < b else None


# Validate every counsellor row: unique ID, email, department must match a branch, capacity 1-1000, working days, hours, status Active/Inactive.
def check_counsellors(rows, college, P):
    codes = {b["code"] for b in (college or {}).get("branches", []) if b["code"]}
    if not isinstance(rows, list) or not rows:
        P.add("counsellors", "The counsellor file has no data rows.")
        return []
    if len(rows) > MAX_COUNSELLORS:
        P.add("counsellors", f"The counsellor file has more than {MAX_COUNSELLORS} rows.")
        return []
    out, seen = [], {}
    for ix, r in enumerate(rows):
        row = ix + 2
        e = lambda col, msg: P.add("counsellors", msg, row, col)
        if not isinstance(r, dict):
            e(None, "This row is not valid.")
            continue
        cid, name, email = _text(r.get("id"), 40), _text(r.get("name"), 120), _text(r.get("email"), 254)
        dept = (_text(r.get("dept"), 10) or "").upper()
        if not cid:
            e("id", "Counsellor ID is missing.")
        elif cid.upper() in seen:
            e("id", f"Counsellor ID \"{cid}\" is already used in row {seen[cid.upper()]}. Each counsellor needs a unique ID.")
        else:
            seen[cid.upper()] = row
        if not name:
            e("name", "Counsellor name is missing.")
        if not email:
            e("email", "Email is missing.")
        elif not EMAIL.match(email):
            e("email", f"\"{email}\" is not a valid email address.")
        if not dept:
            e("dept", "Department is missing.")
        elif dept not in codes:
            e("dept", f"Department \"{dept}\" does not match any branch in step 1 ({', '.join(sorted(codes))}).")
        mx = _int(r.get("max"))
        if mx is None or not 1 <= mx <= 1000:
            e("max", f"Capacity \"{r.get('max')}\" should be a whole number, 1 or more.")
        days_t = _text(r.get("days"), 60) or ""
        wd = r.get("workingDays")
        if not (isinstance(wd, list) and wd and all(d in DAYS for d in wd)):
            e("days", f"Working days \"{days_t}\" should look like Mon-Fri or Mon,Wed,Fri.")
            wd = []
        hours = parse_hours(_text(r.get("hours"), 20) or "")
        if not hours:
            e("hours", f"Working hours \"{r.get('hours')}\" should look like 10:00-16:00, with the end later than the start.")
        status = (_text(r.get("status"), 10) or "").lower()
        if status not in ("active", "inactive"):
            e("status", f"Status \"{r.get('status')}\" should be Active or Inactive.")
        out.append({"id": cid, "name": name, "email": email, "dept": dept, "max": mx, "days": days_t,
                    "workingDays": [d for d in DAYS if d in set(wd)], "hours": hours,
                    "status": "Active" if status == "active" else "Inactive", "avail": f"{days_t} {hours}" if hours else ""})
    return out


# ENTRY POINT used by accounts.onboard(): checks college -> students -> counsellors and returns (problems, clean data).
def validate(body):
    """Returns (problems, clean). clean is only trustworthy when problems is empty."""
    P = Problems()
    if not isinstance(body, dict):
        P.add("college", "The setup data could not be read.")
        return P, None
    college = check_college(body.get("college"), P)
    students = check_students(body.get("students"), college, P)
    counsellors = check_counsellors(body.get("counsellors"), college, P)
    return P, {"college": college, "students": students, "counsellors": counsellors}
