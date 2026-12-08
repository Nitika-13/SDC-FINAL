"""All website logic in plain Python. main.py only turns web requests into calls to this class."""
# ==================================================================================================
# BUSINESS LOGIC of the website (the 'brain'). main.py receives a web request and calls one method here;
# this file applies the rules and calls store.py to read/write the database.
# Main parts (search for these method names):
#   get_state            - everything the dashboard shows        predict_one / predict_many - run the model
#   upload_check/import  - student file upload                    make_draft - AI or template support plan
#   approve_case / case_plan (sends the email) / case_assign / case_advance / case_resolve - the case workflow
# Errors: raise Fail(status, message) -> main.py turns it into a clean JSON error.
# ==================================================================================================
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone

from . import drafts, schemes, upload
from .constants import AVAILABILITY, COUNSELLOR_NAMES, MAX_STUDENTS, SUPPORT_TYPES
from .llm import LLM, LLMError
from .store import Conflict
from .constants import STATES
from .mailer import Mailer, MailError
from .util import link_ok, parse_days, split_hours
from .model_client import ModelClient, ModelError, missing_inputs, payload

# Working-day names, branch-code and time patterns used to validate setup input.
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
CODE = re.compile(r"^[A-Z0-9&-]{1,10}$")
# Every new case starts with these two goals.
DEFAULT_GOALS = ["Meet the counsellor for the first session", "Review the support plan together after two weeks"]


# Current UTC time.
def now():
    return datetime.now(timezone.utc)


# Any stored date/datetime -> 'YYYY-MM-DD' text for the website.
def day(v):
    """Any stored date or datetime -> 'YYYY-MM-DD' for the website."""
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date().isoformat()
    return str(v)[:10]


# Performance label from the latest semester: pass rate under 60% = 'Needs attention'; all passed with SGPA >= 7 = 'Good'; otherwise 'Average'.
def band(sem):
    if not sem:
        return "No results yet"
    rate = sem["passed"] / sem["registered"] if sem["registered"] else 0
    return "Needs attention" if rate < 0.6 else ("Good" if rate == 1 and sem["sgpa"] >= 7 else "Average")


# Extra display fields (class, latest SGPA, latest pass rate) calculated from a student's data.
def derived(s):
    last = s["semesters"][-1] if s.get("semesters") else None
    return {"class": f"{s['branch']}-{s['section']}", "checkpoint": "C", "year": 1,
            "performance_band": band(last), "latest_sgpa": last["sgpa"] if last else None,
            "latest_pass_rate": round(last["passed"] / last["registered"], 3) if last and last["registered"] else None}


# An EXPECTED error with an HTTP status and a message that is safe to show the user (404 not found, 400 bad input, 409 conflict...).
class Fail(Exception):
    def __init__(self, status, message, **extra):
        self.status, self.message, self.extra = status, message, extra


# All website actions in one class.
class Service:
    # Wires the parts together: database (store), model client, Gemini client, email sender and link checker. Tests can pass in fakes.
    def __init__(self, cfg, store, model=None, llm=None, link_check=None, mailer=None):
        self.cfg = cfg
        self.db = store          # every call works on the logged-in college only (see store.py)
        self.model = model or ModelClient(cfg.model_api_url, cfg.model_timeout)
        self.llm = llm or LLM(cfg)
        self.mailer = mailer or Mailer(cfg)
        self.link_check = link_check or link_ok     # opens a web address to see that it works

    # SETUP HELPERS.
    # ------------------------------------------------------------------ setup helpers
    def _setup(self):
        return self.db.setup()

    # Counsellor list with each one's current number of OPEN cases (cur) next to their maximum (max).
    def _counsellors(self):
        active = self.db.active_counts()
        return [{"id": c["id"], "name": c["name"], "dept": c["dept"], "max": c["max"], "cur": active.get(c["id"], 0), "avail": c["avail"],
                 "email": c["email"], "status": c["status"], "active": c["active"]} for c in self.db.counsellors()]

    # Older single-college setup only: creates 2 placeholder counsellors for each new branch.
    def _new_counsellors(self, branch_codes):
        """Old single-college setup only: two placeholder counsellors per new branch."""
        existing = self.db.counsellors()
        n = max([int(c["id"][1:]) for c in existing if re.match(r"^C\d+$", c["id"])] or [0])
        used = {c["name"] for c in existing}
        items = []
        for bi, code in enumerate(branch_codes):
            for k in range(2):
                n += 1
                name = next((x for x in COUNSELLOR_NAMES if x not in used), f"Counsellor {n}")
                used.add(name)
                days_t, hours_t = AVAILABILITY[(bi + k) % 3].split(" ")
                a, b = split_hours(hours_t)
                items.append({"id": f"C{n:03d}", "name": name, "email": None, "dept": code, "max": MAX_STUDENTS, "days": parse_days(days_t),
                              "start": a, "end": b, "status": "Active"})
        if items:
            self.db.add_counsellors(items)

    # SHAPING: convert database records into the names/format the web pages use.
    # ------------------------------------------------------------------ shaping for the website
    @staticmethod
    # Accept a prediction in either format (raw model answer or the stored short format) and return the short format.
    def _pred_from_raw(p):
        if "predicted_outcome" in p:
            return {"outcome": p["predicted_outcome"], "probs": p["probabilities"], "p": p["dropout_probability"],
                    "flag": bool(p["flag_for_counsellor_review"]), "factors": p.get("top_factors", []),
                    "thr": p["review_threshold"], "ver": p["model_version"], "cp": p["checkpoint"]}
        keys = ("outcome", "probs", "p", "flag", "factors", "thr", "ver", "cp")
        return {k: p[k] for k in keys} if all(k in p for k in keys) else None

    # One student as the page needs it: personal/academic fields, latest prediction and prediction history (dates + dropout probability).
    def _ui_student(self, d, preds):
        pred = d.get("prediction") and self._pred_from_raw(d["prediction"])
        hist = [{"date": day(p.get("predicted_at")), "outcome": p.get("outcome") or p.get("predicted_outcome"),
                 "p": p.get("p", p.get("dropout_probability"))} for p in preds]
        fee = d.get("fee_status") or (None if d.get("fee_dues") is None else ("Pending" if d["fee_dues"] else "Paid"))
        return {"id": d["student_id"], "name": d["name"], "email": d.get("email"), "branch": d["branch"], "section": d["section"],
                "age": d.get("age_at_enrollment"), "gender": d.get("gender"), "hostel": d.get("hostel"),
                "firstGen": d.get("first_generation"), "scholarship": d.get("scholarship"), "fee": fee,
                "prevQ": d.get("previous_qualification_percent"), "adm": d.get("admission_percent"),
                "sems": d.get("semesters", []), "failedSubjects": d.get("failed_subjects") or "", "predicted": bool(pred), "pred": pred or None, "hist": hist}

    @staticmethod
    # One case as the page needs it: status, support types, notes, progress, dates, timeline log and goals.
    def _ui_case(k):
        return {"id": k["case_id"], "sid": k["student_id"], "cid": k["counsellor_id"], "status": k["status"],
                "types": k.get("support_types", []),
                "notes": [{"date": day(n.get("date")), "author": n.get("author", ""), "text": n.get("text", "")} for n in k.get("notes", [])],
                "progress": [{"date": day(p.get("date")), "text": p.get("text", "")} for p in k.get("progress_updates", [])],
                "opened": day(k.get("created_at")), "follow": day(k.get("follow_up_date")),
                "closed": day(k.get("closed_on")), "outcome": k.get("outcome"),
                "log": [{"d": day(e.get("date")), "t": e.get("title", ""), "x": e.get("text", "")} for e in k.get("events", [])],
                "goals": [{"t": g["t"], "done": bool(g.get("done"))} for g in k.get("goals", [])]}

    # Load one student and shape it (404 if not found).
    def _student_ui_by_id(self, sid):
        d = self.db.student(sid)
        if not d:
            raise Fail(404, "Student not found.")
        return self._ui_student(d, self.db.prediction_history(sid).get(sid, []))

    # ENDPOINTS (each is called from a route in main.py).
    # ------------------------------------------------------------------ endpoints
    # Health check: which storage is used, whether the model is configured, whether the AI is connected.
    def health(self, ctx):
        return 200, {"status": "ok", "storage": self.db.kind, "model_configured": self.model.configured,
                     "ai_connected": self.llm.configured}

    # THE DASHBOARD LOAD: returns settings, all students with predictions, counsellors with workload, all cases, and config flags in ONE call.
    def get_state(self, ctx):
        hist = self.db.prediction_history()
        students = [self._ui_student(d, hist.get(d["student_id"], [])) for d in self.db.students()]
        cases = [self._ui_case(k) for k in self.db.cases()]
        return 200, {"today": date.today().isoformat(), "setup": self._setup(), "students": students,
                     "counsellors": self._counsellors(), "cases": cases,
                     "config": {"storage": self.db.kind, "model": self.model.configured, "ai": self.llm.configured,
                                "ai_label": self.cfg.llm_model if self.llm.configured else None,
                                "upload_mb": self.cfg.max_upload_mb}}

    # Save college settings (older flow). Validates name, working days, hours, 1-12 branches with unique codes and at least one section each.
    def save_setup(self, ctx):
        b = ctx.body or {}
        college = str(b.get("college", "")).strip()
        days = [d for d in b.get("days", []) if d in DAYS]
        start, end = str(b.get("start", "")), str(b.get("end", ""))
        if not college:
            raise Fail(400, "Please enter the college name.")
        if not days:
            raise Fail(400, "Choose at least one working day.")
        if not (HHMM.match(start) and HHMM.match(end) and start < end):
            raise Fail(400, "College hours must be valid, with the start before the end.")
        branches, seen = [], set()
        for x in b.get("branches", []):
            code = str(x.get("code", "")).strip().upper()
            secs = sorted({str(s).strip().upper() for s in x.get("sections", []) if str(s).strip()})
            if not CODE.match(code):
                raise Fail(400, f"\"{code}\" is not a valid branch short name. Use letters and numbers, up to 10 characters.")
            if code in seen:
                raise Fail(400, f"Two branches have the same short name ({code}).")
            if not secs:
                raise Fail(400, f"Branch {code} needs at least one section.")
            seen.add(code)
            branches.append({"code": code, "name": str(x.get("name") or code).strip()[:80], "sections": secs})
        if not 1 <= len(branches) <= 12:
            raise Fail(400, "Add between 1 and 12 branches.")
        # 'Fresh start' wipes this college's data in the browser-triggered flow (only inside this college).
        fresh = bool(b.get("fresh"))
        old = {x["code"] for x in self._setup()["branches"]}
        try:
            # Everything inside succeeds together or is rolled back (database transaction).
            with self.db.atomic():
                if fresh:
                    self.db.wipe_data()
                    new_codes = [x["code"] for x in branches]
                else:
                    gone = old - seen
                    if gone and self.db.count_students_in_branches(list(gone)):
                        raise Fail(409, "Branch " + ", ".join(sorted(gone)) + " still has students. Use Fresh start to rebuild the website.")
                    new_codes = [c for c in (x["code"] for x in branches) if c not in old]
                st_in = str(b.get("state") or "").strip()
                self.db.apply_setup(college, str(b.get("year") or "").strip(), days, start, end, branches, st_in if st_in in STATES else None)
                self._new_counsellors(new_codes)
        except Conflict as e:
            raise Fail(409, e.message)
        return self.get_state(ctx)

    # Add one branch (and placeholder counsellors for it). Refuses duplicates.
    def add_branch(self, ctx):
        code = str((ctx.body or {}).get("code", "")).strip().upper()
        secs = sorted({str(s).strip().upper() for s in (ctx.body or {}).get("sections", []) if str(s).strip()}) or ["A"]
        if not CODE.match(code):
            raise Fail(400, "That branch short name is not valid.")
        setup = self._setup()
        if not setup["college"]:
            raise Fail(409, "Save the college setup first.")
        if any(x["code"] == code for x in setup["branches"]):
            raise Fail(409, f"{code} is already in the setup.")
        try:
            with self.db.atomic():
                self.db.add_branch(code, code, secs)
                self._new_counsellors([code])
        except Conflict as e:
            raise Fail(409, e.message)
        return 200, {"setup": self._setup(), "counsellors": self._counsellors()}

    # Add one section to a branch.
    def add_section(self, ctx):
        code = str((ctx.body or {}).get("branch", "")).strip().upper()
        sec = str((ctx.body or {}).get("section", "")).strip().upper()
        setup = self._setup()
        br = next((x for x in setup["branches"] if x["code"] == code), None)
        if not br or not re.match(r"^[A-Z0-9]{1,3}$", sec):
            raise Fail(400, "That branch or section is not valid.")
        if sec not in br["sections"]:
            self.db.add_section(code, sec)
        return 200, {"setup": self._setup()}

    # STUDENT FILE UPLOAD. Three calls from the page: inspect -> check -> import.
    # ------------------------------------------------------------------ upload
    # Get the uploaded file and refuse it if it is larger than MAX_UPLOAD_MB.
    def _file(self, ctx):
        if not ctx.file:
            raise Fail(400, "Choose a file to upload.")
        name, data = ctx.file
        if len(data) > self.cfg.max_upload_mb * 1024 * 1024:
            raise Fail(413, f"The file is larger than {self.cfg.max_upload_mb} MB.")
        return name, data

    # STEP 1: read the file and return its columns, a preview and the guessed column mapping.
    def upload_inspect(self, ctx):
        name, data = self._file(ctx)
        try:
            return 200, upload.inspect(data, name, ctx.form.get("sheet") or None, self.cfg.max_upload_rows)
        except upload.UploadError as e:
            raise Fail(400, str(e))

    # Read the file, apply the admin's column mapping and validate every row (upload.check). Shared by 'check' and 'import'.
    def _checked(self, ctx):
        name, data = self._file(ctx)
        setup = self._setup()
        if not setup["branches"]:
            raise Fail(409, "Set up the college and its branches before uploading students.")
        try:
            df, _, _ = upload.read_file(data, name, ctx.form.get("sheet") or None, self.cfg.max_upload_rows)
            mapping = json.loads(ctx.form.get("mapping") or "{}")
            existing = {d["student_id"]: d for d in self.db.students()}
            return upload.check(df, mapping, setup, set(existing)), existing, setup
        except upload.UploadError as e:
            raise Fail(400, str(e))
        except (ValueError, TypeError):
            raise Fail(400, "The column choices could not be read. Upload the file again.")

    # STEP 2: report how many rows are fine, how many will update existing students, and the exact mistakes in the rest. Nothing is saved.
    def upload_check(self, ctx):
        res, _, _ = self._checked(ctx)
        ok = [{k: v for k, v in r.items()} for r in res["ok"]]
        return 200, {"ok_count": len(ok), "update_count": res["updates"], "bad": res["bad"][:200], "bad_count": len(res["bad"]),
                     "unknown_branches": res["unknown_branches"], "branch_sections": res["branch_sections"], "unknown_sections": res["unknown_sections"],
                     "missing": res["missing"], "notes": res["notes"]}

    # STEP 3: save the good rows in ONE transaction. New students are inserted; existing students (same ID) are updated.
    def upload_import(self, ctx):
        res, existing, setup = self._checked(ctx)
        if res["missing"]:
            raise Fail(400, "These required columns are not matched: " + ", ".join(res["missing"]))
        added = updated = cleared = 0
        new_docs = []
        try:
            with self.db.atomic():
                for rec in res["ok"]:
                    was = rec.pop("_exists")
                    fee_dues = rec.pop("fee_dues", None)
                    if was:
                        cur = existing[rec["student_id"]]
                        merged = {**cur, **rec, **({} if fee_dues is None else {"fee_dues": fee_dues})}
                        # If the model inputs of an existing student changed, their old prediction is cleared (it would be out of date) and they must be predicted again.
                        changed = payload(merged) != payload(cur)
                        fields = {k: v for k, v in rec.items() if k != "student_id"}
                        self.db.update_student(rec["student_id"], fields, clear_prediction=changed)
                        cleared += 1 if changed and cur.get("prediction") else 0
                        updated += 1
                    else:
                        new_docs.append(rec)
                        added += 1
                if new_docs:
                    self.db.insert_students(new_docs)
                # Record this upload (file name, counts) in upload_batches for traceability.
                self.db.add_batch(ctx.file[0], added, updated, len(res["bad"]))
        except Conflict as e:
            raise Fail(409, e.message)
        return 200, {"added": added, "updated": updated, "skipped": len(res["bad"]), "predictions_cleared": cleared}

    # PREDICTION: sends students to the model service and saves the answers.
    # ------------------------------------------------------------------ prediction
    # Predict one student. Possible results: not_found, missing_inputs (nothing is guessed), model_error, or ok (saved in predictions).
    def predict_one(self, sid):
        d = self.db.student(sid)
        if not d:
            return {"id": sid, "status": "not_found"}
        miss = missing_inputs(d)
        if miss:
            return {"id": sid, "status": "missing_inputs", "missing": miss}
        try:
            out = self.model.predict(d)
        except ModelError as e:
            return {"id": sid, "status": "model_error", "error": str(e)}
        self.db.save_prediction(sid, out)
        return {"id": sid, "status": "ok"}

    # Predict one student and return the updated student (errors become 404 / 422 / 502).
    def predict_student(self, ctx):
        r = self.predict_one(ctx.params["student_id"])
        if r["status"] == "not_found":
            raise Fail(404, "Student not found.")
        if r["status"] == "missing_inputs":
            raise Fail(422, "The model needs more information before it can run: " + ", ".join(r["missing"]) + ". Nothing was guessed.", missing=r["missing"])
        if r["status"] == "model_error":
            raise Fail(502, r["error"])
        return 200, {"student": self._student_ui_by_id(r["id"])}

    # Predict up to 25 students at once. The slow part is waiting for the model service, so those calls run side by side (6 at a time); database writes stay one after another.
    def predict_many(self, ctx):
        """Up to 25 students at once. The slow part is waiting for the model service, so those calls run side by side (6 at a time).
        Database reads and writes stay one after another."""
        ids = list(dict.fromkeys(str(i) for i in (ctx.body or {}).get("ids", [])))[:25]
        results, jobs = {}, {}
        for i in ids:
            d = self.db.student(i)
            miss = missing_inputs(d) if d else None
            if not d:
                results[i] = {"id": i, "status": "not_found"}
            elif miss:
                results[i] = {"id": i, "status": "missing_inputs", "missing": miss}
            else:
                jobs[i] = d
        if jobs:
            with ThreadPoolExecutor(max_workers=min(6, len(jobs))) as ex:
                futures = {i: ex.submit(self.model.predict, d) for i, d in jobs.items()}
            for i, f in futures.items():
                try:
                    self.db.save_prediction(i, f.result())
                    results[i] = {"id": i, "status": "ok"}
                except ModelError as e:
                    results[i] = {"id": i, "status": "model_error", "error": str(e)}
        ordered = [results[i] for i in ids]
        students = [self._student_ui_by_id(r["id"]) for r in ordered if r["status"] == "ok"]
        return 200, {"results": ordered, "students": students}

    # SUPPORT-PLAN DRAFTS AND THE CASE WORKFLOW.
    # ------------------------------------------------------------------ drafts and cases
    # Create a draft support plan for a student. Order of decisions:
    #  no prediction yet -> refuse | no AI key -> standard template | support type not AI-able -> template | scholarship -> AI search + link check
    #  | otherwise -> ask Gemini for JSON sections | AI fails or gives a bad shape -> standard template.
    # JUDGE: the staff always review the draft; it is labelled 'AI-written' or 'Standard template'.
    def make_draft(self, ctx):
        b = ctx.body or {}
        type_id = b.get("type")
        if type_id not in SUPPORT_TYPES:
            raise Fail(400, "Choose a type of support.")
        s = self.db.student(str(b.get("student_id", "")))
        if not s:
            raise Fail(404, "Student not found.")
        pred = s.get("prediction") and self._pred_from_raw(s["prediction"])
        if not pred:
            raise Fail(409, "Run the prediction for this student first.")
        setup = self._setup()
        progress = self.db.progress_for_student(s["student_id"])
        sections, source, note, links = None, "template", "", []
        state = setup.get("state") or drafts.clean_state(b.get("region"))      # the college's state, chosen at setup (exact list only)
        options = drafts.clean_options(b.get("options"), setup.get("days"))   # the counsellor's choices, checked against fixed lists
        # Names, IDs and emails are removed from the counsellor's note before it is used.
        options["note"] = drafts.redact_note(options["note"], s)             # only present when staff ticked the option; name, ID and email words removed
        if not self.llm.configured:
            note = "No AI assistant is connected. Standard text is shown."
        elif type_id not in drafts.AI_TYPES:
            note = "The AI is not used for this type. Standard text is shown."
        elif type_id == "schol":
            sections, links, note = self._scholarship_ai(state)
            source = "ai" if sections else "template"
        else:
            try:
                # Build the AI context (see drafts.llm_context: no personal data).
                ctxt = drafts.llm_context(type_id, setup, options, state)
                # LAST SAFETY NET: if the context contains any key that is not on the allowed list, stop - nothing is sent to the AI.
                if not set(ctxt) <= drafts.CONTEXT_KEYS:                  # last safety net: never send anything else
                    raise LLMError("blocked: the AI context must stay free of student data")
                # Call Gemini and accept the answer only if it has the expected shape.
                sections = drafts.clean_sections(self.llm.generate_json(drafts.SYSTEM + " " + drafts.TYPE_NOTES[type_id], ctxt))
                if sections:
                    source = "ai"
                else:
                    note = "The AI answer was not usable, so standard text is shown."
            # Any AI failure (key missing, 503 busy, bad answer) -> a short note for staff and the standard template is used instead.
            except LLMError as e:
                note = f"The AI assistant could not be used ({e}). Standard text is shown instead."
        # No usable AI sections -> standard template.
        if not sections:
            sections = drafts.template(s, pred, type_id, setup, progress, options)
        # Plain-language label put on every draft telling staff who wrote it and that they must review it.
        src_note = ("Scholarship names and links were found by an AI assistant using Google Search, and the server opened every link before adding it. "
                    "Staff must confirm each detail on the official site." if source == "ai" and type_id == "schol" else
                    "Written by an AI assistant from the subjects and reasons chosen by staff. It was given no name, ID, email or marks. Staff must review every line."
                    if source == "ai" else "Standard template text. No AI assistant wrote this draft.")
        # Add the standard opening and the 'draft for review' closing.
        sections = drafts.finish(sections, s, pred, src_note)
        # Rule-based scholarship cards (no AI) for scholarship / combined plans.
        cards = schemes.cards(s) if (type_id in ("schol", "comb") and not links) else []
        return 200, {"sections": sections, "source": source, "note": note, "schemes": cards, "links": links,
                     "reference": drafts.ref_code(self.db.cid, s["student_id"])}

    # Gemini searches the web for scholarships (only the STATE NAME is sent). The server then OPENS every link and keeps only the ones that work.
    def _scholarship_ai(self, state):
        """Gemini searches the web for scholarships in the college's state and national ones. Every address it gives is opened by the server;
        only the ones that work are kept. Only the state name is sent. Returns (sections or None, links, note)."""
        where = f"the state of {state}" if state else "India"
        try:
            text = self.llm.generate_grounded(drafts.SYSTEM_SCHOLARSHIP,
                                              f"Find scholarships and financial help for undergraduate engineering and technology college students in {where}. "
                                              "Include state schemes for that state and the main national schemes.")
        except LLMError as e:
            return None, [], f"The AI assistant could not be used ({e}). Standard text is shown instead."
        found = drafts.parse_schemes(text)
        if found:
            with ThreadPoolExecutor(max_workers=6) as ex:
                oks = list(ex.map(lambda x: self.link_check(x["url"]), found))
            found = [x for x, ok in zip(found, oks) if ok]
        if not found:
            return None, [], "The AI did not return links that could be opened, so standard text is shown instead."
        body = ("Scholarships and financial help that may suit students" + (f" in {state}" if state else "") + ". "
                "Each link opened when this draft was made. Please confirm who can apply and the dates on the official site.\n\n" +
                "\n".join(f"- {x['name']}: {x['who']}\n  Link: {x['url']}" for x in found))
        return [{"h": "Scholarship and financial assistance", "t": body}], found, ""

    # Approve a draft and open a case with a chosen counsellor. Rules: counsellor must be from the student's department; the counsellor must have room (max open cases).
    def approve_case(self, ctx):
        b = ctx.body or {}
        s = self.db.student(str(b.get("student_id", "")))
        c = self.db.counsellor(str(b.get("counsellor_id", "")))
        type_id = b.get("type")
        if not s or not c:
            raise Fail(404, "Student or counsellor not found.")
        if type_id not in SUPPORT_TYPES:
            raise Fail(400, "Choose a type of support.")
        if c["dept"] != s["branch"]:
            raise Fail(400, "Choose a counsellor from the student's department.")
        secs = drafts.clean_sections({"sections": b.get("sections")})
        if not secs:
            raise Fail(400, "The draft is empty or not valid.")
        try:
            k = self.db.create_case(s["student_id"], c["id"], [SUPPORT_TYPES[type_id]], DEFAULT_GOALS, secs, str(b.get("source", "template")), c["max"])
        except Conflict as e:
            raise Fail(409, e.message)
        return 200, {"case": self._ui_case(k), "counsellors": self._counsellors()}

    # SEND THE PLAN. The administrator approved a study plan and sent it. This opens a case for the student, or adds the plan to their open case.
    # EMAIL RULES: the address is ALWAYS the one saved for the student (never typed in the request). If email is set up, the email is sent FIRST;
    # if it fails, no case is created (error 502). If email is not set up, the case is still created and 'emailed' is false.
    def case_plan(self, ctx):
        """The administrator approved a study plan and sent it. Opens a case for the student, or adds the plan to their open case."""
        b = ctx.body or {}
        s = self.db.student(str(b.get("student_id", "")))
        if not s:
            raise Fail(404, "Student not found.")
        types = [str(x).strip()[:60] for x in (b.get("types") or []) if str(x).strip()][:6]
        secs = drafts.clean_sections({"sections": b.get("sections")})
        if not types:
            raise Fail(400, "Choose a type of support.")
        if not secs:
            raise Fail(400, "The plan is empty or not valid.")
        # The student's saved email address.
        email = (s.get("email") or "").strip()[:254]             # always the address stored for the student
        subject = " ".join(str(b.get("subject") or "Your study support plan").split())[:150]
        text = str(b.get("body") or "").strip()[:20000]
        emailed = False
        # Email is sent only when BREVO_API_KEY and MAIL_FROM are set.
        if self.mailer.configured:
            if not email:
                raise Fail(400, "This student has no email address on file.")
            if not text:
                raise Fail(400, "The email text is empty.")
            try:
                # Send through Brevo (see mailer.py).
                self.mailer.send(email, s["name"], subject, text)
                emailed = True
            except MailError as e:
                raise Fail(502, f"The email was not sent: {e}")
        try:
            # Save the plan sections and open the case (or add to the open case) in the database.
            k = self.db.open_plan_case(s["student_id"], types, DEFAULT_GOALS, secs, str(b.get("source", "template")), email, date.today().isoformat())
        except Conflict as e:
            raise Fail(409, e.message)
        return 200, {"case": self._ui_case(k), "counsellors": self._counsellors(), "emailed": emailed}

    # Assign (or re-assign) a counsellor to a student's case.
    def case_assign(self, ctx):
        b = ctx.body or {}
        try:
            k = self.db.assign_counsellor(str(b.get("student_id", "")), str(b.get("counsellor_id", "")), date.today().isoformat())
        except Conflict as e:
            raise Fail(409, e.message)
        return 200, {"case": self._ui_case(k), "counsellors": self._counsellors()}

    # After a case is completed, record the real result: stayed enrolled or dropped out. This is the data for judging how well the system worked.
    def case_outcome(self, ctx):
        k = self._case(ctx.params["case_id"])
        v = (ctx.body or {}).get("outcome") or ""
        if v not in ("", "stayed", "dropped"):
            raise Fail(400, "Choose stayed enrolled or dropped out.")
        if k["status"] != "completed":
            raise Fail(409, "The outcome can be recorded after the case is completed.")
        self.db.set_outcome(k["case_id"], v, date.today().isoformat())
        return self._case_reply(k["case_id"])

    # Load a case or return 404.
    def _case(self, cid):
        k = self.db.case(cid)
        if not k:
            raise Fail(404, "Case not found.")
        return k

    # Standard reply after any case change: the updated case + updated counsellor workloads.
    def _case_reply(self, cid):
        return 200, {"case": self._ui_case(self._case(cid)), "counsellors": self._counsellors()}

    # Move a case forward: pending -> in progress -> completed.
    def case_advance(self, ctx):
        k = self._case(ctx.params["case_id"])
        if k["status"] == "pending":
            self.db.set_case_status(k["case_id"], "in_progress")
        elif k["status"] == "in_progress":
            self.db.set_case_status(k["case_id"], "completed", "Case marked as completed.", date.today().isoformat())
        return self._case_reply(k["case_id"])

    # Close a case through counselling alone (no plan emailed).
    def case_resolve(self, ctx):
        """Staff finished the case through counselling alone (for example a misunderstanding or an attendance issue). No email is sent."""
        k = self._case(ctx.params["case_id"])
        if k["status"] == "completed":
            raise Fail(409, "This case is already completed.")
        self.db.resolve_case(k["case_id"], date.today().isoformat())
        return self._case_reply(k["case_id"])

    # Add a note (max 1000 characters) written by the case's counsellor.
    def case_note(self, ctx):
        k = self._case(ctx.params["case_id"])
        text = str((ctx.body or {}).get("text", "")).strip()[:1000]
        if not text:
            raise Fail(400, "Write the note first.")
        c = self.db.counsellor(k["counsellor_id"])
        self.db.add_note(k["case_id"], c["name"] if c else "Counsellor", text, date.today().isoformat())
        return self._case_reply(k["case_id"])

    # Add a goal to the case checklist (max 200 characters).
    def case_goal(self, ctx):
        k = self._case(ctx.params["case_id"])
        text = str((ctx.body or {}).get("text", "")).strip()[:200]
        if not text:
            raise Fail(400, "Write the goal first.")
        self.db.add_goal(k["case_id"], text)
        return self._case_reply(k["case_id"])

    # Tick / untick a goal.
    def case_goal_toggle(self, ctx):
        k = self._case(ctx.params["case_id"])
        try:
            self.db.set_goal_done(k["case_id"], int(ctx.params["index"]), bool((ctx.body or {}).get("done")))
        except Conflict as e:
            raise Fail(404, e.message)
        return self._case_reply(k["case_id"])

    # Set the follow-up date (must be YYYY-MM-DD).
    def case_follow(self, ctx):
        k = self._case(ctx.params["case_id"])
        v = (ctx.body or {}).get("date")
        if v and not re.match(r"^\d{4}-\d{2}-\d{2}$", str(v)):
            raise Fail(400, "Use a valid date.")
        self.db.set_follow_up(k["case_id"], v)
        return self._case_reply(k["case_id"])
