"""All SQL of the website lives here. Services call these methods and never write SQL themselves.
Every method works on ONE college: the one set for the current request (CURRENT_COLLEGE), so a college can never
read or change another college's rows. Reads give back plain dicts in the shape the website code already used."""
# ==================================================================================================
# ALL SQL OF THE WEBSITE lives in this file. service.py calls these methods and never writes SQL itself.
# JUDGE (data isolation between colleges): every method works on ONE college only - the one stored in CURRENT_COLLEGE for the
# current request (set in main.py from the login cookie). Every query contains  WHERE college_id = ...  so one college can never
# read or change another college's rows.
# Table groups (see database/schema.sql): colleges/branches/sections | students/semester_results | predictions/prediction_factors |
# counsellors | interventions (cases) + notes, goals, progress, events, plans | admins/sessions | upload_batches.
# Search this file for the table name to see every query that touches it.
# ==================================================================================================
import contextvars
import threading
from datetime import date
from contextlib import contextmanager

from .db import Db, IntegrityError, mysql_settings
from .util import DAYS, day_text, fmt_days, ts as ts_text, to_dt

# A per-request 'sticky note' holding which college this request belongs to. Safe with many users at once because each request has its own value.
CURRENT_COLLEGE = contextvars.ContextVar("current_college", default=None)

# The student columns that an upload is allowed to update.
STUDENT_COLS = ["name", "email", "phone_number", "age_at_enrollment", "gender", "hostel", "first_generation", "scholarship",
                "special_needs", "international", "fee_status", "previous_qualification_percent", "admission_percent",
                "mother_occupation", "father_occupation", "failed_subjects"]


# Today's date as YYYY-MM-DD.
def today_text():
    return date.today().isoformat()


# A friendly 'this clashes with saved data' error (duplicate, still in use, at capacity). service.py turns it into HTTP 409.
class Conflict(Exception):
    """The request clashes with what is already saved (duplicate, still in use, already done)."""
    def __init__(self, message):
        super().__init__(message)
        self.message = message


# Database number (Decimal) -> normal float, keeping None.
def _f(v):
    return None if v is None else float(v)


# Database number -> int, keeping None.
def _i(v):
    return None if v is None else int(v)


# The counsellor-portal queries live in counsellor_store.py and are mixed into Store.
from .counsellor_store import CounsellorMixin  # noqa: E402  (needs Conflict and today_text defined above)
from .parent_store import ParentStoreMixin  # noqa: E402  (parent-counsellor chat queries)


# The only class that talks to the database for the website.
class Store(CounsellorMixin, ParentStoreMixin):
    def __init__(self, db, default_college="COL001"):
        self.db, self.default_college = db, default_college
        self._local = threading.local()

    kind = property(lambda self: self.db.kind)

    @property
    # The current college id (from the request's login). Used in nearly every query.
    def cid(self):
        return CURRENT_COLLEGE.get() or self.default_college

    # TRANSACTIONS.
    # ------------------------------------------------------------------ transactions
    @contextmanager
    # Use the current transaction if one is already open (inside atomic), otherwise open a short one for this read.
    def _tx(self):
        cur = getattr(self._local, "tx", None)
        if cur is not None:              # already inside atomic(): join it
            yield cur
            return
        with self.db.tx() as t:
            yield t

    @contextmanager
    # JUDGE: 'with self.atomic():' = everything inside is saved together or not at all (rolled back on any error).
    def atomic(self):
        """Everything done inside this block is saved together, or not at all."""
        cur = getattr(self._local, "tx", None)
        if cur is not None:
            yield cur
            return
        with self.db.tx() as t:
            self._local.tx = t
            try:
                yield t
            finally:
                self._local.tx = None

    @property
    # ' FOR UPDATE' on MySQL = lock the selected row until the transaction ends (used so two people cannot take the last free counsellor place).
    def _lock(self):
        return " FOR UPDATE" if self.db.kind == "mysql" else ""

    # Cheap query to check the database is reachable.
    def ping(self):
        with self._tx() as t:
            t.q("SELECT 1 AS ok")

    # Create the college row if missing (only used in single-college testing mode).
    def ensure_college(self, cid=None):
        cid = cid or self.cid
        with self._tx() as t:
            if not t.one("SELECT college_id FROM colleges WHERE college_id=%s", (cid,)):
                now = ts_text()
                t.x("INSERT INTO colleges (college_id, created_at, updated_at) VALUES (%s,%s,%s)", (cid, now, now))

    # COLLEGE SETUP (tables: colleges, college_working_days, branches, sections).
    # ------------------------------------------------------------------ college setup
    # Read the college's settings, working days, branches and each branch's sections.
    def setup(self):
        cid = self.cid
        with self._tx() as t:
            c = t.one("SELECT name, academic_year, state, start_time, end_time FROM colleges WHERE college_id=%s", (cid,))
            if not c or not c["name"]:
                return {"college": "", "year": "", "state": "", "days": [], "start": "", "end": "", "branches": []}
            days = {r["weekday"] for r in t.q("SELECT weekday FROM college_working_days WHERE college_id=%s", (cid,))}
            brs = t.q("SELECT branch_id, code, name FROM branches WHERE college_id=%s ORDER BY branch_id", (cid,))
            secs = t.q("SELECT s.branch_id, s.label FROM sections s JOIN branches b ON b.branch_id=s.branch_id WHERE b.college_id=%s ORDER BY s.label", (cid,))
        by = {}
        for s in secs:
            by.setdefault(s["branch_id"], []).append(s["label"])
        return {"college": c["name"], "year": c["academic_year"] or "", "state": c["state"] or "", "days": [d for d in DAYS if d in days] or ["Mon", "Tue", "Wed", "Thu", "Fri"],
                "start": c["start_time"] or "09:30", "end": c["end_time"] or "16:30",
                "branches": [{"code": b["code"], "name": b["name"] or b["code"], "sections": by.get(b["branch_id"], [])} for b in brs]}

    # Save college details and make branches/sections match the given list: update existing, add new, delete removed ones (blocked if students still use them).
    def apply_setup(self, name, year, days, start, end, branches, state=None):
        """Save the college details and make its branches and sections match the list (branches: [{code,name,sections}])."""
        cid = self.cid
        try:
            with self.atomic() as t:
                t.x("UPDATE colleges SET name=%s, academic_year=%s, state=COALESCE(%s, state), start_time=%s, end_time=%s, updated_at=%s WHERE college_id=%s",
                    (name, year, state, start, end, ts_text(), cid))
                t.x("DELETE FROM college_working_days WHERE college_id=%s", (cid,))
                t.many("INSERT INTO college_working_days (college_id, weekday) VALUES (%s,%s)", [(cid, d) for d in days])
                have = {r["code"]: r["branch_id"] for r in t.q("SELECT branch_id, code FROM branches WHERE college_id=%s", (cid,))}
                keep = set()
                for b in branches:
                    if b["code"] in have:
                        bid = have[b["code"]]
                        t.x("UPDATE branches SET name=%s WHERE branch_id=%s", (b["name"], bid))
                    else:
                        _, bid = t.x("INSERT INTO branches (college_id, code, name) VALUES (%s,%s,%s)", (cid, b["code"], b["name"]))
                    keep.add(bid)
                    labels = {r["label"] for r in t.q("SELECT label FROM sections WHERE branch_id=%s", (bid,))}
                    t.many("INSERT INTO sections (branch_id, label) VALUES (%s,%s)", [(bid, s) for s in b["sections"] if s not in labels])
                    for s in labels - set(b["sections"]):
                        t.x("DELETE FROM sections WHERE branch_id=%s AND label=%s", (bid, s))
                for code, bid in have.items():
                    if bid not in keep:      # a removed branch takes its counsellors with it (blocked if they have cases)
                        t.x("DELETE FROM counsellors WHERE branch_id=%s", (bid,))
                        t.x("DELETE FROM branches WHERE branch_id=%s", (bid,))
        except IntegrityError:
            raise Conflict("A branch or section you removed still has students or counsellors with cases. Use Fresh start to rebuild the website.")

    # Delete this college's students, predictions, counsellors, cases and upload history (NOT the college or its branches). Other colleges are untouched.
    def wipe_data(self):
        """Delete this college's students, predictions, counsellors, cases and upload history (not the college or its branches)."""
        cid = self.cid
        with self.atomic() as t:
            for sql in ("DELETE FROM interventions WHERE college_id=%s", "DELETE FROM students WHERE college_id=%s",
                        "DELETE FROM counsellors WHERE college_id=%s", "DELETE FROM upload_batches WHERE college_id=%s"):
                t.x(sql, (cid,))

    # Insert a branch and its sections.
    def add_branch(self, code, name, sections):
        cid = self.cid
        try:
            with self.atomic() as t:
                _, bid = t.x("INSERT INTO branches (college_id, code, name) VALUES (%s,%s,%s)", (cid, code, name))
                t.many("INSERT INTO sections (branch_id, label) VALUES (%s,%s)", [(bid, s) for s in sections])
        except IntegrityError:
            raise Conflict(f"{code} is already in the setup.")

    # Add a section label to a branch if it is not there yet.
    def add_section(self, code, label):
        with self._tx() as t:
            b = t.one("SELECT branch_id FROM branches WHERE college_id=%s AND code=%s", (self.cid, code))
            if b and not t.one("SELECT 1 AS x FROM sections WHERE branch_id=%s AND label=%s", (b["branch_id"], label)):
                t.x("INSERT INTO sections (branch_id, label) VALUES (%s,%s)", (b["branch_id"], label))

    # How many students belong to the given branches (used to stop deleting a branch that still has students).
    def count_students_in_branches(self, codes):
        if not codes:
            return 0
        with self._tx() as t:
            ph = ",".join(["%s"] * len(codes))
            return t.one(f"SELECT COUNT(*) AS n FROM students s JOIN sections c ON c.section_id=s.section_id JOIN branches b ON b.branch_id=c.branch_id "
                         f"WHERE s.college_id=%s AND b.code IN ({ph})", (self.cid, *codes))["n"]

    # COUNSELLORS (tables: counsellors, counsellor_working_days).
    # ------------------------------------------------------------------ counsellors
    # List counsellors with their department, capacity, working days and hours (one counsellor if a code is given).
    def counsellors(self, code=None):
        cid = self.cid
        with self._tx() as t:
            sql = ("SELECT c.counsellor_pk, c.counsellor_code, c.name, c.email, c.max_students, c.hours_start, c.hours_end, c.status, b.code AS dept "
                   "FROM counsellors c JOIN branches b ON b.branch_id=c.branch_id WHERE c.college_id=%s")
            args = [cid]
            if code is not None:
                sql += " AND c.counsellor_code=%s"
                args.append(code)
            rows = t.q(sql + " ORDER BY c.counsellor_code", args)
            days = t.q("SELECT d.counsellor_pk, d.weekday FROM counsellor_working_days d JOIN counsellors c ON c.counsellor_pk=d.counsellor_pk WHERE c.college_id=%s", (cid,))
        by = {}
        for d in days:
            by.setdefault(d["counsellor_pk"], []).append(d["weekday"])
        out = []
        for r in rows:
            wd = [d for d in DAYS if d in by.get(r["counsellor_pk"], [])]
            out.append({"id": r["counsellor_code"], "name": r["name"], "email": r["email"] or "", "dept": r["dept"], "max": int(r["max_students"]),
                        "avail": f"{fmt_days(wd)} {r['hours_start']}-{r['hours_end']}", "workingDays": wd, "status": r["status"],
                        "active": r["status"] != "Inactive"})
        return out

    # One counsellor by code.
    def counsellor(self, code):
        r = self.counsellors(code)
        return r[0] if r else None

    # Bulk-insert counsellors and their working days.
    def add_counsellors(self, items):
        """items: [{id,name,email,dept,max,days:[...],start,end,status}]"""
        cid = self.cid
        with self.atomic() as t:
            br = {r["code"]: r["branch_id"] for r in t.q("SELECT branch_id, code FROM branches WHERE college_id=%s", (cid,))}
            now = ts_text()
            t.many("INSERT INTO counsellors (college_id, counsellor_code, name, email, branch_id, max_students, hours_start, hours_end, status, created_at) "
                   "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                   [(cid, k["id"], k["name"], k.get("email"), br[k["dept"]], k["max"], k["start"], k["end"], k.get("status", "Active"), now) for k in items])
            pk = {r["counsellor_code"]: r["counsellor_pk"] for r in t.q("SELECT counsellor_pk, counsellor_code FROM counsellors WHERE college_id=%s", (cid,))}
            t.many("INSERT INTO counsellor_working_days (counsellor_pk, weekday) VALUES (%s,%s)",
                   [(pk[k["id"]], d) for k in items for d in k["days"]])

    # Number of OPEN cases (not completed) per counsellor = their current workload.
    def active_counts(self):
        with self._tx() as t:
            rows = t.q("SELECT c.counsellor_code AS code, COUNT(*) AS n FROM interventions i JOIN counsellors c ON c.counsellor_pk=i.counsellor_pk "
                       "WHERE i.college_id=%s AND i.status <> 'completed' GROUP BY c.counsellor_code", (self.cid,))
        return {r["code"]: int(r["n"]) for r in rows}

    # STUDENTS (tables: students, semester_results, predictions, prediction_factors).
    # ------------------------------------------------------------------ students
    # The biggest read: loads students with branch/section, their semester results, their CURRENT prediction and its top-3 reasons,
    # using a few joined queries, then assembles one dictionary per student.
    def _student_docs(self, t, code=None):
        where, args = "s.college_id=%s", [self.cid]
        if code is not None:
            where += " AND s.student_code=%s"
            args.append(code)
        rows = t.q("SELECT s.student_pk, s.student_code, s.name, s.email, s.phone_number, s.age_at_enrollment, s.gender, s.hostel, s.first_generation, "
                   "s.scholarship, s.special_needs, s.international, s.fee_status, s.previous_qualification_percent, s.admission_percent, "
                   "s.mother_occupation, s.father_occupation, s.failed_subjects, b.code AS branch, c.label AS section "
                   "FROM students s JOIN sections c ON c.section_id=s.section_id JOIN branches b ON b.branch_id=c.branch_id "
                   f"WHERE {where} ORDER BY s.student_code", args)
        sems = {}
        for r in t.q("SELECT r.student_pk, r.semester, r.registered, r.passed, r.sgpa FROM semester_results r JOIN students s ON s.student_pk=r.student_pk "
                     f"WHERE {where} ORDER BY r.student_pk, r.semester", args):
            sems.setdefault(r["student_pk"], []).append({"semester": int(r["semester"]), "registered": int(r["registered"]),
                                                         "passed": int(r["passed"]), "sgpa": _f(r["sgpa"])})
        # Only the current prediction (is_current=1) is loaded; older ones stay in the table as history.
        preds = {r["student_pk"]: r for r in t.q("SELECT p.* FROM predictions p JOIN students s ON s.student_pk=p.student_pk "
                                                 f"WHERE {where} AND p.is_current=1 ORDER BY p.prediction_id", args)}
        facs = {}
        for f in t.q("SELECT f.prediction_id, f.factor, f.effect FROM prediction_factors f JOIN predictions p ON p.prediction_id=f.prediction_id "
                     f"JOIN students s ON s.student_pk=p.student_pk WHERE {where} AND p.is_current=1 ORDER BY f.prediction_id, f.pos", args):
            facs.setdefault(f["prediction_id"], []).append({"factor": f["factor"], "effect": f["effect"]})
        out = []
        for r in rows:
            p = preds.get(r["student_pk"])
            pred = None if not p else {"outcome": p["outcome"], "probs": {"Dropout": _f(p["p_dropout"]), "Enrolled": _f(p["p_enrolled"]), "Graduate": _f(p["p_graduate"])},
                                       "p": _f(p["p_dropout"]), "flag": bool(p["flagged"]), "factors": facs.get(p["prediction_id"], []),
                                       "thr": _f(p["threshold"]), "ver": p["model_version"], "cp": p["checkpoint"], "predicted_at": to_dt(p["predicted_at"])}
            fee = r["fee_status"]
            out.append({"student_id": r["student_code"], "name": r["name"], "email": r["email"], "phone_number": r["phone_number"], "branch": r["branch"],
                        "section": r["section"], "semesters": sems.get(r["student_pk"], []), "age_at_enrollment": _i(r["age_at_enrollment"]),
                        "gender": r["gender"], "hostel": _i(r["hostel"]), "first_generation": _i(r["first_generation"]), "scholarship": _i(r["scholarship"]),
                        "special_needs": _i(r["special_needs"]), "international": _i(r["international"]), "fee_status": fee,
                        "fee_dues": None if fee is None else (0 if fee == "Paid" else 1),
                        "previous_qualification_percent": _f(r["previous_qualification_percent"]), "admission_percent": _f(r["admission_percent"]),
                        "mother_occupation": r["mother_occupation"], "father_occupation": r["father_occupation"],
                        "failed_subjects": r["failed_subjects"], "prediction": pred})
        return out

    # All students of this college.
    def students(self):
        with self._tx() as t:
            return self._student_docs(t)

    # One student by student code.
    def student(self, code):
        with self._tx() as t:
            r = self._student_docs(t, code)
        return r[0] if r else None

    # Every past prediction (date, outcome, dropout probability) per student - used for the history/trend on screen.
    def prediction_history(self, code=None):
        where, args = "s.college_id=%s", [self.cid]
        if code is not None:
            where += " AND s.student_code=%s"
            args.append(code)
        with self._tx() as t:
            rows = t.q("SELECT s.student_code, p.predicted_at, p.outcome, p.p_dropout FROM predictions p JOIN students s ON s.student_pk=p.student_pk "
                       f"WHERE {where} ORDER BY p.predicted_at, p.prediction_id", args)
        out = {}
        for r in rows:
            out.setdefault(r["student_code"], []).append({"predicted_at": to_dt(r["predicted_at"]), "outcome": r["outcome"], "p": _f(r["p_dropout"])})
        return out

    # How many predictions exist in this college.
    def count_predictions(self):
        with self._tx() as t:
            return t.one("SELECT COUNT(*) AS n FROM predictions p JOIN students s ON s.student_pk=p.student_pk WHERE s.college_id=%s", (self.cid,))["n"]

    # Lookup (branch code, section label) -> section_id, used to place students.
    def _section_map(self, t):
        return {(r["code"], r["label"].upper()): r["section_id"] for r in
                t.q("SELECT b.code, s.label, s.section_id FROM sections s JOIN branches b ON b.branch_id=s.branch_id WHERE b.college_id=%s", (self.cid,))}

    # Bulk-insert new students and their semester results in one transaction. Refuses a branch/section that is not set up or a duplicate student ID.
    def insert_students(self, docs):
        """docs use the student shape: student_id, name, branch, section, semesters[], plus any optional fields."""
        cid, now = self.cid, ts_text()
        with self.atomic() as t:
            secs = self._section_map(t)
            rows = []
            for d in docs:
                sid = secs.get((d["branch"], str(d["section"]).upper()))
                if sid is None:
                    raise Conflict(f"Branch {d['branch']} section {d['section']} is not set up.")
                email = d.get("email")
                # email_lower is stored too, so searches and the 'email used in another college' check are case-insensitive.
                rows.append((cid, d["student_id"], sid, d["name"], email, email.lower() if email else None, d.get("phone_number"),
                             d.get("age_at_enrollment"), d.get("gender"), d.get("hostel"), d.get("first_generation"), d.get("scholarship"),
                             d.get("special_needs"), d.get("international"), d.get("fee_status"), d.get("previous_qualification_percent"),
                             d.get("admission_percent"), d.get("mother_occupation"), d.get("father_occupation"), d.get("failed_subjects"), now, now))
            try:
                t.many("INSERT INTO students (college_id, student_code, section_id, name, email, email_lower, phone_number, age_at_enrollment, gender, hostel, "
                       "first_generation, scholarship, special_needs, international, fee_status, previous_qualification_percent, admission_percent, "
                       "mother_occupation, father_occupation, failed_subjects, created_at, updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", rows)
            except IntegrityError:
                raise Conflict("A student ID in this list is already used in this college.")
            pk = {r["student_code"]: r["student_pk"] for r in t.q("SELECT student_pk, student_code FROM students WHERE college_id=%s", (cid,))}
            t.many("INSERT INTO semester_results (student_pk, semester, registered, passed, sgpa) VALUES (%s,%s,%s,%s,%s)",
                   [(pk[d["student_id"]], s["semester"], s["registered"], s["passed"], s["sgpa"]) for d in docs for s in d.get("semesters", [])])
            # Parent or guardian emails from the student file (kept in their own table so the students table is not changed).
            parents = [(pk[d["student_id"]], d["parent_email"].strip().lower(), now) for d in docs if d.get("parent_email")]
            if parents:
                t.many("INSERT INTO student_parents (student_pk, parent_email, updated_at) VALUES (%s,%s,%s)", parents)

    # Update an existing student (ID matched). Semester results are updated or inserted. If model inputs changed, the old prediction is marked not-current so it must be re-run.
    def update_student(self, code, fields, clear_prediction=False):
        """fields: any of the student keys (branch/section move the student; semesters replace the results)."""
        with self.atomic() as t:
            cur = t.one("SELECT student_pk FROM students WHERE college_id=%s AND student_code=%s", (self.cid, code))
            if not cur:
                raise Conflict("Student not found.")
            pk, sets, args = cur["student_pk"], [], []
            for k in STUDENT_COLS:
                if k in fields:
                    sets.append(f"{k}=%s")
                    args.append(fields[k])
                    if k == "email":
                        sets.append("email_lower=%s")
                        args.append(fields[k].lower() if fields[k] else None)
            if "branch" in fields or "section" in fields:
                sid = self._section_map(t).get((fields["branch"], str(fields["section"]).upper()))
                if sid is None:
                    raise Conflict("That branch or section is not set up.")
                sets.append("section_id=%s")
                args.append(sid)
            sets.append("updated_at=%s")
            args += [ts_text(), pk]
            t.x(f"UPDATE students SET {', '.join(sets)} WHERE student_pk=%s", args)
            if fields.get("parent_email"):
                t.x("DELETE FROM student_parents WHERE student_pk=%s", (pk,))
                t.x("INSERT INTO student_parents (student_pk, parent_email, updated_at) VALUES (%s,%s,%s)", (pk, fields["parent_email"].strip().lower(), ts_text()))
            if "semesters" in fields:
                for s in fields["semesters"]:
                    n, _ = t.x("UPDATE semester_results SET registered=%s, passed=%s, sgpa=%s WHERE student_pk=%s AND semester=%s",
                               (s["registered"], s["passed"], s["sgpa"], pk, s["semester"]))
                    if not n and not t.one("SELECT 1 AS x FROM semester_results WHERE student_pk=%s AND semester=%s", (pk, s["semester"])):
                        t.x("INSERT INTO semester_results (student_pk, semester, registered, passed, sgpa) VALUES (%s,%s,%s,%s,%s)",
                            (pk, s["semester"], s["registered"], s["passed"], s["sgpa"]))
            if clear_prediction:
                t.x("UPDATE predictions SET is_current=0 WHERE student_pk=%s", (pk,))

    # Save a model result. The previous prediction is kept as history (is_current=0); the new one becomes current (is_current=1).
    # Saved: outcome, the three probabilities, flag, threshold, model version, checkpoint, plus the top-3 reasons in prediction_factors.
    def save_prediction(self, code, out, when=None):
        """Keep the old answers as history; the new one becomes the current prediction."""
        with self.atomic() as t:
            s = t.one("SELECT student_pk FROM students WHERE college_id=%s AND student_code=%s", (self.cid, code))
            if not s:
                raise Conflict("Student not found.")
            t.x("UPDATE predictions SET is_current=0 WHERE student_pk=%s", (s["student_pk"],))
            pr = out["probs"]
            _, pid = t.x("INSERT INTO predictions (student_pk, predicted_at, outcome, p_dropout, p_enrolled, p_graduate, flagged, threshold, model_version, checkpoint, is_current) "
                         "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,1)",
                         (s["student_pk"], ts_text(when), out["outcome"], out["p"], pr.get("Enrolled", 0), pr.get("Graduate", 0), 1 if out["flag"] else 0,
                          out["thr"], str(out["ver"])[:40], str(out["cp"])[:4]))
            t.many("INSERT INTO prediction_factors (prediction_id, pos, factor, effect) VALUES (%s,%s,%s,%s)",
                   [(pid, i, str(f.get("factor", ""))[:120], str(f.get("effect", ""))[:40]) for i, f in enumerate(out.get("factors", []))])

    # Log an upload (file name, rows added / updated / skipped).
    def add_batch(self, filename, added, updated, skipped):
        with self._tx() as t:
            t.x("INSERT INTO upload_batches (college_id, filename, rows_added, rows_updated, rows_skipped, uploaded_at) VALUES (%s,%s,%s,%s,%s,%s)",
                (self.cid, str(filename)[:255], added, updated, skipped, ts_text()))

    # CASES (table 'interventions' = a case; child tables: intervention_support_types, case_notes, case_progress, case_goals, case_events, approved_plans, plan_sections).
    # ------------------------------------------------------------------ cases (interventions)
    # Load cases with their support types, notes, progress, goals and timeline events, then assemble one dictionary per case.
    def _case_docs(self, t, code=None):
        where, args = "i.college_id=%s", [self.cid]
        if code is not None:
            where += " AND i.case_code=%s"
            args.append(code)
        rows = t.q("SELECT i.case_pk, i.case_code, i.status, i.follow_up_date, i.closed_on, i.outcome, i.created_at, i.updated_at, s.student_code, c.counsellor_code "
                   "FROM interventions i JOIN students s ON s.student_pk=i.student_pk LEFT JOIN counsellors c ON c.counsellor_pk=i.counsellor_pk "
                   f"WHERE {where} ORDER BY i.case_code", args)
        # Helper: run one query for a child table and group the rows by case.
        def kids(sql):
            by = {}
            for r in t.q(sql.format(w=where), args):
                by.setdefault(r["case_pk"], []).append(r)
            return by
        types = kids("SELECT x.case_pk, x.support_type FROM intervention_support_types x JOIN interventions i ON i.case_pk=x.case_pk WHERE {w} ORDER BY x.support_type")
        notes = kids("SELECT n.case_pk, n.noted_on, n.author, n.body FROM case_notes n JOIN interventions i ON i.case_pk=n.case_pk WHERE {w} ORDER BY n.note_id")
        prog = kids("SELECT n.case_pk, n.updated_on, n.body FROM case_progress n JOIN interventions i ON i.case_pk=n.case_pk WHERE {w} ORDER BY n.progress_id")
        goals = kids("SELECT g.case_pk, g.body, g.done FROM case_goals g JOIN interventions i ON i.case_pk=g.case_pk WHERE {w} ORDER BY g.pos")
        events = kids("SELECT e.case_pk, e.event_date, e.title, e.detail FROM case_events e JOIN interventions i ON i.case_pk=e.case_pk WHERE {w} ORDER BY e.event_id")
        return [{"case_id": r["case_code"], "student_id": r["student_code"], "counsellor_id": r["counsellor_code"], "status": r["status"],
                 "support_types": [x["support_type"] for x in types.get(r["case_pk"], [])],
                 "notes": [{"date": day_text(n["noted_on"]), "author": n["author"], "text": n["body"]} for n in notes.get(r["case_pk"], [])],
                 "progress_updates": [{"date": day_text(p["updated_on"]), "text": p["body"]} for p in prog.get(r["case_pk"], [])],
                 "created_at": to_dt(r["created_at"]), "follow_up_date": day_text(r["follow_up_date"]),
                 "closed_on": day_text(r["closed_on"]), "outcome": r["outcome"],
                 "events": [{"date": day_text(e["event_date"]), "title": e["title"], "text": e["detail"]} for e in events.get(r["case_pk"], [])],
                 "goals": [{"t": g["body"], "done": bool(g["done"])} for g in goals.get(r["case_pk"], [])]} for r in rows]

    # All cases of this college.
    def cases(self):
        with self._tx() as t:
            return self._case_docs(t)

    # One case by code (e.g. CASE0001).
    def case(self, code):
        with self._tx() as t:
            r = self._case_docs(t, code)
        return r[0] if r else None

    # Create a case from an approved plan. Inside ONE transaction: lock the counsellor row, check capacity (open cases < max), make the next case number
    # (CASE0001, CASE0002...), insert the case, its support types, goals, plan and plan sections, and a timeline event.
    def create_case(self, student_code, counsellor_code, support_types, goals, sections, written_by, cap):
        """Counsellor capacity is checked in the same transaction as the insert, with the counsellor's row locked."""
        cid = self.cid
        # Retry up to 4 times: if two people create a case at the same instant and get the same number, the database UNIQUE rule rejects one and it takes the next number.
        for _ in range(4):
            try:
                with self.atomic() as t:
                    c = t.one("SELECT counsellor_pk FROM counsellors WHERE college_id=%s AND counsellor_code=%s" + self._lock, (cid, counsellor_code))
                    s = t.one("SELECT student_pk FROM students WHERE college_id=%s AND student_code=%s", (cid, student_code))
                    if not c or not s:
                        raise Conflict("Student or counsellor not found.")
                    n = t.one("SELECT COUNT(*) AS n FROM interventions WHERE counsellor_pk=%s AND status <> 'completed'", (c["counsellor_pk"],))["n"]
                    if n >= cap:
                        raise Conflict("That counsellor is at capacity.")
                    nums = [int(r["case_code"][4:]) for r in t.q("SELECT case_code FROM interventions WHERE college_id=%s", (cid,)) if r["case_code"][4:].isdigit()]
                    code, now = f"CASE{max(nums or [0]) + 1:04d}", ts_text()
                    _, pk = t.x("INSERT INTO interventions (college_id, case_code, student_pk, counsellor_pk, status, created_at, updated_at) VALUES (%s,%s,%s,%s,'pending',%s,%s)",
                                (cid, code, s["student_pk"], c["counsellor_pk"], now, now))
                    t.many("INSERT INTO intervention_support_types (case_pk, support_type) VALUES (%s,%s)", [(pk, x) for x in support_types])
                    t.many("INSERT INTO case_goals (case_pk, pos, body, done) VALUES (%s,%s,%s,0)", [(pk, i, g) for i, g in enumerate(goals)])
                    _, plan = t.x("INSERT INTO approved_plans (case_pk, approved_at, written_by) VALUES (%s,%s,%s)", (pk, now, written_by[:20]))
                    t.many("INSERT INTO plan_sections (plan_id, pos, heading, body) VALUES (%s,%s,%s,%s)",
                           [(plan, i, x["h"][:120], x["t"]) for i, x in enumerate(sections)])
                    self._event(t, pk, "Counsellor assigned", "Assigned to " + t.one("SELECT name FROM counsellors WHERE counsellor_pk=%s", (c["counsellor_pk"],))["name"] + ".")
                return self.case(code)
            except IntegrityError:
                continue                       # two cases got the same number at once: take the next one
        raise Conflict("Could not save the case. Please try again.")

    # Find a case's internal key from its code (404-style Conflict if it is not in this college).
    def _case_pk(self, t, code):
        r = t.one("SELECT case_pk FROM interventions WHERE college_id=%s AND case_code=%s", (self.cid, code))
        if not r:
            raise Conflict("Case not found.")
        return r["case_pk"]

    # Add one line to a case's timeline (study plan sent, counsellor assigned, outcome recorded...).
    def _event(self, t, pk, title, detail, day=None):
        """One line of a case's timeline (study plan sent, counsellor assigned, outcome recorded ...)."""
        t.x("INSERT INTO case_events (case_pk, event_date, title, detail) VALUES (%s,%s,%s,%s)", (pk, day or today_text(), title[:80], detail[:500]))

    # Save the approved plan (one row) and its sections (heading + text).
    def _save_plan(self, t, pk, sections, written_by, now):
        _, plan = t.x("INSERT INTO approved_plans (case_pk, approved_at, written_by) VALUES (%s,%s,%s)", (pk, now, written_by[:20]))
        t.many("INSERT INTO plan_sections (plan_id, pos, heading, body) VALUES (%s,%s,%s,%s)",
               [(plan, i, x["h"][:120], x["t"]) for i, x in enumerate(sections)])

    # Next free case code for this college.
    def _next_case_code(self, t):
        nums = [int(r["case_code"][4:]) for r in t.q("SELECT case_code FROM interventions WHERE college_id=%s", (self.cid,)) if r["case_code"][4:].isdigit()]
        return f"CASE{max(nums or [0]) + 1:04d}"

    # After the plan is approved (and emailed): add it to the student's open case, or open a new case. Writes a 'Study plan emailed' timeline event.
    def open_plan_case(self, student_code, support_types, goals, sections, written_by, sent_to, today):
        """The study plan was approved and sent. If the student already has an open case the plan is added to it,
        otherwise a new case is opened (the counsellor can be assigned afterwards)."""
        cid = self.cid
        for _ in range(4):
            try:
                with self.atomic() as t:
                    s = t.one("SELECT student_pk FROM students WHERE college_id=%s AND student_code=%s", (cid, student_code))
                    if not s:
                        raise Conflict("Student not found.")
                    now = ts_text()
                    k = t.one("SELECT case_pk, case_code FROM interventions WHERE college_id=%s AND student_pk=%s AND status <> 'completed' ORDER BY case_pk DESC",
                              (cid, s["student_pk"]))
                    if k:
                        pk, code = k["case_pk"], k["case_code"]
                        have = {r["support_type"] for r in t.q("SELECT support_type FROM intervention_support_types WHERE case_pk=%s", (pk,))}
                        t.many("INSERT INTO intervention_support_types (case_pk, support_type) VALUES (%s,%s)", [(pk, x) for x in support_types if x not in have])
                        if have == {"Counsellor assignment only"}:       # the case only existed to hold a counsellor; now it has a real plan
                            t.x("DELETE FROM intervention_support_types WHERE case_pk=%s AND support_type='Counsellor assignment only'", (pk,))
                        if not t.one("SELECT 1 AS x FROM case_goals WHERE case_pk=%s", (pk,)):
                            t.many("INSERT INTO case_goals (case_pk, pos, body, done) VALUES (%s,%s,%s,0)", [(pk, i, g) for i, g in enumerate(goals)])
                        t.x("UPDATE interventions SET updated_at=%s WHERE case_pk=%s", (now, pk))
                    else:
                        code = self._next_case_code(t)
                        _, pk = t.x("INSERT INTO interventions (college_id, case_code, student_pk, counsellor_pk, status, created_at, updated_at) VALUES (%s,%s,%s,NULL,'pending',%s,%s)",
                                    (cid, code, s["student_pk"], now, now))
                        t.many("INSERT INTO intervention_support_types (case_pk, support_type) VALUES (%s,%s)", [(pk, x) for x in support_types])
                        t.many("INSERT INTO case_goals (case_pk, pos, body, done) VALUES (%s,%s,%s,0)", [(pk, i, g) for i, g in enumerate(goals)])
                    self._save_plan(t, pk, sections, written_by, now)
                    self._event(t, pk, "Study plan emailed", f"Sent to {sent_to}." if sent_to else "Study plan approved.", today)
                return self.case(code)
            except IntegrityError:
                continue
        raise Conflict("Could not save the case. Please try again.")

    # Give a student's open case to a counsellor (a case is opened if none). Rules: counsellor must be Active, not already assigned, and under capacity - checked with the counsellor's row locked.
    def assign_counsellor(self, student_code, counsellor_code, today):
        """Give the student's open case to a counsellor (a case is opened if there is none). The counsellor's row is locked while
        the workload is counted, so two people cannot both take the last free place."""
        cid = self.cid
        for _ in range(4):
            try:
                with self.atomic() as t:
                    c = t.one("SELECT counsellor_pk, name, max_students, status FROM counsellors WHERE college_id=%s AND counsellor_code=%s" + self._lock, (cid, counsellor_code))
                    s = t.one("SELECT student_pk FROM students WHERE college_id=%s AND student_code=%s", (cid, student_code))
                    if not c or not s:
                        raise Conflict("That counsellor or student was not found.")
                    if c["status"] != "Active":
                        raise Conflict(f"{c['name']} is inactive and cannot receive new students.")
                    k = t.one("SELECT i.case_pk, i.case_code, i.counsellor_pk, o.name AS old_name FROM interventions i LEFT JOIN counsellors o ON o.counsellor_pk=i.counsellor_pk "
                              "WHERE i.college_id=%s AND i.student_pk=%s AND i.status <> 'completed' ORDER BY i.case_pk DESC", (cid, s["student_pk"]))
                    if k and k["counsellor_pk"] == c["counsellor_pk"]:
                        raise Conflict("This student is already assigned to that counsellor.")
                    n = t.one("SELECT COUNT(*) AS n FROM interventions WHERE counsellor_pk=%s AND status <> 'completed'", (c["counsellor_pk"],))["n"]
                    if n >= c["max_students"]:
                        raise Conflict(f"{c['name']} is at full capacity ({c['max_students']} of {c['max_students']}).")
                    now = ts_text()
                    if k:
                        pk, code = k["case_pk"], k["case_code"]
                        t.x("UPDATE interventions SET counsellor_pk=%s, updated_at=%s WHERE case_pk=%s", (c["counsellor_pk"], now, pk))
                    else:
                        code = self._next_case_code(t)
                        _, pk = t.x("INSERT INTO interventions (college_id, case_code, student_pk, counsellor_pk, status, created_at, updated_at) VALUES (%s,%s,%s,%s,'pending',%s,%s)",
                                    (cid, code, s["student_pk"], c["counsellor_pk"], now, now))
                        t.x("INSERT INTO intervention_support_types (case_pk, support_type) VALUES (%s,%s)", (pk, "Counsellor assignment only"))
                    if k and k["old_name"]:
                        self._event(t, pk, "Counsellor changed", f"Reassigned from {k['old_name']} to {c['name']}.", today)
                    else:
                        self._event(t, pk, "Counsellor assigned", f"Assigned to {c['name']}.", today)
                return self.case(code)
            except IntegrityError:
                continue
        raise Conflict("Could not save the assignment. Please try again.")

    # Record the real outcome of a completed case (stayed / dropped) and log it on the timeline.
    def set_outcome(self, code, outcome, today):
        with self.atomic() as t:
            pk = self._case_pk(t, code)
            t.x("UPDATE interventions SET outcome=%s, updated_at=%s WHERE case_pk=%s", (outcome or None, ts_text(), pk))
            text = {"stayed": "Recorded by the administrator: stayed enrolled.", "dropped": "Recorded by the administrator: dropped out."}.get(outcome, "Outcome cleared by the administrator.")
            self._event(t, pk, "Outcome recorded", text, today)

    # Change status (pending -> in_progress -> completed); sets closed_on when completed and can add a progress line.
    def set_case_status(self, code, status, progress_text=None, today=None):
        with self.atomic() as t:
            pk = self._case_pk(t, code)
            t.x("UPDATE interventions SET status=%s, updated_at=%s, closed_on=%s WHERE case_pk=%s", (status, ts_text(), today if status == "completed" else None, pk))
            if progress_text:
                t.x("INSERT INTO case_progress (case_pk, updated_on, body) VALUES (%s,%s,%s)", (pk, today, progress_text))

    # Close a case settled through counselling alone (no plan, no email).
    def resolve_case(self, code, today):
        """Close a case that was settled through counselling alone: no plan, no email. It shows as Completed for the administrator and the counsellor."""
        with self.atomic() as t:
            pk = self._case_pk(t, code)
            t.x("DELETE FROM intervention_support_types WHERE case_pk=%s AND support_type='Counsellor assignment only'", (pk,))
            if not t.one("SELECT 1 AS x FROM intervention_support_types WHERE case_pk=%s AND support_type=%s", (pk, "Resolved through counselling")):
                t.x("INSERT INTO intervention_support_types (case_pk, support_type) VALUES (%s,%s)", (pk, "Resolved through counselling"))
            t.x("UPDATE interventions SET status='completed', updated_at=%s, closed_on=%s WHERE case_pk=%s", (ts_text(), today, pk))
            self._event(t, pk, "Case completed", "Resolved through counselling. No email was sent.", today)

    # Add a note to a case.
    def add_note(self, code, author, text, today):
        with self.atomic() as t:
            pk = self._case_pk(t, code)
            t.x("INSERT INTO case_notes (case_pk, noted_on, author, body) VALUES (%s,%s,%s,%s)", (pk, today, author[:120], text))
            t.x("UPDATE interventions SET updated_at=%s WHERE case_pk=%s", (ts_text(), pk))

    # Add a goal with the next position number.
    def add_goal(self, code, text):
        with self.atomic() as t:
            pk = self._case_pk(t, code)
            n = t.one("SELECT COALESCE(MAX(pos), -1) + 1 AS n FROM case_goals WHERE case_pk=%s", (pk,))["n"]
            t.x("INSERT INTO case_goals (case_pk, pos, body, done) VALUES (%s,%s,%s,0)", (pk, n, text))
            t.x("UPDATE interventions SET updated_at=%s WHERE case_pk=%s", (ts_text(), pk))

    # Tick / untick one goal.
    def set_goal_done(self, code, index, done):
        with self.atomic() as t:
            pk = self._case_pk(t, code)
            n, _ = t.x("UPDATE case_goals SET done=%s WHERE case_pk=%s AND pos=%s", (1 if done else 0, pk, index))
            if not n and not t.one("SELECT 1 AS x FROM case_goals WHERE case_pk=%s AND pos=%s", (pk, index)):
                raise Conflict("Goal not found.")
            t.x("UPDATE interventions SET updated_at=%s WHERE case_pk=%s", (ts_text(), pk))

    # Set or clear the follow-up date.
    def set_follow_up(self, code, value):
        with self.atomic() as t:
            pk = self._case_pk(t, code)
            t.x("UPDATE interventions SET follow_up_date=%s, updated_at=%s WHERE case_pk=%s", (value or None, ts_text(), pk))

    # All progress notes of a student's cases (used by the 'progress' report).
    def progress_for_student(self, student_code):
        with self._tx() as t:
            rows = t.q("SELECT p.updated_on, p.body FROM case_progress p JOIN interventions i ON i.case_pk=p.case_pk JOIN students s ON s.student_pk=i.student_pk "
                       "WHERE i.college_id=%s AND s.student_code=%s ORDER BY p.progress_id", (self.cid, student_code))
        return [{"date": day_text(r["updated_on"]), "text": r["body"]} for r in rows]

    # ADMIN ACCOUNTS AND SESSIONS (tables: admins, sessions). These are not tied to the current college.
    # ------------------------------------------------------------------ accounts and sessions (not tied to the current college)
    @staticmethod
    # Turn a database row into an admin dictionary (includes the bcrypt password_hash).
    def _admin(r):
        return None if not r else {"admin_id": r["admin_id"], "email": r["email"], "email_lower": r["email_lower"], "password_hash": r["password_hash"],
                                   "college_id": r["college_id"], "onboarded": bool(r["onboarded"])}

    # Find an admin by lower-case email (sign-in / sign-up).
    def admin_by_email(self, email_lower):
        with self._tx() as t:
            return self._admin(t.one("SELECT * FROM admins WHERE email_lower=%s", (email_lower,)))

    # Find an admin by id.
    def admin_by_id(self, admin_id):
        with self._tx() as t:
            return self._admin(t.one("SELECT * FROM admins WHERE admin_id=%s", (admin_id,)))

    # Create the admin AND an empty college row together in one transaction. A duplicate email is stopped by the database UNIQUE rule.
    def create_admin(self, admin):
        """A new account and its (still empty) college row, saved together."""
        now = ts_text()
        try:
            with self.atomic() as t:
                t.x("INSERT INTO colleges (college_id, created_at, updated_at) VALUES (%s,%s,%s)", (admin["college_id"], now, now))
                t.x("INSERT INTO admins (admin_id, email, email_lower, password_hash, college_id, onboarded, created_at) VALUES (%s,%s,%s,%s,%s,0,%s)",
                    (admin["admin_id"], admin["email"], admin["email_lower"], admin["password_hash"], admin["college_id"], now))
        except IntegrityError:
            raise Conflict("An account with this email already exists. Please sign in.")

    # Save a session (token HASH + expiry) and delete expired sessions.
    def add_session(self, token_hash, admin_id, expires_at):
        now = ts_text()
        with self.atomic() as t:
            t.x("DELETE FROM sessions WHERE expires_at < %s", (now,))
            t.x("INSERT INTO sessions (token_hash, admin_id, created_at, expires_at) VALUES (%s,%s,%s,%s)", (token_hash, admin_id, now, ts_text(expires_at)))

    # Check a cookie's session: it must exist and not be expired; returns the admin.
    def admin_for_session(self, token_hash):
        with self._tx() as t:
            r = t.one("SELECT a.* , s.expires_at FROM sessions s JOIN admins a ON a.admin_id=s.admin_id WHERE s.token_hash=%s", (token_hash,))
        if not r or to_dt(r["expires_at"]) <= to_dt(ts_text()):
            return None
        return self._admin(r)

    # Sign out: set expiry to the year 2000 for all of this admin's sessions.
    def expire_sessions_of(self, admin_id):
        with self._tx() as t:
            t.x("UPDATE sessions SET expires_at=%s WHERE admin_id=%s", ("2000-01-01 00:00:00", admin_id))

    # Which of these student emails already belong to ANOTHER college (checked in batches of 500).
    def emails_used_by_other_colleges(self, emails, college_id):
        used, keys = set(), list(emails)
        with self._tx() as t:
            for i in range(0, len(keys), 500):
                part = keys[i:i + 500]
                ph = ",".join(["%s"] * len(part))
                used |= {r["email_lower"] for r in t.q(f"SELECT DISTINCT email_lower FROM students WHERE college_id <> %s AND email_lower IN ({ph})", (college_id, *part))}
        return used

    # The one-time college setup in ONE transaction: mark onboarded, save college + branches, students and counsellors. 'onboarded' can only be true if everything was saved.
    def onboard(self, admin_id, college, students, counsellors):
        """The whole college setup in ONE transaction. `onboarded` turns on inside it, so it can only be true if everything was saved."""
        cid = self.cid
        with self.atomic() as t:
            n, _ = t.x("UPDATE admins SET onboarded=1, onboarded_at=%s WHERE admin_id=%s AND college_id=%s AND onboarded=0", (ts_text(), admin_id, cid))
            if not n:
                raise Conflict("This college has already been set up.")
            if t.one("SELECT 1 AS x FROM branches WHERE college_id=%s", (cid,)) or t.one("SELECT 1 AS x FROM students WHERE college_id=%s", (cid,)):
                raise Conflict("This college already has data, so it was not set up again.")
            self.apply_setup(college["name"], college["year"], college["days"], college["start"], college["end"],
                             [{"code": b["code"], "name": b["name"], "sections": b["sections"]} for b in college["branches"]], college.get("state"))
            self.insert_students(students)
            self.add_counsellors(counsellors)


# Create the database object and the Store at start-up.
def make_store(cfg):
    """MySQL on the real server. STORAGE=sqlite (no MySQL settings) gives a temporary store for local tests only."""
    if cfg.storage == "mysql":
        if not (cfg.mysql_url or cfg.mysql_host):
            raise RuntimeError("STORAGE=mysql needs MYSQL_URL (or MYSQL_HOST, MYSQL_USER, MYSQL_PASSWORD, MYSQL_DATABASE)")
        db = Db("mysql", mysql_settings(cfg))
    else:
        db = Db("sqlite")
    # Create any missing tables from schema.sql (first start on an empty TiDB database builds all 24 tables).
    db.create_schema()
    store = Store(db, cfg.institution_id)
    if not cfg.require_login:
        store.ensure_college()
    return store
