"""Sends the approved study plan to the student by Brevo's web API (plain HTTPS, so it also works on hosts that block normal email ports).
The key is read from the environment only. The address is always the one stored for the student, never one typed into the request."""


class MailError(RuntimeError):
    pass


def default_post(url, headers, body, timeout):
    import requests
    r = requests.post(url, headers=headers, json=body, timeout=timeout)
    try:
        data = r.json() if r.content else {}
    except ValueError:
        data = {}
    return r.status_code, data


class Mailer:
    URL = "https://api.brevo.com/v3/smtp/email"

    def __init__(self, cfg, post=None):
        self.key, self.sender, self.name = cfg.brevo_api_key, cfg.mail_from, cfg.mail_from_name
        self.post = post or default_post

    @property
    def configured(self):
        return bool(self.key and self.sender)

    def send(self, to_email, to_name, subject, text):
        if not self.configured:
            raise MailError("Email is not set up on the server.")
        body = {"sender": {"name": self.name, "email": self.sender}, "to": [{"email": to_email, "name": to_name or to_email}],
                "replyTo": {"email": self.sender, "name": self.name}, "subject": subject, "textContent": text}
        headers = {"api-key": self.key, "accept": "application/json", "content-type": "application/json"}
        try:
            code, out = self.post(self.URL, headers, body, 20)
        except Exception as e:
            raise MailError(f"could not reach the email service ({type(e).__name__})")
        if code not in (200, 201, 202):
            why = ""
            if isinstance(out, dict) and out.get("message"):
                why = " Brevo says: " + str(out["message"])[:300]      # Brevo's own explanation; it never contains the key
            raise MailError(f"the email service refused the message (status {code}).{why}")
        return True
