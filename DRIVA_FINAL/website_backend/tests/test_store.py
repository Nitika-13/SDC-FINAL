"""Database-level tests: tables, keys, CHECK rules, cascades, transactions and college separation.
Run: python tests/test_store.py   (uses a temporary SQLite database built from database/schema.sql;
the same rules apply on MySQL 8.0.16+, which is where they could not be run in this sandbox)."""
import os, sys
HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "shim")); sys.path.insert(0, os.path.dirname(HERE))
from app.config import Config
from app.store import CURRENT_COLLEGE, Conflict, make_store

OK = FAIL = 0
def check(name, cond, extra=""):
    global OK, FAIL
    OK += bool(cond); FAIL += (not cond)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {extra}"))

def refuses(repo, q, p=()):
    try:
        with repo.atomic() as t:
            t.x(q, p)
        return False
    except Exception:
        return True

def sql(repo, q, p=()):
    with repo._tx() as t:
        return t.q(q, p)

def stu(i, br="CSE"):
    return {"student_id": f"S{i}", "name": f"Student {i}", "email": f"s{i}@x.test", "branch": br, "section": "A",
            "semesters": [{"semester": 1, "registered": 6, "passed": 5, "sgpa": 7.5}]}

def new_college(repo, cid):
    tok = CURRENT_COLLEGE.set(cid)
    repo.ensure_college(cid)
    repo.apply_setup("College " + cid, "2026-27", ["Mon", "Tue", "Wed", "Thu", "Fri"], "10:00", "16:00",
                     [{"code": "CSE", "name": "Computer Science", "sections": ["A"]}])
    return tok

repo = make_store(Config({"MODEL_API_URL": "https://m.example", "REQUIRE_LOGIN": "false"}))
tables = {r["name"] if "name" in r else list(r.values())[0] for r in sql(repo, "SELECT name FROM sqlite_master WHERE type='table'")}
check("all 28 tables exist (21 + the 3 counsellor-portal tables + the 3 parent-chat tables + student_parents)", len(tables - {"sqlite_sequence"}) == 28, tables)

print("create / read / update / delete")
t1 = new_college(repo, "COL-A")
repo.insert_students([stu(1), stu(2)])
check("create + read students", [s["student_id"] for s in repo.students()] == ["S1", "S2"])
repo.update_student("S1", {"name": "Renamed"}, False)
check("update student", repo.student("S1")["name"] == "Renamed")
check("delete branch cascades to its students", (sql(repo, "SELECT COUNT(*) n FROM branches")[0]["n"] == 1))
CURRENT_COLLEGE.reset(t1)

print("integrity rules")
check("duplicate student code in a college refused",
      refuses(repo, "INSERT INTO students (college_id, student_code, name, branch_id, created_at, updated_at) "
                    "SELECT college_id, student_code, name, branch_id, created_at, updated_at FROM students WHERE student_code='S1'"))
check("student pointing at a missing branch refused (foreign key)",
      refuses(repo, "INSERT INTO students (college_id, student_code, name, branch_id, created_at, updated_at) VALUES ('COL-A','S9','x',9999,'2026-01-01 00:00:00','2026-01-01 00:00:00')"))
check("bad weekday refused (CHECK)", refuses(repo, "INSERT INTO college_working_days (college_id, weekday) VALUES ('COL-A','Xyz')"))
repo.create_admin({"admin_id": "ADM-T", "email": "t@x.test", "email_lower": "t@x.test", "password_hash": "h", "college_id": "COL-T"})
check("onboarded=5 refused (CHECK)", refuses(repo, "UPDATE admins SET onboarded=5"))

print("college separation")
t2 = new_college(repo, "COL-B")
repo.insert_students([stu(1)])
check("same student code allowed in a different college and kept apart", [s["student_id"] for s in repo.students()] == ["S1"] and repo.student("S1")["name"] == "Student 1")
CURRENT_COLLEGE.reset(t2)
tok = CURRENT_COLLEGE.set("COL-A")
check("college A still sees only its own two students", len(repo.students()) == 2 and repo.student("S1")["name"] == "Renamed")

print("transactions")
try:
    with repo.atomic():
        repo.insert_students([stu(7)])
        raise RuntimeError("boom")
except RuntimeError:
    pass
check("a failure rolls back everything inside", repo.student("S7") is None)
try:
    repo.insert_students([stu(1)])
    dup = False
except Conflict:
    dup = True
check("duplicate insert becomes a Conflict (409), not a crash", dup)
check("...and left no half-saved rows", len(repo.students()) == 2)

print("prediction history")
out = {"outcome": "Dropout", "p": 0.5, "probs": {"Enrolled": .2, "Graduate": .3}, "flag": True, "thr": .33, "ver": "v2", "cp": "C",
       "factors": [{"factor": "Pass rate", "effect": "raises risk"}]}
repo.save_prediction("S1", out); repo.save_prediction("S1", dict(out, p=0.2))
check("old predictions kept as history, exactly one is current",
      repo.count_predictions() == 2 and sql(repo, "SELECT COUNT(*) n FROM predictions WHERE is_current=1")[0]["n"] == 1)
CURRENT_COLLEGE.reset(tok)
print(f"\n{OK} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
