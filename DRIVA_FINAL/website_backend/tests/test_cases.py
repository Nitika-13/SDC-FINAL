"""Tests for saving intervention cases and plans in the database, and for signing out.
Run: python tests/test_cases.py   (temporary SQLite database built from database/schema.sql)"""
import os, sys
HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "shim")); sys.path.insert(0, os.path.dirname(HERE))
from starlette.testclient import TestClient
from app.config import Config
from app.llm import LLM
from app.main import create_app
from app.model_client import ModelClient
from app.service import Service
from app.store import make_store

OK = FAIL = 0
def check(name, cond, extra=""):
    global OK, FAIL
    OK += bool(cond); FAIL += (not cond)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {extra}"))

cfg = Config({"MODEL_API_URL": "https://m.example", "REQUIRE_LOGIN": "false"})
repo = make_store(cfg)
svc = Service(cfg, repo, ModelClient(cfg.model_api_url, post=lambda *a: (500, {}), sleep=lambda s: None), LLM(cfg))
c = TestClient(create_app(cfg, svc))

c.post("/api/setup", json={"college": "Test College", "year": "2026-27", "days": ["Mon", "Tue"], "start": "09:00", "end": "15:00", "fresh": True,
                           "branches": [{"code": "CSE", "name": "Computer Science", "sections": ["A"]}]})
repo.insert_students([{"student_id": f"S{i}", "name": f"Student {i}", "email": f"s{i}@x.test", "branch": "CSE", "section": "A",
                       "semesters": [{"semester": 1, "registered": 6, "passed": 3, "sgpa": 6.0}]} for i in range(1, 5)])
cons = [x for x in c.get("/api/state").json()["counsellors"] if x["dept"] == "CSE"]
SECS = [{"h": "Academic goals", "t": "- Clear two more subjects this semester."}, {"h": "Weekly targets", "t": "- One practice set a week."}]

print("plan approved and sent -> case saved")
r = c.post("/api/cases/plan", json={"student_id": "S1", "types": ["Academic Improvement Plan"], "sections": SECS, "source": "template", "sent_to": "s1@x.test"})
k = r.json().get("case", {})
check("case created without a counsellor", r.status_code == 200 and k["status"] == "pending" and k["cid"] is None and k["id"] == "CASE0001", r.text[:300])
check("default goals saved", [g["t"] for g in k["goals"]][0].startswith("Meet the counsellor"))
check("timeline says plan was emailed", k["log"][0]["t"] == "Study plan emailed" and "s1@x.test" in k["log"][0]["x"])
with repo._tx() as t:
    check("plan and its sections are in the tables", t.one("SELECT COUNT(*) n FROM approved_plans")["n"] == 1 and t.one("SELECT COUNT(*) n FROM plan_sections")["n"] == 2)
check("empty plan -> 400", c.post("/api/cases/plan", json={"student_id": "S1", "types": ["x"], "sections": []}).status_code == 400)
check("unknown student -> 404", c.post("/api/cases/plan", json={"student_id": "NOPE", "types": ["x"], "sections": SECS}).status_code == 404)
r = c.post("/api/cases/plan", json={"student_id": "S1", "types": ["General Study Timetable"], "sections": SECS})
k2 = r.json()["case"]
check("second plan joins the same open case", k2["id"] == "CASE0001" and len(k2["types"]) == 2 and len(k2["log"]) == 2)

print("assign a counsellor")
r = c.post("/api/cases/assign", json={"student_id": "S1", "counsellor_id": cons[0]["id"]}); k = r.json().get("case", {})
check("assigned", r.status_code == 200 and k["cid"] == cons[0]["id"] and k["log"][-1]["t"] == "Counsellor assigned", r.text[:300])
check("workload counted", next(x for x in r.json()["counsellors"] if x["id"] == cons[0]["id"])["cur"] == 1)
check("same counsellor again -> 409", c.post("/api/cases/assign", json={"student_id": "S1", "counsellor_id": cons[0]["id"]}).status_code == 409)
r = c.post("/api/cases/assign", json={"student_id": "S1", "counsellor_id": cons[1]["id"]}); k = r.json()["case"]
check("reassign keeps history", k["cid"] == cons[1]["id"] and k["log"][-1]["t"] == "Counsellor changed" and len(k["log"]) == 4)
r = c.post("/api/cases/assign", json={"student_id": "S2", "counsellor_id": cons[0]["id"]}); k = r.json()["case"]
check("assign with no case opens one", k["id"] == "CASE0002" and k["types"] == ["Counsellor assignment only"])
check("bad ids -> 409", c.post("/api/cases/assign", json={"student_id": "S2", "counsellor_id": "ZZZ"}).status_code == 409)

print("status, outcome")
check("outcome before completion -> 409", c.post("/api/cases/CASE0002/outcome", json={"outcome": "stayed"}).status_code == 409)
c.post("/api/cases/CASE0002/advance"); r = c.post("/api/cases/CASE0002/advance"); k = r.json()["case"]
check("completed, closing date saved", k["status"] == "completed" and k["closed"])
r = c.post("/api/cases/CASE0002/outcome", json={"outcome": "dropped"}); k = r.json()["case"]
check("outcome saved with timeline line", k["outcome"] == "dropped" and k["log"][-1]["t"] == "Outcome recorded")
check("bad outcome -> 400", c.post("/api/cases/CASE0002/outcome", json={"outcome": "maybe"}).status_code == 400)
r = c.post("/api/cases/CASE0002/outcome", json={"outcome": ""}); check("outcome cleared", r.json()["case"]["outcome"] is None)

print("everything is still there after a reload (read from the database)")
st = c.get("/api/state").json()
ids = {k["id"]: k for k in st["cases"]}
check("both cases come back with timeline, goals, outcome", set(ids) == {"CASE0001", "CASE0002"} and len(ids["CASE0001"]["log"]) == 4 and ids["CASE0002"]["status"] == "completed")

print("database rules")
try:
    with repo.atomic() as t:
        t.x("UPDATE interventions SET outcome='maybe'")
    bad = False
except Exception:
    bad = True
check("outcome CHECK rule refuses a wrong value", bad)

print("sign out")
cfg2 = Config({"MODEL_API_URL": "https://m.example"})
from app.accounts import Accounts
class H:
    hash = staticmethod(lambda p: "h$" + p); verify = staticmethod(lambda p, h: h == "h$" + p)
repo2 = make_store(cfg2)
svc2 = Service(cfg2, repo2, ModelClient(cfg2.model_api_url, post=lambda *a: (500, {}), sleep=lambda s: None), LLM(cfg2))
c2 = TestClient(create_app(cfg2, svc2, Accounts(cfg2, repo2, H())))
c2.post("/api/auth/signup", json={"email": "a@x.test", "password": "longenough1"})
check("signed in", c2.get("/api/auth/me").status_code == 200)
r = c2.post("/api/auth/logout")
check("logout ok", r.status_code == 200 and r.json()["signed_out"] is True)
check("after logout the session no longer works", c2.get("/api/auth/me").status_code == 401 and c2.get("/api/state").status_code == 401)
check("logout without being signed in -> 401", TestClient(create_app(cfg2, svc2, Accounts(cfg2, repo2, H()))).post("/api/auth/logout").status_code == 401)
r = c2.post("/api/auth/login", json={"email": "a@x.test", "password": "longenough1"})
check("can sign in again", r.status_code == 200 and c2.get("/api/auth/me").status_code == 200)
print(f"\n{OK} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
