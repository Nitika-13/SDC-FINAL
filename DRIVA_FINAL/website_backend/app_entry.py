"""Render start command:  uvicorn app_entry:app --host 0.0.0.0 --port $PORT"""
# START POINT OF THE WEBSITE BACKEND.
# Render runs:  uvicorn app_entry:app   -> this file builds the app by calling create_app() in app/main.py.
# Request path:  browser -> app/main.py (routes) -> app/service.py (rules) -> app/store.py (database).
from app.main import create_app

app = create_app()
