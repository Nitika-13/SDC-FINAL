# Student Dropout Prediction: website backend (FastAPI) + frontend

One Render web service serves both the API (`/api/...`) and the website (`/`).

## What is in the folder
- `app/` the backend: `accounts.py` (sign up, sign in, sessions, college setup in one transaction), `onboarding.py` (server-side checks of the setup data), `config.py` (env vars), `db.py` (MySQL connection, transactions), `store.py` (every SQL query; one college per account), `upload.py` (pandas file reading and checks), `model_client.py` (calls your prediction model), `llm.py` (Gemini, swappable), `drafts.py` (AI prompt, privacy filter, fallback template), `schemes.py` + `scholarships.json` (scholarship repository), `service.py` (all website logic), `main.py` (FastAPI routes)
- `frontend/` the Student Dropout Prediction website: `index.html` (map, Sign in / Sign up), `early-warning-console/setup.html` (college setup), `early-warning-console/index.html` (the dashboard). `API_BASE` is `/api` in all three, because this service serves both the pages and the API.
- `docs/BACKEND_ONBOARDING.md` the contract the pages were built against; `docs/CODE_GUIDE.md` how the code fits together (start here to learn it)
- `database/schema.sql` the MySQL tables (created automatically on first start); `docs/DATABASE.md` the ER diagram and design
- `app_entry.py`, `requirements.txt`, `.env.example`
- `tests/` automated tests (`test_api.py`, `e2e.py`, `dev_server.py`)

## Run on your computer (Windows PowerShell)
1. `pip install -r requirements.txt`
2. Copy `.env.example` to a new file named `.env` and fill in your values (MySQL password, and `GEMINI_API_KEY` if you have one). `.env` is in `.gitignore`, so it is never uploaded.
3. `python -m uvicorn app_entry:app --port 8001 --env-file .env`, then open http://127.0.0.1:8001
4. On the setup page use the files in `DRIVA_demo_files` (4 branches: CSE, ECE and CSM with 2 sections each, IT with 1). Choose a state in "College details" (Gemini uses it to look for scholarships). The academic year can be typed as 2026-27 or 2026-2027. See `DEMO_SETUP_VALUES.txt` for what to type.

## Put the code on GitHub (no secrets)
1. Check that `.gitignore` is in this folder and that no `.env` file is staged: `git status` must not list `.env`.
2. `git init`, `git add .`, `git commit -m "Student Dropout Prediction website"`.
3. Create an empty repository on github.com (private is fine), then `git remote add origin <its address>`, `git branch -M main`, `git push -u origin main`.
4. If a key or password was ever pasted into a file that got committed, change that key or password, because git history keeps it.

## Deploy on Render (new Web Service from a GitHub repo containing this folder)
1. Build command: `pip install -r requirements.txt`
2. Start command: `uvicorn app_entry:app --host 0.0.0.0 --port $PORT`
3. Environment (Render -> Environment). Values go only here, never in code or chat:
   - MySQL 8.0.16 or newer (needed so the CHECK rules are enforced). Either `MYSQL_URL` (`mysql://user:password@host:3306/dbname`) or `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DATABASE`. Create the empty database first; the tables are created on first start. Hosted MySQL usually needs TLS: set `MYSQL_SSL=true` (and `MYSQL_SSL_CA` only if your host gives you its own certificate file). Allow Render's outbound addresses in the database firewall
   - Nothing else is needed for login when the pages and the API are served together (same address). If the pages are hosted somewhere else, set `FRONTEND_ORIGINS` to that exact origin (for example `https://driva.example.com`, no trailing slash) and change `API_BASE` in the three pages to this service's address. The session cookie then becomes `SameSite=None; Secure` automatically
   - `MODEL_API_URL` (base URL of the model service, without `/predict`)
   - `GEMINI_API_KEY` (optional; the AI is sent no student data. Without it the website writes drafts from a standard template and says so)
   - `LLM_MODEL=gemini-3.8-flash` (optional; change to another Gemini model name)
4. Open `/api/health`: it shows `storage: mysql`, `model_configured: true`, `ai_connected: true`.

## Behaviour to know
- Login: each college admin signs up with an email and password (bcrypt hash, 8 to 72 characters). The session is a random token in an httpOnly cookie (7 days); only its SHA-256 hash is stored. Every `/api` call except `health`, `auth/signup` and `auth/login` needs that cookie, and the college comes from the session only. Ten wrong passwords for one email from one address in 15 minutes pause sign-in (per server process). No password reset, email verification or logout yet.
- College setup (`POST /api/onboarding`) is checked again on the server (same rules as the page), then the college, students, counsellors and the admin's `onboarded=true` are written in ONE MySQL transaction. If anything fails nothing is saved and `onboarded` stays false. A student email already used by another college is refused.
- New students have no prediction ("not evaluated"). The dashboard loads `GET /api/state` for the logged-in college and runs predictions through `POST /api/students/predict`.
- Support plans, counsellor assignments, case status, outcome and the case timeline are saved in MySQL. The "Send to Student" email is still only simulated: no real email leaves the site.
- The dashboard has a Sign out button (`POST /api/auth/logout`). It ends all of that admin's sessions.
- Uploading never predicts. Predictions run only when staff press Predict. The server asks the model service for up to 6 students at the same time and keeps its connection open, so a batch is much faster than one by one. The first request after the free model service has been idle can still take about a minute.
- If a student lacks inputs the model needs (previous qualification %, hostel, first-generation, scholarship), the website says what is missing. Nothing is guessed. Add those columns in the upload.
- Re-uploading an existing student ID updates them; a saved prediction is cleared only if the data the model uses changed.
- Fresh start deletes all students, predictions, counsellors and cases for the institution, then rebuilds from the branches you enter.
- The AI is Gemini only (`GEMINI_API_KEY`). It is sent NO student information: no name, ID, email, marks, branch, model result or counsellor note. It receives only the support type, the college working days and hours, the counsellor's plan choices (study hours per day 1 to 4, focus areas from a fixed list) and, for scholarships, a state name from a fixed list. The server checks these against the lists and blocks the call if anything else is present. Progress reviews never use the AI. If the key is missing or the call fails, standard template text is used. Scholarship facts come only from `scholarships.json`; every entry is an UNVERIFIED placeholder until you fill in checked details and set `"verified": true`.
- Counsellor capacity (15) is enforced on the server.
- The sample seed's old `--predict` rows are not shown as predictions; press Predict in the website.

## Tests (what was and was not verified)
`python tests/test_cases.py` (25 checks: plans, counsellor assignment, outcome, sign out), `python tests/e2e_cases.py` (browser: plan -> counsellor -> back to Tracked cases -> reload. Its later steps that open a case row and advance it are out of date, because the dashboard has no case detail page, and they fail with or without the recent changes), `python tests/test_store.py` (14 database checks: tables, keys, CHECK rules, rollback, college separation), `python tests/test_api.py` (89 checks, including that predictions run side by side, including that the online AI request carries no name, ID, email, marks or branch, old single-college API with `REQUIRE_LOGIN=false`), `python tests/test_accounts.py` (103 checks: sign up / sign in, onboarding errors and rollback, two colleges kept apart, cookies, CORS, website files), `python tests/e2e_login.py` against `python tests/dev_server.py --port 8791` (real browser: sign up, setup, dashboard, sign in again), and `python tests/test_bcrypt.py` after `pip install bcrypt`.
NOT tested here: real FastAPI (a small stand-in over Starlette was used), real bcrypt (a test-only hasher was used; `test_bcrypt.py` checks the real one), real MySQL and PyMySQL (the same tables were run on SQLite, which supports transactions, foreign keys and CHECK rules; MySQL-only behaviour such as row locking and TLS was not run), real Excel files in the setup page (a CSV reader replaced SheetJS because the CDN is not reachable), real Gemini (a stand-in server was used), your deployed model service.


## What changed in this version
- Website name is "Student Dropout Prediction" (graduation-cap symbol). Back and forward arrows sit at the top of the dashboard.
- Setup page asks for the college's **state**; the Intervention Centre no longer asks.
- Student file has an optional `failed_subjects` column (names separated by `;`). The counsellor can tick subjects and reasons, and choose remedial days and hours, before the plan is written.
- The timetable shows remedial classes after college hours on the chosen days.
- Scholarships: with a Gemini key the server asks Gemini (with Google Search) for schemes for the college's state and national ones, then opens every link itself and keeps only the ones that work. Staff must still confirm each detail on the official site. Without a key, or if no link works, the standard template list is shown.
- What Gemini receives: subject names, reasons from a fixed list, study hours, focus areas, remedial days and time, the college's days and hours, and the state. It never receives a name, ID, email, marks, branch or the model's result.
- The demo marks, subjects and reasons are made up. The four team emails in the demo file are real.

## Counsellor portal
Counsellors sign in from the same login page (Sign in -> Counsellor) with their own email and one shared password set in `COUNSELLOR_PASSWORD`. See `docs/COUNSELLOR_PORTAL.md`.
