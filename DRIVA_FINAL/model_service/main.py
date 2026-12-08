"""main.py - FastAPI app.   Local:  python -m uvicorn main:app --reload"""
# ==================================================================================================
# MODEL SERVICE - web layer (this file)
# This is the SEPARATE small service (hosted on Render) that holds the machine-learning model.
# The main website (website_backend) calls POST /predict here with one student's data and gets back
# the dropout risk. Keeping the model in its own service means the website can be updated without
# touching the model, and the model can be tested alone (open /docs in a browser).
# File map of model_service:  main.py (web API) -> engine.py (prediction logic) -> model_bundle.joblib
# (the trained model) ; features.py + train_model.py are only used when TRAINING the model.
# ==================================================================================================
from typing import Literal, Optional
# FastAPI = the web framework. HTTPException lets us return proper error codes (e.g. 422).
from fastapi import FastAPI, HTTPException
# pydantic checks every incoming value (type and range) BEFORE our code runs, so bad data is rejected early.
from pydantic import BaseModel, Field, model_validator
# engine.py has the real prediction code; this file only receives requests and passes them on.
import engine

# Parent occupation, shown in /docs as a dropdown of names. Numbers 1-9 = NCO-2015 divisions
# (same 9 groups as ISCO-08, which the training data used). "Unknown" = not recorded.
# Maps a readable occupation name (what the user picks) to the group number 0-9 the model was trained on.
OCCUPATION_GROUPS = {
    "Unknown": 0,
    "Manager / senior official": 1,
    "Professional": 2,                          # e.g. doctor, teacher, engineer, lawyer
    "Technician / associate professional": 3,   # e.g. lab technician, nurse, junior engineer
    "Clerical worker": 4,                       # e.g. office clerk, data entry, cashier
    "Service or sales worker": 5,               # e.g. shopkeeper, cook, security guard
    "Skilled farmer / fishery worker": 6,
    "Craft or trades worker": 7,                # e.g. mason, tailor, electrician, carpenter
    "Machine operator / assembler": 8,          # e.g. factory operator, driver
    "Elementary / unskilled worker": 9,         # e.g. labourer, cleaner, helper
}
# A type that only allows the names above - anything else is rejected automatically with an error.
OccupationName = Literal[tuple(OCCUPATION_GROUPS)]

# The web application object. title/description/version show up on the /docs page.
app = FastAPI(title="Student Early-Warning API",
              description="Predicts Dropout / Enrolled / Graduate from admission, semester-1 and semester-2 data "
                          "(Logistic Regression, UCI 697, nested-CV validated).", version="2.0")


# One semester's result. Each field has a valid range (ge = greater or equal, le = less or equal),
# so impossible values like SGPA 14 or -3 subjects are refused.
class Semester(BaseModel):
    registered: int = Field(..., ge=0, le=40, description="Subjects registered")
    passed: int = Field(..., ge=0, le=40, description="Subjects passed")
    sgpa: float = Field(..., ge=0, le=10, description="SGPA on a 0-10 scale (0 if nothing was evaluated)")

    # Extra rule that runs after the fields are checked: you cannot pass more subjects than you registered for.
    @model_validator(mode="after")
    def passed_not_more_than_registered(self):
        if self.passed > self.registered:
            raise ValueError("passed cannot be greater than registered")
        return self


# One student, as sent by the website. Admission data is required; semester 1 / semester 2 are optional.
# Which of them are present decides the checkpoint: none = A (at admission), sem 1 = B, sem 1 + sem 2 = C.
class Student(BaseModel):
    previous_qualification_percent: float = Field(..., ge=0, le=100, description="12th / previous qualification %")
    admission_percent: Optional[float] = Field(None, ge=0, le=100, description="Admission score %, leave out if unknown")
    hostel: int = Field(..., ge=0, le=1, description="1 = studying away from home / hostel")
    first_generation: int = Field(..., ge=0, le=1, description="1 = neither parent attended higher education")
    scholarship: int = Field(..., ge=0, le=1)
    fee_dues: int = Field(0, ge=0, le=1, description="1 = fees pending (used from semester 1 onwards)")
    semester1: Optional[Semester] = Field(None, description="Leave out at admission time (checkpoint A)")
    semester2: Optional[Semester] = Field(None, description="Add after semester 2 (checkpoint C)")
    # The v2 model added these extra fields. They are all optional, so older callers still work.
    # ---- new in v2 (all optional; leave out if unknown) ----
    age_at_enrollment: Optional[int] = Field(None, ge=14, le=80, description="Age in years at admission")
    gender: Optional[Literal["male", "female"]] = Field(None, description="Leave out if not recorded")
    special_needs: Optional[int] = Field(None, ge=0, le=1, description="1 = has a recorded special educational need")
    international: Optional[int] = Field(None, ge=0, le=1, description="1 = not a national of the country (usually 0 in India)")
    mother_occupation: Optional[OccupationName] = Field(None, description="Mother's main occupation (broad group). Leave out or choose Unknown if not recorded")
    father_occupation: Optional[OccupationName] = Field(None, description="Father's main occupation (broad group). Leave out or choose Unknown if not recorded")

    # Example JSON shown on the /docs page so a tester can click 'Try it out' with ready sample data.
    model_config = {"json_schema_extra": {"example": {
        "previous_qualification_percent": 72, "admission_percent": 68, "hostel": 1, "first_generation": 1,
        "scholarship": 0, "fee_dues": 1,
        "age_at_enrollment": 19, "gender": "female", "special_needs": 0, "international": 0,
        "mother_occupation": "Elementary / unskilled worker", "father_occupation": "Craft or trades worker",
        "semester1": {"registered": 6, "passed": 3, "sgpa": 5.5},
        "semester2": {"registered": 6, "passed": 2, "sgpa": 4.8}}}}


# Home route: just tells you the API is alive.
@app.get("/")
def root():
    return {"message": "Student Early-Warning API is running. Open /docs to test.", "endpoints": ["/health", "/predict", "/docs"]}


# Returns the allowed occupation names (used for a dropdown in a frontend).
@app.get("/occupations")
def occupations():
    """The allowed occupation names (handy for a frontend dropdown)."""
    return list(OCCUPATION_GROUPS)


# Health check. Render pings this to see the service is up; it also shows which checkpoints (A, B, C) were loaded.
@app.get("/health")
def health():
    return {"status": "ok", "checkpoints_loaded": list(engine.BUNDLE["models"])}


# THE MAIN ENDPOINT. Flow: website sends student JSON -> pydantic validates it -> we convert occupation
# names to group numbers -> engine.predict() returns risk, flag and top-3 reasons -> sent back as JSON.
@app.post("/predict")
def predict(student: Student):
    try:
        d = student.model_dump()
        # Replace the occupation NAME with its group NUMBER (unknown -> 0), because the model only understands numbers.
        for who in ("mother", "father"):      # occupation name -> group number the model was trained on
            d[f"{who}_occupation_group"] = OCCUPATION_GROUPS.get(d.pop(f"{who}_occupation"), 0)
        return engine.predict(d)
    # engine raises ValueError for inconsistent input (e.g. semester 2 without semester 1) -> return HTTP 422 'unprocessable'.
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
