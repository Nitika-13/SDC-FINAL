"""Database methods for the parent chat (conversations, parent sessions, messages). Added to the Store class as a mixin, like counsellor_store.py.
Sign-in lookups (the invitation and the parent's cookie) look across colleges because the parent has no college yet; everything else is limited
to the current college."""
# ==================================================================================================
# SQL OF THE PARENT CHAT (tables parent_conversations, parent_sessions, parent_messages). The rules and web handlers are in parent_chat.py.
# JUDGE (security): only SHA-256 hashes of the invitation token and of the parent's cookie token are stored. The invitation is used up
# with one UPDATE that only succeeds while the hash is still present, so it works exactly once even if the link is clicked twice at once.
# ==================================================================================================
from datetime import datetime, timedelta, timezone

from .store import Conflict, today_text
from .util import to_dt, ts as ts_text

INVITE_DAYS = 7              # an invitation link works for 7 days and only once
SESSION_DAYS = 7             # a parent's sign-in on one device lasts 7 days (renewed when used)
MAX_TEXT = 1000              # longest message
MAX_PER_HOUR = 30            # messages one person may send per hour
MAX_BEFORE_ACCEPT = 3        # counsellor messages allowed before the parent opens the link
MAX_SHOWN = 300              # newest messages sent to the screen


def now():
    return datetime.now(timezone.utc)


# Hide most of an email address on the counsellor's screen: rahul@gmail.com -> r***@gmail.com
def mask_email(e):
    name, _, dom = (e or "").partition("@")
    return (name[:1] + "***@" + dom) if dom else ""


class ParentStoreMixin:
    # The conversation of a case (this college only), or None. Joined with the case and student so one query gives the screen what it needs.
    def chat_for_case(self, case_code):
        with self._tx() as t:
            r = t.one("SELECT v.conv_pk, v.parent_email, v.status, v.accepted_at, v.consent_on, i.case_pk, i.status AS case_status "
                      "FROM parent_conversations v JOIN interventions i ON i.case_pk=v.case_pk "
                      "WHERE v.college_id=%s AND i.college_id=%s AND i.case_code=%s", (self.cid, self.cid, case_code))
        return r

    # The parent email on file for the student of a case (from the student file), or None.
    def chat_parent_email(self, case_code):
        with self._tx() as t:
            r = t.one("SELECT p.parent_email FROM interventions i JOIN student_parents p ON p.student_pk=i.student_pk "
                      "WHERE i.college_id=%s AND i.case_code=%s", (self.cid, case_code))
        return r["parent_email"] if r else None

    # Start a conversation for a case with the counsellor's first message. The case must still be open. One conversation per case.
    def chat_start(self, case_code, parent_email, consent_by, first_text, invite_hash, invite_expires):
        cid, stamp = self.cid, ts_text()
        with self.atomic() as t:
            c = t.one("SELECT i.case_pk, i.status, s.name FROM interventions i JOIN students s ON s.student_pk=i.student_pk "
                      "WHERE i.college_id=%s AND i.case_code=%s", (cid, case_code))
            if not c:
                raise Conflict("Case not found.")
            if c["status"] == "completed":
                raise Conflict("This case is completed, so a parent chat cannot be started.")
            if t.one("SELECT 1 AS x FROM parent_conversations WHERE case_pk=%s", (c["case_pk"],)):
                raise Conflict("A parent chat already exists for this case.")
            _, conv = t.x("INSERT INTO parent_conversations (college_id, case_pk, parent_email, status, consent_by, consent_on, invite_hash, invite_expires, "
                          "created_at, updated_at) VALUES (%s,%s,%s,'invited',%s,%s,%s,%s,%s,%s)",
                          (cid, c["case_pk"], parent_email, consent_by[:120], today_text(), invite_hash, ts_text(invite_expires), stamp, stamp))
            t.x("INSERT INTO parent_messages (conv_pk, sender, body, sent_at) VALUES (%s,'counsellor',%s,%s)", (conv, first_text, stamp))
            self._event(t, c["case_pk"], "Parent chat started", f"{consent_by} invited the parent to chat. The student's agreement was recorded.", today_text())
            return {"conv_pk": conv, "student_name": c["name"]}

    # Remove a conversation (used when the invitation email could not be sent, so the counsellor can try again).
    def chat_delete(self, conv_pk):
        with self.atomic() as t:
            t.x("DELETE FROM parent_conversations WHERE conv_pk=%s AND college_id=%s", (conv_pk, self.cid))

    # New invitation link: replaces the old one and signs the parent out everywhere (revocation).
    def chat_new_invite(self, conv_pk, invite_hash, invite_expires):
        with self.atomic() as t:
            n, _ = t.x("UPDATE parent_conversations SET invite_hash=%s, invite_expires=%s, updated_at=%s WHERE conv_pk=%s AND college_id=%s",
                       (invite_hash, ts_text(invite_expires), ts_text(), conv_pk, self.cid))
            if not n:
                raise Conflict("Parent chat not found.")
            t.x("DELETE FROM parent_sessions WHERE conv_pk=%s", (conv_pk,))

    # ACCEPT: look the invitation up by its hash (across colleges - the parent has no college yet), check it is unused and not expired,
    # use it up, and create the parent's session. Returns the conversation's college id, or None when the link is not valid.
    def chat_accept(self, invite_hash, session_hash, session_expires):
        stamp = ts_text()
        with self.atomic() as t:
            r = t.one("SELECT conv_pk, college_id, invite_expires FROM parent_conversations WHERE invite_hash=%s", (invite_hash,))
            if not r or to_dt(r["invite_expires"]) <= to_dt(stamp):
                return None
            # Single use: the UPDATE only succeeds while the hash is still there, so two clicks at once cannot both win.
            n, _ = t.x("UPDATE parent_conversations SET invite_hash=NULL, invite_expires=NULL, status='active', "
                       "accepted_at=COALESCE(accepted_at, %s), updated_at=%s WHERE conv_pk=%s AND invite_hash=%s", (stamp, stamp, r["conv_pk"], invite_hash))
            if not n:
                return None
            t.x("DELETE FROM parent_sessions WHERE expires_at < %s", (stamp,))
            t.x("INSERT INTO parent_sessions (token_hash, conv_pk, created_at, expires_at) VALUES (%s,%s,%s,%s)",
                (session_hash, r["conv_pk"], stamp, ts_text(session_expires)))
            return {"conv_pk": r["conv_pk"], "college_id": r["college_id"]}

    # Who is this parent session? Checks it exists and has not expired. Also gives the facts the parent page may show (and nothing else).
    def chat_for_session(self, token_hash_, renew_to=None):
        with self._tx() as t:
            r = t.one("SELECT s.expires_at, v.conv_pk, v.college_id, v.status, i.status AS case_status, st.name AS student_name, b.code AS branch_code, "
                      "b.name AS branch_name, c.name AS counsellor_name, o.name AS college_name "
                      "FROM parent_sessions s JOIN parent_conversations v ON v.conv_pk=s.conv_pk JOIN interventions i ON i.case_pk=v.case_pk "
                      "JOIN students st ON st.student_pk=i.student_pk JOIN sections sc ON sc.section_id=st.section_id JOIN branches b ON b.branch_id=sc.branch_id "
                      "LEFT JOIN counsellors c ON c.counsellor_pk=i.counsellor_pk LEFT JOIN colleges o ON o.college_id=v.college_id "
                      "WHERE s.token_hash=%s", (token_hash_,))
            if not r or to_dt(r["expires_at"]) <= to_dt(ts_text()):
                return None
            # Renew only when less than 6 days are left, so polling does not write to the database every few seconds.
            if renew_to is not None and to_dt(r["expires_at"]) < to_dt(ts_text(now() + timedelta(days=SESSION_DAYS - 1))):
                t.x("UPDATE parent_sessions SET expires_at=%s WHERE token_hash=%s", (ts_text(renew_to), token_hash_))
        return r

    # Messages of a conversation, oldest first (newest MAX_SHOWN). 'after' = only messages with a larger id (for polling).
    def chat_messages(self, conv_pk, after=0):
        with self._tx() as t:
            rows = t.q("SELECT message_id, sender, body, sent_at FROM parent_messages WHERE conv_pk=%s AND message_id>%s ORDER BY message_id DESC LIMIT %s",
                       (conv_pk, after, MAX_SHOWN))
        return [{"id": int(r["message_id"]), "from": r["sender"], "text": r["body"], "at": to_dt(r["sent_at"]).isoformat()} for r in reversed(rows)]

    # Add a message after checking the limits. Everything is checked and saved in one transaction.
    def chat_add_message(self, conv_pk, sender, body):
        stamp = ts_text()
        with self.atomic() as t:
            v = t.one("SELECT v.status, i.status AS case_status FROM parent_conversations v JOIN interventions i ON i.case_pk=v.case_pk "
                      "WHERE v.conv_pk=%s", (conv_pk,))
            if not v:
                raise Conflict("Parent chat not found.")
            if v["case_status"] == "completed":
                raise Conflict("This case is completed, so the chat can only be read.")
            hour_ago = ts_text(now() - timedelta(hours=1))
            if t.one("SELECT COUNT(*) AS n FROM parent_messages WHERE conv_pk=%s AND sender=%s AND sent_at>=%s", (conv_pk, sender, hour_ago))["n"] >= MAX_PER_HOUR:
                raise Conflict("You have sent many messages in the last hour. Please wait a little before sending more.")
            if sender == "counsellor" and v["status"] == "invited":
                if t.one("SELECT COUNT(*) AS n FROM parent_messages WHERE conv_pk=%s AND sender='counsellor'", (conv_pk,))["n"] >= MAX_BEFORE_ACCEPT:
                    raise Conflict(f"The parent has not opened the invitation yet. You can send {MAX_BEFORE_ACCEPT} messages before they do.")
            t.x("INSERT INTO parent_messages (conv_pk, sender, body, sent_at) VALUES (%s,%s,%s,%s)", (conv_pk, sender, body, stamp))
            t.x("UPDATE parent_conversations SET updated_at=%s WHERE conv_pk=%s", (stamp, conv_pk))

    # The details the invitation email needs: student's name, counsellor's name, college name.
    def chat_mail_facts(self, case_code):
        with self._tx() as t:
            return t.one("SELECT st.name AS student_name, c.name AS counsellor_name, o.name AS college_name FROM interventions i "
                         "JOIN students st ON st.student_pk=i.student_pk LEFT JOIN counsellors c ON c.counsellor_pk=i.counsellor_pk "
                         "LEFT JOIN colleges o ON o.college_id=i.college_id WHERE i.college_id=%s AND i.case_code=%s", (self.cid, case_code))


