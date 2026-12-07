"""Verified scholarship repository. The AI never writes scheme facts: they come from scholarships.json only."""
import json
import os

from .constants import SCHEME_STATUS

PATH = os.path.join(os.path.dirname(__file__), "scholarships.json")
OPS = {"==": lambda a, b: a == b, "!=": lambda a, b: a != b, ">=": lambda a, b: a >= b,
       "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, "<": lambda a, b: a < b}


def load(path=PATH):
    with open(path, encoding="utf-8") as f:
        return json.load(f)["schemes"]


def evaluate(scheme, student):
    """Return one of the five allowed statuses. Only a verified scheme with rules can say more than 'unverified'."""
    if not scheme.get("verified"):
        return "scheme_information_unverified"
    rules = scheme.get("rules") or []
    if not rules:
        return "insufficient_information"
    met = unknown = 0
    for r in rules:
        v = student.get(r["field"])
        if v is None:
            unknown += 1
        elif OPS[r["op"]](v, r["value"]):
            met += 1
        else:
            return "not_eligible_based_on_known_rules"
    if unknown == 0:
        return "conditions_met_based_on_provided_data"
    return "potential_match" if met else "insufficient_information"


def cards(student, path=PATH):
    out = []
    for s in load(path):
        st = evaluate(s, student)
        out.append({"id": s["id"], "name": s["name"], "status": st, "status_text": SCHEME_STATUS[st],
                    "official_url": s["official_url"], "verified": bool(s.get("verified")),
                    "verified_on": s.get("verified_on"), "description": s.get("description"),
                    "documents": s.get("documents") or [], "steps": s.get("steps") or []})
    return out
