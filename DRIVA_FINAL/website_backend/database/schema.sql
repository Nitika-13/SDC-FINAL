-- DRIVA / Student Dropout Early-Warning System: MySQL 8.0.16+ schema (InnoDB, utf8mb4).
-- Run once:  mysql -u USER -p DATABASE < database/schema.sql      (the website also creates missing tables itself on start-up)
-- Every row that belongs to a college carries college_id, so one college can never read another college's rows.
-- The schema is in third normal form: lists (working days, support types, notes, goals, plan sections, model reasons)
-- live in their own child tables, and nothing is stored twice (a student's branch comes from the section; the
-- student's current prediction is the newest row of `predictions`, not a copy).

CREATE TABLE colleges (
  college_id     VARCHAR(24)  NOT NULL,
  name           VARCHAR(120) NULL,
  academic_year  CHAR(7)      NULL,
  state          VARCHAR(40)  NULL,
  start_time     CHAR(5)      NULL,
  end_time       CHAR(5)      NULL,
  created_at     DATETIME     NOT NULL,
  updated_at     DATETIME     NOT NULL,
  PRIMARY KEY (college_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE college_working_days (
  college_id  VARCHAR(24) NOT NULL,
  weekday     CHAR(3)     NOT NULL,
  PRIMARY KEY (college_id, weekday),
  CONSTRAINT ck_cwd_day CHECK (weekday IN ('Mon','Tue','Wed','Thu','Fri','Sat','Sun')),
  CONSTRAINT fk_cwd_college FOREIGN KEY (college_id) REFERENCES colleges (college_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE admins (
  admin_id       VARCHAR(24)  NOT NULL,
  email          VARCHAR(254) NOT NULL,
  email_lower    VARCHAR(254) NOT NULL,
  password_hash  VARCHAR(100) NOT NULL,
  college_id     VARCHAR(24)  NOT NULL,
  onboarded      TINYINT      NOT NULL DEFAULT 0,
  onboarded_at   DATETIME     NULL,
  created_at     DATETIME     NOT NULL,
  PRIMARY KEY (admin_id),
  CONSTRAINT uq_admins_email UNIQUE (email_lower),
  CONSTRAINT uq_admins_college UNIQUE (college_id),
  CONSTRAINT ck_admins_onb CHECK (onboarded IN (0,1)),
  CONSTRAINT fk_admins_college FOREIGN KEY (college_id) REFERENCES colleges (college_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE sessions (
  token_hash  CHAR(64)    NOT NULL,
  admin_id    VARCHAR(24) NOT NULL,
  created_at  DATETIME    NOT NULL,
  expires_at  DATETIME    NOT NULL,
  PRIMARY KEY (token_hash),
  CONSTRAINT fk_sessions_admin FOREIGN KEY (admin_id) REFERENCES admins (admin_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE INDEX ix_sessions_expires ON sessions (expires_at);

CREATE TABLE branches (
  branch_id   INT UNSIGNED NOT NULL AUTO_INCREMENT,
  college_id  VARCHAR(24)  NOT NULL,
  code        VARCHAR(10)  NOT NULL,
  name        VARCHAR(80)  NOT NULL,
  PRIMARY KEY (branch_id),
  CONSTRAINT uq_branches_code UNIQUE (college_id, code),
  CONSTRAINT fk_branches_college FOREIGN KEY (college_id) REFERENCES colleges (college_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE sections (
  section_id  INT UNSIGNED NOT NULL AUTO_INCREMENT,
  branch_id   INT UNSIGNED NOT NULL,
  label       VARCHAR(3)   NOT NULL,
  PRIMARY KEY (section_id),
  CONSTRAINT uq_sections_label UNIQUE (branch_id, label),
  CONSTRAINT fk_sections_branch FOREIGN KEY (branch_id) REFERENCES branches (branch_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE counsellors (
  counsellor_pk    INT UNSIGNED NOT NULL AUTO_INCREMENT,
  college_id       VARCHAR(24)  NOT NULL,
  counsellor_code  VARCHAR(40)  NOT NULL,
  name             VARCHAR(120) NOT NULL,
  email            VARCHAR(254) NULL,
  branch_id        INT UNSIGNED NOT NULL,
  max_students     SMALLINT UNSIGNED NOT NULL,
  hours_start      CHAR(5)      NOT NULL,
  hours_end        CHAR(5)      NOT NULL,
  status           VARCHAR(8)   NOT NULL DEFAULT 'Active',
  created_at       DATETIME     NOT NULL,
  PRIMARY KEY (counsellor_pk),
  CONSTRAINT uq_counsellors_code UNIQUE (college_id, counsellor_code),
  CONSTRAINT ck_counsellors_status CHECK (status IN ('Active','Inactive')),
  CONSTRAINT ck_counsellors_max CHECK (max_students >= 1),
  CONSTRAINT ck_counsellors_hours CHECK (hours_start < hours_end),
  CONSTRAINT fk_counsellors_college FOREIGN KEY (college_id) REFERENCES colleges (college_id) ON DELETE CASCADE,
  CONSTRAINT fk_counsellors_branch FOREIGN KEY (branch_id) REFERENCES branches (branch_id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE INDEX ix_counsellors_branch ON counsellors (branch_id);

CREATE TABLE counsellor_working_days (
  counsellor_pk  INT UNSIGNED NOT NULL,
  weekday        CHAR(3)      NOT NULL,
  PRIMARY KEY (counsellor_pk, weekday),
  CONSTRAINT ck_cnwd_day CHECK (weekday IN ('Mon','Tue','Wed','Thu','Fri','Sat','Sun')),
  CONSTRAINT fk_cnwd_counsellor FOREIGN KEY (counsellor_pk) REFERENCES counsellors (counsellor_pk) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE students (
  student_pk                      INT UNSIGNED NOT NULL AUTO_INCREMENT,
  college_id                      VARCHAR(24)  NOT NULL,
  student_code                    VARCHAR(40)  NOT NULL,
  section_id                      INT UNSIGNED NOT NULL,
  name                            VARCHAR(120) NOT NULL,
  email                           VARCHAR(254) NULL,
  email_lower                     VARCHAR(254) NULL,
  phone_number                    VARCHAR(30)  NULL,
  age_at_enrollment               TINYINT UNSIGNED NULL,
  gender                          VARCHAR(6)   NULL,
  hostel                          TINYINT      NULL,
  first_generation                TINYINT      NULL,
  scholarship                     TINYINT      NULL,
  special_needs                   TINYINT      NULL,
  international                   TINYINT      NULL,
  fee_status                      VARCHAR(7)   NULL,
  previous_qualification_percent  DECIMAL(5,2) NULL,
  admission_percent               DECIMAL(5,2) NULL,
  mother_occupation               VARCHAR(60)  NULL,
  father_occupation               VARCHAR(60)  NULL,
  failed_subjects                 VARCHAR(255) NULL,
  created_at                      DATETIME     NOT NULL,
  updated_at                      DATETIME     NOT NULL,
  PRIMARY KEY (student_pk),
  CONSTRAINT uq_students_code UNIQUE (college_id, student_code),
  CONSTRAINT ck_students_gender CHECK (gender IS NULL OR gender IN ('male','female')),
  CONSTRAINT ck_students_fee CHECK (fee_status IS NULL OR fee_status IN ('Paid','Pending')),
  CONSTRAINT ck_students_flags CHECK ((hostel IS NULL OR hostel IN (0,1)) AND (first_generation IS NULL OR first_generation IN (0,1))
                                      AND (scholarship IS NULL OR scholarship IN (0,1)) AND (special_needs IS NULL OR special_needs IN (0,1))
                                      AND (international IS NULL OR international IN (0,1))),
  CONSTRAINT ck_students_pct CHECK ((previous_qualification_percent IS NULL OR previous_qualification_percent BETWEEN 0 AND 100)
                                    AND (admission_percent IS NULL OR admission_percent BETWEEN 0 AND 100)),
  CONSTRAINT fk_students_college FOREIGN KEY (college_id) REFERENCES colleges (college_id) ON DELETE CASCADE,
  CONSTRAINT fk_students_section FOREIGN KEY (section_id) REFERENCES sections (section_id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE INDEX ix_students_section ON students (section_id);
CREATE INDEX ix_students_email ON students (email_lower);

CREATE TABLE semester_results (
  student_pk  INT UNSIGNED NOT NULL,
  semester    TINYINT      NOT NULL,
  registered  SMALLINT UNSIGNED NOT NULL,
  passed      SMALLINT UNSIGNED NOT NULL,
  sgpa        DECIMAL(4,2) NOT NULL,
  PRIMARY KEY (student_pk, semester),
  CONSTRAINT ck_sem_no CHECK (semester BETWEEN 1 AND 12),
  CONSTRAINT ck_sem_passed CHECK (passed <= registered),
  CONSTRAINT ck_sem_sgpa CHECK (sgpa BETWEEN 0 AND 10),
  CONSTRAINT fk_sem_student FOREIGN KEY (student_pk) REFERENCES students (student_pk) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE predictions (
  prediction_id  BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  student_pk     INT UNSIGNED  NOT NULL,
  predicted_at   DATETIME      NOT NULL,
  outcome        VARCHAR(10)   NOT NULL,
  p_dropout      DECIMAL(9,6)  NOT NULL,
  p_enrolled     DECIMAL(9,6)  NOT NULL,
  p_graduate     DECIMAL(9,6)  NOT NULL,
  flagged        TINYINT       NOT NULL,
  threshold      DECIMAL(9,6)  NOT NULL,
  model_version  VARCHAR(40)   NOT NULL,
  checkpoint     VARCHAR(4)    NOT NULL,
  is_current     TINYINT       NOT NULL DEFAULT 1,
  PRIMARY KEY (prediction_id),
  CONSTRAINT ck_pred_outcome CHECK (outcome IN ('Dropout','Enrolled','Graduate')),
  CONSTRAINT ck_pred_flag CHECK (flagged IN (0,1) AND is_current IN (0,1)),
  CONSTRAINT ck_pred_p CHECK (p_dropout BETWEEN 0 AND 1 AND p_enrolled BETWEEN 0 AND 1 AND p_graduate BETWEEN 0 AND 1),
  CONSTRAINT fk_pred_student FOREIGN KEY (student_pk) REFERENCES students (student_pk) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE INDEX ix_pred_student ON predictions (student_pk, is_current);

CREATE TABLE prediction_factors (
  prediction_id  BIGINT UNSIGNED NOT NULL,
  pos            TINYINT         NOT NULL,
  factor         VARCHAR(120)    NOT NULL,
  effect         VARCHAR(40)     NOT NULL,
  PRIMARY KEY (prediction_id, pos),
  CONSTRAINT fk_pf_pred FOREIGN KEY (prediction_id) REFERENCES predictions (prediction_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE interventions (
  case_pk         INT UNSIGNED NOT NULL AUTO_INCREMENT,
  college_id      VARCHAR(24)  NOT NULL,
  case_code       VARCHAR(12)  NOT NULL,
  student_pk      INT UNSIGNED NOT NULL,
  counsellor_pk   INT UNSIGNED NULL,
  status          VARCHAR(12)  NOT NULL DEFAULT 'pending',
  follow_up_date  DATE         NULL,
  closed_on       DATE         NULL,
  outcome         VARCHAR(10)  NULL,
  created_at      DATETIME     NOT NULL,
  updated_at      DATETIME     NOT NULL,
  PRIMARY KEY (case_pk),
  CONSTRAINT uq_cases_code UNIQUE (college_id, case_code),
  CONSTRAINT ck_cases_status CHECK (status IN ('pending','in_progress','completed')),
  CONSTRAINT ck_cases_outcome CHECK (outcome IS NULL OR outcome IN ('stayed','dropped')),
  CONSTRAINT fk_cases_college FOREIGN KEY (college_id) REFERENCES colleges (college_id) ON DELETE CASCADE,
  CONSTRAINT fk_cases_student FOREIGN KEY (student_pk) REFERENCES students (student_pk) ON DELETE CASCADE,
  CONSTRAINT fk_cases_counsellor FOREIGN KEY (counsellor_pk) REFERENCES counsellors (counsellor_pk) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE INDEX ix_cases_student ON interventions (student_pk);
CREATE INDEX ix_cases_counsellor ON interventions (counsellor_pk, status);

CREATE TABLE intervention_support_types (
  case_pk       INT UNSIGNED NOT NULL,
  support_type  VARCHAR(60)  NOT NULL,
  PRIMARY KEY (case_pk, support_type),
  CONSTRAINT fk_ist_case FOREIGN KEY (case_pk) REFERENCES interventions (case_pk) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE case_events (
  event_id    INT UNSIGNED NOT NULL AUTO_INCREMENT,
  case_pk     INT UNSIGNED NOT NULL,
  event_date  DATE         NOT NULL,
  title       VARCHAR(80)  NOT NULL,
  detail      VARCHAR(500) NOT NULL,
  PRIMARY KEY (event_id),
  CONSTRAINT fk_events_case FOREIGN KEY (case_pk) REFERENCES interventions (case_pk) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE INDEX ix_events_case ON case_events (case_pk);

CREATE TABLE case_notes (
  note_id   INT UNSIGNED NOT NULL AUTO_INCREMENT,
  case_pk   INT UNSIGNED NOT NULL,
  noted_on  DATE         NOT NULL,
  author    VARCHAR(120) NOT NULL,
  body      VARCHAR(1000) NOT NULL,
  PRIMARY KEY (note_id),
  CONSTRAINT fk_notes_case FOREIGN KEY (case_pk) REFERENCES interventions (case_pk) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE INDEX ix_notes_case ON case_notes (case_pk);

CREATE TABLE case_progress (
  progress_id  INT UNSIGNED NOT NULL AUTO_INCREMENT,
  case_pk      INT UNSIGNED NOT NULL,
  updated_on   DATE         NOT NULL,
  body         VARCHAR(1000) NOT NULL,
  PRIMARY KEY (progress_id),
  CONSTRAINT fk_progress_case FOREIGN KEY (case_pk) REFERENCES interventions (case_pk) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE INDEX ix_progress_case ON case_progress (case_pk);

CREATE TABLE case_goals (
  goal_id  INT UNSIGNED NOT NULL AUTO_INCREMENT,
  case_pk  INT UNSIGNED NOT NULL,
  pos      SMALLINT     NOT NULL,
  body     VARCHAR(200) NOT NULL,
  done     TINYINT      NOT NULL DEFAULT 0,
  PRIMARY KEY (goal_id),
  CONSTRAINT uq_goals_pos UNIQUE (case_pk, pos),
  CONSTRAINT ck_goals_done CHECK (done IN (0,1)),
  CONSTRAINT fk_goals_case FOREIGN KEY (case_pk) REFERENCES interventions (case_pk) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE approved_plans (
  plan_id      INT UNSIGNED NOT NULL AUTO_INCREMENT,
  case_pk      INT UNSIGNED NOT NULL,
  approved_at  DATETIME     NOT NULL,
  written_by   VARCHAR(20)  NOT NULL,
  PRIMARY KEY (plan_id),
  CONSTRAINT fk_plans_case FOREIGN KEY (case_pk) REFERENCES interventions (case_pk) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE plan_sections (
  plan_id  INT UNSIGNED NOT NULL,
  pos      SMALLINT     NOT NULL,
  heading  VARCHAR(120) NOT NULL,
  body     TEXT         NOT NULL,
  PRIMARY KEY (plan_id, pos),
  CONSTRAINT fk_psec_plan FOREIGN KEY (plan_id) REFERENCES approved_plans (plan_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE upload_batches (
  batch_id     INT UNSIGNED NOT NULL AUTO_INCREMENT,
  college_id   VARCHAR(24)  NOT NULL,
  filename     VARCHAR(255) NOT NULL,
  rows_added   INT UNSIGNED NOT NULL,
  rows_updated INT UNSIGNED NOT NULL,
  rows_skipped INT UNSIGNED NOT NULL,
  uploaded_at  DATETIME     NOT NULL,
  PRIMARY KEY (batch_id),
  CONSTRAINT fk_batches_college FOREIGN KEY (college_id) REFERENCES colleges (college_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ============ Counsellor portal (added: counsellor sign-in, profile, and the three follow-up sessions) ============
-- A counsellor's profile details (the counsellors table itself is unchanged). is_demo = 1 marks made-up demo details.
CREATE TABLE counsellor_profiles (
  counsellor_pk  INT UNSIGNED NOT NULL,
  gender         VARCHAR(10)  NULL,
  phone          VARCHAR(30)  NULL,
  designation    VARCHAR(80)  NULL,
  qualification  VARCHAR(120) NULL,
  office         VARCHAR(80)  NULL,
  languages      VARCHAR(120) NULL,
  about          VARCHAR(500) NULL,
  is_demo        TINYINT      NOT NULL DEFAULT 0,
  updated_at     DATETIME     NOT NULL,
  PRIMARY KEY (counsellor_pk),
  CONSTRAINT ck_cprof_demo CHECK (is_demo IN (0,1)),
  CONSTRAINT fk_cprof_counsellor FOREIGN KEY (counsellor_pk) REFERENCES counsellors (counsellor_pk) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Counsellor sign-in sessions (kept apart from the administrators' sessions). Only the SHA-256 hash of the cookie token is stored.
CREATE TABLE counsellor_sessions (
  token_hash     CHAR(64)     NOT NULL,
  counsellor_pk  INT UNSIGNED NOT NULL,
  created_at     DATETIME     NOT NULL,
  expires_at     DATETIME     NOT NULL,
  PRIMARY KEY (token_hash),
  CONSTRAINT fk_csess_counsellor FOREIGN KEY (counsellor_pk) REFERENCES counsellors (counsellor_pk) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE INDEX ix_csess_expires ON counsellor_sessions (expires_at);

-- The three follow-up sessions of a case. on_date = planned date (or the date it happened); next_on = new date after a missed session.
CREATE TABLE case_sessions (
  session_id  INT UNSIGNED NOT NULL AUTO_INCREMENT,
  case_pk     INT UNSIGNED NOT NULL,
  session_no  TINYINT      NOT NULL,
  status      VARCHAR(10)  NOT NULL DEFAULT 'scheduled',
  on_date     DATE         NULL,
  next_on     DATE         NULL,
  summary     VARCHAR(1000) NULL,
  updated_at  DATETIME     NOT NULL,
  PRIMARY KEY (session_id),
  CONSTRAINT uq_sessions_no UNIQUE (case_pk, session_no),
  CONSTRAINT ck_sessions_no CHECK (session_no BETWEEN 1 AND 3),
  CONSTRAINT ck_sessions_status CHECK (status IN ('scheduled','held','missed')),
  CONSTRAINT fk_sessions_case FOREIGN KEY (case_pk) REFERENCES interventions (case_pk) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
