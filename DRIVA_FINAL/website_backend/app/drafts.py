"""Support-plan drafts. The AI writes the wording; a plain template is used when no AI is connected or it fails.
The AI (Gemini) sees no student information at all: no name, ID, phone, email, marks, branch or model result. The counsellor's note is sent only when
staff tick "Provide the counsellor's note to the AI", and then with the student's name, ID and email words removed first."""
import re
import hashlib
import json

from .constants import STATES
from .util import DAYS, clean_subjects

SYSTEM = (
    "You help college staff write study-support text for Indian college students. "
    "You are given the subjects a student still has to clear and the reasons a counsellor chose, but never any name, ID, email, marks or risk result, and you must not ask for any. "
    "Do not invent deadlines, amounts, scholarship names, links or eligibility. Do not promise results. "
    "Write in plain, warm, second-person language (\"you\"). Keep a calm, practical tone. "
    'Return only JSON: {"sections":[{"h":"heading","t":"plain text, hyphen bullets allowed"}]} using exactly the headings you are told to use.')
SYSTEM_SCHOLARSHIP = (
    "You help college staff in India find scholarships and financial help for undergraduate engineering and technology students. "
    "Use Google Search and use only official government sites or well-known recognised organisations. Give real, current schemes only. "
    "If you are not sure that a scheme or its web address is real, leave it out. Do not say that any student is eligible. "
    "Answer with 4 to 6 lines and nothing else. Each line has exactly this form, with the vertical bar between the three parts:\n"
    "Scheme name | who it is for in one short sentence | full official web address starting with https://")

FOCUS = ["Revision", "Practice problems", "Concept clarity", "Time management", "Exam preparation"]    # what a counsellor may tick
REASONS = ["Difficulty understanding concepts", "Irregular attendance", "Not enough study time", "Needs more practice",
           "Exam anxiety", "Travel or hostel difficulties", "Needs help with time management"]            # generic study reasons the counsellor may tick
AI_TYPES = ("acad", "time", "habit", "schol", "comb")      # progress reviews use recorded notes, so they never go to the AI
CONTEXT_KEYS = {"support_type", "state", "study_hours_per_day", "focus_areas", "failed_subjects", "reasons",
                "remedial_days", "remedial_time", "college_days", "college_start", "college_end", "counsellor_note"}


def clean_state(x):
    """Only an exact state or union-territory name is passed on. Anything else becomes empty, so free text never reaches the AI."""
    x = " ".join(str(x or "").replace("&", "and").split()).lower()
    return next((n for n in STATES if n.lower() == x), "")


def clean_options(raw, college_days=None):
    """The counsellor's choices for a custom plan, checked against fixed lists: study hours (1 to 4), focus areas, reasons, the subjects
    to clear, and remedial classes (days that are college days, 1 to 3 hours after college). Nothing else is accepted."""
    raw = raw if isinstance(raw, dict) else {}
    lst = lambda k: raw.get(k) if isinstance(raw.get(k), list) else []

    def num(k, lo, hi, d):
        try:
            return min(hi, max(lo, int(raw.get(k, d))))
        except (TypeError, ValueError):
            return d
    rdays = [d for d in DAYS if d in lst("remedial_days") and (not college_days or d in college_days)]
    return {"hours": num("hours", 1, 4, 2), "focus": [f for f in FOCUS if f in lst("focus")], "reasons": [r for r in REASONS if r in lst("reasons")],
            "subjects": clean_subjects(lst("subjects"), 6), "remedial_days": rdays, "remedial_hours": num("remedial_hours", 1, 3, 2),
            "note": " ".join(str(raw.get("note") or "").split())[:800]}


def redact_note(note, student):
    """Remove the student's email, ID and name words from the counsellor's note before it is used in a draft or sent to the AI."""
    note = re.sub(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", "the student", note or "")
    words = [w for w in re.split(r"\W+", student.get("name") or "") if len(w) >= 3] + [str(student.get("student_id") or "")]
    for w in words:
        if w:
            note = re.sub(re.escape(w), "the student", note, flags=re.I)
    return note.strip()


ACAD = '"Academic goals", "Weekly learning targets", "Self-assessment and checkpoints"'
TIME = '"General study timetable (after college hours)"'
HABIT = '"Time management and study habits"'
PLAN_TAIL = (" Build the plan around the subjects to clear (give each subject its own weekly target) and the reasons given, "
             "and fit the study hours per day and the focus areas. If a counsellor note is given, use it to personalise the plan.")
TYPE_NOTES = {
    "acad": f"Write one section for each of these headings, in this order: {ACAD}." + PLAN_TAIL,
    "time": f"Write one section headed {TIME}: a weekly timetable AFTER college hours. Use the college days and hours given. On each remedial day, "
            "put the remedial class at exactly the remedial time given and name the subjects. On the other days, give self-study blocks for the subjects "
            "to clear, within the study hours per day. Add a short rest day line." + PLAN_TAIL,
    "habit": f"Write one section headed {HABIT}." + PLAN_TAIL,
    "comb": f"Write one section for each of these headings, in this order: {ACAD}, {TIME}, {HABIT}. In the timetable, put remedial classes on the remedial days at the remedial time given." + PLAN_TAIL,
}


def ref_code(institution_id, student_id):
    return "REF-" + hashlib.sha256(f"{institution_id}:{student_id}".encode()).hexdigest()[:8].upper()


def llm_context(type_id, setup, options, state=""):
    """The ONLY facts the AI receives for a study plan: the support type, the college days and hours, and what the counsellor chose
    (subjects to clear, reasons, study hours, focus areas, remedial days). No name, ID, email, phone, marks, branch or risk result is ever passed in."""
    ctx = {"support_type": type_id, "college_days": setup.get("days"), "college_start": setup.get("start"), "college_end": setup.get("end")}
    if type_id in ("acad", "time", "habit", "comb"):
        ctx.update({"study_hours_per_day": options["hours"], "focus_areas": options["focus"], "failed_subjects": options["subjects"], "reasons": options["reasons"]})
        if options.get("note"):
            ctx["counsellor_note"] = options["note"]
    if type_id in ("time", "comb") and options["remedial_days"]:
        end = setup.get("end") or "16:30"
        ctx["remedial_days"] = options["remedial_days"]
        ctx["remedial_time"] = f"{end}-{_add_min(end, 60 * options['remedial_hours'])}"
    if type_id == "schol" and state:
        ctx["state"] = state
    return ctx


def _add_min(t, m):
    h, mi = (int(x) for x in t.split(":"))
    x = h * 60 + mi + m
    return f"{(x // 60) % 24:02d}:{x % 60:02d}"


def template(student, pred, type_id, setup, progress, options=None):
    options = options or clean_options({})
    reasons = "; ".join(f["factor"].lower() for f in pred.get("factors", []) if f["effect"] == "raises risk") or "results in the first year"
    out = []
    add = lambda h, t: out.append({"h": h, "t": t})

    def acad():
        subj = ", ".join(options["subjects"])
        add("Academic goals", ("Clear " + subj + " in the coming exams. " if subj else "Raise the number of subjects cleared in the coming semester. ") + "Set one clear target per month and review it with the counsellor."
            + (f"\nCounsellor's note: {options['note']}" if options.get("note") else ""))
        add("Weekly learning targets", "- Cover one topic from each registered subject every week.\n- Finish one practice set per subject before the weekend.\n- Note down doubts and bring them to the weekly session.")
        add("Self-assessment and checkpoints", "- A short self-test every Friday.\n- A checkpoint with the counsellor after two weeks and again after six weeks.")

    def time():
        days = setup.get("days") or ["Mon", "Tue", "Wed", "Thu", "Fri"]
        end = setup.get("end") or "16:30"
        subj = options["subjects"]
        rem = [d for d in options["remedial_days"] if d in days]
        rend = _add_min(end, 60 * options["remedial_hours"])
        a = _add_min(end, 60); b = _add_min(a, 60); c = _add_min(b, 15); d = _add_min(c, 60)
        lines = []
        for k, x in enumerate(days):
            focus = subj[k % len(subj)] if subj else "the day's classes"
            if x in rem:
                lines.append(f"{x}: {end}-{rend} Remedial class" + (f" ({', '.join(subj)})" if subj else "") + f" at college, then {rend}-{_add_min(rend, 45)} revise what was taught")
            else:
                lines.append(f"{x}: {a}-{b} Self-study: {focus} · {c}-{d} Practice problems")
        add("General study timetable (after college hours)",
            f"College runs {setup.get('start') or '09:30'} to {end} on {', '.join(days)}.\n" + "\n".join(lines) +
            f"\nSunday: one hour of weekly review and one self-assessment.\nBreaks of 10 to 15 minutes between blocks.\nThis is a general plan. It does not use the student's class periods."
            + (f"\nCounsellor's note: {options['note']}" if options.get("note") else ""))

    def habit():
        add("Time management and study habits", "- Plan the next day each evening and write three priorities.\n- Study in blocks of 45 minutes, then rest for 10.\n- Keep the phone away during study blocks.\n- Sleep and meal times stay fixed.")

    if type_id == "acad": acad()
    elif type_id == "time": time()
    elif type_id == "habit": habit()
    elif type_id == "comb": acad(); time(); habit()
    elif type_id == "prog":
        a, b = (student["semesters"] + [None, None])[:2]
        add("Recorded progress", "\n".join(f"- {p['date']}: {p['text']}" for p in progress) or "No progress updates are recorded.")
        res = "\n".join(f"Semester {x['semester']}: {x['passed']} of {x['registered']} passed, SGPA {x['sgpa']:.1f}." for x in student["semesters"])
        add("Recorded results", res + "\nThese records do not show whether the support caused any change.")
        add("Suggested adjustments for staff to review", "- If sessions were missed, agree new times with the student.\n- Keep targets small and check them weekly.\n- Add a revision block before the next internal tests.")
    if type_id in ("schol", "comb"):
        add("Scholarship and financial assistance", "Review the schemes below with the student. Eligibility is not decided here. Confirm every detail on the official website.")
    return out


def finish(sections, student, pred, source_note):
    """Add the standard opening and closing so every draft reads the same, whatever wrote the middle."""
    reasons = "; ".join(f["factor"].lower() for f in pred.get("factors", []) if f["effect"] == "raises risk") or "results in the first year"
    head = {"h": "Support plan", "t": f"Reasons returned by the prediction model: {reasons}.\n{source_note}"}
    tail = {"h": "Note for staff", "t": "This is a draft for review. It is not a prediction and not a final decision."}
    return [head] + [s for s in sections if s["h"] not in ("Support plan", "Note for staff")] + [tail]


def parse_schemes(text):
    """'Name | who | https://...' lines -> [{name, who, url}]. Lines in any other shape are ignored."""
    import re
    out = []
    for line in str(text or "").splitlines():
        line = line.strip().lstrip("-*0123456789. ").strip()
        parts = [p.strip() for p in line.split("|")]
        m = re.search(r"https?://[^\s|)>\]]+", parts[-1]) if len(parts) >= 3 else None
        if m:
            out.append({"name": parts[0][:90], "who": parts[1][:200], "url": m.group(0).rstrip(".,;")})
    return out[:6]


def clean_sections(raw):
    """Accept the AI's answer only if it has the expected shape. Returns None otherwise."""
    try:
        secs = raw["sections"]
        if not isinstance(secs, list) or not 1 <= len(secs) <= 10:
            return None
        out = []
        for s in secs:
            h, t = str(s["h"]).strip()[:80], str(s["t"]).strip()[:2500]
            if not h or not t:
                return None
            out.append({"h": h, "t": t})
        return out
    except (KeyError, TypeError):
        return None
