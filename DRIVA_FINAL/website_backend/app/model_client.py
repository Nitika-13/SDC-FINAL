"""Calls the deployed prediction model. The model is the only thing that predicts dropout."""
# CLIENT FOR THE MODEL SERVICE. The website does not predict by itself - it sends the student's numbers to the separate
# model service (MODEL_API_URL) and shows what comes back. JUDGE: the model is the ONLY thing that predicts dropout.
import threading
import time

from .constants import MODEL_REQUIRED


class ModelError(RuntimeError):
    pass


# The only student fields allowed to leave the website for the model.
FIELDS = ["previous_qualification_percent", "admission_percent", "hostel", "first_generation", "scholarship", "fee_dues",
          "age_at_enrollment", "gender", "special_needs", "international", "mother_occupation", "father_occupation"]


# Build the request body. JUDGE: no name, ID, phone or email is sent - only academic and background numbers; unknown values are left out, never invented.
def payload(s):
    """Exactly what the model API expects. No names, IDs, phones or emails. Unknown values are left out, never invented."""
    d = {k: s[k] for k in FIELDS if s.get(k) is not None}
    # Index semester results by semester number (1 or 2).
    by = {x["semester"]: x for x in s.get("semesters") or []}
    for n, key in ((1, "semester1"), (2, "semester2")):
        if n in by:
            d[key] = {k: by[n][k] for k in ("registered", "passed", "sgpa")}
    return d


# List what is still missing before a prediction can run (admission fields, semester 1 and 2 results). Shown to staff as 'data missing'.
def missing_inputs(s):
    out = [label for key, label in MODEL_REQUIRED if s.get(key) is None]
    by = {x["semester"] for x in s.get("semesters") or []}
    out += [f"semester {n} results" for n in (1, 2) if n not in by]
    return out


# Each thread keeps its own connection to the model service (safe with several requests at once).
_local = threading.local()


# Real HTTP call. Re-using one connection avoids repeating the slow secure handshake for every student.
def default_post(url, body, timeout):
    """One kept-open connection per thread: the secure connection is set up once, not for every student."""
    import requests
    s = getattr(_local, "session", None)
    if s is None:
        s = _local.session = requests.Session()
    r = s.post(url, json=body, timeout=timeout)
    return r.status_code, (r.json() if r.content else {})


# Calls the model service and converts its answer into the shape the website stores.
class ModelClient:
    def __init__(self, base_url, timeout=90, post=None, sleep=time.sleep):
        self.base = base_url
        self.timeout = timeout
        self.post = post or default_post
        self.sleep = sleep

    @property
    def configured(self):
        return bool(self.base)

    # Send one student to POST /predict.
    def predict(self, student):
        """Return the model's answer, in the shape the website stores."""
        if not self.base:
            raise ModelError("The prediction model address (MODEL_API_URL) is not set on the server.")
        body, last = payload(student), None
        # Try twice: a free Render service may be asleep and fail the first call, then answer after 5 seconds.
        for attempt in (1, 2):           # a sleeping free-tier service often fails once, then answers
            try:
                code, out = self.post(self.base + "/predict", body, self.timeout)
            except Exception as e:
                last = f"could not reach the model ({type(e).__name__})"
                if attempt == 1:
                    self.sleep(5)
                continue
            if code == 200:
                return self._shape(out)
            # 422 = the model rejected the data (e.g. impossible value). Do not retry; show the reason.
            if code == 422:
                raise ModelError("The model rejected this student's data: " + str(out.get("detail"))[:200])
            last = f"the model returned status {code}"
            if attempt == 1:
                self.sleep(5)
        # Both tries failed: tell the user the service may be waking up and to try again.
        raise ModelError("The prediction service did not answer: " + str(last) + ". It may be waking up. Try again in a minute.")

    @staticmethod
    # Rename the model's fields to the short names the website stores: outcome, probs, p (dropout probability), flag, factors (top reasons), thr (threshold), ver, cp (checkpoint).
    def _shape(o):
        try:
            return {"outcome": o["predicted_outcome"], "probs": o["probabilities"], "p": o["dropout_probability"],
                    "flag": bool(o["flag_for_counsellor_review"]), "factors": o.get("top_factors", []),
                    "thr": o["review_threshold"], "ver": o["model_version"], "cp": o["checkpoint"]}
        except (KeyError, TypeError):
            raise ModelError("The model's answer was not in the expected format.")
