# DRIVA final folder

Open this folder in VS Code (File -> Open Folder -> DRIVA_FINAL).

- `website_backend/`  the website: login, setup, admin dashboard, counsellor portal, backend, database schema, tests, docs.
- `model_service/`    the prediction model service (deployed separately on Render). Unchanged. Not needed to run the website locally if MODEL_API_URL points at the deployed one.

## Run the website
1. Open a terminal in `website_backend`.
2. `pip install -r requirements.txt`
3. Copy `.env.example` to a new file named `.env` and fill in your values (database, MODEL_API_URL, keys, and COUNSELLOR_PASSWORD).
   `.env` is in `.gitignore`, so it never goes to GitHub.
4. `python -m uvicorn app_entry:app --port 8001 --env-file .env`
5. Open http://localhost:8001

## Use the new demo files (this update changed the emails and the counsellors)
1. Stop the server and run `python tools/reset_database.py` in `website_backend` (it clears the old data; the old college, students and counsellors are removed).
2. Start the server, sign up again, and on the setup page use the values in `demo_files/DEMO_SETUP_VALUES.txt`
   (25 students per section, 8 counsellors; the college name can be anything) and upload `demo_files/demo_students.xlsx` and `demo_files/demo_counsellors.xlsx`.
3. Counsellor sign-in: pick Counsellor, email `nishaverma@sunrisecollege.edu` (the part after @ can be any college), password = COUNSELLOR_PASSWORD from your `.env`.
The made-up personal details of the 8 demo counsellors (phone, gender, designation ...) are fake and are marked as demo on their profile page.

## The workflow
Predict -> assign a counsellor (you return to the Intervention Centre) -> later open the case in Tracked cases, read the counsellor's note, click Add support plan -> send the email. The fourth support option closes a case without an email.

## Read next
- `website_backend/docs/COUNSELLOR_PORTAL.md`  how the counsellor side works, and its honest limits
- `website_backend/docs/DATABASE.md`           the tables
- `website_backend/README.md`                  the full guide
