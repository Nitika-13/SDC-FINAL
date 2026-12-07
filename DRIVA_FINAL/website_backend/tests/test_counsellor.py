"""Tests for the counsellor portal: sign-in, separate sessions, own cases only, notes, the three sessions, profile, college separation.
Run:  python tests/test_counsellor.py   (temporary SQLite database built from the real schema, fake model, TEST-ONLY password hasher)"""
import hashlib, json, os, sys
HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "shim")); sys.path.insert(0, os.path.dirname(HERE))
from datetime import date, timedelta
from starlette.testclient import TestClient
from app.accounts import Accounts
from app.config import Config
from app.counsellors import CounsellorPortal
from app.llm import LLM
from app.main import create_app
from app.model_client import ModelClient
from app.service import Service
from app.store import make_store

OK = FAIL = 0
def check(name, cond, extra=""):
    global OK, FAIL
    OK += bool(cond); FAIL += (not cond)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {str(extra)[:300]}"))

class TestHasher:
    def hash(self, pw): return "test$" + hashlib.sha256(pw.encode()).hexdigest()
    def verify(self, pw, h): return h == self.hash(pw)

def students(prefix, domain, n=4):
    return [{"id": f"{prefix}{i:03d}", "name": f"Student {prefix}{i}", "email": f"{prefix.lower()}{i}@{domain}", "branch": "CSE", "section": "A", "age": 18,
             "gender": "female", "hostel": 1, "firstGen": 0, "scholarship": 1, "fee": "Paid", "prevQ": 80, "adm": 70,
             "sems": [{"semester": 1, "registered": 8, "passed": 4, "sgpa": 6.2}, {"semester": 2, "registered": 8, "passed": 5, "sgpa": 6.0}]} for i in range(1, n + 1)]

def cons():
    mk = lambda i, name, email, st: {"id": i, "name": name, "email": email, "dept": "CSE", "max": 10, "cur": 0, "days": "Mon-Fri", "workingDays": ["Mon", "Tue", "Wed", "Thu", "Fri"],
                                    "hours": "10:00-16:00", "status": st, "avail": "Mon-Fri 10:00-16:00"}
    return [mk("C001", "Nitika Vaspula", "nitikavaspula@edu.in", "Active"), mk("C002", "Ravi Kumar", "ravi@edu.in", "Active"), mk("C003", "Off Duty", "off@edu.in", "Inactive")]

def payload(name, prefix, domain):
    return {"college": {"name": name, "academicYear": "2026-27", "state": "Telangana", "startTime": "09:30", "endTime": "16:30",
                        "workingDays": ["Mon", "Tue", "Wed", "Thu", "Fri"], "branches": [{"code": "CSE", "name": "Computer Science", "sections": ["A"]}]},
            "students": students(prefix, domain), "counsellors": cons()}

cfg = Config({"MODEL_API_URL": "https://m.example", "COUNSELLOR_PASSWORD": "shared-pass-123"})
repo = make_store(cfg)
svc = Service(cfg, repo, ModelClient(cfg.model_api_url, post=lambda *a: (500, {}), sleep=lambda s: None), LLM(cfg))
app = create_app(cfg, svc, Accounts(cfg, repo, TestHasher()))

def new_admin(email, college, prefix, domain):
    c = TestClient(app)
    c.post("/api/auth/signup", json={"email": email, "password": "correct horse"})
    r = c.post("/api/onboarding", json=payload(college, prefix, domain))
    assert r.status_code == 200, r.text
    return c

A = new_admin("admin@a.test", "Sunrise Institute", "S", "a.test")
SECS = [{"h": "Goals", "t": "- Pass two more subjects."}]
A.post("/api/cases/plan", json={"student_id": "S001", "types": ["Academic Improvement Plan"], "sections": SECS})
A.post("/api/cases/plan", json={"student_id": "S002", "types": ["Academic Improvement Plan"], "sections": SECS})
A.post("/api/cases/assign", json={"student_id": "S001", "counsellor_id": "C001"})
A.post("/api/cases/assign", json={"student_id": "S002", "counsellor_id": "C002"})

print("sign-in")
off = TestClient(create_app(Config({"MODEL_API_URL": "https://m.example"}), svc, Accounts(cfg, repo, TestHasher())))
check("no COUNSELLOR_PASSWORD set -> sign-in is off (503)", off.post("/api/counsellor/login", json={"email": "nitikavaspula@edu.in", "password": "x"}).status_code == 503)
N = TestClient(app)
r = N.post("/api/counsellor/login", json={"email": "nitikavaspula@edu.in", "password": "wrong"})
check("wrong password -> 401 generic", r.status_code == 401 and r.json()["message"] == "Incorrect email or password.", r.text)
r = N.post("/api/counsellor/login", json={"email": "nobody@edu.in", "password": "shared-pass-123"})
check("unknown email with the right password -> same 401", r.status_code == 401 and r.json()["message"] == "Incorrect email or password.", r.text)
check("empty password -> 400", N.post("/api/counsellor/login", json={"email": "nitikavaspula@edu.in", "password": ""}).status_code == 400)
check("inactive counsellor cannot sign in (403)", TestClient(app).post("/api/counsellor/login", json={"email": "off@edu.in", "password": "shared-pass-123"}).status_code == 403)
check("not signed in -> home is 401", N.get("/api/counsellor/home").status_code == 401)
r = N.post("/api/counsellor/login", json={"email": " NitikaVaspula@EDU.in ", "password": "shared-pass-123"})
check("sign-in ok (email case and spaces ignored)", r.status_code == 200 and r.json()["name"] == "Nitika Vaspula", r.text)
sc = r.headers.get("set-cookie", "").lower()
check("own cookie, httpOnly, not the admin cookie", "driva_session_c=" in sc and "httponly" in sc and "driva_session=" not in sc.replace("driva_session_c=", ""), sc)
with repo._tx() as t:
    tk = N.cookies.get("driva_session_c")
    rows = t.q("SELECT * FROM counsellor_sessions")
check("session stored by hash only", len(rows) >= 1 and tk not in json.dumps(rows, default=str))
check("counsellor cookie does NOT open admin pages", N.get("/api/state").status_code == 401 and N.get("/api/auth/me").status_code == 401)
check("admin cookie does NOT open counsellor pages", A.get("/api/counsellor/home").status_code == 401)

print("own students only")
h = N.get("/api/counsellor/home").json()
check("only the assigned student is listed", [i["student"]["id"] for i in h["items"]] == ["S001"], h)
it = h["items"][0]
check("case has three sessions, all scheduled with no date", [s["no"] for s in it["case"]["sessions"]] == [1, 2, 3] and all(s["status"] == "scheduled" and not s["date"] for s in it["case"]["sessions"]))
check("student view has phone field and no parent/occupation data", "phone" not in it["student"] and "firstGen" not in it["student"] and "mother_occupation" not in json.dumps(it))
cid = it["case"]["id"]
other = A.get("/api/state").json()["cases"]
other_id = next(k["id"] for k in other if k["sid"] == "S002")
check("cannot add a note to another counsellor's case (404)", N.post(f"/api/counsellor/cases/{other_id}/note", json={"text": "hello there"}).status_code == 404)
check("cannot change another counsellor's session (404)", N.post(f"/api/counsellor/cases/{other_id}/sessions/1", json={"status": "scheduled", "date": date.today().isoformat()}).status_code == 404)
check("unknown case -> 404", N.post("/api/counsellor/cases/CASE9999/note", json={"text": "hello there"}).status_code == 404)

print("notes reach the administrator")
check("empty note -> 400", N.post(f"/api/counsellor/cases/{cid}/note", json={"text": " "}).status_code == 400)
r = N.post(f"/api/counsellor/cases/{cid}/note", json={"text": "Spoke to the student. Struggling with maths."})
check("note saved", r.status_code == 200 and r.json()["item"]["case"]["notes"][-1]["author"] == "Nitika Vaspula", r.text[:300])
k = next(x for x in A.get("/api/state").json()["cases"] if x["id"] == cid)
check("administrator's Tracked cases now has the counsellor note", k["notes"] and k["notes"][-1]["text"].startswith("Spoke to the student") and k["notes"][-1]["author"] == "Nitika Vaspula", k["notes"])

print("three follow-up sessions")
today = date.today(); d = lambda n: (today + timedelta(days=n)).isoformat()
S = lambda no, **b: N.post(f"/api/counsellor/cases/{cid}/sessions/{no}", json=b)
check("session 4 -> 400", S(4, status="held", summary="x y z").status_code == 400)
check("scheduled needs a date", S(1, status="scheduled").status_code == 400)
check("held needs what happened", S(1, status="held", date=d(0), summary="").status_code == 400)
check("missed needs the new date", S(1, status="missed", date=d(0)).status_code == 400)
check("new date before the missed date -> 400", S(1, status="missed", date=d(0), next=d(-3)).status_code == 400)
check("bad date -> 400", S(1, status="scheduled", date="31-12-2026").status_code == 400)
check("bad status -> 400", S(1, status="done", date=d(0)).status_code == 400)
r = S(1, status="scheduled", date=d(2)); s1 = r.json()["item"]["case"]["sessions"][0]
check("session 1 scheduled", r.status_code == 200 and s1["status"] == "scheduled" and s1["date"] == d(2), r.text[:300])
r = S(1, status="missed", date=d(2), next=d(5), summary="Student was unwell"); s1 = r.json()["item"]["case"]["sessions"][0]
check("session 1 missed and scheduled again", s1["status"] == "missed" and s1["date"] == d(2) and s1["next"] == d(5), s1)
r = S(1, status="held", date=d(5), summary="Went through the timetable. Student agreed to weekly check-ins."); s1 = r.json()["item"]["case"]["sessions"][0]
check("session 1 then held", s1["status"] == "held" and "timetable" in s1["summary"] and s1["next"] is None, s1)
S(2, status="held", date=d(12), summary="Marks improving in maths.")
sess = N.get("/api/counsellor/home").json()["items"][0]["case"]["sessions"]
check("sessions persist after reload", [s["status"] for s in sess] == ["held", "held", "scheduled"], sess)
log = [e["t"] for e in next(x for x in A.get("/api/state").json()["cases"] if x["id"] == cid)["log"]]
check("administrator's timeline shows every session update", {"Session 1 scheduled", "Session 1 missed", "Session 1 held", "Session 2 held"} <= set(log), log)
notes = next(x for x in A.get("/api/state").json()["cases"] if x["id"] == cid)["notes"]
check("a completed session's note shows in the administrator's Tracked cases", any("timetable" in n["text"] and n["author"] == "Nitika Vaspula" for n in notes), notes)
with repo._tx() as t:
    check("exactly 3 session rows for the case", t.one("SELECT COUNT(*) n FROM case_sessions cs JOIN interventions i ON i.case_pk=cs.case_pk WHERE i.case_code=%s", (cid,))["n"] == 3)

print("resolved through counselling (no email)")
k2 = next(x for x in A.get("/api/state").json()["cases"] if x["sid"] == "S002")
r = A.post(f"/api/cases/{k2['id']}/resolve")
c2 = r.json()["case"] if r.status_code == 200 else {}
check("resolve -> case completed, with the new type and a timeline line", r.status_code == 200 and c2["status"] == "completed" and "Resolved through counselling" in c2["types"] and any(e["t"] == "Case completed" for e in c2["log"]), r.text[:300])
check("resolving again -> 409", A.post(f"/api/cases/{k2['id']}/resolve").status_code == 409)
RV = TestClient(app); RV.post("/api/counsellor/login", json={"email": "ravi@edu.in", "password": "shared-pass-123"})
check("the counsellor sees it as completed", RV.get("/api/counsellor/home").json()["items"][0]["case"]["status"] == "completed")

print("completed case is read-only")
A.post(f"/api/cases/{cid}/advance"); A.post(f"/api/cases/{cid}/advance")
check("note on a completed case -> 409", N.post(f"/api/counsellor/cases/{cid}/note", json={"text": "late note"}).status_code == 409)
check("session on a completed case -> 409", S(3, status="scheduled", date=d(20)).status_code == 409)
check("completed case can still be read", N.get("/api/counsellor/home").json()["items"][0]["case"]["status"] == "completed")

print("profile")
p = N.get("/api/counsellor/profile").json()["profile"]
check("profile shows name, department, college, hours, days", p["name"] == "Nitika Vaspula" and p["dept"] == "CSE" and p["college"] == "Sunrise Institute" and p["hours"] == "10:00-16:00" and len(p["days"]) == 5, p)
check("no made-up details unless saved", p["phone"] == "" and p["gender"] == "" and p["demo"] is False)
check("bad phone -> 400", N.post("/api/counsellor/profile", json={"phone": "abc"}).status_code == 400)
check("bad gender -> 400", N.post("/api/counsellor/profile", json={"gender": "robot"}).status_code == 400)
r = N.post("/api/counsellor/profile", json={"gender": "female", "phone": "+91 90000 00001", "designation": "Senior Counsellor", "languages": "English, Telugu", "about": "Here to help."})
check("profile saved and read back", r.status_code == 200 and r.json()["profile"]["phone"] == "+91 90000 00001" and r.json()["profile"]["designation"] == "Senior Counsellor", r.text[:300])
check("saving again updates the same row", N.post("/api/counsellor/profile", json={"gender": "female", "phone": "+91 90000 00002"}).json()["profile"]["phone"] == "+91 90000 00002")
with repo._tx() as t:
    check("one profile row", t.one("SELECT COUNT(*) n FROM counsellor_profiles")["n"] == 1)

print("demo counsellor details")
dc = TestClient(app); dc.post("/api/auth/signup", json={"email": "demo.admin@sunrisecollege.edu", "password": "correct horse"})
pl = payload("Sunrise College", "D", "sunrisecollege.edu"); pl["counsellors"] = [dict(cons()[0], id="C001", name="Prof. Nisha Verma", email="nishaverma@anycollege.org")]
check("demo college set up", dc.post("/api/onboarding", json=pl).status_code == 200)
DC = TestClient(app); DC.post("/api/counsellor/login", json={"email": "nishaverma@anycollege.org", "password": "shared-pass-123"})
pr = DC.get("/api/counsellor/profile").json()["profile"]
check("a listed demo counsellor gets made-up details, flagged as demo", pr["demo"] is True and pr["phone"].startswith("+91") and pr["gender"] == "female" and pr["designation"], pr)
check("the home page carries the same profile", DC.get("/api/counsellor/home").json()["profile"]["phone"] == pr["phone"])
check("other counsellors (not in the demo list) get nothing invented", N.get("/api/counsellor/profile").json()["profile"]["phone"] in ("", "+91 90000 00002") and not N.get("/api/counsellor/profile").json()["profile"]["demo"])

print("same email in two colleges")
B = new_admin("admin@b.test", "Moonrise College", "T", "b.test")
M = TestClient(app)
r = M.post("/api/counsellor/login", json={"email": "nitikavaspula@edu.in", "password": "shared-pass-123"})
check("asked for the college name (409, need_college)", r.status_code == 409 and r.json().get("need_college") is True, r.text)
check("wrong college name -> still 409", M.post("/api/counsellor/login", json={"email": "nitikavaspula@edu.in", "password": "shared-pass-123", "college": "Nope"}).status_code == 409)
r = M.post("/api/counsellor/login", json={"email": "nitikavaspula@edu.in", "password": "shared-pass-123", "college": "moonrise  college"})
check("college name (any case) signs in to the right college", r.status_code == 200 and r.json()["college"] == "Moonrise College", r.text)
check("college B counsellor sees none of college A's students", M.get("/api/counsellor/home").json()["items"] == [])

print("sign out")
r = N.post("/api/counsellor/logout")
check("logout ok", r.status_code == 200)
check("session no longer works", N.get("/api/counsellor/home").status_code == 401)
check("admin still signed in", A.get("/api/auth/me").status_code == 200)

print("rate limit")
R = TestClient(app)
for _ in range(10):
    R.post("/api/counsellor/login", json={"email": "ravi@edu.in", "password": "bad"})
check("11th try is blocked (429), even with the right password", R.post("/api/counsellor/login", json={"email": "ravi@edu.in", "password": "shared-pass-123"}).status_code == 429)

print(f"\n{OK} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
