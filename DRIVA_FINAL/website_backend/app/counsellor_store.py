"""Database methods for the counsellor portal. Added as a mixin so store.py stays almost unchanged.
Sign-in lookups look across colleges (a counsellor does not have a college yet); everything after sign-in is limited to the
counsellor's own college and to the cases assigned to that counsellor."""
# DATABASE METHODS for the counsellor portal (kept in a separate mixin so store.py stays smaller).
# Sign-in lookups search ACROSS colleges (a counsellor has no college yet); everything after sign-in is limited to the
# counsellor's own college and to the cases assigned to that counsellor.
from .db import IntegrityError
from .store import Conflict, today_text
from .util import day_text, to_dt, ts as ts_text

# The profile columns a counsellor can fill in.
PROFILE_FIELDS = ("gender", "phone", "designation", "qualification", "office", "languages", "about")


# Added to the main Store class (store.py) as extra methods.
class CounsellorMixin:
    # ------------------------------------------------------------------ sign-in and sessions
    # Find every counsellor with this email in any college (joins counsellors with colleges to get the college name). Used only at sign-in.
    def counsellors_by_email(self, email_lower):
        """Every counsellor (in any college) with this email. Used only at sign-in."""
        with self._tx() as t:
            rows = t.q("SELECT c.counsellor_pk, c.college_id, c.counsellor_code, c.name, c.status, o.name AS college_name "
                       "FROM counsellors c JOIN colleges o ON o.college_id=c.college_id WHERE LOWER(c.email)=%s", (email_lower,))
        return [{"counsellor_pk": r["counsellor_pk"], "college_id": r["college_id"], "code": r["counsellor_code"], "name": r["name"],
                 "status": r["status"], "college_name": r["college_name"] or ""} for r in rows]

    # Save a new session (token HASH + expiry). Also deletes old expired sessions to keep the table small.
    def add_counsellor_session(self, token_hash, counsellor_pk, expires_at):
        now = ts_text()
        with self.atomic() as t:
            t.x("DELETE FROM counsellor_sessions WHERE expires_at < %s", (now,))
            t.x("INSERT INTO counsellor_sessions (token_hash, counsellor_pk, created_at, expires_at) VALUES (%s,%s,%s,%s)",
                (token_hash, counsellor_pk, now, ts_text(expires_at)))

    # Check a session: it must exist, not be expired, and the counsellor must not be Inactive. Returns who they are and which college.
    def counsellor_for_session(self, token_hash):
        with self._tx() as t:
            r = t.one("SELECT c.counsellor_pk, c.college_id, c.counsellor_code, c.name, c.status, s.expires_at "
                      "FROM counsellor_sessions s JOIN counsellors c ON c.counsellor_pk=s.counsellor_pk WHERE s.token_hash=%s", (token_hash,))
        if not r or to_dt(r["expires_at"]) <= to_dt(ts_text()) or r["status"] == "Inactive":
            return None
        return {"counsellor_pk": r["counsellor_pk"], "college_id": r["college_id"], "code": r["counsellor_code"], "name": r["name"]}

    # Sign out: set the expiry to the year 2000 so the session is dead.
    def expire_counsellor_sessions(self, counsellor_pk):
        with self._tx() as t:
            t.x("UPDATE counsellor_sessions SET expires_at=%s WHERE counsellor_pk=%s", ("2000-01-01 00:00:00", counsellor_pk))

    # ------------------------------------------------------------------ profile
    # Profile + college + department + working days + current workload (number of open cases), joined from several tables.
    def counsellor_profile(self, counsellor_pk):
        with self._tx() as t:
            r = t.one("SELECT c.counsellor_pk, c.counsellor_code, c.name, c.email, c.max_students, c.hours_start, c.hours_end, c.status, "
                      "b.code AS dept_code, b.name AS dept_name, o.name AS college_name, o.academic_year, "
                      "p.gender, p.phone, p.designation, p.qualification, p.office, p.languages, p.about, p.is_demo "
                      "FROM counsellors c JOIN branches b ON b.branch_id=c.branch_id JOIN colleges o ON o.college_id=c.college_id "
                      "LEFT JOIN counsellor_profiles p ON p.counsellor_pk=c.counsellor_pk WHERE c.counsellor_pk=%s AND c.college_id=%s",
                      (counsellor_pk, self.cid))
            days = [d["weekday"] for d in t.q("SELECT weekday FROM counsellor_working_days WHERE counsellor_pk=%s", (counsellor_pk,))]
            load = t.one("SELECT COUNT(*) AS n FROM interventions WHERE counsellor_pk=%s AND status <> 'completed'", (counsellor_pk,))["n"]
        if not r:
            return None
        order = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        return {"id": r["counsellor_code"], "name": r["name"], "email": r["email"] or "", "dept": r["dept_code"], "deptName": r["dept_name"],
                "college": r["college_name"] or "", "year": r["academic_year"] or "", "max": int(r["max_students"]), "load": int(load),
                "days": [d for d in order if d in days], "hours": f"{r['hours_start']}-{r['hours_end']}", "status": r["status"],
                "gender": r["gender"] or "", "phone": r["phone"] or "", "designation": r["designation"] or "",
                "qualification": r["qualification"] or "", "office": r["office"] or "", "languages": r["languages"] or "",
                "about": r["about"] or "", "demo": bool(r["is_demo"]), "saved": r["is_demo"] is not None}

    # Update the profile row, or insert it the first time. is_demo marks made-up demo details.
    def save_counsellor_profile(self, counsellor_pk, fields, is_demo=0):
        vals = [fields.get(k) or None for k in PROFILE_FIELDS]
        now = ts_text()
        with self.atomic() as t:
            if not t.one("SELECT 1 AS x FROM counsellors WHERE counsellor_pk=%s AND college_id=%s", (counsellor_pk, self.cid)):
                raise Conflict("Counsellor not found.")
            n, _ = t.x("UPDATE counsellor_profiles SET gender=%s, phone=%s, designation=%s, qualification=%s, office=%s, languages=%s, about=%s, "
                       "is_demo=%s, updated_at=%s WHERE counsellor_pk=%s", (*vals, is_demo, now, counsellor_pk))
            if not n:
                t.x("INSERT INTO counsellor_profiles (counsellor_pk, gender, phone, designation, qualification, office, languages, about, is_demo, updated_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", (counsellor_pk, *vals, is_demo, now))

    # ------------------------------------------------------------------ cases of this counsellor
    # Codes of the cases assigned to this counsellor.
    def my_case_codes(self, counsellor_pk):
        with self._tx() as t:
            rows = t.q("SELECT case_code FROM interventions WHERE college_id=%s AND counsellor_pk=%s ORDER BY case_code", (self.cid, counsellor_pk))
        return [r["case_code"] for r in rows]

    # SECURITY: returns the case only if it is assigned to this counsellor in this college.
    def my_case(self, counsellor_pk, case_code):
        """The case only if it is assigned to this counsellor (in this college). Otherwise None."""
        with self._tx() as t:
            r = t.one("SELECT case_pk, status FROM interventions WHERE college_id=%s AND case_code=%s AND counsellor_pk=%s",
                      (self.cid, case_code, counsellor_pk))
        return r

    # Get the 3 follow-up sessions for each case; creates missing rows as 'scheduled' with no date.
    def sessions_for(self, case_codes):
        """{case_code: [three session dicts]}. Missing sessions are created as 'scheduled' with no date."""
        if not case_codes:
            return {}
        out = {}
        with self.atomic() as t:
            ph = ",".join(["%s"] * len(case_codes))
            pks = {r["case_pk"]: r["case_code"] for r in t.q(f"SELECT case_pk, case_code FROM interventions WHERE college_id=%s AND case_code IN ({ph})", (self.cid, *case_codes))}
            have = {}
            for r in t.q(f"SELECT case_pk, session_no, status, on_date, next_on, summary FROM case_sessions WHERE case_pk IN ({','.join(['%s'] * len(pks))})", list(pks)) if pks else []:
                have.setdefault(r["case_pk"], {})[int(r["session_no"])] = r
            now = ts_text()
            for pk in pks:
                for no in (1, 2, 3):
                    if no not in have.get(pk, {}):
                        try:
                            t.x("INSERT INTO case_sessions (case_pk, session_no, status, updated_at) VALUES (%s,%s,'scheduled',%s)", (pk, no, now))
                        except IntegrityError:
                            pass
                        have.setdefault(pk, {})[no] = {"session_no": no, "status": "scheduled", "on_date": None, "next_on": None, "summary": None}
            for pk, code in pks.items():
                out[code] = [{"no": no, "status": have[pk][no]["status"], "date": day_text(have[pk][no]["on_date"]),
                              "next": day_text(have[pk][no]["next_on"]), "summary": have[pk][no]["summary"] or ""} for no in (1, 2, 3)]
        return out

    # Save one session, add a line on the case timeline, and (if held) add the counsellor's summary as a case note the admin can read.
    def update_session(self, case_code, no, status, on_date, next_on, summary, who):
        """Save one session and write a line on the case timeline, which the administrator sees in Tracked cases."""
        with self.atomic() as t:
            c = t.one("SELECT case_pk FROM interventions WHERE college_id=%s AND case_code=%s", (self.cid, case_code))
            if not c:
                raise Conflict("Case not found.")
            pk = c["case_pk"]
            now = ts_text()
            n, _ = t.x("UPDATE case_sessions SET status=%s, on_date=%s, next_on=%s, summary=%s, updated_at=%s WHERE case_pk=%s AND session_no=%s",
                       (status, on_date, next_on, summary or None, now, pk, no))
            if not n:
                t.x("INSERT INTO case_sessions (case_pk, session_no, status, on_date, next_on, summary, updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    (pk, no, status, on_date, next_on, summary or None, now))
            if status == "held":
                title, text = f"Session {no} held", f"{who} met the student on {on_date}.\n" + (summary or "")
            elif status == "missed":
                title, text = f"Session {no} missed", f"The student missed session {no} (planned {on_date}). Scheduled again for {next_on}." + (f" {summary}" if summary else "")
            else:
                title, text = f"Session {no} scheduled", f"{who} scheduled session {no} for {on_date}."
            self._event(t, pk, title, text, today_text())
            if status == "held" and summary:               # the counsellor's note: this is what the administrator reads in Tracked cases
                t.x("INSERT INTO case_notes (case_pk, noted_on, author, body) VALUES (%s,%s,%s,%s)", (pk, today_text(), who[:120], f"Session {no}: {summary}"[:1000]))
            t.x("UPDATE interventions SET updated_at=%s WHERE case_pk=%s", (now, pk))
