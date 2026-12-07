"""All settings come from environment variables. Nothing secret is ever written in code."""
import os


def _flag(name, default="false"):
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


class Config:
    def __init__(self, env=None):
        e = env if env is not None else os.environ
        g = lambda k, d="": (e.get(k) or d).strip()
        # MySQL: either MYSQL_URL=mysql://user:password@host:3306/database, or the separate MYSQL_* values
        self.mysql_url = g("MYSQL_URL")
        self.mysql_host = g("MYSQL_HOST")
        self.mysql_port = int(g("MYSQL_PORT", "3306"))
        self.mysql_user = g("MYSQL_USER")
        self.mysql_password = (e.get("MYSQL_PASSWORD") or "")
        self.mysql_database = g("MYSQL_DATABASE", "driva")
        self.mysql_ssl = _on(g("MYSQL_SSL", "false"))          # true for hosted MySQL that requires TLS (Aiven, Railway, PlanetScale, ...)
        self.mysql_ssl_ca = g("MYSQL_SSL_CA")                  # path to the provider's CA file, if they give you one
        self.institution_id = g("INSTITUTION_ID", "COL001")    # only used when REQUIRE_LOGIN=false (single-college testing)
        self.storage = g("STORAGE", "mysql" if (self.mysql_url or self.mysql_host) else "sqlite").lower()   # "sqlite" = temporary, for local tests only
        self.model_api_url = g("MODEL_API_URL").rstrip("/")
        self.model_timeout = int(g("MODEL_TIMEOUT", "90"))
        key = g("GEMINI_API_KEY") or g("LLM_API_KEY")        # the key is read from the environment only
        self.llm_api_key = key
        self.llm_provider = "gemini" if key else "none"       # online Gemini is the only AI; it is never sent student information
        self.llm_model = g("LLM_MODEL", "gemini-3.8-flash")
        self.llm_base_url = g("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        self.llm_timeout = int(g("LLM_TIMEOUT", "60"))
        self.brevo_api_key = g("BREVO_API_KEY")                # email is sent through Brevo's web API; the key lives in the environment only
        self.mail_from = g("MAIL_FROM")                        # must be a sender address verified in Brevo
        self.mail_from_name = g("MAIL_FROM_NAME", "Student Dropout Prediction")
        self.allow_reset = (g("ALLOW_RESET", "false").lower() in ("1", "true", "yes", "on"))
        self.frontend_dir = g("FRONTEND_DIR", os.path.join(os.path.dirname(os.path.dirname(__file__)), "frontend"))
        self.max_upload_mb = int(g("MAX_UPLOAD_MB", "10"))
        self.max_upload_rows = int(g("MAX_UPLOAD_ROWS", "20000"))

        # ---- login and sessions
        self.require_login = _on(g("REQUIRE_LOGIN", "true"))
        # Only needed when the pages are served from a DIFFERENT address than this backend. Exact origins, comma separated,
        # for example  https://driva.example.com  (no trailing slash, never "*").
        self.frontend_origins = [o.strip().rstrip("/") for o in g("FRONTEND_ORIGINS").split(",") if o.strip() and o.strip() != "*"]
        # "none" is required for cross-origin cookies; the same-origin default is "lax". Override with COOKIE_SAMESITE.
        auto = "none" if self.frontend_origins else "lax"
        ss = g("COOKIE_SAMESITE", auto).lower()
        self.cookie_samesite = ss if ss in ("lax", "strict", "none") else auto
        self.cookie_secure = g("COOKIE_SECURE", "auto").lower()     # auto = Secure whenever the request is https
        self.cookie_name = g("COOKIE_NAME", "driva_session")
        self.session_days = max(1, int(g("SESSION_DAYS", "7")))
        self.max_body_mb = int(g("MAX_BODY_MB", "30"))
        # One shared password for every counsellor (the team's choice). Counsellor sign-in stays switched OFF until this is set.
        # It is read from the environment only. It is never written in code or saved in the database.
        self.counsellor_password = (e.get("COUNSELLOR_PASSWORD") or "").strip()
        # Made-up personal details (phone, gender ...) for the demo counsellors listed in app/demo_profiles.json. Set DEMO_PROFILES=false to switch off.
        self.demo_profiles = _on(g("DEMO_PROFILES", "true"))


def _on(v):
    return str(v).strip().lower() in ("1", "true", "yes", "on")
