"""Tests for login, onboarding, one-college-per-account separation, the transaction, cookies and CORS.
Run:  python tests/test_accounts.py
Uses a temporary SQLite database built from the real schema, a fake prediction model, and a TEST-ONLY password hasher (the sandbox has no bcrypt).
The real hasher is checked separately in tests/test_bcrypt.py, which needs `pip install bcrypt`."""
import hashlib, json, os, sys
HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "shim")); sys.path.insert(0, os.path.dirname(HERE))

from starlette.testclient import TestClient
from app.accounts import Accounts, Limiter
from app.config import Config
from app.llm import LLM
from app.main import create_app
from app.model_client import ModelClient
from app.store import Store, make_store
from app.service import Service

OK = FAIL = 0
def check(name, cond, extra=""):
    global OK, FAIL
    if cond: OK += 1
    else: FAIL += 1; print("  FAIL:", name, extra)

class TestHasher:           # NOT secure: only so the tests can run without bcrypt
    def hash(self, pw): return "test$" + hashlib.sha256(pw.encode()).hexdigest()
    def verify(self, pw, h): return h == self.hash(pw)

def sql(repo, q, p=()):
    with repo._tx() as t:
        return t.q(q, p)

def count(repo, table):
    return sql(repo, f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]

def fake_model(url, body, timeout):
    p = 0.55 if body["semester1"]["passed"] < 6 else 0.12
    return 200, {"checkpoint": "C", "predicted_outcome": "Dropout" if p > .3 else "Graduate",
                 "probabilities": {"Dropout": p, "Enrolled": .3, "Graduate": 1 - p - .3}, "dropout_probability": p,
                 "flag_for_counsellor_review": p > .3, "review_threshold": .33, "model_version": "v2",
                 "top_factors": [{"factor": "Semester 1 pass rate", "effect": "raises risk"}]}

def build(env=None, limiter=None):
    e = {"MODEL_API_URL": "https://model.example"}
    e.update(env or {})
    cfg = Config(e)
    repo = make_store(cfg)
    svc = Service(cfg, repo, ModelClient(cfg.model_api_url, post=fake_model, sleep=lambda s: None), LLM(cfg))
    acc = Accounts(cfg, repo, TestHasher(), limiter)
    return TestClient(create_app(cfg, svc, acc)), repo, cfg

def students(n=6, prefix="S", domain="college.test", passed=7):
    return [{"id": f"{prefix}{i:04d}", "name": f"Student {i}", "email": f"{prefix.lower()}{i:04d}@{domain}", "branch": "CSE" if i % 2 else "IT",
             "section": "A", "age": 18, "gender": "male" if i % 2 else "female", "hostel": 1, "firstGen": 0, "scholarship": 1,
             "fee": "Paid", "prevQ": 80.5, "adm": 70, "sems": [{"semester": 1, "registered": 8, "passed": passed if i != 2 else 3, "sgpa": 7.4},
                                                              {"semester": 2, "registered": 8, "passed": 7, "sgpa": 7.0}]} for i in range(1, n + 1)]

def counsellors():
    return [{"id": "C001", "name": "Prof. Nisha Verma", "email": "nisha@college.test", "dept": "CSE", "max": 15, "cur": 0, "days": "Mon-Fri",
             "workingDays": ["Mon", "Tue", "Wed", "Thu", "Fri"], "hours": "10:00-16:00", "status": "Active", "avail": "Mon-Fri 10:00-16:00"},
            {"id": "C002", "name": "Dr. Ravi Kumar", "email": "ravi@college.test", "dept": "IT", "max": 10, "cur": 0, "days": "Mon,Wed",
             "workingDays": ["Mon", "Wed"], "hours": "09:30-15:30", "status": "Inactive", "avail": "Mon,Wed 09:30-15:30"}]

def payload(**kw):
    p = {"college": {"name": "Sunrise Institute", "academicYear": "2026-27", "state": "Telangana", "startTime": "09:30", "endTime": "16:30",
                     "workingDays": ["Mon", "Tue", "Wed", "Thu", "Fri"],
                     "branches": [{"code": "CSE", "name": "Computer Science", "sections": ["A", "B"]}, {"code": "IT", "name": "Information Technology", "sections": ["A"]}]},
         "students": students(), "counsellors": counsellors()}
    p.update(kw)
    return p

def signup(c, email="admin@college.test", pw="correct horse"):
    return c.post("/api/auth/signup", json={"email": email, "password": pw})

# ------------------------------------------------------------------ sign up / sign in
print("sign up")
c, repo, cfg = build()
r = signup(c)
check("signup 201", r.status_code == 201, r.text)
check("signup body has email and onboarded=false", r.json() == {"email": "admin@college.test", "onboarded": False}, r.text)
sc = r.headers.get("set-cookie", "")
check("cookie is httpOnly", "httponly" in sc.lower(), sc)
check("cookie SameSite=lax by default", "samesite=lax" in sc.lower(), sc)
check("cookie has a max-age", "max-age=" in sc.lower())
check("no password or token in the reply body", "correct horse" not in r.text and "token" not in r.text.lower())
adm = sql(repo, "SELECT * FROM admins")
check("one admin saved", len(adm) == 1)
check("password stored only as a hash", adm[0]["password_hash"].startswith("test$") and "correct horse" not in json.dumps(adm, default=str))
tokv = c.cookies.get("driva_session")
check("session saved by hash, never the raw token", tokv and tokv not in json.dumps(sql(repo, "SELECT * FROM sessions"), default=str) and count(repo, "sessions") == 1)
check("each admin gets their own college id", adm[0]["college_id"].startswith("COL-") and adm[0]["college_id"] != cfg.institution_id)
r = c.get("/api/auth/me")
check("me after signup", r.status_code == 200 and r.json() == {"email": "admin@college.test", "onboarded": False}, r.text)

r = signup(build()[0], "bad", "correct horse"); check("bad email 400 with message", r.status_code == 400 and r.json()["message"])
r = signup(build()[0], "a@b.co", "short"); check("short password 400", r.status_code == 400 and "8" in r.json()["message"])
r = signup(build()[0], "a@b.co", "x" * 80); check("password over 72 bytes refused, not cut", r.status_code == 400)
r = signup(build()[0], "a@b.co", "é" * 40); check("72-byte limit counts bytes", r.status_code == 400)
r = c.post("/api/auth/signup", json={"email": "Admin@College.test ", "password": "another pass 1"})
check("duplicate email (any case) -> 409 with message", r.status_code == 409 and "already exists" in r.json()["message"], r.text)
check("duplicate did not create a second admin", count(repo, "admins") == 1)
r = c.post("/api/auth/signup", data="email=a")
check("form-encoded signup is not accepted", r.status_code == 400)

print("sign in")
c2 = TestClient(c.app)
r = c2.get("/api/auth/me"); check("me without cookie -> 401 {message}", r.status_code == 401 and r.json()["message"], r.text)
r = c2.post("/api/auth/login", json={"email": "admin@college.test", "password": "wrong password"})
check("wrong password -> 401", r.status_code == 401 and r.json()["message"] == "Incorrect email or password.", r.text)
check("wrong password sets no cookie", "set-cookie" not in r.headers)
r = c2.post("/api/auth/login", json={"email": "nobody@college.test", "password": "correct horse"})
check("unknown email -> same 401 message", r.status_code == 401 and r.json()["message"] == "Incorrect email or password.")
r = c2.post("/api/auth/login", json={"email": "admin@college.test", "password": ""})
check("empty password -> 400", r.status_code == 400)
r = c2.post("/api/auth/login", json={"email": " ADMIN@college.test", "password": "correct horse"})
check("login ok (email case/space ignored)", r.status_code == 200 and r.json()["onboarded"] is False and "httponly" in r.headers["set-cookie"].lower(), r.text)
check("me after login", c2.get("/api/auth/me").status_code == 200)
check("login created a new session", count(repo, "sessions") == 2)
c3 = TestClient(c.app); c3.cookies.set("driva_session", "not-a-real-token")
check("forged cookie -> 401", c3.get("/api/auth/me").status_code == 401)
repo.expire_sessions_of(adm[0]["admin_id"])
check("expired session -> 401", c.get("/api/auth/me").status_code == 401)

print("data is closed to anyone not logged in")
cx = TestClient(c.app)
for m, path in (("get", "/api/state"), ("post", "/api/setup"), ("post", "/api/students/predict"), ("post", "/api/cases"), ("post", "/api/drafts"), ("post", "/api/upload/import"), ("post", "/api/onboarding")):
    r = getattr(cx, m)(path)
    check(f"{m.upper()} {path} -> 401", r.status_code == 401 and r.json()["message"] == "Please sign in.", r.text)
check("health stays open", cx.get("/api/health").status_code == 200)

print("rate limit on wrong passwords")
t = [1000.0]
c, repo, cfg = build(limiter=Limiter(limit=3, window=60, clock=lambda: t[0]))
signup(c); cc = TestClient(c.app)
codes = [cc.post("/api/auth/login", json={"email": "admin@college.test", "password": "nope nope 1"}).status_code for _ in range(4)]
check("3 wrong tries then 429", codes == [401, 401, 401, 429], codes)
check("even the right password waits", cc.post("/api/auth/login", json={"email": "admin@college.test", "password": "correct horse"}).status_code == 429)
t[0] += 120
check("after the wait it works again", cc.post("/api/auth/login", json={"email": "admin@college.test", "password": "correct horse"}).status_code == 200)

# ------------------------------------------------------------------ onboarding
print("onboarding: validation errors (nothing saved)")
c, repo, cfg = build()
signup(c)
bad = payload()
bad["students"][2]["email"] = "not-an-email"          # data row 3 -> Excel row 4
bad["students"][3]["branch"] = "MECH"                 # Excel row 5
bad["students"][4]["sems"][0]["passed"] = 12          # Excel row 6, more passed than registered
bad["students"][1]["id"] = bad["students"][0]["id"]   # duplicate id, Excel row 3
bad["counsellors"][1]["dept"] = "ZZZ"                 # Excel row 3
bad["counsellors"][0]["hours"] = "17:00-09:00"
bad["college"]["academicYear"] = "2026-28"
r = c.post("/api/onboarding", json=bad)
check("400", r.status_code == 400, r.text)
errs = r.json().get("errors", [])
check("errors have section", all(e.get("section") in ("college", "students", "counsellors") for e in errs))
def has(sec, row, col, frag=""):
    return any(e["section"] == sec and e.get("row") == row and e.get("column") == col and frag in e["message"] for e in errs)
check("bad email on Excel row 4", has("students", 4, "email", "not a valid email"), errs)
check("unknown branch on row 5", has("students", 5, "branch", "MECH"), errs)
check("passed>registered on row 6", has("students", 6, "s1_passed", "more than"), errs)
check("duplicate id on row 3", has("students", 3, "id", "already used in row 2"), errs)
check("counsellor dept on row 3", has("counsellors", 3, "dept", "ZZZ"), errs)
check("counsellor hours on row 2", has("counsellors", 2, "hours"), errs)
check("college error has no row", any(e["section"] == "college" and "row" not in e and "2026-27" in e["message"] for e in errs), errs)
check("message field present too", bool(r.json().get("message")))
me = c.get("/api/auth/me").json()
check("still not onboarded", me["onboarded"] is False)
check("nothing saved", count(repo, "students") == 0 and count(repo, "counsellors") == 0 and count(repo, "branches") == 0)
for label, mut in (("no students", lambda p: p.update(students=[])), ("no counsellors", lambda p: p.update(counsellors=[])),
                   ("students not a list", lambda p: p.update(students="x")), ("body not an object", None)):
    if mut is None:
        r = c.post("/api/onboarding", json=[1, 2])
    else:
        p = payload(); mut(p); r = c.post("/api/onboarding", json=p)
    check(f"{label} -> 400", r.status_code == 400 and r.json().get("errors"), r.text)
p = payload(); p["students"][0]["hostel"] = True; p["students"][1]["age"] = "18"; p["students"][2]["prevQ"] = float("nan") if False else "85"
r = c.post("/api/onboarding", json=p); errs = r.json().get("errors", [])
check("booleans / strings are not accepted as numbers", has("students", 2, "hostel") and has("students", 3, "age") and has("students", 4, "prevQ"), errs)
p = payload(); p["college_id"] = "COL001"; p["institution_id"] = "COL001"; p["college"]["college_id"] = "COL001"
check("a college id sent in the body is ignored (setup still fine)", c.post("/api/onboarding", json=p).status_code == 200)
check("...and it went to the admin's own college", {x["college_id"] for x in sql(repo, "SELECT college_id FROM students")} == {sql(repo, "SELECT college_id FROM admins")[0]["college_id"]})

print("onboarding: success, then the dashboard data")
c, repo, cfg = build()
signup(c)
r = c.post("/api/onboarding", json=payload())
check("200", r.status_code == 200 and r.json() == {"onboarded": True, "students": 6, "counsellors": 2}, r.text)
check("me says onboarded", c.get("/api/auth/me").json()["onboarded"] is True)
st = c.get("/api/state").json()
check("state has this college's setup", st["setup"]["college"] == "Sunrise Institute" and st["setup"]["year"] == "2026-27" and [b["code"] for b in st["setup"]["branches"]] == ["CSE", "IT"], st["setup"])
check("state has 6 students", len(st["students"]) == 6)
check("ALL students start not evaluated", all(s["predicted"] is False and s["pred"] is None and s["hist"] == [] for s in st["students"]))
check("no cases yet", st["cases"] == [])
check("counsellors loaded with new fields", [x["id"] for x in st["counsellors"]] == ["C001", "C002"] and st["counsellors"][0]["email"] == "nisha@college.test"
      and st["counsellors"][0]["active"] is True and st["counsellors"][1]["active"] is False and st["counsellors"][1]["avail"] == "Mon,Wed 09:30-15:30" and st["counsellors"][0]["cur"] == 0, st["counsellors"])
s1 = next(s for s in st["students"] if s["id"] == "S0001")
check("student fields kept", s1["fee"] == "Paid" and s1["prevQ"] == 80.5 and s1["adm"] == 70 and s1["hostel"] == 1 and len(s1["sems"]) == 2 and s1["gender"] == "male")
r = c.post("/api/onboarding", json=payload())
check("onboarding again -> 409, no duplicates", r.status_code == 409 and r.json()["message"] and len(c.get("/api/state").json()["students"]) == 6, r.text)

print("evaluate after onboarding (uses the existing model client)")
r = c.post("/api/students/S0002/predict")
check("predict works on the new college's student", r.status_code == 200 and r.json()["student"]["predicted"] is True and r.json()["student"]["pred"]["flag"] is True, r.text)
r = c.post("/api/students/predict", json={"ids": ["S0001", "S0003", "NOPE"]})
res = {x["id"]: x["status"] for x in r.json()["results"]}
check("batch predict", res == {"S0001": "ok", "S0003": "ok", "NOPE": "not_found"} and len(r.json()["students"]) == 2, r.text)
st = c.get("/api/state").json()
check("flags change only for evaluated students", sum(s["predicted"] for s in st["students"]) == 3)

print("two colleges never see each other")
c2 = TestClient(c.app)
signup(c2, "other@elsewhere.test", "other password 1")
check("new account sees an empty college", c2.get("/api/state").json()["students"] == [] and c2.get("/api/state").json()["setup"]["college"] == "")
r = c2.post("/api/students/S0001/predict")
check("other college cannot reach S0001", r.status_code == 404, r.text)
r = c2.post("/api/onboarding", json=payload())
errs = r.json().get("errors", [])
check("same student emails -> 'already registered to another college'", r.status_code == 400 and sum(1 for e in errs if "another college" in e["message"]) == 6 and errs[0].get("row") == 2 and errs[0].get("column") == "email", r.text)
p2 = payload(students=students(4, "S", "second.test"), counsellors=counsellors())
p2["college"]["name"] = "Second College"
r = c2.post("/api/onboarding", json=p2)
check("same student IDs in another college are fine", r.status_code == 200, r.text)
st2 = c2.get("/api/state").json(); st1 = c.get("/api/state").json()
check("college 2 has 4 students, college 1 still 6", len(st2["students"]) == 4 and len(st1["students"]) == 6)
check("college names stay separate", st2["setup"]["college"] == "Second College" and st1["setup"]["college"] == "Sunrise Institute")
check("college 2 students all not evaluated (college 1's predictions did not leak)", all(not s["predicted"] for s in st2["students"]))
check("each college has its own row with its name", count(repo, "colleges WHERE name IS NOT NULL") == 2)

print("transaction: a failure part-way saves nothing and leaves onboarded=false")
c, repo, cfg = build()
signup(c)
orig = Store.add_counsellors
state = {"boom": True}
def boom(self, items):
    if state["boom"]:
        raise RuntimeError("simulated database failure")
    return orig(self, items)
Store.add_counsellors = boom
r = c.post("/api/onboarding", json=payload())
check("failure -> 500 with message", r.status_code == 500 and r.json()["message"], r.text)
check("institution + students rolled back", count(repo, "branches") == 0 and count(repo, "students") == 0 and count(repo, "semester_results") == 0 and count(repo, "counsellors") == 0)
check("onboarded still false", c.get("/api/auth/me").json()["onboarded"] is False and sql(repo, "SELECT onboarded FROM admins")[0]["onboarded"] == 0)
state["boom"] = False
r = c.post("/api/onboarding", json=payload())
Store.add_counsellors = orig
check("retry then works", r.status_code == 200 and c.get("/api/auth/me").json()["onboarded"] is True and count(repo, "students") == 6, r.text)
check("session survived the rollback", count(repo, "sessions") == 1 and count(repo, "admins") == 1)

# ------------------------------------------------------------------ cookies, CORS, origin checks
print("cross-origin setup (frontend on another address)")
FE = "https://driva-frontend.example.com"
c, repo, cfg = build({"FRONTEND_ORIGINS": FE + "/, *"})
check("'*' is never accepted and trailing slash removed", cfg.frontend_origins == [FE])
r = c.options("/api/auth/login", headers={"Origin": FE, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"})
check("preflight allowed for the exact frontend origin", r.headers.get("access-control-allow-origin") == FE and r.headers.get("access-control-allow-credentials") == "true", dict(r.headers))
r = c.options("/api/auth/login", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
check("preflight NOT allowed for another origin", "access-control-allow-origin" not in r.headers, dict(r.headers))
r = c.post("/api/auth/signup", json={"email": "a@b.co", "password": "long enough pw"}, headers={"Origin": FE})
sc = r.headers.get("set-cookie", "").lower()
check("signup from the frontend origin works with credentials headers", r.status_code == 201 and r.headers.get("access-control-allow-origin") == FE and r.headers.get("access-control-allow-credentials") == "true", dict(r.headers))
check("cross-origin cookie is SameSite=None; Secure; HttpOnly", "samesite=none" in sc and "secure" in sc and "httponly" in sc, sc)
r = c.post("/api/auth/login", json={"email": "a@b.co", "password": "long enough pw"}, headers={"Origin": "https://evil.example"})
check("POST from another origin is refused (403), even before checking the password", r.status_code == 403 and "set-cookie" not in r.headers, r.text)
r = c.get("/api/auth/me", headers={"Origin": "https://evil.example"})
check("a cross-origin page cannot read the answer (no allow-origin header)", "access-control-allow-origin" not in r.headers)

print("same-origin setup (backend serves the pages)")
c, repo, cfg = build()
r = c.post("/api/auth/signup", json={"email": "a@b.co", "password": "long enough pw"}, headers={"Origin": "http://testserver"})
check("same-origin POST allowed", r.status_code == 201, r.text)
r = c.post("/api/auth/login", json={"email": "a@b.co", "password": "long enough pw"}, headers={"Origin": "https://evil.example"})
check("other-origin POST refused", r.status_code == 403)
check("no CORS headers at all when FRONTEND_ORIGINS is empty", "access-control-allow-origin" not in c.options("/api/auth/login", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"}).headers)
r = c.get("/api/auth/me", headers={"x-forwarded-proto": "https"})
c4 = TestClient(c.app, base_url="https://testserver")
r = c4.post("/api/auth/signup", json={"email": "z@b.co", "password": "long enough pw"})
check("over https the cookie is Secure", "secure" in r.headers["set-cookie"].lower() and "samesite=lax" in r.headers["set-cookie"].lower(), r.headers.get("set-cookie"))
check("API replies are not cached", c.get("/api/health").headers.get("cache-control") == "no-store")

print("legacy mode (REQUIRE_LOGIN=false) still works without an account")
c, repo, cfg = build({"REQUIRE_LOGIN": "false"})
check("state open", c.get("/api/state").status_code == 200)
check("auth/me still needs a session", c.get("/api/auth/me").status_code == 401)

print("website files")
c, repo, cfg = build()
for path, frag in (("/", "Sign in"), ("/early-warning-console/setup.html", "Enter Dashboard"), ("/early-warning-console/index.html", "authGate")):
    r = c.get(path)
    check(f"{path} served", r.status_code == 200 and frag in r.text, r.status_code)
check("preview mode is off in all three files", all("PREVIEW: false" in c.get(p).text or "PREVIEW:false" in c.get(p).text for p in ("/", "/early-warning-console/setup.html", "/early-warning-console/index.html")))
check("no data.json fixture served", c.get("/early-warning-console/data.json").status_code == 404)
check("path traversal blocked", c.get("/../app/config.py").status_code in (404, 400) and "Config" not in c.get("/..%2fapp/config.py").text)

print(f"\n{OK} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
