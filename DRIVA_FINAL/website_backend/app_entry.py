"""Render start command:  uvicorn app_entry:app --host 0.0.0.0 --port $PORT"""
from app.main import create_app

app = create_app()
