"""Checks the REAL password hasher. Needs:  pip install bcrypt   (it could not be installed where the other tests were written).
Run:  python tests/test_bcrypt.py"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "shim")); sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from app.accounts import BcryptHasher
h = BcryptHasher(rounds=4)
a = h.hash("correct horse battery")
assert a.startswith("$2") and "correct horse" not in a, a
assert h.verify("correct horse battery", a) is True
assert h.verify("correct horse batterY", a) is False
assert h.verify("x", "not a bcrypt hash") is False
assert h.hash("same") != h.hash("same"), "every hash must use its own salt"
print("bcrypt hasher OK")
