"""LOCAL TEST SERVER (not for deployment). Temporary SQLite database (same tables as MySQL), a FAKE prediction model, no AI key.
It serves the DRIVA pages and the API on one address, so the whole login -> setup -> dashboard flow can be tried.
Run:  python tests/dev_server.py [--port 8765]
Passwords use bcrypt when it is installed. If it is not, a clearly NON-SECURE stand-in is used and a warning is printed."""
import argparse, hashlib, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [os.path.join(HERE, "shim"), ROOT]

ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, default=8765)
ap.add_argument("--origins", default="", help="frontend origins, if the pages are served from somewhere else")
a = ap.parse_args()

from app.accounts import Accounts, BcryptHasher
from app.config import Config
from app.llm import LLM
from app.main import create_app
from app.model_client import ModelClient
from app.store import make_store
from app.service import Service

try:
    import bcrypt  # noqa
    hasher = BcryptHasher(rounds=4)      # low cost only because this is a throw-away test server
except ImportError:
    print("WARNING: bcrypt is not installed. Using a NON-SECURE test hasher. Never do this on a real server.")
    class hasher:
        hash = staticmethod(lambda pw: "insecure$" + hashlib.sha256(pw.encode()).hexdigest())
        verify = staticmethod(lambda pw, h: h == "insecure$" + hashlib.sha256(pw.encode()).hexdigest())

def post_model(url, body, timeout):
    p = 0.6 if body["semester1"]["passed"] < 5 else 0.15
    return 200, {"checkpoint": "C", "predicted_outcome": "Dropout" if p > .33 else "Graduate", "probabilities": {"Dropout": p, "Enrolled": .25, "Graduate": .75 - p},
                 "dropout_probability": p, "flag_for_counsellor_review": p > .33, "review_threshold": .33, "model_version": "fake",
                 "top_factors": [{"factor": "Semester 1 pass rate", "effect": "raises risk"}]}

cfg = Config({"MODEL_API_URL": "http://local-test-model", "FRONTEND_ORIGINS": a.origins,
              "COUNSELLOR_PASSWORD": os.environ.get("COUNSELLOR_PASSWORD", "demo-counsellor-pass")})   # test-only shared password
repo = make_store(cfg)
svc = Service(cfg, repo, ModelClient("http://local-test-model", post=post_model, sleep=lambda s: None), LLM(cfg))
app = create_app(cfg, svc, Accounts(cfg, repo, hasher))
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=a.port, log_level="warning")
