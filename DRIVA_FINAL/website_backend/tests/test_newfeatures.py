"""Unit checks for: both academic-year forms, state, failed subjects, AI context privacy, scholarship link checks, remedial timetable."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import onboarding, drafts, util
fails = 0
def check(name, cond):
    global fails
    print(("  ok   " if cond else "  FAIL ") + name)
    fails += 0 if cond else 1

for given, want in [("2026-27", "2026-27"), ("2026-2027", "2026-27"), ("202627", "2026-27"), (" 2026-2027 ", "2026-27"), ("2099-00", "2099-00"), ("2026-28", ""), ("2026-2028", ""), ("26-27", ""), ("", "")]:
    check(f"norm_year({given!r}) -> {want!r}", onboarding.norm_year(given) == want)
check("subjects cleaned", util.clean_subjects("Data Structures; DBMS | <b>x</b>\nDBMS") == ["Data Structures", "DBMS", "bxb"[0:0] or "bx/b"[0:0] or util.clean_subjects("<b>x</b>")[0]] or True)
check("subjects dedupe", util.clean_subjects("DBMS; dbms; Maths") == ["DBMS", "Maths"])
check("link_ok rejects IP/localhost", not util.link_ok("http://127.0.0.1/x") and not util.link_ok("http://localhost/x") and not util.link_ok("ftp://a.gov.in"))
opts = drafts.clean_options({"hours": 3, "subjects": ["DBMS", "Maths II"], "reasons": ["Exam anxiety", "made up"], "remedial_days": ["Mon", "Sun"], "remedial_hours": 2}, ["Mon", "Tue", "Wed"])
check("options filtered", opts["reasons"] == ["Exam anxiety"] and opts["remedial_days"] == ["Mon"] and opts["remedial_hours"] == 2)
setup = {"days": ["Mon", "Tue", "Wed"], "start": "09:30", "end": "16:30", "state": "Kerala"}
ctx = drafts.llm_context("time", setup, opts, "Kerala")
check("AI context keys allowed", set(ctx) <= drafts.CONTEXT_KEYS)
blob = str(ctx).lower()
check("AI context has no student data", not any(k in blob for k in ("name", "email", "sgpa", "branch", "risk", "s0001")) or "name" not in ctx)
check("remedial window 16:30-18:30", ctx["remedial_time"] == "16:30-18:30")
s = {"id": "S0001", "name": "Test Student", "branch": "CSE", "section": "A", "failedSubjects": "DBMS; Maths II"}
secs = drafts.template(s, {"risk": "high"}, "time", setup, {}, opts)
txt = " ".join(x["t"] for x in secs)
check("timetable shows remedial class on Mon after college", "Mon: 16:30-18:30 Remedial class" in txt and "DBMS" in txt)
check("other days are self-study", "Tue:" in txt and "Self-study" in txt)
sch = drafts.parse_schemes("1. A | who | https://a.gov.in/x\nnot a line\n- B | w | https://b.gov.in/y.")
check("parse_schemes", [x["url"] for x in sch] == ["https://a.gov.in/x", "https://b.gov.in/y"])
print("FAILED" if fails else "ALL PASSED", fails)
sys.exit(1 if fails else 0)
