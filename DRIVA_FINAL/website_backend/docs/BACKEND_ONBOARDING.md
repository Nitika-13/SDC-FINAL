# DRIVA – Backend notes for login and college setup

The frontend is ready. This file lists what the backend must provide.
All requests send the session cookie (`credentials: "include"`). Nothing is stored in the browser.

## Page flow

1. **First page** (`DRIVA/index.html`) has two buttons: **Sign in** and **Sign up**.
2. **Sign up:** asks for email, password and confirm password. It calls `POST /api/auth/signup`, then goes to `early-warning-console/setup.html`.
3. **Setup page:** collects the college form, the student file and the counsellor file. It sends them to `POST /api/onboarding`, then goes to the dashboard.
4. **Sign in:** asks for email and password. It calls `POST /api/auth/login`, then goes straight to `early-warning-console/index.html`. The setup form is never shown again.
5. **Setup page and dashboard:** both ask `GET /api/auth/me` and send anyone who isn't logged in back to the first page.

## Endpoints

| Method | Path | Body | Success reply | Notes |
|---|---|---|---|---|
| POST | `/api/auth/signup` | `{email, password}` | 201 + session cookie | 409 `{message}` if the email already has an account. Hash the password (e.g. bcrypt) |
| POST | `/api/auth/login` | `{email, password}` | 200 + session cookie | 401 on wrong email or password |
| GET | `/api/auth/me` | – | 200 `{email, onboarded}` | 401 if not logged in |
| POST | `/api/onboarding` | see below | 200 | Saves everything, then sets `onboarded = true` |

Error replies: any non-2xx with `{message:"..."}`. The message is shown to the user.

**Preview mode:** `PREVIEW: true` is currently switched on in three files (`DRIVA/index.html`, `setup.html` and the dashboard's `index.html`). It skips every backend call so the pages can be clicked through without a server. Set all three to `false` once the backend is running.

## POST /api/onboarding

The frontend has already checked everything. **The backend must check it again**, because a browser can be bypassed.

```json
{
  "college": {
    "name": "Sunrise Institute of Technology",
    "academicYear": "2026-27",
    "startTime": "09:30", "endTime": "16:30",
    "workingDays": ["Mon","Tue","Wed","Thu","Fri"],
    "branches": [ {"code":"CSE","name":"Computer Science and Engineering","sections":["A","B"]} ]
  },
  "students": [
    {"id":"S0001","name":"Rahul","email":"s0001@demo.example","branch":"CSE","section":"A",
     "age":18,"gender":"male","hostel":1,"firstGen":0,"scholarship":1,"fee":"Paid",
     "prevQ":85,"adm":90,
     "sems":[{"semester":1,"registered":8,"passed":7,"sgpa":7.4},
             {"semester":2,"registered":8,"passed":8,"sgpa":7.9}]}
  ],
  "counsellors": [
    {"id":"C001","name":"Prof. Nisha Verma","email":"nisha@college.edu","dept":"CSE","max":15,"cur":0,
     "days":"Mon-Fri","workingDays":["Mon","Tue","Wed","Thu","Fri"],"hours":"10:00-16:00",
     "status":"Active","avail":"Mon-Fri 10:00-16:00"}
  ]
}
```

- **Students** use the same shape as the dashboard's existing `data.json` (`id, name, email, branch, section, age, gender, hostel, firstGen, scholarship, fee, prevQ, adm, sems`). No prediction fields are sent.
- **Counsellors** keep the existing fields `id, name, dept, max, cur, avail`. The new fields are `email, days, workingDays, hours, status`. `avail` is built from days and hours, so the existing dashboard code keeps working.

### What the backend should do

1. Get the admin and their college from the session. Never take the college ID from the request body.
2. If this college is already onboarded, reply 409 and do not create duplicates.
3. Validate everything again.
4. Save the college, students and counsellors in **one database transaction**. Link every record to this college.
5. Set `onboarded = true` only after the transaction commits.
6. If anything fails, roll back, leave `onboarded = false`, and reply with an error.

### Validation errors

Reply 400 in this format, and the page shows each error under the right section:

```json
{"errors":[
  {"section":"students","row":5,"column":"email","message":"Email already registered to another college."},
  {"section":"counsellors","row":2,"column":"dept","message":"..."},
  {"section":"college","message":"..."}
]}
```

`row` is the Excel row number, where the header is row 1 and the first data row is row 2.

## ML model

The page does **not** build model inputs or invent missing values. The backend should:

- map the saved student fields to the model's features using your **existing preprocessing pipeline**
- keep website-only fields (name, email, section, the `sems` structure) out of the model input unless the model needs them
- report any feature the model needs that isn't in the student file, rather than filling it with a made-up value

## Demo data

After login, the dashboard should load the logged-in college's own data from the backend instead of the bundled `data.json` / "Demo Engineering College". Keep `data.json` as a development fixture only.
