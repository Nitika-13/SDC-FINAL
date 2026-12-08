"""FastAPI wiring. Routes are thin: they read the request, call Service or Accounts, and return JSON.
Who is asking (and therefore which college's data) is decided here from the session cookie, never from the request body."""
# ==================================================================================================
# WEB LAYER of the website backend (FastAPI). Every URL the browser can call is listed in create_app().
# JUDGE (security): who is asking, and therefore WHICH COLLEGE's data they may see, is decided here from the
# session cookie - never from anything sent in the request body.
# Flow of one request:  route() -> check origin and size -> read body -> check login cookie -> set CURRENT_COLLEGE
# -> run the service method in a thread -> convert result/errors to JSON -> (set cookie).
# Search this file for: headers_mw (security headers), origin_ok (CSRF protection), route (the common wrapper), P = "/api" (URL list).
# ==================================================================================================
import math
import os
from datetime import date, datetime
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.cors import CORSMiddleware
from starlette.staticfiles import StaticFiles

from .accounts import Accounts
from .counsellors import CounsellorPortal
from .mailer import Mailer
from .parent_chat import ParentChat
from .config import Config
from .service import Fail, Service
from .store import CURRENT_COLLEGE, make_store

# Route types. PUBLIC = anyone, ALWAYS = signed-in admin, API = admin (unless REQUIRE_LOGIN is off), COUNS = signed-in counsellor.
COUNS = "counsellor"                  # routes for a signed-in counsellor (own cookie, own college, own cases)
PARENT = "parent"                     # routes for a parent who opened the invitation link (own cookie, one conversation only)
PUBLIC, ALWAYS, API = "public", "always", "api"     # who may call a route: anyone / logged-in admins / admins unless REQUIRE_LOGIN=false


# Everything about one request in one place: URL params, query, body, uploaded file, who is signed in, the client address.
class Ctx:
    def __init__(self, params=None, query=None, body=None, form=None, file=None):
        self.params, self.query, self.body, self.form, self.file = params or {}, query or {}, body, form or {}, file
        self.admin, self.ip = None, ""
        self.set_cookie = None            # {"value", "max_age"} -> a session cookie is sent with the reply
        self.counsellor, self.cookie_name = None, None
        self.parent, self.base_url = None, ""      # the signed-in parent (parent chat); the website address the request used


# Make a result safe to send as JSON: dates become text, NaN/infinity become null.
def clean(o):
    """Make any value safe for JSON (dates, NaN)."""
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    if isinstance(o, float) and (math.isnan(o) or math.isinf(o)):
        return None
    return o


# Standard error reply shape: {error, message}. The login/setup pages read 'message'.
def error_body(message, **extra):
    return clean({"error": message, "message": message, **extra})     # "message" is what the login and setup pages read


# Builds the whole application. Parameters let tests pass in fake parts.
def create_app(cfg=None, service=None, accounts=None, portal=None, parent=None):
    # Create the main parts: settings, service (business rules), accounts (admin login), counsellor portal.
    cfg = cfg or Config()
    svc = service or Service(cfg, make_store(cfg))
    acc = accounts or Accounts(cfg, svc.db)
    cn = portal or CounsellorPortal(cfg, svc.db, svc)
    pc = parent or ParentChat(cfg, svc.db, getattr(svc, "mailer", None) or Mailer(cfg))
    app = FastAPI(title="Student Dropout Prediction API", version="2.0")

    # CORS: allow another website address to call this backend ONLY if listed in FRONTEND_ORIGINS (exact addresses, never '*').
    # ---- CORS: only when the pages live on a different address than this backend. Exact origins only, never "*".
    if cfg.frontend_origins:
        app.add_middleware(CORSMiddleware, allow_origins=cfg.frontend_origins, allow_credentials=True,
                           allow_methods=["GET", "POST", "OPTIONS"], allow_headers=["Content-Type", "Accept"], max_age=600)

    # Security headers added to every reply:
    # nosniff = the browser must not guess file types; X-Frame-Options DENY = the site cannot be shown inside another site's frame (clickjacking);
    # Referrer-Policy = do not leak page addresses; Cache-Control no-store = API answers (private data) are never cached.
    async def headers_mw(request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api") else "no-cache"
        return resp
    app.add_middleware(BaseHTTPMiddleware, dispatch=headers_mw)

    # Decide if the session cookie gets the 'Secure' flag (sent only over https). 'auto' = Secure whenever the request is https.
    def cookie_secure(request):
        s = cfg.cookie_secure
        if cfg.cookie_samesite == "none" or s in ("1", "true", "yes", "on"):
            return True                      # browsers refuse SameSite=None cookies that are not Secure
        if s in ("0", "false", "no", "off"):
            return False
        return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"

    # CSRF protection: a browser sends an Origin header on every POST. Only requests coming from this website's own address are accepted.
    def origin_ok(request):
        """A browser sends Origin on every POST. Only this website's own address (or FRONTEND_ORIGINS) may post."""
        o = request.headers.get("origin")
        if not o:
            return True
        o = o.rstrip("/")
        return o in cfg.frontend_origins or urlparse(o).netloc == request.headers.get("host", "")

    # THE COMMON WRAPPER used by every URL below. For each request it: 1) builds Ctx  2) rejects foreign origins (403)
    # 3) rejects oversized bodies (413)  4) reads JSON or an uploaded file  5) checks login  6) runs the real method
    # 7) turns errors into clean JSON  8) sets the session cookie if needed.
    def route(method, path, fn, who=API):
        # The function FastAPI actually calls for each request.
        async def endpoint(request: Request):
            ctx = Ctx(params=dict(request.path_params), query=dict(request.query_params))
            # Client address (behind Render's proxy it arrives in X-Forwarded-For). Used for the sign-in rate limit.
            xff = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            ctx.ip = xff or (request.client.host if request.client else "")
            # The website's own address, used to build the parent-chat invitation link (PUBLIC_URL overrides it).
            proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip() or request.url.scheme
            ctx.base_url = f"{proto}://{request.headers.get('host', '')}"
            # Block cross-site POSTs (CSRF).
            if method != "GET" and not origin_ok(request):
                return JSONResponse(error_body("This request is not allowed from this website."), status_code=403)
            try:
                # Refuse requests bigger than MAX_BODY_MB.
                if int(request.headers.get("content-length") or 0) > cfg.max_body_mb * 1024 * 1024:
                    return JSONResponse(error_body(f"The request is larger than {cfg.max_body_mb} MB."), status_code=413)
            except ValueError:
                return JSONResponse(error_body("The request could not be read."), status_code=400)
            ctype = request.headers.get("content-type", "")
            try:
                # File uploads (the student/counsellor CSV or Excel) arrive as multipart form data.
                if ctype.startswith("multipart/"):
                    form = await request.form()
                    ctx.form = {k: v for k, v in form.items() if isinstance(v, str)}
                    f = form.get("file")
                    if f is not None and hasattr(f, "read"):
                        ctx.file = (f.filename, await f.read())
                # Normal JSON request body.
                elif method == "POST" and "json" in ctype:
                    ctx.body = await request.json()
            except Exception:
                return JSONResponse(error_body("The request could not be read."), status_code=400)
            # 'inst' = the college id this request is allowed to see.
            inst = None
            # ADMIN LOGIN CHECK: look up the session cookie. No valid session -> 401 'Please sign in'. The college id comes from the admin's account.
            if who == ALWAYS or (who == API and cfg.require_login):
                try:
                    ctx.admin = await run_in_threadpool(acc.resolve, request.cookies.get(cfg.cookie_name))
                except Exception:
                    import logging
                    logging.getLogger("uvicorn.error").exception("Could not check the session")
                    return JSONResponse(error_body("Something went wrong on the server. Please try again."), status_code=500)
                if not ctx.admin:
                    return JSONResponse(error_body("Please sign in."), status_code=401)
                inst = ctx.admin["college_id"]

            # COUNSELLOR LOGIN CHECK: counsellors use a separate cookie (name + '_c') and their college id comes from their own record.
            if who == COUNS:
                try:
                    ctx.counsellor = await run_in_threadpool(cn.resolve, request.cookies.get(cfg.cookie_name + "_c"))
                except Exception:
                    import logging
                    logging.getLogger("uvicorn.error").exception("Could not check the counsellor session")
                    return JSONResponse(error_body("Something went wrong on the server. Please try again."), status_code=500)
                if not ctx.counsellor:
                    return JSONResponse(error_body("Please sign in."), status_code=401)
                inst = ctx.counsellor["college_id"]

            # PARENT LOGIN CHECK: a parent has their own cookie (name + '_p'); it opens one conversation only, and the college comes from that conversation.
            if who == PARENT:
                try:
                    ctx.parent = await run_in_threadpool(pc.resolve, request.cookies.get(cfg.cookie_name + "_p"))
                except Exception:
                    import logging
                    logging.getLogger("uvicorn.error").exception("Could not check the parent session")
                    return JSONResponse(error_body("Something went wrong on the server. Please try again."), status_code=500)
                if not ctx.parent:
                    return JSONResponse(error_body("Please open the link from your email again."), status_code=401)
                inst = ctx.parent["college_id"]

            # Run the real method with CURRENT_COLLEGE set, so every database query inside is limited to this college.
            def run():
                tok = CURRENT_COLLEGE.set(inst)      # every database call in fn now belongs to this college only
                try:
                    return fn(ctx)
                finally:
                    CURRENT_COLLEGE.reset(tok)
            try:
                # The service code is normal (blocking) Python, so it runs in a worker thread and does not freeze the web server.
                status, payload = await run_in_threadpool(run)
            # Fail = an expected, user-friendly error (wrong password, missing field...). Returned with its own status code.
            except Fail as e:
                return JSONResponse(error_body(e.message, **e.extra), status_code=e.status)
            # Anything unexpected: logged on the server, and the user only sees a generic message (no internal details leak).
            except Exception:
                import logging
                logging.getLogger("uvicorn.error").exception("Unhandled error on %s", path)
                return JSONResponse(error_body("Something went wrong on the server. Please try again."), status_code=500)
            # Success reply. If a session was started, send it as an httpOnly cookie (JavaScript cannot read it), Secure when https, with the SameSite rule.
            resp = JSONResponse(clean(payload), status_code=status)
            if ctx.set_cookie:
                resp.set_cookie(ctx.cookie_name or cfg.cookie_name, ctx.set_cookie["value"], max_age=ctx.set_cookie["max_age"], path="/", httponly=True,
                                secure=cookie_secure(request), samesite=cfg.cookie_samesite)
            return resp
        # Register this URL with FastAPI.
        app.add_api_route(path, endpoint, methods=[method], name=f"{method}_{path}")

    # THE LIST OF ALL API URLS. Pattern: route(HTTP method, URL, function to run, who may call it).
    P = "/api"
    # Public health check.
    route("GET", f"{P}/health", svc.health, PUBLIC)
    # Admin account: sign up, sign in, sign out, who am I.
    route("POST", f"{P}/auth/signup", acc.signup, PUBLIC)
    route("POST", f"{P}/auth/login", acc.login, PUBLIC)
    route("POST", f"{P}/auth/logout", acc.logout, ALWAYS)
    route("GET", f"{P}/auth/me", acc.me, ALWAYS)
    # One-time college setup.
    route("POST", f"{P}/onboarding", acc.onboard, ALWAYS)
    # Counsellor portal URLs: sign in, own profile, own cases, notes, sessions.
    # ---- counsellor portal
    route("POST", f"{P}/counsellor/login", cn.login, PUBLIC)
    route("POST", f"{P}/counsellor/logout", cn.logout, COUNS)
    route("GET", f"{P}/counsellor/me", cn.me, COUNS)
    route("GET", f"{P}/counsellor/home", cn.home, COUNS)
    route("GET", f"{P}/counsellor/profile", cn.profile, COUNS)
    route("POST", f"{P}/counsellor/profile", cn.save_profile, COUNS)
    route("POST", f"{P}/counsellor/cases/{{case_id}}/note", cn.add_note, COUNS)
    route("POST", f"{P}/counsellor/cases/{{case_id}}/sessions/{{no}}", cn.save_session, COUNS)
    # Parent chat, counsellor side: read the chat of an assigned case, start it (emails the invitation), send a message, send a new link.
    route("GET", f"{P}/counsellor/cases/{{case_id}}/parent-chat", pc.c_get, COUNS)
    route("POST", f"{P}/counsellor/cases/{{case_id}}/parent-chat/start", pc.c_start, COUNS)
    route("POST", f"{P}/counsellor/cases/{{case_id}}/parent-chat/message", pc.c_send, COUNS)
    route("POST", f"{P}/counsellor/cases/{{case_id}}/parent-chat/resend", pc.c_resend, COUNS)
    # Parent chat, parent side: open the invitation link, read the chat, send a message, sign out.
    route("POST", f"{P}/parent/accept", pc.p_accept, PUBLIC)
    route("GET", f"{P}/parent/chat", pc.p_get, PARENT)
    route("POST", f"{P}/parent/message", pc.p_send, PARENT)
    route("POST", f"{P}/parent/logout", pc.p_logout, PARENT)
    # Admin dashboard URLs. /state returns everything the dashboard needs in one call.
    route("GET", f"{P}/state", svc.get_state)
    # College settings: working days, branches, sections.
    route("POST", f"{P}/setup", svc.save_setup)
    route("POST", f"{P}/setup/branch", svc.add_branch)
    route("POST", f"{P}/setup/section", svc.add_section)
    # Upload steps: inspect (read columns) -> check (find mistakes) -> import (save students).
    route("POST", f"{P}/upload/inspect", svc.upload_inspect)
    route("POST", f"{P}/upload/check", svc.upload_check)
    route("POST", f"{P}/upload/import", svc.upload_import)
    # Run the model for many students at once, or for one student.
    route("POST", f"{P}/students/predict", svc.predict_many)
    route("POST", f"{P}/students/{{student_id}}/predict", svc.predict_student)
    # Make a support-plan draft (AI or standard template).
    route("POST", f"{P}/drafts", svc.make_draft)
    # CASES: create/approve a case, send the plan (email), assign a counsellor, record outcome, move stage, resolve, add notes and goals.
    route("POST", f"{P}/cases", svc.approve_case)
    route("POST", f"{P}/cases/plan", svc.case_plan)
    route("POST", f"{P}/cases/assign", svc.case_assign)
    route("POST", f"{P}/cases/{{case_id}}/outcome", svc.case_outcome)
    route("POST", f"{P}/cases/{{case_id}}/advance", svc.case_advance)
    route("POST", f"{P}/cases/{{case_id}}/resolve", svc.case_resolve)
    route("POST", f"{P}/cases/{{case_id}}/note", svc.case_note)
    route("POST", f"{P}/cases/{{case_id}}/goal", svc.case_goal)
    route("POST", f"{P}/cases/{{case_id}}/goals/{{index}}", svc.case_goal_toggle)
    route("POST", f"{P}/cases/{{case_id}}/follow", svc.case_follow)

    # Serve the HTML pages: login page at '/', setup page and dashboard under /early-warning-console/.
    # ---- the website itself (login page at "/", setup page and dashboard under /early-warning-console/)
    if os.path.isdir(cfg.frontend_dir):
        app.mount("/", StaticFiles(directory=cfg.frontend_dir, html=True), name="site")
    else:
        @app.get("/")
        async def home():
            return JSONResponse({"message": "API is running. The website folder was not found."})

    return app
