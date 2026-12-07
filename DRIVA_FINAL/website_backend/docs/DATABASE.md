# Database design (MySQL 8.0.16+, InnoDB)

All tables are in `database/schema.sql`. The backend creates any missing table when it starts. Every query is in `app/store.py`.

## ER diagram

```mermaid
erDiagram
  colleges ||--o{ college_working_days : "has"
  colleges ||--|| admins : "is run by"
  admins ||--o{ sessions : "signs in with"
  colleges ||--o{ branches : "offers"
  branches ||--o{ sections : "split into"
  colleges ||--o{ counsellors : "employs"
  branches ||--o{ counsellors : "serves"
  counsellors ||--o{ counsellor_working_days : "works on"
  sections ||--o{ students : "contains"
  colleges ||--o{ students : "enrols"
  students ||--o{ semester_results : "has"
  students ||--o{ predictions : "is evaluated by"
  predictions ||--o{ prediction_factors : "explained by"
  students ||--o{ interventions : "gets"
  counsellors ||--o{ interventions : "handles"
  colleges ||--o{ interventions : "owns"
  interventions ||--o{ intervention_support_types : "uses"
  interventions ||--o{ case_events : "timeline"
  interventions ||--o{ case_notes : "records"
  interventions ||--o{ case_progress : "tracks"
  interventions ||--o{ case_goals : "sets"
  interventions ||--o| approved_plans : "has"
  approved_plans ||--o{ plan_sections : "made of"
  colleges ||--o{ upload_batches : "logs"
```

## The five rubric points

| Rubric item | Where it is |
|---|---|
| Schema / tables | 21 tables in `database/schema.sql` (colleges, admins, sessions, branches, sections, students, semester_results, predictions, prediction_factors, counsellors, interventions, notes, goals, timeline events, plans, upload log and their day/support-type lists) |
| Relationships / normalization | Every repeating group has its own table instead of a list inside a row: working days, semester results, prediction reasons, support types, notes, goals, plan sections. Branch and section are separate tables, so a branch name is stored once. Each table holds facts about one thing only (third normal form). One deliberate shortcut: `students`, `counsellors` and `interventions` also store `college_id`, so "unique per college" rules can be enforced by the database itself |
| Storage / retrieval | Indexed lookups by college and code; `GET /api/state` joins branches, sections, students, semester results and the current prediction; prediction history is kept (`is_current` marks the latest) |
| CRUD | Create: sign up, setup, uploads, predictions, cases. Read: dashboard state, history, cases. Update: re-upload changes a student, case status, notes, goals, follow-up. Delete: remove a branch/section, fresh start (children are removed by cascade) |
| Integrity | Primary keys; foreign keys (CASCADE for owned rows, RESTRICT where deleting would orphan work, e.g. a counsellor with cases); UNIQUE (one email per admin, one student code per college); CHECK rules (weekday names, SGPA 0 to 10, passed <= registered, probabilities 0 to 1, status values); transactions (setup saves everything or nothing; counsellor capacity is checked with the counsellor's row locked) |

## Passwords and sessions
`admins.password_hash` is a bcrypt hash. `sessions.token_hash` is the SHA-256 of the cookie token; the token itself is never stored.

## Honest limits
- Run on SQLite here (same tables, translated by `Db._to_sqlite`); not yet run on a real MySQL server.
- Cases, plans, goals, notes and the case timeline are saved by the dashboard through the backend (checked in a real browser against the SQLite copy of these tables). A case can exist before a counsellor is assigned, so `interventions.counsellor_pk` may be empty.

## Added later: counsellor portal (3 more tables, 24 in total)
`counsellor_profiles`, `counsellor_sessions` and `case_sessions` were added for the counsellor sign-in, profile and the three follow-up sessions. Their columns are listed in `docs/COUNSELLOR_PORTAL.md`. They are created automatically on start-up; the first 21 tables are unchanged.
