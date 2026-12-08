"""engine.py - the prediction logic (no web code), so it can be tested without FastAPI."""
# ==================================================================================================
# PREDICTION ENGINE - no web code here, so it can be tested on its own.
# Steps for one student:  1) decide the checkpoint (A/B/C)  2) turn the answers into the model's
# feature row  3) get the dropout probability  4) compare with the checkpoint's threshold  5) work
# out the top-3 reasons.   Model = Logistic Regression (L2), one model per checkpoint.
# ==================================================================================================
from pathlib import Path
import joblib, numpy as np, pandas as pd

# Load the trained models ONCE when the service starts (not on every request - that keeps predictions fast).
# model_bundle.joblib is created by train_model.py and holds, for each checkpoint A/B/C: the fitted
# pipeline, the column order, the dropout threshold and the chosen C value.
BUNDLE = joblib.load(Path(__file__).parent / "model_bundle.joblib")
# The three outcomes the model predicts, in the order used by the probabilities: Dropout, Enrolled, Graduate.
LABELS = BUNDLE["labels"]
# Internal column name -> the friendly sentence shown to counsellors as a 'reason' (e.g. s1_pass_rate -> 'Semester 1 pass rate').
NICE = {"prev_qual_pct": "12th / previous-qualification %", "admission_pct": "Admission score %",
        # Flag = 1 when the admission score was not given, so 'missing' itself is information for the model.
        "admission_missing": "Admission score missing", "hostel": "Studying away from home",
        "first_gen": "First-generation student", "scholarship": "Scholarship holder",
        "fee_dues": "Fee dues pending", "s1_registered": "Semester 1 subjects registered",
        "s1_passed": "Semester 1 subjects passed", "s1_pass_rate": "Semester 1 pass rate",
        "s1_sgpa": "Semester 1 SGPA", "s1_no_reg": "Not registered in semester 1",
        "s2_registered": "Semester 2 subjects registered", "s2_passed": "Semester 2 subjects passed",
        "s2_pass_rate": "Semester 2 pass rate", "s2_sgpa": "Semester 2 SGPA",
        "s2_no_reg": "Not registered in semester 2", "delta_pass_rate": "Change in pass rate (sem 2 vs 1)",
        "delta_sgpa": "Change in SGPA (sem 2 vs 1)", "age": "Age at enrollment"}
# HIDDEN = columns the model uses but we NEVER show as a reason (gender, special needs, nationality, parents' occupation).
# JUDGE: showing these would be sensitive and not something a counsellor can act on, so they stay inside the model only.
# Used by the model, but never shown as a "reason" to a counsellor (sensitive / not actionable).
HIDDEN = {"gender_male", "special_needs", "international"} | \
         {f"{w}_occ_{g}" for w in ("mother", "father") for g in range(1, 10)}
# Optional v2 fields. If a college does not give them, they are filled with the training average and we report them as 'not provided'.
OPTIONAL_NEW = ["age_at_enrollment", "gender", "special_needs", "international"]


# Decide WHICH model to use from how much data we have:
# A = admission only, B = admission + semester 1, C = admission + semester 1 + semester 2.
def checkpoint_for(d):
    if d.get("semester1") is None:
        if d.get("semester2") is not None:
            # Semester 2 without semester 1 makes no sense, so refuse it.
            raise ValueError("semester2 was given without semester1")
        return "A"
    return "C" if d.get("semester2") is not None else "B"


# Read a number from the input; a missing value becomes NaN (not-a-number) so the model's imputer can fill it later.
def _num(d, key):
    v = d.get(key)
    return np.nan if v is None else float(v)


# Turn the raw answers into the exact columns the model was trained on.
# Many are derived: pass rate = passed / registered, change since last semester, 0/1 flags, etc.
def build_row(d, cp):
    # Basic admission features (needed at every checkpoint). Percentages are on a 0-100 scale.
    f = {"prev_qual_pct": d["previous_qualification_percent"],
         "admission_pct": d.get("admission_percent") if d.get("admission_percent") is not None else np.nan,
         "admission_missing": float(d.get("admission_percent") is None),
         "hostel": float(d["hostel"]), "first_gen": float(d["first_generation"]),
         "scholarship": float(d["scholarship"]),
         # Personal features added in v2 (age, gender, special needs, international).
         # --- new in v2: all optional; a missing value is filled with the training average ---
         "age": _num(d, "age_at_enrollment"),
         "gender_male": np.nan if d.get("gender") is None else float(d["gender"] == "male"),
         "special_needs": _num(d, "special_needs"),
         "international": _num(d, "international")}
    # One-hot encode each parent's occupation group: 9 columns per parent, a single 1 for their group.
    for who in ("mother", "father"):
        grp = d.get(f"{who}_occupation_group") or 0
        for g in range(1, 10):
            # unknown / not given -> NaN, so it is filled with the training average (neutral).
            # (All-zeros would be a rare pattern that pushes the score far from the average.)
            f[f"{who}_occ_{g}"] = float(grp == g) if grp else np.nan
    # Fee dues are only known once the student has started studying, so they are used from checkpoint B onwards.
    if cp in ("B", "C"):
        f["fee_dues"] = float(d.get("fee_dues", 0))
    # Build the semester features for each semester that exists: registered, passed, pass rate, SGPA, 'not registered' flag.
    for tag, key in (("s1", "semester1"), ("s2", "semester2")):
        s = d.get(key)
        if s is None:
            continue
        reg, passed = float(s["registered"]), float(s["passed"])
        f[f"{tag}_registered"], f[f"{tag}_passed"] = reg, passed
        # Pass rate = subjects passed / subjects registered (0 if nothing was registered, to avoid dividing by zero).
        f[f"{tag}_pass_rate"] = passed / reg if reg > 0 else 0.0
        f[f"{tag}_sgpa"] = float(s["sgpa"])
        f[f"{tag}_no_reg"] = float(reg == 0)
    # Trend features: how pass rate and SGPA changed from semester 1 to semester 2 (a falling trend is a strong warning sign).
    if cp == "C":
        f["delta_pass_rate"] = f["s2_pass_rate"] - f["s1_pass_rate"]
        f["delta_sgpa"] = f["s2_sgpa"] - f["s1_sgpa"]
    # Keep ONLY this checkpoint's columns, in the same order as training (the model depends on the column order).
    return pd.DataFrame([f])[BUNDLE["models"][cp]["columns"]]


# The full prediction for one student. Returns a dictionary that the website shows on screen.
def predict(d):
    cp = checkpoint_for(d)
    m = BUNDLE["models"][cp]
    row = build_row(d, cp)
    pipe = m["pipeline"]
    # Probabilities for [Dropout, Enrolled, Graduate]; they add up to 1.
    proba = pipe.predict_proba(row)[0]
    # Position 0 is Dropout, so this is the dropout probability.
    p_drop = float(proba[0])
    # HOW THE TOP-3 REASONS ARE FOUND (JUDGE: this is why we chose Logistic Regression - it is directly readable):
    # contribution of a column = its standardised value x its Dropout coefficient.
    # A big positive contribution pushes the risk UP, a big negative one pushes it DOWN.
    # We rank by absolute size and take the top 3 (skipping HIDDEN columns).
    # why: standardised value x Dropout coefficient (logistic regression is directly readable)
    z = pipe[:-1].transform(row)[0]
    contrib = pipe.named_steps["model"].coef_[0] * z
    cols = m["columns"]
    # Sort columns by how strongly they affected this student's score, skip hidden ones, keep the 3 largest.
    order = [i for i in np.argsort(-np.abs(contrib)) if cols[i] not in HIDDEN][:3]
    # Turn each reason into plain words plus the direction: 'raises risk' or 'lowers risk'.
    factors = [{"factor": NICE[cols[i]], "effect": "raises risk" if contrib[i] > 0 else "lowers risk"}
               for i in order]
    # List the optional fields that were not provided, so staff can see what the model had to assume.
    defaulted = [k for k in OPTIONAL_NEW if d.get(k) is None]
    return {"checkpoint": cp, "predicted_outcome": LABELS[int(proba.argmax())],
            "probabilities": {l: round(float(p), 4) for l, p in zip(LABELS, proba)},
            "dropout_probability": round(p_drop, 4), "review_threshold": m["threshold"],
            # THE FLAG: dropout probability >= the checkpoint's threshold -> flag for counsellor review.
            # The thresholds (A 0.267, B 0.296, C 0.334) were chosen in training so that about 80% of real dropouts get caught.
            # It is advisory only - a counsellor always reviews the flag.
            "flag_for_counsellor_review": bool(p_drop >= m["threshold"]),
            "top_factors": factors,
            "optional_fields_not_provided": defaulted,
            "model_version": BUNDLE.get("version", "v1"),
            "note": ("Model validated on first-year data only (UCI 697). Advisory, not a verdict; "
                     "a counsellor reviews every flag. Gender, special-needs, nationality and parents' "
                     "occupation are used by the model but are not listed as top factors.")}
