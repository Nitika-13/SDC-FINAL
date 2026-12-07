# Counsellor portal

What was added, how it works, and how to switch it on. Nothing in the admin flow (sign up, setup, upload, predict, plans, emails) was changed, except one small refresh on the dashboard (see "What the administrator sees").

## Switch it on
1. Set the environment variable `COUNSELLOR_PASSWORD` (your `.env`, or Render -> Environment). Until it is set, counsellor sign-in answers "not switched on yet".
2. Restart the server. The three new tables are created automatically on start (`counsellor_profiles`, `counsellor_sessions`, `case_sessions`). Existing tables and data are untouched.
3. Counsellors sign in with the email the administrator saved for them (the email column of the counsellor sheet) and the shared password.

## The flow
Login page -> **Sign in** -> choose **Admin** or **Counsellor**.
- Counsellor: email + shared password. If the same email is used in two colleges, the page then asks for the college name.
- Lands on **My students**: only students whose case is assigned to this counsellor.
- Open a student: details, risk and reasons, semester results, **three follow-up sessions**, **notes**, case timeline.
- **My profile**: name, ID, email, college, department, days and hours (from the administrator) plus gender, phone, designation, qualification, office, languages, about (the counsellor edits).

## Follow-up sessions
Every case has sessions 1, 2 and 3. Each is **Scheduled** (with a date), **Held** (date + what happened) or **Missed** (date it was planned + the new date + optional reason). Every save also writes a line on the case timeline.

## What the administrator sees
- A counsellor note is saved in `case_notes`, the same table as the administrator's own notes, so it appears in Tracked cases.
- Session updates appear in the case timeline (for example "Session 2 missed ... Scheduled again for ...").
- The dashboard now asks the backend for the cases every 30 seconds (and when the tab is shown again) and redraws only if something changed and nothing is being typed or open. Otherwise a normal page refresh shows the new data too.

## Safety rules in the code
- The counsellor's college and identity come from their own cookie (`driva_session_c`), never from the request. A counsellor cookie does not open admin pages and an admin cookie does not open counsellor pages.
- A counsellor can only read or change cases assigned to them. Completed cases are read-only.
- Wrong email and wrong password give the same message. 10 wrong tries per email and place block sign-in for 15 minutes.
- Counsellors do not see parents' occupations or the student's other private columns. They see: ID, name, class, email, phone, age, gender, hostel, first-generation, scholarship, fees, previous marks, failed subjects, semester results, risk and the model's top reasons.
- The shared password is read from the environment only. It is not saved in the database or in code.

## Honest limits
- **One shared password is weak.** Anyone who knows a counsellor's email and the shared password can sign in as that counsellor. Rotate it when a counsellor leaves. Per-counsellor passwords are the proper next step.
- The shared password is one value for the whole server, not one per college.
- Counsellors cannot add students. Students come from the administrator's uploads; the counsellor sees the ones assigned to them.
- A counsellor cannot change a case's status (waiting, in progress, completed). The administrator does that.
- Tested on SQLite with the same schema file. Not yet run on a real MySQL or TiDB server.
- The profile details are empty until the counsellor saves them. `tools/add_demo_counsellor_profiles.py` can fill made-up demo values (marked as demo on the page).

## New API routes
`POST /api/counsellor/login` · `POST /api/counsellor/logout` · `GET /api/counsellor/me` · `GET /api/counsellor/home` · `GET|POST /api/counsellor/profile` · `POST /api/counsellor/cases/{case}/note` · `POST /api/counsellor/cases/{case}/sessions/{1|2|3}`

## New tables
`counsellor_profiles` (counsellor_pk PK, gender, phone, designation, qualification, office, languages, about, is_demo, updated_at) ·
`counsellor_sessions` (token_hash PK = SHA-256 of the cookie token, counsellor_pk, created_at, expires_at) ·
`case_sessions` (session_id PK, case_pk, session_no 1-3, status scheduled/held/missed, on_date, next_on, summary, updated_at; UNIQUE case_pk+session_no)


## Update: one Session box, note-first workflow
- Student page: one **Session** box. Pick the date, then **Session completed** (write the note) or **Missed** (pick the next follow-up date). The box always works on the next session that is not completed yet (3 in total). A completed session's note is also saved as a case note, so the administrator sees it in Tracked cases.
- Phone number and the first-generation flag are no longer sent to the counsellor page. The "About you" form is gone: the profile is one read-only box. For the 8 demo counsellors listed in `app/demo_profiles.json`, gender, phone (random), designation, qualification, office and languages are MADE-UP and flagged `is_demo` (switch off with `DEMO_PROFILES=false`).
- Administrator workflow: Select student -> Assign counsellor -> Counsellor note (waits) -> Select support -> Generate draft -> Review -> Email. Tracked cases has a Status column; clicking a case shows the counsellor's note and the case history, with an **Add support plan** button once a note exists. After sending, the green bar stays 5 seconds and the wizard resets. The counsellor's note text is never sent to the AI.
- Tested only on SQLite and in a local browser; not on real MySQL/TiDB.

- Later update: no Missed option (date, then note). Admin: assigning returns to the Intervention Centre; open the case in Tracked cases to read the note. A fourth support option (resolved through counselling) completes a case with no email. The counsellor's note goes to the AI only when staff tick the option, with the student's name, ID and email words removed first.
