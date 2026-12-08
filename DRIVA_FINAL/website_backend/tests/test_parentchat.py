"""Tests for the parent chat: invitation, consent, single-use link, parent session, who may read what, limits, read-only after completion.
Run:  python tests/test_parentchat.py   (temporary SQLite database built from the real schema, fake model, TEST-ONLY password hasher)"""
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
             "sems": [{"semester": 1, "registered": 8, "passed": 4, "sgpa": 6.2}, {"semester": 2, "registered": 8, "passed": 5, "sgpa": 6.0}],
             "parentEmail": {1: "Parent.One@Example.com", 3: "two@example.com"}.get(i)} for i in range(1, n + 1)]

def cons():
    mk = lambda i, name, email, st: {"id": i, "name": name, "email": email, "dept": "CSE", "max": 10, "cur": 0, "days": "Mon-Fri", "workingDays": ["Mon", "Tue", "Wed", "Thu", "Fri"],
                                    "hours": "10:00-16:00", "status": st, "avail": "Mon-Fri 10:00-16:00"}
    return [mk("C001", "Nitika Vaspula", "nitikavaspula@edu.in", "Active"), mk("C002", "Ravi Kumar", "ravi@edu.in", "Active"), mk("C003", "Off Duty", "off@edu.in", "Inactive")]

def payload(name, prefix, domain):
    return {"college": {"name": name, "academicYear": "2026-27", "state": "Telangana", "startTime": "09:30", "endTime": "16:30",
                        "workingDays": ["Mon", "Tue", "Wed", "Thu", "Fri"], "branches": [{"code": "CSE", "name": "Computer Science", "sections": ["A"]}]},
            "students": students(prefix, domain), "counsellors": cons()}

cfg = Config({"MODEL_API_URL": "https://m.example", "COUNSELLOR_PASSWORD": "shared-pass-123", "BREVO_API_KEY": "k", "MAIL_FROM": "noreply@college.test"})
repo = make_store(cfg)
SENT = []
FAIL_MAIL = [False]
def fake_post(url, headers, body, timeout):
    if FAIL_MAIL[0]:
        return 400, {"message": "sender not verified"}
    SENT.append(body); return 201, {}
from app.mailer import Mailer
svc = Service(cfg, repo, ModelClient(cfg.model_api_url, post=lambda *a: (500, {}), sleep=lambda s: None), LLM(cfg), mailer=Mailer(cfg, post=fake_post))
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


def login(email):
    c = TestClient(app)
    r = c.post("/api/counsellor/login", json={"email": email, "password": "shared-pass-123"})
    assert r.status_code == 200, r.text
    return c

def case_id_of(sid):
    return next(k["id"] for k in A.get("/api/state").json()["cases"] if k["sid"] == sid)

N1, N2 = login("nitikavaspula@edu.in"), login("ravi@edu.in")
c1, c2 = case_id_of("S001"), case_id_of("S002")
base = f"/api/counsellor/cases/{c1}/parent-chat"
START = {"parent_email": "typed.by.counsellor@example.com", "consent": True, "message": "Hello, I am your child's counsellor. Please look at the plan with them."}

print("starting a chat")
check("no chat yet -> state none", N1.get(base).json()["chat"]["state"] == "none")
check("not signed in -> 401", TestClient(app).get(base).status_code == 401)
check("another counsellor's case -> 404", N2.get(base).status_code == 404 and N2.post(base + "/start", json=START).status_code == 404)
check("admin cookie cannot use it", A.get(base).status_code == 401)
check("no parent email on file for the student -> 400", N2.post(f"/api/counsellor/cases/{c2}/parent-chat/start", json=START).status_code == 400)
check("card state shows the masked email on file, not the typed one", N1.get(base).json()["chat"]["parent"] == "p***@example.com")
check("no consent -> 400", N1.post(base + "/start", json={**START, "consent": False}).status_code == 400)
check("consent must be the value true, not text -> 400", N1.post(base + "/start", json={**START, "consent": "yes"}).status_code == 400)
check("empty message -> 400", N1.post(base + "/start", json={**START, "message": "  "}).status_code == 400)
check("message over 1000 characters -> 400", N1.post(base + "/start", json={**START, "message": "x" * 1001}).status_code == 400)
check("nothing was created by the failed attempts", N1.get(base).json()["chat"]["state"] == "none" and not SENT)

FAIL_MAIL[0] = True
r = N1.post(base + "/start", json=START)
check("email refused -> 502 and no chat is left behind", r.status_code == 502 and N1.get(base).json()["chat"]["state"] == "none", r.text)
FAIL_MAIL[0] = False
r = N1.post(base + "/start", json=START)
check("start ok, emailed", r.status_code == 200 and r.json()["emailed"] is True and r.json()["chat"]["state"] == "invited", r.text)
check("no link is returned when the email was sent", "inviteLink" not in r.json())
check("one email sent to the address from the student file, not a typed one (lower case)", len(SENT) == 1 and SENT[0]["to"][0]["email"] == "parent.one@example.com", SENT)
mail = SENT[0]["textContent"]
check("email has the link and the counsellor/student names", "/parent-chat.html#t=" in mail and "Nitika Vaspula" in mail and "Student S1" in mail, mail)
check("email does not contain the first message, marks or risk", "Please look at the plan" not in mail and "risk" not in mail.lower() and "sgpa" not in mail.lower())
token = mail.split("#t=")[1].split()[0]
ch = r.json()["chat"]
check("counsellor sees the masked address and the first message", ch["parent"] == "p***@example.com" and ch["messages"][0]["text"] == START["message"] and ch["messages"][0]["from"] == "counsellor", ch)
check("second start for the same case -> 409", N1.post(base + "/start", json=START).status_code == 409)
check("case timeline records it", any("Parent chat started" in json.dumps(k) for k in A.get("/api/state").json()["cases"] if k["id"] == c1))
with repo._tx() as t:
    row = t.one("SELECT * FROM parent_conversations"); sess = t.q("SELECT * FROM parent_sessions")
check("only the hash of the token is stored", token not in json.dumps(row, default=str) and row["invite_hash"] and len(row["invite_hash"]) == 64)
check("consent is recorded with who and when", row["consent_by"] == "Nitika Vaspula" and row["consent_on"])

print("before the parent opens the link")
P = TestClient(app)
check("parent not signed in -> 401", P.get("/api/parent/chat").status_code == 401 and P.post("/api/parent/message", json={"text": "hi"}).status_code == 401)
check("counsellor can send up to 3 messages before the parent opens it", N1.post(base + "/message", json={"text": "Second message"}).status_code == 200 and N1.post(base + "/message", json={"text": "Third message"}).status_code == 200)
check("4th message before the parent opens it -> 409", N1.post(base + "/message", json={"text": "Fourth"}).status_code == 409)

print("the parent opens the link")
check("wrong token -> 410", TestClient(app).post("/api/parent/accept", json={"token": "wrong"}).status_code == 410)
check("empty token -> 400", TestClient(app).post("/api/parent/accept", json={"token": ""}).status_code == 400)
r = P.post("/api/parent/accept", json={"token": token})
sc = r.headers.get("set-cookie", "").lower()
check("accept ok, own httpOnly cookie", r.status_code == 200 and "driva_session_p=" in sc and "httponly" in sc, sc)
check("the link works only once", TestClient(app).post("/api/parent/accept", json={"token": token}).status_code == 410)
ptk = P.cookies.get("driva_session_p")
with repo._tx() as t:
    sess = t.q("SELECT * FROM parent_sessions"); row = t.one("SELECT * FROM parent_conversations")
check("session stored by hash only; invitation used up", ptk not in json.dumps(sess, default=str) and len(sess) == 1 and row["invite_hash"] is None and row["status"] == "active")
pc = P.get("/api/parent/chat").json()["chat"]
check("parent sees the first messages already waiting", [m["text"] for m in pc["messages"]] == [START["message"], "Second message", "Third message"], pc)
check("parent sees student name, department and counsellor name", pc["student"] == "Student S1" and pc["counsellor"] == "Nitika Vaspula" and pc["department"] == "Computer Science", pc)
view = P.get("/api/parent/chat").json()["chat"]
blob = json.dumps({**view, "messages": [{"from": m["from"], "id": m["id"]} for m in view["messages"]]}).lower()      # the words of the messages are typed by people, so only the page's own fields are scanned
check("parent page has no marks, risk, notes, plan, other students or email", not any(w in blob for w in ["sgpa", "risk", "prob", "dropout", "plan", "note", "parent.one", "s002", "firstgen", "scholarship", "email"]), blob[:400])
check("admin and counsellor pages are closed to the parent cookie", P.get("/api/state").status_code == 401 and P.get("/api/counsellor/home").status_code == 401)
check("parent cookie does not open the counsellor chat route", P.get(base).status_code == 401)

print("talking")
r = P.post("/api/parent/message", json={"text": "Thank you. He has been unwell and missed classes."})
check("parent sends a message", r.status_code == 200 and r.json()["chat"]["messages"][-1]["from"] == "parent", r.text)
check("counsellor sees the reply", N1.get(base).json()["chat"]["messages"][-1]["text"].startswith("Thank you"))
check("after the parent opened it, the counsellor may send more", N1.post(base + "/message", json={"text": "Noted. We will arrange extra classes."}).status_code == 200)
after = P.get("/api/parent/chat").json()["chat"]["messages"][-1]["id"]
check("polling with 'after' returns only newer messages", P.get(f"/api/parent/chat?after={after}").json()["chat"]["messages"] == [])
check("empty message -> 400", P.post("/api/parent/message", json={"text": " "}).status_code == 400)
check("message over 1000 characters -> 400", P.post("/api/parent/message", json={"text": "y" * 1001}).status_code == 400)
check("messages are stored as plain text (no markup is interpreted by the server)", P.post("/api/parent/message", json={"text": "<b>hi</b>"}).json()["chat"]["messages"][-1]["text"] == "<b>hi</b>")

print("limits")
for i in range(40):
    r = P.post("/api/parent/message", json={"text": f"spam {i}"})
check("more than 30 messages in an hour -> 409", r.status_code == 409, r.text)

print("another parent / another college")
N3 = None
sec = [{"h": "Goals", "t": "- x"}]
A.post("/api/cases/plan", json={"student_id": "S003", "types": ["Academic Improvement Plan"], "sections": sec})
A.post("/api/cases/assign", json={"student_id": "S003", "counsellor_id": "C001"})
c3 = case_id_of("S003")
r = N1.post(f"/api/counsellor/cases/{c3}/parent-chat/start", json=START)
tok2 = SENT[-1]["textContent"].split("#t=")[1].split()[0]
P2 = TestClient(app); P2.post("/api/parent/accept", json={"token": tok2})
check("second parent sees only their own conversation", P2.get("/api/parent/chat").json()["chat"]["student"] == "Student S3" and all("spam" not in m["text"] for m in P2.get("/api/parent/chat").json()["chat"]["messages"]))
B = new_admin("admin@b.test", "Other College", "T", "b.test")
check("another college's admin cannot see parent chats", B.get(base).status_code == 401)

print("new link, revocation")
r = N1.post(base + "/resend")
check("resend emails a new link", r.status_code == 200 and r.json()["emailed"] is True and len(SENT) >= 3, r.text)
newtok = SENT[-1]["textContent"].split("#t=")[1].split()[0]
check("old parent session stops working after a resend", P.get("/api/parent/chat").status_code == 401)
check("old link is dead, new link works", TestClient(app).post("/api/parent/accept", json={"token": token}).status_code == 410)
P3 = TestClient(app)
check("new link opens the same conversation with all messages", P3.post("/api/parent/accept", json={"token": newtok}).status_code == 200 and len(P3.get("/api/parent/chat").json()["chat"]["messages"]) >= 5)
check("resend on a case with no chat -> 404", N2.post(f"/api/counsellor/cases/{c2}/parent-chat/resend").status_code == 404)

print("expiry")
with repo.atomic() as t:
    t.x("UPDATE parent_sessions SET expires_at='2000-01-01 00:00:00'")
check("expired parent session -> 401", P3.get("/api/parent/chat").status_code == 401)
r = N1.post(base + "/resend"); newtok2 = SENT[-1]["textContent"].split("#t=")[1].split()[0]
with repo.atomic() as t:
    t.x("UPDATE parent_conversations SET invite_expires='2000-01-01 00:00:00' WHERE invite_hash IS NOT NULL")
check("expired invitation -> 410", TestClient(app).post("/api/parent/accept", json={"token": newtok2}).status_code == 410)

print("completed case is read-only")
N1.post(base + "/resend"); newtok3 = SENT[-1]["textContent"].split("#t=")[1].split()[0]
P4 = TestClient(app); P4.post("/api/parent/accept", json={"token": newtok3})
rr = A.post(f"/api/cases/{c1}/resolve", json={"outcome": "stayed"})
check("case resolved", rr.status_code == 200, rr.text[:200])
check("parent can still read, but not send (409)", P4.get("/api/parent/chat").json()["chat"]["readOnly"] is True and P4.post("/api/parent/message", json={"text": "hi"}).status_code == 409)
check("counsellor sees it read-only and cannot send or resend", N1.get(base).json()["chat"]["readOnly"] is True and N1.post(base + "/message", json={"text": "hi"}).status_code in (404, 409) and N1.post(base + "/resend").status_code in (404, 409))

print("email not set up (the link is returned so the team can still try the page)")
cfg2 = Config({"MODEL_API_URL": "https://m.example", "COUNSELLOR_PASSWORD": "shared-pass-123"})
repo2 = make_store(cfg2)
svc2 = Service(cfg2, repo2, ModelClient(cfg2.model_api_url, post=lambda *a: (500, {}), sleep=lambda s: None), LLM(cfg2))
app2 = create_app(cfg2, svc2, Accounts(cfg2, repo2, TestHasher()))
A2 = TestClient(app2); A2.post("/api/auth/signup", json={"email": "x@y.test", "password": "correct horse"}); A2.post("/api/onboarding", json=payload("Sunrise", "S", "a.test"))
A2.post("/api/cases/plan", json={"student_id": "S001", "types": ["Academic Improvement Plan"], "sections": sec}); A2.post("/api/cases/assign", json={"student_id": "S001", "counsellor_id": "C001"})
NN = TestClient(app2); NN.post("/api/counsellor/login", json={"email": "nitikavaspula@edu.in", "password": "shared-pass-123"})
cc = next(k["id"] for k in A2.get("/api/state").json()["cases"] if k["sid"] == "S001")
r = NN.post(f"/api/counsellor/cases/{cc}/parent-chat/start", json=START)
check("not configured: chat created, emailed false, link returned", r.status_code == 200 and r.json()["emailed"] is False and "/parent-chat.html#t=" in r.json().get("inviteLink", ""), r.text)

print("parent email from the student file (upload and update)")
import io
csv = "ID,Name,Email,Branch,Section,Semester 1 Registered,Semester 1 Passed,Semester 1 SGPA,Semester 2 Registered,Semester 2 Passed,Semester 2 SGPA,Parent Email\nS002,Student S2,s2@a.test,CSE,A,8,5,6.5,8,6,6.4,Later.Parent@Example.com\nS099,New Kid,s99@a.test,CSE,A,8,5,6.5,8,6,6.4,bad-address\n".encode()
ins = A.post("/api/upload/inspect", files={"file": ("f.csv", csv)}, data={"mapping": "{}", "sheet": ""})
mp = ins.json()["map"]
check("the Parent Email column is recognised by its header", mp.get("parent_email") == 11, mp)
r = A.post("/api/upload/check", files={"file": ("f.csv", csv)}, data={"mapping": json.dumps(mp), "sheet": ""})
check("upload check accepts the parent email column; a bad address is a row error", r.status_code == 200 and r.json()["ok_count"] == 1 and r.json()["bad_count"] == 1, r.text[:300])
r = A.post("/api/upload/import", files={"file": ("f.csv", csv)}, data={"mapping": json.dumps(mp), "sheet": ""})
check("import updates the existing student", r.status_code == 200, r.text[:300])
r = N2.post(f"/api/counsellor/cases/{c2}/parent-chat/start", json=START)
check("after the upload the counsellor can invite that parent without typing the email", r.status_code == 200 and SENT[-1]["to"][0]["email"] == "later.parent@example.com", r.text[:300])

print(f"\n{OK} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
