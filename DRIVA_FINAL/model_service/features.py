"""features.py - turns the raw UCI 697 columns into model features.

v2 adds 4 personal features + 18 parent-occupation features to the original 19.
Occupation is reduced to the 9 broad ISCO-08 major groups. India's NCO-2015 divisions 1-9 follow the
same 9 groups, so an Indian college can map a parent's job to a group 1-9 directly.
Group 0 / missing / unknown -> all occupation columns are 0 for that parent.
"""
# ==================================================================================================
# FEATURE BUILDER - used ONLY during training (train_model.py).
# Takes the raw UCI dataset columns (Portuguese university data, 4,424 students) and converts them into
# the model's features, in the same way engine.py builds them for a live student. Both must match,
# otherwise the model would see different data in training and in use.
# ==================================================================================================
import re
import numpy as np
import pandas as pd

# Column groups per checkpoint: A = admission only, B = A + fees + semester 1, C = B + semester 2 + trend.
# ---- original 19 features (unchanged) --------------------------------------------------------
OLD_A = ["prev_qual_pct", "admission_pct", "admission_missing", "hostel", "first_gen", "scholarship"]
OLD_B = OLD_A + ["fee_dues", "s1_registered", "s1_passed", "s1_pass_rate", "s1_sgpa", "s1_no_reg"]
OLD_C = OLD_B + ["s2_registered", "s2_passed", "s2_pass_rate", "s2_sgpa", "s2_no_reg",
                 "delta_pass_rate", "delta_sgpa"]
# ---- new features ------------------------------------------------------------------------------
# v2 additions: personal columns and parent-occupation columns (9 groups x 2 parents = 18).
PERSONAL = ["age", "gender_male", "special_needs", "international"]
OCC = [f"{who}_occ_{g}" for who in ("mother", "father") for g in range(1, 10)]
NEW = PERSONAL + OCC

# Final column lists the three models use (old features + new ones).
NEW_A = OLD_A + NEW
NEW_B = OLD_B + NEW
NEW_C = OLD_C + NEW
# Every feature that build_features() produces, in a fixed order.
CHECKPOINT_C = NEW_C          # everything build_features() returns, in a fixed order


# Lower-case and strip symbols so column names match even if the CSV spelling/spacing differs a little.
def normalize_name(name):
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


# Convert the dataset's detailed occupation code into one of 9 broad groups (matches India's NCO-2015 divisions 1-9). 0 = unknown.
def occupation_group(code):
    """UCI occupation code -> broad group 1-9, or 0 when unknown / armed forces / 'student' / blank.
    UCI codes: 1-9 are the major groups themselves; 10 and 101-103 armed forces; 90 other; 99 blank;
    11x..19x are detailed codes whose middle digit is the major group (e.g. 123 -> group 2)."""
    if pd.isna(code):
        return 0
    c = int(code)
    if 1 <= c <= 9:
        return c
    if c >= 110:
        g = c // 10 - 10
        return g if 1 <= g <= 9 else 0
    return 0


# Main function: raw dataset -> table of model features (one row per student).
def build_features(data):
    column_map = {normalize_name(col): col for col in data.columns}

    # Find a dataset column by name, ignoring case/spaces. Returns None if the column does not exist.
    def get_column(name):
        return column_map.get(normalize_name(name))

    f = pd.DataFrame(index=data.index)

    prev_grade = get_column("Previous qualification (grade)")
    admission_grade = get_column("Admission grade")
    if prev_grade:
        # The dataset grades are out of 200, so dividing by 2 gives a percentage out of 100.
        f["prev_qual_pct"] = data[prev_grade] / 2
    if admission_grade:
        f["admission_missing"] = data[admission_grade].isna().astype(float)
        f["admission_pct"] = data[admission_grade] / 2

    displaced, scholarship = get_column("Displaced"), get_column("Scholarship holder")
    if displaced:
        # 'Displaced' (living away from home) is used as the hostel flag.
        f["hostel"] = data[displaced]
    if scholarship:
        f["scholarship"] = data[scholarship]

    mother, father = get_column("Mother's qualification"), get_column("Father's qualification")
    # Qualification codes that mean the parent attended higher education.
    higher_education = {2, 3, 4, 5, 6, 40, 41, 42, 43, 44}
    if mother and father:
        # First-generation = NEITHER parent has higher education.
        f["first_gen"] = (~data[mother].isin(higher_education) & ~data[father].isin(higher_education)).astype(float)

    debtor, fees = get_column("Debtor"), get_column("Tuition fees up to date")
    if debtor and fees:
        # Fee dues = marked as a debtor OR tuition fees not up to date.
        f["fee_dues"] = ((data[debtor] == 1) | (data[fees] == 0)).astype(float)

    # Same semester features as engine.py: registered, passed, pass rate, SGPA (grade/2 -> 0-10 scale), 'not registered' flag.
    for semester, prefix in [("1st sem", "s1"), ("2nd sem", "s2")]:
        enrolled_col = get_column(f"Curricular units {semester} (enrolled)")
        approved_col = get_column(f"Curricular units {semester} (approved)")
        grade_col = get_column(f"Curricular units {semester} (grade)")
        if enrolled_col and approved_col and grade_col:
            enrolled, approved = data[enrolled_col], data[approved_col]
            f[f"{prefix}_registered"] = enrolled.astype(float)
            f[f"{prefix}_passed"] = approved.astype(float)
            f[f"{prefix}_pass_rate"] = np.where(enrolled > 0, approved / enrolled, 0.0)
            f[f"{prefix}_sgpa"] = data[grade_col] / 2
            f[f"{prefix}_no_reg"] = (enrolled == 0).astype(float)
    # Trend features (change from semester 1 to semester 2).
    if "s1_pass_rate" in f.columns and "s2_pass_rate" in f.columns:
        f["delta_pass_rate"] = f["s2_pass_rate"] - f["s1_pass_rate"]
        f["delta_sgpa"] = f["s2_sgpa"] - f["s1_sgpa"]

    # Age, gender, special needs and international flag.
    # ---- new personal features ----
    age, gender = get_column("Age at enrollment"), get_column("Gender")
    needs, nat = get_column("Educational special needs"), get_column("Nacionality")
    if age:
        f["age"] = data[age].astype(float)
    if gender:
        f["gender_male"] = (data[gender] == 1).astype(float)          # UCI: 1 = male, 0 = female
    if needs:
        f["special_needs"] = data[needs].astype(float)
    if nat:
        f["international"] = (data[nat] != 1).astype(float)           # UCI: 1 = Portuguese (home country)
    # One 0/1 column per occupation group, separately for mother and father.
    # ---- new occupation features (9 broad groups, one 0/1 column per group) ----
    for who, name in (("mother", "Mother's occupation"), ("father", "Father's occupation")):
        col = get_column(name)
        if col:
            grp = data[col].map(occupation_group)
            for g in range(1, 10):
                f[f"{who}_occ_{g}"] = (grp == g).astype(float)

    # Safety check: stop with a clear error if any required column could not be built.
    missing = set(CHECKPOINT_C) - set(f.columns)
    if missing:
        raise ValueError(f"Missing required features: {sorted(missing)}")
    return f[CHECKPOINT_C].astype(float)
