"""Reading and checking an uploaded student file with pandas. Nothing here predicts anything."""
# ==================================================================================================
# STUDENT FILE UPLOAD (CSV / Excel) using pandas. This file only READS and CHECKS data - it predicts nothing.
# Upload flow in the website:  1) inspect  = read the file and guess which column is which
#                              2) check    = validate every row and list mistakes
#                              3) import   = save the good rows (in service.py / store.py)
# Search this file for: auto_map (column guessing), check (row validation), read_file (reading).
# ==================================================================================================
import io
import re

import pandas as pd

from .constants import OCCUPATIONS

# REQUIRED columns. Each line = (internal key, label shown on screen, list of accepted header spellings written in lower case without symbols).
# So a college's own column names (e.g. 'Roll No', 'Dept', 'Sem1 Passed') are recognised automatically.
REQ = [("student_id", "Student ID", ["studentid", "id", "rollno", "rollnumber", "regno", "registrationnumber", "admissionnumber"]),
       ("name", "Student name", ["name", "studentname", "fullname"]),
       ("branch", "Branch", ["branch", "department", "dept", "course", "stream"]),
       ("section", "Section", ["section", "sec", "class", "division"]),
       ("s1_registered", "Semester 1: subjects registered", ["semester1registered", "sem1registered", "s1registered", "sem1enrolled", "semester1enrolled", "1stsemregistered", "curricularunits1stsemenrolled"]),
       ("s1_passed", "Semester 1: subjects passed", ["semester1passed", "sem1passed", "s1passed", "sem1approved", "semester1approved", "curricularunits1stsemapproved"]),
       ("s1_sgpa", "Semester 1: SGPA", ["semester1sgpa", "sem1sgpa", "s1sgpa", "sem1grade", "semester1grade", "curricularunits1stsemgrade"]),
       ("s2_registered", "Semester 2: subjects registered", ["semester2registered", "sem2registered", "s2registered", "sem2enrolled", "semester2enrolled", "2ndsemregistered", "curricularunits2ndsemenrolled"]),
       ("s2_passed", "Semester 2: subjects passed", ["semester2passed", "sem2passed", "s2passed", "sem2approved", "semester2approved", "curricularunits2ndsemapproved"]),
       ("s2_sgpa", "Semester 2: SGPA", ["semester2sgpa", "sem2sgpa", "s2sgpa", "sem2grade", "semester2grade", "curricularunits2ndsemgrade"])]
# OPTIONAL columns. If present they improve the prediction (age, previous qualification %, admission %, fee status, hostel, etc.).
OPT = [("email", "Email", ["email", "emailid", "mail"]),
       ("phone", "Phone number", ["phone", "phonenumber", "mobile", "mobilenumber"]),
       ("gender", "Gender", ["gender", "sex"]),
       ("age", "Age at enrolment", ["age", "ageatenrollment", "ageatenrolment"]),
       ("prevQ", "Previous qualification %", ["previousqualificationpercent", "previousqualification", "tenthpercent", "intermediatepercent", "twelfthpercent"]),
       ("adm", "Admission marks %", ["admissionpercent", "admissiongrade", "admissionmarks", "eamcet"]),
       ("fee", "Fee status (paid / pending)", ["feestatus", "fee", "feesdue", "feedues", "tuitionfeesuptodate"]),
       ("hostel", "Hostel (yes / no)", ["hostel", "hosteller", "awayfromhome"]),
       ("first_generation", "First-generation student (yes / no)", ["firstgeneration", "firstgen", "firstgenerationstudent"]),
       ("scholarship", "Scholarship holder (yes / no)", ["scholarship", "scholarshipholder", "hasscholarship"]),
       ("special_needs", "Special educational need (yes / no)", ["specialneeds", "specialeducationalneeds", "disability"]),
       ("international", "International student (yes / no)", ["international", "internationalstudent"]),
       ("mother_occupation", "Mother's occupation group", ["motheroccupation", "mothersoccupation"]),
       ("father_occupation", "Father's occupation group", ["fatheroccupation", "fathersoccupation"]),
       ("parent_email", "Parent or guardian email", ["parentemail", "parentsemail", "guardianemail", "parentmail"])]
# List of required keys.
REQ_KEYS = [r[0] for r in REQ]
ALL = REQ + OPT
# Normalise a header or value: lower case, only letters and digits (so 'Sem 1 Passed' == 'sem1passed').
NORM = lambda t: re.sub(r"[^a-z0-9]", "", str(t).lower())
# Lookup of the allowed parent-occupation names.
OCC = {NORM(o): o for o in OCCUPATIONS}


# Error type for problems with the uploaded file; the message is shown to the user.
class UploadError(ValueError):
    pass


# Tell the page which columns are required and which are optional.
def columns_meta():
    return {"required": [{"key": k, "label": l} for k, l, _ in REQ], "optional": [{"key": k, "label": l} for k, l, _ in OPT]}


# Read an .xlsx or .csv into a table of text values. Old .xls is refused. Empty rows are dropped, and files over the row limit are refused.
def read_file(data, filename, sheet=None, max_rows=20000):
    """Return (dataframe of strings, sheet names, chosen sheet)."""
    name = (filename or "").lower()
    try:
        if name.endswith(".csv"):
            df = pd.read_csv(io.BytesIO(data), dtype=str, keep_default_na=False, encoding="utf-8-sig")
            sheets, chosen = [], None
        elif name.endswith(".xlsx"):
            xl = pd.ExcelFile(io.BytesIO(data), engine="openpyxl")
            sheets = list(xl.sheet_names)
            chosen = sheet if sheet in sheets else sheets[0]
            df = xl.parse(chosen, dtype=str, keep_default_na=False)
        elif name.endswith(".xls"):
            raise UploadError("Old .xls files are not supported. Save the sheet as .xlsx or CSV and upload again.")
        else:
            raise UploadError("Please use an .xlsx or .csv file.")
    except UploadError:
        raise
    except Exception:
        raise UploadError("This file could not be read. Check that it is a real Excel or CSV file.")
    df.columns = [str(c).strip() for c in df.columns]
    df = df.apply(lambda c: c.astype(str).str.strip())
    df = df[~(df == "").all(axis=1)].reset_index(drop=True)
    if len(df) > max_rows:
        raise UploadError(f"The file has more than {max_rows} rows. Split it and upload in parts.")
    if len(df.columns) == 0:
        raise UploadError("The file has no columns.")
    return df, sheets, chosen


# Guess which file column matches each field by comparing normalised header names with the accepted spellings. The admin can still change the guess on screen.
def auto_map(columns):
    n = [NORM(c) for c in columns]
    m = {}
    for k, _, syn in ALL:
        i = next((j for j, h in enumerate(n) if h in syn or h == NORM(k)), "")
        m[k] = i
    return m


# STEP 1: summary for the page: sheet names, columns, row count, a 4-row preview and the guessed column mapping.
def inspect(data, filename, sheet=None, max_rows=20000):
    df, sheets, chosen = read_file(data, filename, sheet, max_rows)
    cols = list(df.columns)
    return {"filename": filename, "sheets": sheets, "sheet": chosen, "columns": cols, "rows": int(len(df)),
            "preview": df.head(4).values.tolist(), "map": auto_map(cols), "fields": columns_meta()}


# Text -> number, or None if it is not a number.
def _num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


# Yes/no text (yes, y, 1, true, no, n, 0, false) -> 1 or 0; anything else -> None (an error).
def _yn(s):
    v = str(s).strip().lower()
    if v in ("1", "yes", "y", "true", "t"):
        return 1
    if v in ("0", "no", "n", "false", "f"):
        return 0
    return None


# Read the admin's column choices (column positions) sent from the page.
def parse_mapping(raw):
    out = {}
    for k, _, _ in ALL:
        v = (raw or {}).get(k, "")
        out[k] = "" if v in ("", None) else int(v)
    return out


# STEP 2: validate EVERY row and sort them into 'ok' (can be imported) and 'bad' (with the exact reasons).
# Also counts branches/sections that are not yet in the setup, and how many rows would UPDATE an existing student.
def check(df, mapping, setup, existing_ids):
    """Validate every row. Returns the rows that can be imported and the problems found."""
    m = parse_mapping(mapping)
    cols = list(df.columns)
    for k, v in m.items():
        if v != "" and not (0 <= v < len(cols)):
            raise UploadError("A column choice does not match the file. Upload the file again.")
    # The result object: ok rows, bad rows, unknown branches/sections, number of updates, missing required columns, notes.
    res = {"ok": [], "bad": [], "unknown_branches": {}, "unknown_sections": {}, "updates": 0,
           "missing": [l for k, l, _ in REQ if m[k] == ""], "notes": [], "branch_sections": {}}
    # If a required column was not matched, stop here - nothing can be checked.
    if res["missing"]:
        return res
    # The college's branches from the setup, for matching each row's branch and section.
    branches = {b["code"].upper(): b for b in setup.get("branches", [])}
    seen = set()
    # Read one cell of a row using the chosen column mapping.
    g = lambda row, k: "" if m[k] == "" else str(row.iloc[m[k]]).strip()
    for ix in range(len(df)):
        row = df.iloc[ix]
        errs, setup_only = [], False
        sid, name = g(row, "student_id"), g(row, "name")
        bc, sec = g(row, "branch").upper(), g(row, "section").upper()
        if not sid:
            errs.append("student ID is missing")
        elif sid in seen:
            errs.append(f"student ID {sid} appears twice in the file")
        seen.add(sid)
        if not name:
            errs.append("name is missing")
        b = branches.get(bc)
        if not bc:
            errs.append("branch is missing")
        elif not b:
            res["unknown_branches"][bc] = res["unknown_branches"].get(bc, 0) + 1
            if sec:
                res["branch_sections"].setdefault(bc, set()).add(sec)
            errs.append(f"branch {bc} is not in the setup")
            setup_only = len(errs) == 1
        elif not sec:
            errs.append("section is missing")
        elif sec not in [x.upper() for x in b["sections"]]:
            key = f"{b['code']}|{sec}"
            res["unknown_sections"][key] = res["unknown_sections"].get(key, 0) + 1
            errs.append(f"section {sec} is not set up for {b['code']}")
            setup_only = len(errs) == 1
        # Semester 1 and 2 results: numbers, whole subject counts, passed <= registered, SGPA 0-10.
        sems = []
        for n in (1, 2):
            rg, ps, sg = (_num(g(row, f"s{n}_{x}")) for x in ("registered", "passed", "sgpa"))
            if None in (rg, ps, sg):
                errs.append(f"semester {n} results must be numbers")
                continue
            if rg < 0 or ps < 0 or rg != int(rg) or ps != int(ps):
                errs.append(f"semester {n}: subject counts must be whole numbers")
            elif ps > rg:
                errs.append(f"semester {n}: passed is more than registered")
            if not 0 <= sg <= 10:
                errs.append(f"semester {n}: SGPA must be between 0 and 10")
            sems.append({"semester": n, "registered": int(rg), "passed": int(ps), "sgpa": round(sg, 2)})
        # Optional values: each is checked only if the column exists AND the cell is not empty. Wrong values become row errors, not guesses.
        opt = {}
        for key, lo, hi, label in (("age", 14, 80, "age"), ("prevQ", 0, 100, "previous qualification %"), ("adm", 0, 100, "admission marks %")):
            raw = g(row, key) if m[key] != "" else ""
            if raw:
                v = _num(raw)
                if v is None or not lo <= v <= hi:
                    errs.append(f"{label} must be a number from {lo} to {hi}")
                else:
                    opt[key] = int(v) if key == "age" else v
        for key, label in (("hostel", "hostel"), ("first_generation", "first generation"), ("scholarship", "scholarship"),
                           ("special_needs", "special needs"), ("international", "international")):
            raw = g(row, key) if m[key] != "" else ""
            if raw:
                v = _yn(raw)
                if v is None:
                    errs.append(f"{label} must be yes or no")
                else:
                    opt[key] = v
        # Fee status words (paid / cleared / no dues vs pending / due / unpaid) are converted to fee_dues 0 or 1.
        fee = g(row, "fee") if m["fee"] != "" else ""
        if fee:
            f = fee.lower()
            if f in ("paid", "clear", "cleared", "no dues", "nil", "0", "no", "n"):
                opt["fee_dues"], opt["fee_status"] = 0, "Paid"
            elif f in ("pending", "due", "dues", "unpaid", "1", "yes", "y"):
                opt["fee_dues"], opt["fee_status"] = 1, "Pending"
            else:
                errs.append("fee status must be paid or pending")
        gen = g(row, "gender").lower() if m["gender"] != "" else ""
        if gen in ("male", "m"):
            opt["gender"] = "male"
        elif gen in ("female", "f"):
            opt["gender"] = "female"
        # Occupation text must match one of the model's 9 groups, otherwise it is left blank and a note is added (the model treats blank as unknown).
        for key in ("mother_occupation", "father_occupation"):
            raw = g(row, key) if m[key] != "" else ""
            if raw:
                if NORM(raw) in OCC:
                    opt[key] = OCC[NORM(raw)]
                else:
                    res["notes"].append(f"Row {ix + 2}: {key.replace('_', ' ')} \"{raw}\" is not one of the model's groups, so it was left blank.")
        pe = g(row, "parent_email") if m["parent_email"] != "" else ""
        if pe:
            if re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", pe) and len(pe) <= 254:
                opt["parent_email"] = pe
            else:
                errs.append("parent email is not a valid email address")
        # Any error -> the row goes to 'bad' with its Excel row number; 'setup_only' means the ONLY problem is a branch/section missing from the setup (the admin can add it and re-check).
        if errs:
            res["bad"].append({"row": ix + 2, "errors": errs, "setup_only": setup_only})
            continue
        email, phone = g(row, "email"), g(row, "phone") if m["phone"] != "" else ""
        # Build the clean student record for importing (only reached when the row has no errors).
        rec = {"student_id": sid, "name": name, "branch": b["code"],
               "section": next(x for x in b["sections"] if x.upper() == sec), "semesters": sems}
        if email:
            rec["email"] = email
        if phone:
            rec["phone_number"] = phone
        rec.update({"age_at_enrollment": opt.pop("age", None)} if "age" in opt else {})
        if "prevQ" in opt:
            rec["previous_qualification_percent"] = opt.pop("prevQ")
        if "adm" in opt:
            rec["admission_percent"] = opt.pop("adm")
        rec.update(opt)
        # Mark whether this student ID already exists (the import will update instead of insert).
        rec["_exists"] = sid in existing_ids
        res["updates"] += rec["_exists"]
        res["ok"].append(rec)
    res["notes"] = res["notes"][:5]
    res["branch_sections"] = {k: sorted(v) for k, v in res["branch_sections"].items()}
    return res
