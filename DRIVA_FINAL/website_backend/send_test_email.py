"""Sends ONE test email through Brevo to check your key and sender. Usage (inside this folder, after filling in .env):
    python send_test_email.py someone@example.com
It reads BREVO_API_KEY, MAIL_FROM and MAIL_FROM_NAME from .env. It never prints the key."""
import os, sys
try:
    from dotenv import load_dotenv
    load_dotenv(".env")
except ImportError:
    pass
from app.config import Config
from app.mailer import Mailer, MailError
if len(sys.argv) != 2 or "@" not in sys.argv[1]:
    sys.exit("Usage: python send_test_email.py someone@example.com")
m = Mailer(Config())
if not m.configured:
    sys.exit("BREVO_API_KEY or MAIL_FROM is empty. Check your .env file.")
try:
    m.send(sys.argv[1], "", "Test from Student Dropout Prediction", "This is a test email. If you can read it, sending works.")
    print("Sent. Check the inbox (and the spam folder).")
except MailError as e:
    sys.exit(f"Failed: {e}")
