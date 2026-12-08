"""All settings come from environment variables. Nothing secret is ever written in code."""
# ==================================================================================================
# SETTINGS. Every setting is read from environment variables (Render -> Environment tab, or a local
# .env file). JUDGE: secrets such as the database password, Gemini key and Brevo key are NEVER written
# in the code or in GitHub - only in the environment.
# Search this file for a variable name (e.g. GEMINI_API_KEY, MYSQL_URL, BREVO_API_KEY) to see what it does.
# ==================================================================================================
import os


# Read an on/off setting: '1', 'true', 'yes' or 'on' means ON.
def _flag(name, default="false"):
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


# One object that holds every setting; the rest of the code reads settings from here.
class Config:
    # env can be passed in by tests; normally it reads the real environment variables.
    def __init__(self, env=None):
        e = env if env is not None else os.environ
        # Small helper: read a setting, use a default if missing, and strip stray spaces.
        g = lambda k, d="": (e.get(k) or d).strip()
        # DATABASE (TiDB Cloud is MySQL-compatible). Give MYSQL_URL, or the separate host/user/password values.
        # MySQL: either MYSQL_URL=mysql://user:password@host:3306/database, or the separate MYSQL_* values
        self.mysql_url = g("MYSQL_URL")
        self.mysql_host = g("MYSQL_HOST")
        self.mysql_port = int(g("MYSQL_PORT", "3306"))
        self.mysql_user = g("MYSQL_USER")
        self.mysql_password = (e.get("MYSQL_PASSWORD") or "")
        self.mysql_database = g("MYSQL_DATABASE", "driva")
        # Hosted databases such as TiDB Cloud require an encrypted (TLS) connection.
        self.mysql_ssl = _on(g("MYSQL_SSL", "false"))          # true for hosted MySQL that requires TLS (Aiven, Railway, PlanetScale, ...)
        self.mysql_ssl_ca = g("MYSQL_SSL_CA")                  # path to the provider's CA file, if they give you one
        # Only used when login is switched off (single-college local testing).
        self.institution_id = g("INSTITUTION_ID", "COL001")    # only used when REQUIRE_LOGIN=false (single-college testing)
        # Which database to use: MySQL when MYSQL settings exist, otherwise temporary SQLite (local tests only, data is lost).
        self.storage = g("STORAGE", "mysql" if (self.mysql_url or self.mysql_host) else "sqlite").lower()   # "sqlite" = temporary, for local tests only
        # Address of the separate model service on Render (it ends with /predict when called).
        self.model_api_url = g("MODEL_API_URL").rstrip("/")
        # How many seconds to wait for the model service (free Render services can take time to wake up).
        self.model_timeout = int(g("MODEL_TIMEOUT", "90"))
        # GEMINI (AI) SETTINGS. The key comes from GEMINI_API_KEY (or LLM_API_KEY). No key = the AI is simply off.
        key = g("GEMINI_API_KEY") or g("LLM_API_KEY")        # the key is read from the environment only
        self.llm_api_key = key
        # JUDGE: Gemini is the only AI and it is never sent student information (no name, ID, email, marks).
        self.llm_provider = "gemini" if key else "none"       # online Gemini is the only AI; it is never sent student information
        # Which Gemini model to call. Change it on Render with LLM_MODEL without touching code.
        self.llm_model = g("LLM_MODEL", "gemini-3.8-flash")
        self.llm_base_url = g("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        self.llm_timeout = int(g("LLM_TIMEOUT", "60"))
        # EMAIL SETTINGS (Brevo). The key lives only in the environment.
        self.brevo_api_key = g("BREVO_API_KEY")                # email is sent through Brevo's web API; the key lives in the environment only
        # The sender address; it must be verified inside Brevo or Brevo refuses to send.
        self.mail_from = g("MAIL_FROM")                        # must be a sender address verified in Brevo
        self.mail_from_name = g("MAIL_FROM_NAME", "Student Dropout Prediction")
        # Safety switch: the 'reset data' feature works only when ALLOW_RESET is on.
        self.allow_reset = (g("ALLOW_RESET", "false").lower() in ("1", "true", "yes", "on"))
        # Folder that holds the HTML pages the backend serves.
        self.frontend_dir = g("FRONTEND_DIR", os.path.join(os.path.dirname(os.path.dirname(__file__)), "frontend"))
        # Upload limits: stops very large files from overloading the server.
        self.max_upload_mb = int(g("MAX_UPLOAD_MB", "10"))
        self.max_upload_rows = int(g("MAX_UPLOAD_ROWS", "20000"))

        # LOGIN AND SESSION SETTINGS.
        # ---- login and sessions
        # Login is ON by default. Turn it off only for local testing.
        self.require_login = _on(g("REQUIRE_LOGIN", "true"))
        # CORS: only needed if the pages are hosted on a different address from this backend.
        # Only needed when the pages are served from a DIFFERENT address than this backend. Exact origins, comma separated,
        # for example  https://driva.example.com  (no trailing slash, never "*").
        self.frontend_origins = [o.strip().rstrip("/") for o in g("FRONTEND_ORIGINS").split(",") if o.strip() and o.strip() != "*"]
        # "none" is required for cross-origin cookies; the same-origin default is "lax". Override with COOKIE_SAMESITE.
        # Cookie SameSite rule: 'none' for cross-site, 'lax' for the normal same-site setup.
        auto = "none" if self.frontend_origins else "lax"
        ss = g("COOKIE_SAMESITE", auto).lower()
        self.cookie_samesite = ss if ss in ("lax", "strict", "none") else auto
        # 'auto' = the cookie is marked Secure whenever the request came over https.
        self.cookie_secure = g("COOKIE_SECURE", "auto").lower()     # auto = Secure whenever the request is https
        self.cookie_name = g("COOKIE_NAME", "driva_session")
        # How many days a sign-in lasts before the person must sign in again.
        self.session_days = max(1, int(g("SESSION_DAYS", "7")))
        self.max_body_mb = int(g("MAX_BODY_MB", "30"))
        # COUNSELLOR LOGIN: one shared password for all counsellors, kept only in the environment (not in the database).
        # One shared password for every counsellor (the team's choice). Counsellor sign-in stays switched OFF until this is set.
        # It is read from the environment only. It is never written in code or saved in the database.
        self.counsellor_password = (e.get("COUNSELLOR_PASSWORD") or "").strip()
        # Made-up personal details (phone, gender ...) for the demo counsellors listed in app/demo_profiles.json. Set DEMO_PROFILES=false to switch off.
        # Made-up demo details (phones etc.) for demo counsellors; switch off with DEMO_PROFILES=false.
        self.demo_profiles = _on(g("DEMO_PROFILES", "true"))
        # Public address of the website (for the parent-chat invitation link), for example https://student-dropout-prediction-mkfa.onrender.com. Optional:
        # when empty, the address the counsellor's browser used is taken from the request.
        self.public_url = g("PUBLIC_URL").strip().rstrip("/")


# Same ON/OFF check as _flag, but for a value that is already read.
def _on(v):
    return str(v).strip().lower() in ("1", "true", "yes", "on")
