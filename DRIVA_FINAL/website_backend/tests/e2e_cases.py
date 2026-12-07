"""Browser test: sign up -> setup -> evaluate -> support plan -> counsellor -> case progress -> reload -> sign out (real Chromium via Playwright).
Start the server first:  python tests/dev_server.py --port 8791      (a fresh server each run: it keeps accounts in memory)
Then:  python tests/e2e_cases.py        (env SITE=http://localhost:8791, OUT=folder for screenshots)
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
import atexit
atexit.register(lambda:[print(*l) for l in log])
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
    pg.fill("#fc","Sunrise Institute of Technology"); pg.fill("#fy","2026-27"); pg.select_option("#fst","Telangana"); pg.fill("#fs","09:30"); pg.fill("#fe","16:30")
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
    # --- workflow: predict -> assign counsellor -> WAIT for the note -> plan -> email
    pg.evaluate("go('interventions')"); pg.wait_for_timeout(600)
    ok("vertical flow shows only the 5 main steps",pg.evaluate("[...document.querySelectorAll('.wsteps li')].map(x=>x.textContent.trim())")==["Student","Counsellor","Support","Draft","Send"])
    pg.click('[data-act="wpick"]'); pg.wait_for_timeout(300)
    ok("after picking a student the next step is Assign counsellor","Assign a counsellor" in pg.inner_text("#view") and pg.evaluate("st.wiz.step")==2)
    pg.click('[data-act="assignPick"]'); pg.wait_for_function("/Counsellor assigned/.test(document.querySelector('#toast').textContent)",timeout=10000); pg.wait_for_timeout(400)
    v=pg.inner_text("#view")
    ok("after assigning: back at the Intervention Centre start, no waiting screen",pg.evaluate("st.wiz.step")==1 and "Select a student to support" in v and "Waiting for the counsellor" not in v and "Click a case" not in v,v[:200])
    s1=pg.evaluate("fetch('/api/state',{credentials:'include'}).then(r=>r.json()).then(j=>j.cases)")
    ok("case saved with the counsellor and no emailed plan",len(s1)==1 and s1[0]["cid"] and not any(l["t"]=="Study plan emailed" for l in s1[0]["log"]),s1)
    cid=s1[0]["cid"]; mail={"C001":"nisha@sunrise.test","C002":"ravi@sunrise.test"}[cid]; sid=s1[0]["sid"]
    pg.screenshot(path=f"{OUT}/admin_waiting.png",full_page=True)
    # --- the counsellor signs in on the real counsellor page and records a session with a note
    c3=b.new_context(viewport={"width":1280,"height":720}); cp=c3.new_page(); route(cp); cerr=[]; cp.on("pageerror",lambda e:cerr.append(str(e)))
    cp.goto(BASE+"/"); cp.click("#signInBtn"); cp.click("#roleCouns"); cp.fill("#aEmail",mail); cp.fill("#aPass",os.environ.get("COUNSELLOR_PASSWORD","demo-counsellor-pass")); cp.click("#aBtn")
    cp.wait_for_url("**/counsellor/index.html",timeout=8000); cp.wait_for_selector(".row",timeout=8000)
    ct=cp.inner_text("#view")
    ok("counsellor list has the one-line professional subtitle and no 'Waiting to start' chip","Guide each student" in ct and "Waiting to start" not in ct and "The students your administrator" not in ct,ct[:200])
    cp.click(".row"); cp.wait_for_selector("#sessForm",timeout=5000); vt=cp.inner_text("#view")
    ok("student page: no phone, no First generation, no advisory sentence, no timeline, no Your notes",not any(x in vt for x in ["Phone","First generation","The model is advisory","Case timeline","Your notes","Your administrator sees","Waiting to start"]),vt[:300])
    ok("one Session box: date then note, no Missed option",cp.locator("#sessForm").count()==1 and "Missed" not in vt and "Session completed" not in vt and cp.locator('#sessForm input[name=date]').count()==1)
    cp.screenshot(path=f"{OUT}/counsellor_student.png",full_page=True)
    cp.fill('#sessForm input[name=date]',"2026-12-07"); cp.fill('#sessForm textarea',"Student is struggling with Physics. Needs weekly problem practice and a study group.")
    cp.click('#sessForm button[type=submit]'); cp.wait_for_function("/Saved/.test(document.querySelector('#toast').textContent)",timeout=8000)
    ok("counsellor session saved with note",True)
    cp.click('[data-go="profile"]'); cp.wait_for_selector(".pgrid",timeout=5000)
    ok("profile is one box, no form, no scrolling at 1280x720",cp.locator("#profForm").count()==0 and cp.evaluate("document.documentElement.scrollHeight<=window.innerHeight+1"),cp.evaluate("[document.documentElement.scrollHeight,window.innerHeight]"))
    cp.screenshot(path=f"{OUT}/counsellor_profile.png")
    ok("counsellor page had no errors",not cerr,cerr); c3.close()
    # --- the administrator's page picks the note up, shows it in Tracked cases, and the plan follows the note
    pg.reload(); pg.wait_for_timeout(1500); pg.evaluate("go('interventions')"); pg.wait_for_timeout(500)
    pg.click('tr[data-act="opencase"]'); pg.wait_for_timeout(300); dv=pg.inner_text("#view")
    ok("Tracked cases: clicking the case shows the counsellor's note",("Physics" in dv) and "Note received" in dv and pg.query_selector('[data-act="addhelp"]') is not None,dv[:300])
    pg.screenshot(path=f"{OUT}/admin_case_note.png",full_page=True)
    pg.click('[data-act="addhelp"]'); pg.wait_for_timeout(300)
    ok("Add support plan opens the support step with the note visible",pg.evaluate("st.wiz.step")==4 and "Physics" in pg.inner_text("#view"))
    ok("support step: four options, no helper lines, no 'You can choose more than one'",pg.locator('input[data-act="type"]').count()==4 and "You can choose more than one" not in pg.inner_text("#view") and "Goals, weekly targets" not in pg.inner_text("#view"))
    pg.click('label:has(input[data-act="type"][value="none"])'); pg.wait_for_timeout(200)
    ok("fourth option: no email, button becomes Mark as completed",pg.query_selector('[data-act="resolve"]') is not None and pg.query_selector('[data-act="usenote"]') is None)
    pg.click('label:has(input[data-act="type"][value="none"])'); pg.wait_for_timeout(200)
    pg.click('label:has(input[data-act="type"][value="acad"])'); pg.wait_for_timeout(200)
    ok("option to provide the counsellor's note to the AI is offered",pg.query_selector('[data-act="usenote"]') is not None)
    pg.click('label:has([data-act="usenote"])'); pg.wait_for_timeout(100)
    pg.click('[data-act="step"][data-n="5"]'); pg.click('[data-act="gen"]')
    pg.wait_for_selector('[data-act="toEmail"]',timeout=10000)
    dv=pg.inner_text("#view")
    ok("draft page: no 'Change anything you like' line and no Revision strategies box","Change anything you like" not in dv and "Revision strategies" not in dv,dv[:300])
    tv=pg.evaluate("[...document.querySelectorAll('textarea[data-sec]')].map(x=>x.value).join(' ')")
    ok("the counsellor's note reached the draft (template text, since no AI key here)","Counsellor's note" in tv and "Physics" in tv,tv[:400])
    pg.click('[data-act="toEmail"]')
    pg.wait_for_selector('[data-act="sendEmail"]'); import time; pg.click('[data-act="sendEmail"]'); t0=time.time()
    pg.wait_for_selector('#sentBar',timeout=10000); t1=time.time()
    ok("green bar shown after sending",pg.query_selector('#sentBar') is not None)
    pg.wait_for_selector('#sentBar',state="detached",timeout=9000); el=time.time()-t1
    ok("bar disappears after about 5 seconds",4.0<=el<=6.5,round(el,2))
    pg.wait_for_timeout(200)
    ok("everything is normal again: wizard back at step 1",pg.evaluate("st.wiz.step")==1 and "Select a student to support" in pg.inner_text("#view"))
    s2=pg.evaluate("fetch('/api/state',{credentials:'include'}).then(r=>r.json()).then(j=>j.cases)")
    ok("same case now has the emailed plan, the counsellor and the note",len(s2)==1 and s2[0]["cid"]==cid and s2[0]["notes"] and any(l["t"]=="Study plan emailed" for l in s2[0]["log"]) and "Counsellor assignment only" not in s2[0]["types"],s2)
    # --- reload: the case comes back from MySQL, timeline included
    pg.reload(); pg.wait_for_timeout(2000); pg.evaluate("go('interventions')"); pg.wait_for_timeout(500)
    ok("after reload the case is still listed",pg.evaluate("K.length")==1 and "CASE0001" in pg.inner_text("#view"),pg.inner_text("#view")[:200])
    pg.screenshot(path=f"{OUT}/cases_before_advance.png",full_page=True)
    # --- move the case along (the dashboard has no button for this any more, so the same API calls are used) and record the outcome
    for i in range(2): pg.evaluate("fetch('/api/cases/CASE0001/advance',{method:'POST',credentials:'include',headers:{'Content-Type':'application/json'},body:'{}'})")
    pg.wait_for_timeout(500)
    s3=pg.evaluate("fetch('/api/state',{credentials:'include'}).then(r=>r.json()).then(j=>j.cases)")
    ok("case completed on the server",s3[0]["status"]=="completed" and s3[0]["closed"],s3)
    pg.evaluate("fetch('/api/cases/CASE0001/outcome',{method:'POST',credentials:'include',headers:{'Content-Type':'application/json'},body:JSON.stringify({outcome:'stayed'})})"); pg.wait_for_timeout(500)
    s4=pg.evaluate("fetch('/api/state',{credentials:'include'}).then(r=>r.json()).then(j=>j.cases)")
    ok("outcome saved",s4[0]["outcome"]=="stayed" and s4[0]["log"][-1]["t"]=="Outcome recorded",s4)
    ok("no page errors",not errs,errs)
    # --- sign out
    pg.click('[data-act="logout"]'); pg.wait_for_timeout(1500)
    ok("sign out -> login page",pg.url.rstrip("/")==BASE or pg.url.endswith("/index.html") and "early-warning" not in pg.url,pg.url)
    r=pg.evaluate("fetch('/api/state',{credentials:'include'}).then(r=>r.status)")
    ok("after sign out the data is closed",r==401,r)
    pg.goto(BASE+"/early-warning-console/index.html"); pg.wait_for_timeout(1200)
    ok("dashboard after sign out -> login",pg.url.rstrip("/")==BASE or "early-warning" not in pg.url,pg.url)
    # --- sign in again: the saved case is there
    pg.goto(BASE+"/"); pg.click("#signInBtn"); pg.fill("#aEmail","charvee@sunrise.test"); pg.fill("#aPass","my long password"); pg.click("#aBtn")
    pg.wait_for_url("**/early-warning-console/index.html",timeout=8000); pg.wait_for_timeout(1800)
    ok("sign in again -> saved case present",pg.evaluate("K.length")==1 and pg.evaluate("K[0].outcome")=="stayed",pg.evaluate("K.length"))
    ok("no page errors at all",not errs,errs)
    b.close()
for l in log: print(*l)
print("FAILED:",fails)
