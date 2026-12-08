"""Sends ONE test email through Brevo to check your key and sender. Usage (inside this folder, after filling in .env):
    python send_test_email.py someone@example.com
It reads BREVO_API_KEY, MAIL_FROM and MAIL_FROM_NAME from .env. It never prints the key."""
# HELPER SCRIPT (not part of the website). Use it to check that the Brevo key and the verified sender address work BEFORE the demo.
import os, sys
try:
    from dotenv import load_dotenv
    load_dotenv(".env")
except ImportError:
    pass
# Reuses the website's own settings loader and email sender, so the test behaves exactly like the real site.
from app.config import Config
from app.mailer import Mailer, MailError
# Needs exactly one argument: the address to send the test to.
if len(sys.argv) != 2 or "@" not in sys.argv[1]:
    sys.exit("Usage: python send_test_email.py someone@example.com")
# Build the sender from BREVO_API_KEY, MAIL_FROM and MAIL_FROM_NAME in the .env file (the key is never printed).
m = Mailer(Config())
# Stop with a clear message if the key or the sender address is missing.
if not m.configured:
    sys.exit("BREVO_API_KEY or MAIL_FROM is empty. Check your .env file.")
try:
    # Send one short test email. If it arrives (check spam too), the real study-plan emails will work as well.
    m.send(sys.argv[1], "", "Test from Student Dropout Prediction", "This is a test email. If you can read it, sending works.")
    print("Sent. Check the inbox (and the spam folder).")
except MailError as e:
    sys.exit(f"Failed: {e}")
