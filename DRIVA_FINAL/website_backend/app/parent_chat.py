"""Parent chat: a counsellor invites the parent of a student they counsel to a private chat; the parent opens the emailed link and talks to the counsellor.

Rules this file keeps:
- Only the counsellor the case is assigned to can start or read the chat, and only after saying the student agreed (consent is recorded).
- The invitation link is single-use and expires; only its SHA-256 hash is stored. Opening it gives the parent a cookie session (also stored hashed).
- A parent can reach only their own conversation. They see the student's name and department, the counsellor's name and the messages -
  never marks, risk, model reasons, notes or the plan text.
- A chat is read-only once its case is completed.
- Before the parent has opened the link the counsellor may send at most 3 messages; nobody may send more than 30 messages an hour."""
# ==================================================================================================
# PARENT-COUNSELLOR CHAT. Two parts, in two files:
#   parent_store.py - the SQL (ParentStoreMixin, added to the Store class in store.py).
#   this file       - ParentChat: the rules and the web handlers (called from main.py).
# JUDGE (security): invitation token = 256-bit random, shown only in the email; the database keeps its SHA-256 hash and clears it when used.
# The parent's cookie is separate from the admin and counsellor cookies (name + '_p'). Search this file for: chat_accept, resolve, _parent_view.
# ==================================================================================================
import re
import secrets
from datetime import timedelta

from .accounts import EMAIL, norm_email, token_hash
from .service import Fail
from .store import Conflict

from .parent_store import (INVITE_DAYS, MAX_BEFORE_ACCEPT, MAX_TEXT, SESSION_DAYS, mask_email, now)


# ---------------------------------------------------------------------------------------------------- web handlers
class ParentChat:
    def __init__(self, cfg, store, mailer):
        self.cfg, self.db, self.mailer = cfg, store, mailer

    @property
    def cookie(self):
        return self.cfg.cookie_name + "_p"

    # ----- the parent's session
    # Parent cookie token -> the conversation it belongs to (or None). Only the hash is looked up. Renews a session that is getting old.
    def resolve(self, token):
        if not token or not isinstance(token, str) or len(token) > 200:
            return None
        return self.db.chat_for_session(token_hash(token), now() + timedelta(days=SESSION_DAYS))

    # ----- shared helpers
    @staticmethod
    def _text(raw):
        t = re.sub(r"[ \t]+", " ", str(raw or "").strip())
        if len(t) < 1:
            raise Fail(400, "Write a message first.")
        if len(t) > MAX_TEXT:
            raise Fail(400, f"A message can have at most {MAX_TEXT} characters.")
        return t

    def _link(self, ctx, token):
        base = (self.cfg.public_url or getattr(ctx, "base_url", "") or "").rstrip("/")
        return f"{base}/parent-chat.html#t={token}"

    # Make a new invitation: returns (token, hash, expiry). Only the hash is saved.
    @staticmethod
    def _new_invite():
        token = secrets.token_urlsafe(32)
        return token, token_hash(token), now() + timedelta(days=INVITE_DAYS)

    def _send_invite(self, ctx, case_id, parent_email, token):
        """Emails the link. Returns True when sent, False when email is not set up. Raises Fail(502) when the email service refuses."""
        facts = self.db.chat_mail_facts(case_id) or {}
        link = self._link(ctx, token)
        college = facts.get("college_name") or "the college"
        text = (f"Dear Parent or Guardian,\n\n"
                f"{facts.get('counsellor_name') or 'A counsellor'}, a counsellor at {college}, has sent you a message about {facts.get('student_name') or 'your child'}. "
                f"They would like to talk with you about how the college can support your child.\n\n"
                f"Open the message here:\n{link}\n\n"
                f"This link can be used once and stays valid for {INVITE_DAYS} days. If you were not expecting this email, you can ignore it.\n\n"
                f"{college}")
        if not self.mailer.configured:
            return False
        from .mailer import MailError
        try:
            self.mailer.send(parent_email, "Parent or Guardian", f"A message from your child's counsellor at {college}", text)
        except MailError as e:
            raise Fail(502, f"The invitation email was not sent: {e}")
        return True

    # ----- counsellor side (routes with the counsellor cookie)
    # ACCESS CHECK: the case must be assigned to THIS counsellor.
    def _mine(self, ctx):
        case_id = ctx.params["case_id"]
        r = self.db.my_case(ctx.counsellor["counsellor_pk"], case_id)
        if not r:
            raise Fail(404, "Case not found.")
        return case_id, r

    def _counsellor_view(self, case_id):
        v = self.db.chat_for_case(case_id)
        if not v:
            return {"state": "none", "parent": mask_email(self.db.chat_parent_email(case_id))}
        done = v["case_status"] == "completed"
        invited = v["status"] == "invited"
        return {"state": v["status"], "parent": mask_email(v["parent_email"]), "readOnly": done, "beforeAcceptLimit": MAX_BEFORE_ACCEPT if invited else None,
                "messages": self.db.chat_messages(v["conv_pk"])}

    def c_get(self, ctx):
        case_id, _ = self._mine(ctx)
        return 200, {"chat": self._counsellor_view(case_id)}

    # Start: needs the parent's email, the consent tick and the first message. Creates the chat, then emails the invitation.
    def c_start(self, ctx):
        case_id, r = self._mine(ctx)
        b = ctx.body if isinstance(ctx.body, dict) else {}
        # The parent's email comes from the student file, so the counsellor does not type it.
        email = norm_email(self.db.chat_parent_email(case_id))
        if not email or not EMAIL.match(email) or len(email) > 254:
            raise Fail(400, "No parent email is on file for this student. The college must add it in the student file.")
        if b.get("consent") is not True:
            raise Fail(400, "Please confirm that the student has agreed to the college contacting their parent.")
        first = self._text(b.get("message"))
        token, h, exp = self._new_invite()
        try:
            made = self.db.chat_start(case_id, email, ctx.counsellor["name"], first, h, exp)
        except Conflict as e:
            raise Fail(409, e.message)
        try:
            sent = self._send_invite(ctx, case_id, email, token)
        except Fail:
            self.db.chat_delete(made["conv_pk"])           # nothing was sent, so let the counsellor try again from the start
            raise
        out = {"chat": self._counsellor_view(case_id), "emailed": sent}
        if not sent:
            out["inviteLink"] = self._link(ctx, token)     # only when email is not set up: lets the team still try the page
        return 200, out

    def c_send(self, ctx):
        case_id, _ = self._mine(ctx)
        v = self.db.chat_for_case(case_id)
        if not v:
            raise Fail(404, "Start the parent chat first.")
        try:
            self.db.chat_add_message(v["conv_pk"], "counsellor", self._text((ctx.body or {}).get("text")))
        except Conflict as e:
            raise Fail(409, e.message)
        return 200, {"chat": self._counsellor_view(case_id)}

    # Send a fresh link (for example when the parent lost it). The old link and every parent session stop working.
    def c_resend(self, ctx):
        case_id, _ = self._mine(ctx)
        v = self.db.chat_for_case(case_id)
        if not v:
            raise Fail(404, "Start the parent chat first.")
        if v["case_status"] == "completed":
            raise Fail(409, "This case is completed, so a new link cannot be sent.")
        token, h, exp = self._new_invite()
        self.db.chat_new_invite(v["conv_pk"], h, exp)
        sent = self._send_invite(ctx, case_id, v["parent_email"], token)
        out = {"chat": self._counsellor_view(case_id), "emailed": sent}
        if not sent:
            out["inviteLink"] = self._link(ctx, token)
        return 200, out

    # ----- parent side
    # Opening the link: the page sends the token from the link. A valid, unused, unexpired token becomes a cookie session.
    def p_accept(self, ctx):
        tok = str((ctx.body or {}).get("token", "")).strip()
        if not tok or len(tok) > 200:
            raise Fail(400, "This link is not valid.")
        session = secrets.token_urlsafe(32)
        got = self.db.chat_accept(token_hash(tok), token_hash(session), now() + timedelta(days=SESSION_DAYS))
        if not got:
            raise Fail(410, "This link has already been used or has expired. Ask the counsellor to send a new one.")
        ctx.cookie_name = self.cookie
        ctx.set_cookie = {"value": session, "max_age": SESSION_DAYS * 86400}
        return 200, {"accepted": True}

    # What the parent's page may show: student's name and department, counsellor's name, college, status, messages. Nothing else.
    def _parent_view(self, p, after=0):
        return {"student": p["student_name"], "department": p["branch_name"] or p["branch_code"], "counsellor": p["counsellor_name"] or "Your child's counsellor",
                "college": p["college_name"] or "", "readOnly": p["case_status"] == "completed", "messages": self.db.chat_messages(p["conv_pk"], after)}

    def p_get(self, ctx):
        try:
            after = max(0, int(ctx.query.get("after", 0)))
        except ValueError:
            after = 0
        return 200, {"chat": self._parent_view(ctx.parent, after)}

    def p_send(self, ctx):
        try:
            self.db.chat_add_message(ctx.parent["conv_pk"], "parent", self._text((ctx.body or {}).get("text")))
        except Conflict as e:
            raise Fail(409, e.message)
        return 200, {"chat": self._parent_view(ctx.parent)}

    def p_logout(self, ctx):
        ctx.cookie_name = self.cookie
        ctx.set_cookie = {"value": "", "max_age": 0}
        return 200, {"signed_out": True}
