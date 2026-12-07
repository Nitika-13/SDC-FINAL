"""Builds small test files (good, with problems, with extra optional columns)."""
import io, sys
import pandas as pd

H = ["Student ID", "Name", "Branch", "Section", "Semester 1 Registered", "Semester 1 Passed", "Semester 1 SGPA",
     "Semester 2 Registered", "Semester 2 Passed", "Semester 2 SGPA"]

def rows(n, branches=("CSE", "ECE", "IT"), secs=("A", "B")):
    out = []
    for i in range(1, n + 1):
        b, s = branches[i % len(branches)], secs[i % len(secs)]
        out.append([f"T{i:03d}", f"Test Student {i}", b, s, 8, 4 + i % 4, 6.0 + (i % 5) * .5, 7, 3 + i % 4, 5.5 + (i % 5) * .5])
    return out

def xlsx(df):
    b = io.BytesIO(); df.to_excel(b, index=False, engine="openpyxl"); return b.getvalue()

def good(extra=False):
    df = pd.DataFrame(rows(12), columns=H)
    if extra:
        df["Email"] = [f"t{i}@x.example" for i in range(12)]
        df["Hostel"] = ["yes", "no"] * 6; df["First Generation"] = ["no", "yes", "no"] * 4
        df["Scholarship"] = ["no"] * 12; df["Fee Status"] = ["Paid", "Pending"] * 6
        df["Previous Qualification Percent"] = [70 + i for i in range(12)]
    return df

def bad():
    df = pd.DataFrame(rows(6), columns=H)
    df.loc[0, "Semester 1 Passed"] = 12      # passed > registered
    df.loc[1, "Semester 2 SGPA"] = 14        # bad sgpa
    df.loc[2, "Section"] = "Z"               # unknown section
    df.loc[3, "Student ID"] = df.loc[4, "Student ID"]  # duplicate
    return df
