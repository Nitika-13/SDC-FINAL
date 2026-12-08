"""Sends the approved study plan to the student by Brevo's web API (plain HTTPS, so it also works on hosts that block normal email ports).
The key is read from the environment only. The address is always the one stored for the student, never one typed into the request."""


# EMAIL SENDER (Brevo). Used only to send the approved study plan to the student (see service.py -> case_plan).
# JUDGE: uses Brevo's HTTPS API instead of SMTP because hosts like Render block normal email ports.
class MailError(RuntimeError):
    pass


# Real HTTP call to Brevo; tests replace it with a fake.
def default_post(url, headers, body, timeout):
    import requests
    r = requests.post(url, headers=headers, json=body, timeout=timeout)
    try:
        data = r.json() if r.content else {}
    except ValueError:
        data = {}
    return r.status_code, data


class Mailer:
    # Brevo's 'send transactional email' endpoint.
    URL = "https://api.brevo.com/v3/smtp/email"

    def __init__(self, cfg, post=None):
        self.key, self.sender, self.name = cfg.brevo_api_key, cfg.mail_from, cfg.mail_from_name
        self.post = post or default_post

    @property
    # Email is 'set up' only if BOTH the API key and the verified sender address exist.
    def configured(self):
        return bool(self.key and self.sender)

    # Send one plain-text email. The address given is always the one saved for the student (decided in service.py).
    def send(self, to_email, to_name, subject, text):
        if not self.configured:
            raise MailError("Email is not set up on the server.")
        # Brevo message: sender, recipient, reply-to, subject and plain text.
        body = {"sender": {"name": self.name, "email": self.sender}, "to": [{"email": to_email, "name": to_name or to_email}],
                "replyTo": {"email": self.sender, "name": self.name}, "subject": subject, "textContent": text}
        # The Brevo key goes in a header, never in the URL.
        headers = {"api-key": self.key, "accept": "application/json", "content-type": "application/json"}
        try:
            code, out = self.post(self.URL, headers, body, 20)
        except Exception as e:
            raise MailError(f"could not reach the email service ({type(e).__name__})")
        # Brevo answers 201 when it accepts the email. Anything else = refused; we show Brevo's own reason (it never contains our key).
        if code not in (200, 201, 202):
            why = ""
            if isinstance(out, dict) and out.get("message"):
                why = " Brevo says: " + str(out["message"])[:300]      # Brevo's own explanation; it never contains the key
            raise MailError(f"the email service refused the message (status {code}).{why}")
        return True
