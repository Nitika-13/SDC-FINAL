"""FastAPI wiring. Routes are thin: they read the request, call Service or Accounts, and return JSON.
Who is asking (and therefore which college's data) is decided here from the session cookie, never from the request body."""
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
from .config import Config
from .service import Fail, Service
from .store import CURRENT_COLLEGE, make_store

COUNS = "counsellor"                  # routes for a signed-in counsellor (own cookie, own college, own cases)
PUBLIC, ALWAYS, API = "public", "always", "api"     # who may call a route: anyone / logged-in admins / admins unless REQUIRE_LOGIN=false


class Ctx:
    def __init__(self, params=None, query=None, body=None, form=None, file=None):
        self.params, self.query, self.body, self.form, self.file = params or {}, query or {}, body, form or {}, file
        self.admin, self.ip = None, ""
        self.set_cookie = None            # {"value", "max_age"} -> a session cookie is sent with the reply
        self.counsellor, self.cookie_name = None, None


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


def error_body(message, **extra):
    return clean({"error": message, "message": message, **extra})     # "message" is what the login and setup pages read


def create_app(cfg=None, service=None, accounts=None, portal=None):
    cfg = cfg or Config()
    svc = service or Service(cfg, make_store(cfg))
    acc = accounts or Accounts(cfg, svc.db)
    cn = portal or CounsellorPortal(cfg, svc.db, svc)
    app = FastAPI(title="Student Dropout Prediction API", version="2.0")

    # ---- CORS: only when the pages live on a different address than this backend. Exact origins only, never "*".
    if cfg.frontend_origins:
        app.add_middleware(CORSMiddleware, allow_origins=cfg.frontend_origins, allow_credentials=True,
                           allow_methods=["GET", "POST", "OPTIONS"], allow_headers=["Content-Type", "Accept"], max_age=600)

    async def headers_mw(request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api") else "no-cache"
        return resp
    app.add_middleware(BaseHTTPMiddleware, dispatch=headers_mw)

    def cookie_secure(request):
        s = cfg.cookie_secure
        if cfg.cookie_samesite == "none" or s in ("1", "true", "yes", "on"):
            return True                      # browsers refuse SameSite=None cookies that are not Secure
        if s in ("0", "false", "no", "off"):
            return False
        return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"

    def origin_ok(request):
        """A browser sends Origin on every POST. Only this website's own address (or FRONTEND_ORIGINS) may post."""
        o = request.headers.get("origin")
        if not o:
            return True
        o = o.rstrip("/")
        return o in cfg.frontend_origins or urlparse(o).netloc == request.headers.get("host", "")

    def route(method, path, fn, who=API):
        async def endpoint(request: Request):
            ctx = Ctx(params=dict(request.path_params), query=dict(request.query_params))
            xff = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            ctx.ip = xff or (request.client.host if request.client else "")
            if method != "GET" and not origin_ok(request):
                return JSONResponse(error_body("This request is not allowed from this website."), status_code=403)
            try:
                if int(request.headers.get("content-length") or 0) > cfg.max_body_mb * 1024 * 1024:
                    return JSONResponse(error_body(f"The request is larger than {cfg.max_body_mb} MB."), status_code=413)
            except ValueError:
                return JSONResponse(error_body("The request could not be read."), status_code=400)
            ctype = request.headers.get("content-type", "")
            try:
                if ctype.startswith("multipart/"):
                    form = await request.form()
                    ctx.form = {k: v for k, v in form.items() if isinstance(v, str)}
                    f = form.get("file")
                    if f is not None and hasattr(f, "read"):
                        ctx.file = (f.filename, await f.read())
                elif method == "POST" and "json" in ctype:
                    ctx.body = await request.json()
            except Exception:
                return JSONResponse(error_body("The request could not be read."), status_code=400)
            inst = None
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

            def run():
                tok = CURRENT_COLLEGE.set(inst)      # every database call in fn now belongs to this college only
                try:
                    return fn(ctx)
                finally:
                    CURRENT_COLLEGE.reset(tok)
            try:
                status, payload = await run_in_threadpool(run)
            except Fail as e:
                return JSONResponse(error_body(e.message, **e.extra), status_code=e.status)
            except Exception:
                import logging
                logging.getLogger("uvicorn.error").exception("Unhandled error on %s", path)
                return JSONResponse(error_body("Something went wrong on the server. Please try again."), status_code=500)
            resp = JSONResponse(clean(payload), status_code=status)
            if ctx.set_cookie:
                resp.set_cookie(ctx.cookie_name or cfg.cookie_name, ctx.set_cookie["value"], max_age=ctx.set_cookie["max_age"], path="/", httponly=True,
                                secure=cookie_secure(request), samesite=cfg.cookie_samesite)
            return resp
        app.add_api_route(path, endpoint, methods=[method], name=f"{method}_{path}")

    P = "/api"
    route("GET", f"{P}/health", svc.health, PUBLIC)
    route("POST", f"{P}/auth/signup", acc.signup, PUBLIC)
    route("POST", f"{P}/auth/login", acc.login, PUBLIC)
    route("POST", f"{P}/auth/logout", acc.logout, ALWAYS)
    route("GET", f"{P}/auth/me", acc.me, ALWAYS)
    route("POST", f"{P}/onboarding", acc.onboard, ALWAYS)
    # ---- counsellor portal
    route("POST", f"{P}/counsellor/login", cn.login, PUBLIC)
    route("POST", f"{P}/counsellor/logout", cn.logout, COUNS)
    route("GET", f"{P}/counsellor/me", cn.me, COUNS)
    route("GET", f"{P}/counsellor/home", cn.home, COUNS)
    route("GET", f"{P}/counsellor/profile", cn.profile, COUNS)
    route("POST", f"{P}/counsellor/profile", cn.save_profile, COUNS)
    route("POST", f"{P}/counsellor/cases/{{case_id}}/note", cn.add_note, COUNS)
    route("POST", f"{P}/counsellor/cases/{{case_id}}/sessions/{{no}}", cn.save_session, COUNS)
    route("GET", f"{P}/state", svc.get_state)
    route("POST", f"{P}/setup", svc.save_setup)
    route("POST", f"{P}/setup/branch", svc.add_branch)
    route("POST", f"{P}/setup/section", svc.add_section)
    route("POST", f"{P}/upload/inspect", svc.upload_inspect)
    route("POST", f"{P}/upload/check", svc.upload_check)
    route("POST", f"{P}/upload/import", svc.upload_import)
    route("POST", f"{P}/students/predict", svc.predict_many)
    route("POST", f"{P}/students/{{student_id}}/predict", svc.predict_student)
    route("POST", f"{P}/drafts", svc.make_draft)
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

    # ---- the website itself (login page at "/", setup page and dashboard under /early-warning-console/)
    if os.path.isdir(cfg.frontend_dir):
        app.mount("/", StaticFiles(directory=cfg.frontend_dir, html=True), name="site")
    else:
        @app.get("/")
        async def home():
            return JSONResponse({"message": "API is running. The website folder was not found."})

    return app
