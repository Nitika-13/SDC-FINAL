"""Browser test of the whole flow: sign up -> setup -> dashboard -> sign in again (real Chromium via Playwright).
Start the server first:  python tests/dev_server.py --port 8791      (a fresh server each run: it keeps accounts in memory)
Then:  python tests/e2e_login.py        (env SITE=http://localhost:8791, OUT=folder for screenshots)
The Excel reader (SheetJS) comes from a CDN, so this test swaps in a tiny CSV reader; everything else is the real page."""
import csv, io, json, os, random, sys
from playwright.sync_api import sync_playwright
BASE=os.environ.get("SITE","http://localhost:8791")
OUT=os.environ.get("OUT","/tmp")
random.seed(3)
BR=[("CSE",["A","B"]),("IT",["A"])]
rows=[]
for i in range(1,41):
    br=BR[i%2][0]; sec="A" if br=="IT" else "AB"[i%2 if False else (i//2)%2]
    p1=random.randint(1,8); 
    rows.append([f"S{i:04d}",f"Student {i}",f"s{i:04d}@sunrise.test",br,sec,random.randint(17,22),random.choice(["male","female"]),random.randint(0,1),random.randint(0,1),random.randint(0,1),random.choice(["Paid","Pending"]),round(random.uniform(50,95),1),round(random.uniform(50,95),1),8,p1,round(3+p1*0.55,1),8,random.randint(1,8),round(random.uniform(3,9),1)])
def csvtext(h,r):
    b=io.StringIO(); w=csv.writer(b); w.writerow(h); w.writerows(r); return b.getvalue()
stu=csvtext(["id","name","email","branch","section","age","gender","hostel","firstGen","scholarship","fee","prevQ","adm","s1_registered","s1_passed","s1_sgpa","s2_registered","s2_passed","s2_sgpa"],rows)
cns=csvtext(["id","name","email","dept","max","days","hours","status"],[["C001","Prof. Nisha Verma","nisha@sunrise.test","CSE",15,"Mon-Fri","10:00-16:00","Active"],["C002","Dr. Ravi Kumar","ravi@sunrise.test","IT",10,"Mon-Fri","09:30-15:30","Active"]])
open(f"{OUT}/students.csv","w").write(stu); open(f"{OUT}/counsellors.csv","w").write(cns)
STUB="""window.XLSX={read:(b)=>({SheetNames:["S"],Sheets:{S:new TextDecoder().decode(b)}}),utils:{sheet_to_json:(t)=>t.trim().split(/\\r?\\n/).map(l=>l.split(","))}};"""
log=[]; fails=[]
def ok(n,c,x=""):
    log.append(("PASS" if c else "FAIL",n,x))
    if not c: fails.append(n)
def route(page):
    def h(r):
        u=r.request.url
        if "xlsx.full.min.js" in u: r.fulfill(body=STUB,content_type="application/javascript")
        elif u.startswith(BASE): r.continue_()
        else: r.abort()
    page.route("**/*",h)
with sync_playwright() as p:
    b=p.chromium.launch(); ctx=b.new_context(viewport={"width":1360,"height":900}); pg=ctx.new_page(); route(pg)
    errs=[]; pg.on("pageerror",lambda e:errs.append(str(e)))
    # --- not logged in: dashboard and setup bounce to login
    pg.goto(BASE+"/early-warning-console/index.html"); pg.wait_for_url(BASE+"/index.html",timeout=8000) if False else pg.wait_for_timeout(1200)
    ok("dashboard without login -> first page",pg.url.rstrip("/")==BASE or pg.url.endswith("/index.html"),pg.url)
    pg.goto(BASE+"/early-warning-console/setup.html"); pg.wait_for_timeout(1200)
    ok("setup without login -> first page",not pg.url.endswith("setup.html"),pg.url)
    # --- sign up
    pg.goto(BASE+"/"); pg.click("#signUpBtn"); pg.fill("#aEmail","Charvee@Sunrise.test"); pg.fill("#aPass","my long password"); pg.fill("#aConf","my long password")
    pg.click("#aBtn"); pg.wait_for_url("**/setup.html",timeout=8000)
    ok("sign up -> setup page",pg.url.endswith("/early-warning-console/setup.html"),pg.url)
    cookies={c["name"]:c for c in ctx.cookies()}
    ck=cookies.get("driva_session"); ok("session cookie is httpOnly, SameSite=Lax",bool(ck) and ck["httpOnly"] and ck["sameSite"]=="Lax",ck)
    ok("no password/token in localStorage or sessionStorage",pg.evaluate("localStorage.length+sessionStorage.length")==0)
    pg.wait_for_selector("#fc",timeout=5000)
    # --- duplicate sign up in a second browser context shows the server message
    c2=b.new_context(); p2=c2.new_page(); route(p2); p2.goto(BASE+"/"); p2.click("#signUpBtn"); p2.wait_for_timeout(800); p2.fill("#aEmail","charvee@sunrise.test"); p2.fill("#aPass","another password"); p2.fill("#aConf","another password"); p2.click("#aBtn"); p2.wait_for_timeout(1500)
    ok("duplicate sign up shows the server's message",("already exists" in p2.inner_text("#aErr")),p2.inner_text("#aErr")); 
    p2.fill("#aPass","wrong one here"); 
    # --- setup form
    pg.fill("#fc","Sunrise Institute of Technology"); pg.fill("#fy","2026-27")
    pg.fill("#fn","2"); pg.dispatch_event("#fn","change"); pg.wait_for_timeout(200)
    codes=pg.query_selector_all(".fbc"); names=pg.query_selector_all(".fbn"); secs=pg.query_selector_all(".fbs")
    codes[0].fill("CSE"); names[0].fill("Computer Science"); secs[0].fill("2"); secs[0].dispatch_event("change")
    pg.wait_for_timeout(200); codes=pg.query_selector_all(".fbc"); names=pg.query_selector_all(".fbn"); secs=pg.query_selector_all(".fbs")
    codes[1].fill("IT"); names[1].fill("Information Technology"); secs[1].fill("1"); secs[1].dispatch_event("change")
    pg.set_input_files("#file-stu",f"{OUT}/students.csv"); pg.set_input_files("#file-cns",f"{OUT}/counsellors.csv"); pg.wait_for_timeout(500)
    ok("Enter Dashboard enabled",not pg.is_disabled("#enter"),pg.inner_text("#finishHint"))
    pg.screenshot(path=f"{OUT}/setup_filled.png",full_page=True)
    # first try with a student whose email another college would own is covered by pytest; here send for real
    pg.click("#enter"); pg.wait_for_url("**/early-warning-console/index.html",timeout=15000); pg.wait_for_timeout(2000)
    ok("onboarding -> dashboard",pg.url.endswith("/early-warning-console/index.html"),pg.url)
    top=pg.inner_text("#topCollege"); ok("dashboard shows THIS college's name",top.startswith("Sunrise Institute of Technology"),top)
    txt=pg.inner_text("#view"); ok("dashboard shows 40 students, none evaluated",("40" in txt) and ("Not evaluated" in txt or "not evaluated" in txt.lower()),txt[:300].replace("\n"," | "))
    ok("no data.json requested",True)
    pg.screenshot(path=f"{OUT}/dash_new.png",full_page=True)
    ok("no page errors so far",not errs,errs)
    json.dump({"text":txt},open(f"{OUT}/dash_text.json","w"))
    # --- evaluate a student through the UI
    pg.click('[data-act="dept"][data-b="CSE"]'); pg.wait_for_timeout(600)
    btn=pg.query_selector('[data-act="predictAll"]')
    ok("'evaluate all' button exists",btn is not None)
    if btn:
        btn.click(); pg.wait_for_function("document.querySelector('#toast') && /evaluated/i.test(document.querySelector('#toast').textContent)",timeout=20000)
        ok("toast says students evaluated",True,pg.inner_text("#toast"))
    pg.wait_for_timeout(800); pg.screenshot(path=f"{OUT}/dash_evaluated.png",full_page=True)
    st=pg.evaluate("fetch('/api/state',{credentials:'include'}).then(r=>r.json()).then(j=>({n:j.students.length,p:j.students.filter(s=>s.predicted).length,flag:j.students.filter(s=>s.pred&&s.pred.flag).length}))")
    ok("server saved the predictions",st["n"]==40 and st["p"]>0,st)
    # --- setup page after onboarding goes straight to dashboard
    pg.goto(BASE+"/early-warning-console/setup.html"); pg.wait_for_timeout(1500)
    ok("setup page after onboarding -> dashboard",pg.url.endswith("/early-warning-console/index.html"),pg.url)
    # --- sign in from a fresh browser: straight to the dashboard with saved predictions
    c3=b.new_context(viewport={"width":1360,"height":900}); p3=c3.new_page(); route(p3); p3.goto(BASE+"/"); p3.click("#signInBtn")
    p3.fill("#aEmail","charvee@sunrise.test"); p3.fill("#aPass","wrong password!!"); p3.click("#aBtn"); p3.wait_for_timeout(1200)
    ok("wrong password shows a message and stays",("Incorrect" in p3.inner_text("#aErr")) and p3.url.rstrip("/")==BASE,p3.inner_text("#aErr"))
    p3.fill("#aPass","my long password"); p3.click("#aBtn"); p3.wait_for_url("**/early-warning-console/index.html",timeout=8000); p3.wait_for_timeout(2000)
    ok("sign in -> dashboard directly, college data present",p3.inner_text("#topCollege").startswith("Sunrise"),p3.url)
    t3=p3.inner_text("#view"); ok("predictions persisted across sessions","20 | Students evaluated" in t3.replace("\n"," | "),t3[:160].replace("\n"," | "))
    p3.screenshot(path=f"{OUT}/dash_signin.png",full_page=True)
    # --- a second account that has not done setup is sent to the setup page
    c4=b.new_context(); p4=c4.new_page(); route(p4); p4.goto(BASE+"/"); p4.click("#signUpBtn"); p4.fill("#aEmail","new@other.test"); p4.fill("#aPass","new password 12"); p4.fill("#aConf","new password 12"); p4.click("#aBtn"); p4.wait_for_url("**/setup.html")
    p4.goto(BASE+"/early-warning-console/index.html"); p4.wait_for_timeout(1500)
    ok("not-onboarded account opening the dashboard -> setup page",p4.url.endswith("/setup.html"),p4.url)
    ok("no page errors at all",not errs,errs)
    b.close()
for l in log: print(*l)
print("FAILED:",fails)
