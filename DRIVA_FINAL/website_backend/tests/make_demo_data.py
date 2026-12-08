"""Builds the demo student and counsellor files. All names, marks and subjects are MADE UP for demonstration.
The four real email addresses belong to the team members, who agreed to receive the demo emails.
Run:  python tests/make_demo_data.py <output folder> ["College Name"]
25 students in every section. Student emails look like firstnamelastname@gmail.com; counsellor emails use the college name given here
(firstnamelastname@collegename.edu). No dots, no spaces."""
# TEST HELPER (not part of the website). Generates the demo student and counsellor files used to try the website. Everything is MADE UP (except the team's own emails, with their agreement).
import random, re, sys, csv, os
HERE = os.path.dirname(os.path.abspath(__file__))
for cand in (os.path.join(HERE, "..", "..", "model_service"), "/mnt/user-data/outputs/DRIVA_complete_project/model_api"):
    if os.path.isfile(os.path.join(cand, "engine.py")):
        sys.path.insert(0, cand); break
# It runs the REAL prediction engine from model_service so the demo students get realistic marks that match a risk level.
import engine
# Fixed seed: running it again gives the same demo data.
random.seed(2026)
OUT = sys.argv[1]
COLLEGE = sys.argv[2] if len(sys.argv) > 2 else "Sunrise College"
DOMAIN = re.sub(r"[^a-z0-9]", "", COLLEGE.lower()) + ".edu"
# 25 students per section.
PER_SECTION = 25
# Make a unique email like firstnamelastname@collegename.edu (adds a number if the same name appears twice).
def make_mail(name, taken, domain=None):
    domain = domain or DOMAIN
    base = re.sub(r"[^a-z]", "", re.sub(r"^(prof|dr)\.?\s+", "", name.lower()))
    m, n = f"{base}@{domain}", 1
    while m in taken:
        n += 1; m = f"{base}{n}@{domain}"
    taken.add(m); return m
# Branches and their sections used in the demo.
DEPTS = [("CSE", ["A", "B"]), ("CSM", ["A", "B"]), ("ECE", ["A", "B"]), ("IT", ["A"])]
# Made-up subject names per branch (used for 'subjects still to clear').
SUBJ = {
 "CSE": ["Data Structures", "Discrete Mathematics", "Operating Systems", "Database Management Systems", "Computer Networks", "Design and Analysis of Algorithms", "Object Oriented Programming", "Software Engineering"],
 "CSM": ["Machine Learning", "Probability and Statistics", "Data Structures", "Linear Algebra", "Python Programming", "Artificial Intelligence", "Database Management Systems", "Data Mining"],
 "ECE": ["Network Analysis", "Electronic Devices and Circuits", "Signals and Systems", "Digital Electronics", "Electromagnetic Theory", "Analog Communications", "Control Systems", "Microprocessors"],
 "IT": ["Data Structures", "Web Technologies", "Computer Organization", "Database Management Systems", "Operating Systems", "Information Security", "Java Programming", "Software Engineering"]}
COMMON = ["Engineering Mathematics", "Engineering Physics", "Engineering Chemistry", "Basic Electrical Engineering", "English Communication"]
FIRST_M = "Aarav Arjun Rohan Karthik Vikram Sai Rahul Aditya Manish Pranav Harsha Nikhil Varun Teja Ishaan Kiran Naveen Sandeep Rakesh Dev Yash Mohan Abhinav Srinivas Tarun Ritesh Akhil Vamsi Chaitanya".split()
FIRST_F = "Ananya Priya Sneha Divya Meera Lakshmi Pooja Kavya Swathi Anjali Isha Neha Shreya Bhavana Tanvi Riya Sowmya Pallavi Keerthi Deepika Manasa Sanjana Varsha Aishwarya Mounika Sahithi Rohini Jyothi Namrata Sirisha".split()
LAST = "Sharma Reddy Kumar Rao Naidu Verma Gupta Singh Patel Iyer Nair Mehta Joshi Das Menon Pillai Chowdary Yadav Shetty Bhat Kulkarni Desai Agarwal Mishra Prasad Varma Goud Raju Babu Murthy".split()
# One real team member per branch, so demo emails can actually be received during the presentation.
REAL = {"CSE": ("Charvee Gaddi", "gcharvee0@gmail.com"), "ECE": ("Nitika Vaspula", "nitika030508@gmail.com"),
        "CSM": ("Ananya Reddy", "ananya.reddy0503@gmail.com"), "IT": ("Harshini Purthala", "purthalaharshini@gmail.com")}

# Convert one student row into the JSON the model service expects.
def body(r):
    d = {"previous_qualification_percent": r["prevQ"], "admission_percent": r["adm"], "hostel": r["hostel"], "first_generation": r["firstGen"],
         "scholarship": r["scholarship"], "fee_dues": 1 if r["fee"] == "Pending" else 0, "age_at_enrollment": r["age"], "gender": r["gender"],
         "semester1": {"registered": r["s1_registered"], "passed": r["s1_passed"], "sgpa": r["s1_sgpa"]},
         "semester2": {"registered": r["s2_registered"], "passed": r["s2_passed"], "sgpa": r["s2_sgpa"]}}
    return d
def risk(r):
    p = engine.predict(body(r)); return p["dropout_probability"], p["flag_for_counsellor_review"], p["review_threshold"]

def subjects(dept, r):
    f1, f2 = r["s1_registered"] - r["s1_passed"], r["s2_registered"] - r["s2_passed"]
    pool1 = random.sample(COMMON + SUBJ[dept][:2], 7); pool2 = random.sample(SUBJ[dept], 8)
    names = pool1[:min(f1, 3)] + [x for x in pool2 if x not in pool1][:min(f2, 3)]
    return "; ".join(names[:4 if r.get("_four") else 3])

used = set()
def person(g):
    while True:
        n = f"{random.choice(FIRST_F if g == 'female' else FIRST_M)} {random.choice(LAST)}"
        if n not in used and n not in [v[0] for v in REAL.values()]: used.add(n); return n

def normal(dept, sec):
    g = random.choice(["male", "female"]); level = random.random()   # level: 0 weak ... 1 strong
    reg1, reg2 = random.choice([6, 7, 8]), random.choice([6, 7, 8])
    if level < .22: p1, p2 = random.randint(2, reg1 - 2), random.randint(2, reg2 - 2); sg = (random.uniform(4.2, 6.0), random.uniform(4.0, 6.0))
    elif level < .5: p1, p2 = reg1 - random.randint(0, 2), reg2 - random.randint(0, 2); sg = (random.uniform(5.8, 7.6), random.uniform(5.8, 7.6))
    else: p1, p2 = reg1 - random.randint(0, 1), reg2 - random.randint(0, 1); sg = (random.uniform(7.0, 9.4), random.uniform(7.0, 9.4))
    pend = random.random() < (.45 if level < .22 else .1)
    r = dict(name=person(g), branch=dept, section=sec, age=random.choice([18, 18, 18, 19, 19, 20]), gender=g, hostel=int(random.random() < .35),
             firstGen=int(random.random() < (.55 if level < .5 else .3)), scholarship=int(random.random() < .35), fee="Pending" if pend else "Paid",
             prevQ=round(random.uniform(55, 95) if level >= .22 else random.uniform(50, 72)), adm=round(random.uniform(55, 95) if level >= .22 else random.uniform(50, 72)),
             s1_registered=reg1, s1_passed=p1, s1_sgpa=round(sg[0], 1), s2_registered=reg2, s2_passed=p2, s2_sgpa=round(sg[1], 1))
    return r

def real(dept):
    name, mail = REAL[dept]       # (the CSE student gets 4 failed subjects, all other students at most 3)
    for _ in range(200):
        reg1, reg2 = 8, 8
        r = dict(name=name, branch=dept, section="", age=19, gender="female", hostel=1, firstGen=1, scholarship=0, fee="Pending",
                 prevQ=random.randint(52, 64), adm=random.randint(52, 64), s1_registered=reg1, s1_passed=random.randint(2, 4), s1_sgpa=round(random.uniform(4.0, 5.2), 1),
                 s2_registered=reg2, s2_passed=random.randint(1, 3), s2_sgpa=round(random.uniform(3.6, 4.8), 1))
        r["_four"] = dept == "CSE"
        if risk(r)[0] >= .6: return r, mail
    raise SystemExit("could not build a high-risk student for " + dept)

rows, k = [], 1
taken = set()
for dept, secs in DEPTS:
    for sec in secs:
        n = PER_SECTION
        part = [normal(dept, sec) for _ in range(n)]
        if sec == "A":                       # one real team member per department, placed at a random position among the others
            r, mail = real(dept); r["section"] = sec; r["_mail"] = mail
            part[random.randint(5, n - 6)] = r
        rows.append(part)
flat = [r for part in rows for r in part]
cols = ["id", "name", "email", "branch", "section", "age", "gender", "hostel", "firstGen", "scholarship", "fee", "prevQ", "adm",
        "s1_registered", "s1_passed", "s1_sgpa", "s2_registered", "s2_passed", "s2_sgpa", "failed_subjects"]
stats = {"high": 0, "n": 0}
real_rows = []
with open(os.path.join(OUT, "demo_students.csv"), "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f); w.writerow(cols)
    for i, r in enumerate(flat, 1):
        r["id"] = f"S{i:04d}"; r["email"] = r.pop("_mail", None) or make_mail(r["name"], taken, "gmail.com")
        r["failed_subjects"] = subjects(r["branch"], r)
        pr = risk(r); stats["n"] += 1; stats["high"] += pr[1]
        if r["email"] in {v[1] for v in REAL.values()}: real_rows.append((r["id"], r["name"], r["branch"], r["section"], round(pr[0], 3), pr[1], r["failed_subjects"]))
        w.writerow([r[c] for c in cols])
print("students", stats, "sections", [len(p) for p in rows])
for x in real_rows: print(x)
CN = [("Prof. Nisha Verma", "CSE"), ("Prof. Rajesh Kumar", "CSE"), ("Prof. Suresh Naidu", "CSM"), ("Prof. Meera Iyer", "CSM"),
      ("Prof. Kavitha Reddy", "ECE"), ("Prof. Arun Patel", "ECE"), ("Prof. Sanjay Gupta", "IT"), ("Prof. Deepa Nair", "IT")]     # 2 for each department
cn_rows = []
with open(os.path.join(OUT, "demo_counsellors.csv"), "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f); w.writerow(["id", "name", "email", "dept", "max", "days", "hours", "status"])
    for i, (n, d) in enumerate(CN, 1):
        row = [f"C{i:03d}", n, make_mail(n, taken), d, 15, "Mon-Fri", "10:00-16:00", "Active"]; w.writerow(row); cn_rows.append(row)
print("counsellors", len(cn_rows), [r[2] for r in cn_rows])
# the same two files as Excel, because the setup page accepts .xlsx and .csv
try:
    import openpyxl
    for name in ("demo_students", "demo_counsellors"):
        wb = openpyxl.Workbook(); ws = wb.active
        for rec in csv.reader(open(os.path.join(OUT, name + ".csv"), encoding="utf-8")):
            ws.append([float(x) if re.fullmatch(r"-?\d+(\.\d+)?", x) and x.lstrip("-")[:1] != "0" or x in ("0",) else x for x in rec])
        wb.save(os.path.join(OUT, name + ".xlsx"))
except ImportError:
    print("openpyxl is not installed, so only the .csv files were written")
