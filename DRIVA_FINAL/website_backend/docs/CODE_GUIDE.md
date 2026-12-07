# Code guide: how the whole project fits together

Read this first. It follows one student's journey through the site and says which file does each step.

## The big picture

```
Browser (HTML + CSS + JavaScript)  --/api/...-->  Python backend (FastAPI)  --SQL-->  MySQL database
                                                         |
                                                         +--> Prediction model on Render (a separate service)
```

- **Frontend** = what you see. Three pages in `frontend/`, written in HTML, CSS and plain JavaScript.
- **Backend** = the server. Python files in `app/`. It checks the data, talks to the database and calls the model.
- **Database** = MySQL. The tables are described in `database/schema.sql`.
- **Model** = the separate service at `MODEL_API_URL`. It is the only thing that predicts dropout.

## Folder map

| Folder or file | What it is |
|---|---|
| `frontend/index.html` | Login page with the India map. Sign in and sign up. |
| `frontend/early-warning-console/setup.html` | First-time college setup: college details and the two Excel uploads. |
| `frontend/early-warning-console/index.html` | The dashboard: departments, students, predictions, counsellors, intervention cases. |
| `app_entry.py` | The start file Render runs. Two lines. |
| `app/main.py` | The list of web addresses (routes) and who is allowed to use them. |
| `app/accounts.py` | Sign up, sign in, sign out, college setup. |
| `app/service.py` | The website's logic: predictions, plans, cases. |
| `app/store.py` | Every SQL query. The only file that talks to the database tables. |
| `app/db.py` | The database connection and transactions. |
| `app/onboarding.py` | Checks the setup data again on the server. |
| `app/upload.py` | Reads and checks an uploaded student file. |
| `app/model_client.py` | Sends a student's data to the prediction model. |
| `app/drafts.py`, `app/llm.py`, `app/schemes.py` | Support-plan drafts, the AI (Gemini) call, the scholarship list. |
| `app/config.py` | Reads the settings (database, model address) from environment variables. |
| `database/schema.sql` | All 21 tables. |
| `tests/` | Automatic tests. |

## The journey, step by step

### 1. Sign up
- Page: `frontend/index.html`. The sign-up form sends `POST /api/auth/signup`.
- Backend: `Accounts.signup` in `app/accounts.py`. It checks the email and password, hashes the password with bcrypt, saves the admin and an empty college through `Store.create_admin`, and starts a session.
- The browser receives a cookie named `driva_session`. The page never sees or stores the password.

### 2. College setup
- Page: `setup.html`. It reads the two Excel files in the browser, checks them, and sends everything to `POST /api/onboarding`.
- Backend: `Accounts.onboard` checks again with `onboarding.validate`, then `Store.onboard` saves the college, departments, students and counsellors in ONE transaction. If anything fails, nothing is saved.
- Tables used: `colleges`, `branches`, `sections`, `students`, `semester_results`, `counsellors`, `counsellor_working_days`.

### 3. Open the dashboard
- Page: `early-warning-console/index.html`. At the bottom of its script it calls `api("/state")`.
- Backend: `Service.get_state` in `app/service.py` collects students, counsellors and cases for the logged-in college only.

### 4. Evaluate students (the prediction)
- Page: the "evaluate all" button runs `remotePredict()`, which sends `POST /api/students/predict`.
- Backend: `Service.predict_many` builds the model input (`model_client.payload`), calls the model, then saves the answer with `Store.save_prediction`.
- Tables used: `predictions` (every answer is kept; `is_current` marks the latest) and `prediction_factors` (the reasons).

### 5. Create a support plan
- Page: the Intervention Centre wizard. The steps are: choose a student, choose support, generate a draft, edit, preview, send.
- The draft is built by `buildDraftMulti()` in the dashboard (a template, in the browser). `Service.make_draft` (Gemini) exists in the backend but the dashboard does not call it yet.
- "Send to Student" calls `POST /api/cases/plan` -> `Service.case_plan` -> `Store.open_plan_case`. The email itself is only simulated in this version.
- Tables used: `interventions`, `intervention_support_types`, `case_goals`, `approved_plans`, `plan_sections`, `case_events`.

### 6. Assign a counsellor
- Page: `assignCase()` -> `POST /api/cases/assign` -> `Service.case_assign` -> `Store.assign_counsellor`.
- The counsellor's row is locked while their workload is counted, so two people can't take the last free place.

### 7. Track the case
- Move status: `POST /api/cases/{id}/advance` (pending, then in progress, then completed).
- Notes, goals and follow-up dates have backend endpoints too (`case_note`, `case_goal`, `case_follow` in `service.py`).
- Outcome (stayed or dropped out): `POST /api/cases/{id}/outcome`.
- Everything is saved in the case tables, so it is still there after a refresh or the next sign-in.

### 8. Sign out
- The "Sign out" button calls `POST /api/auth/logout` (`Accounts.logout`). It ends the session and clears the cookie.

## Ideas worth knowing for your viva
- **One college per account.** The college always comes from the session cookie on the server, never from anything the browser sends (`app/main.py`, `CURRENT_COLLEGE`).
- **Passwords:** stored only as bcrypt hashes. Session tokens are stored only as SHA-256 hashes.
- **Transactions:** setup and case creation save everything or nothing (`Store.atomic`).
- **Normalization:** repeating lists (working days, semester results, reasons, goals, notes) are separate tables. See `docs/DATABASE.md`.
- **Model separation:** the website never predicts. It only asks the model service and saves the answer.

## Suggested reading order
1. `database/schema.sql` (what is stored)
2. `app/store.py` (how it is stored and read)
3. `app/service.py` (the logic)
4. `app/main.py` (the web addresses)
5. The scripts in the three pages (how the buttons call the backend)

## Known gaps (be honest about these)
- Adding, editing or deactivating a counsellor on the Counsellors page changes only the page; it is not saved to MySQL.
- Sending a plan saves it and the timeline entry; no real email is sent.
- The dashboard still contains unused old code (`pageSetup`, `doImport`, `rerenderSetup`, `makeCounsellors`).
- There is no password reset.
