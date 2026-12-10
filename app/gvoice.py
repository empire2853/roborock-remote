"""Texting through Google Voice.

Google Voice forwards each text to Gmail. Replying to that email makes Google Voice
send the reply back as a text. This module finds new forwarded texts, checks the
sender is allowed, and replies.
"""

from __future__ import annotations

import base64
import logging
import re
from dataclasses import dataclass
from email.mime.text import MIMEText
from email.utils import parseaddr

from .config import Settings, _digits

_LOGGER = logging.getLogger(__name__)

GV_DOMAIN = "txt.voice.google.com"
SEARCH_QUERY = f"is:unread from:{GV_DOMAIN} newer_than:1d"
DONE_LABEL = "robot-handled"

# Lines Google Voice adds around the actual text.
_FOOTER_MARKERS = (
    "to respond to this text message",
    "your account",
    "help center",
    "help forum",
    "voice.google.com",
    "this email was sent to",
    "google llc",
    "you are receiving this",
)


@dataclass
class IncomingText:
    message_id: str
    thread_id: str
    reply_to: str  # the @txt.voice.google.com address to reply to
    rfc_message_id: str  # Message-ID header, for threading the reply
    subject: str
    sender_numbers: set[str]  # 10-digit numbers seen in the From header / subject
    body: str
    authenticated: bool = False  # Gmail confirmed the email really came from Google Voice


def extract_numbers(*texts: str) -> set[str]:
    """All phone numbers (as last-10-digits) found in the given strings."""
    found: set[str] = set()
    for text in texts:
        for match in re.findall(r"(?<!\d)(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)", text):
            digits = _digits(match)
            if len(digits) == 10:
                found.add(digits)
    return found


def extract_body(plain_text: str) -> str:
    """The text message itself, without Google Voice's footer."""
    lines: list[str] = []
    for raw in plain_text.replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        lowered = line.lower()
        # A line that is only a link (Google Voice puts <https://voice.google.com> above the text): skip it.
        if re.fullmatch(r"[<\[]https?://\S+[>\]]\.?", line):
            continue
        if any(marker in lowered for marker in _FOOTER_MARKERS) or line.startswith(">"):
            break
        lines.append(line)
    return " ".join(line for line in lines if line).strip()


def is_allowed(text: IncomingText, settings: Settings) -> bool:
    return text.authenticated and bool(text.sender_numbers & settings.allowed_numbers)


def _header(headers: list[dict], name: str) -> str:
    for h in headers:
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "")
    return ""


def _plain_part(payload: dict) -> str:
    """Find the text/plain body in a Gmail API message payload."""
    if payload.get("mimeType") == "text/plain" and payload.get("body", {}).get("data"):
        return base64.urlsafe_b64decode(payload["body"]["data"]).decode("utf-8", "replace")
    for part in payload.get("parts", []) or []:
        text = _plain_part(part)
        if text:
            return text
    if payload.get("mimeType") == "text/html" and payload.get("body", {}).get("data"):
        html = base64.urlsafe_b64decode(payload["body"]["data"]).decode("utf-8", "replace")
        return re.sub(r"<[^>]+>", "\n", html)
    return ""


def parse_gmail_message(msg: dict) -> IncomingText | None:
    headers = msg.get("payload", {}).get("headers", [])
    from_header = _header(headers, "From")
    _, address = parseaddr(from_header)
    if not address.lower().endswith("@" + GV_DOMAIN):
        return None
    subject = _header(headers, "Subject")
    return IncomingText(
        message_id=msg["id"],
        thread_id=msg.get("threadId", ""),
        reply_to=address,
        rfc_message_id=_header(headers, "Message-ID") or _header(headers, "Message-Id"),
        subject=subject,
        # The From header looks like "(917) 555-1234 <1YOURGV.1SENDER.xyz@txt.voice.google.com>".
        # Every number in it (and in the subject) is collected; only the sender's will be on the allow list.
        sender_numbers=extract_numbers(from_header, subject),
        body=extract_body(_plain_part(msg.get("payload", {}))),
        authenticated=_passed_auth(_header(headers, "Authentication-Results")),
    )


def _passed_auth(results: str) -> bool:
    """True if Gmail verified the email really came from Google Voice (not a forged From address)."""
    r = results.lower()
    return ("dkim=pass" in r or "spf=pass" in r) and "google.com" in r


class GmailClient:
    """Minimal Gmail API client using a stored refresh token."""

    SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]

    def __init__(self, settings: Settings) -> None:
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        creds = Credentials(
            token=None,
            refresh_token=settings.gmail_refresh_token,
            client_id=settings.gmail_client_id,
            client_secret=settings.gmail_client_secret,
            token_uri="https://oauth2.googleapis.com/token",
            scopes=self.SCOPES,
        )
        self._settings = settings
        self._api = build("gmail", "v1", credentials=creds, cache_discovery=False)
        self._label_id: str | None = None

    def watch(self) -> dict:
        """Ask Gmail to notify our Pub/Sub topic about new mail. Must be renewed at least weekly."""
        # Watch the whole mailbox (not just the inbox), so a Gmail filter can move the texts out of the inbox.
        body = {"topicName": self._settings.gmail_pubsub_topic}
        return self._api.users().watch(userId="me", body=body).execute()

    def new_texts(self) -> list[dict]:
        resp = self._api.users().messages().list(userId="me", q=SEARCH_QUERY, maxResults=20).execute()
        messages = []
        for ref in resp.get("messages", []) or []:
            messages.append(self._api.users().messages().get(userId="me", id=ref["id"], format="full").execute())
        messages.sort(key=lambda m: int(m.get("internalDate", "0")))  # oldest first
        return messages

    def _done_label(self) -> str:
        if self._label_id:
            return self._label_id
        labels = self._api.users().labels().list(userId="me").execute().get("labels", [])
        for label in labels:
            if label["name"] == DONE_LABEL:
                self._label_id = label["id"]
                return self._label_id
        created = self._api.users().labels().create(userId="me", body={"name": DONE_LABEL}).execute()
        self._label_id = created["id"]
        return self._label_id

    def mark_handled(self, message_id: str) -> None:
        self._api.users().messages().modify(
            userId="me", id=message_id, body={"removeLabelIds": ["UNREAD"], "addLabelIds": [self._done_label()]}
        ).execute()

    def reply(self, text: IncomingText, reply_body: str) -> None:
        mime = MIMEText(reply_body, "plain", "utf-8")
        mime["To"] = text.reply_to
        mime["Subject"] = text.subject if text.subject.lower().startswith("re:") else f"Re: {text.subject}"
        if text.rfc_message_id:
            mime["In-Reply-To"] = text.rfc_message_id
            mime["References"] = text.rfc_message_id
        raw = base64.urlsafe_b64encode(mime.as_bytes()).decode()
        self._api.users().messages().send(userId="me", body={"raw": raw, "threadId": text.thread_id}).execute()
