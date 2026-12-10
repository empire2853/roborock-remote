import base64

from app.config import Settings
from app.gvoice import extract_body, extract_numbers, is_allowed, parse_gmail_message

GV_BODY = """clean kitchen

To respond to this text message, reply to this email or visit Google Voice.

YOUR ACCOUNT <https://voice.google.com> HELP CENTER <https://support.google.com/voice#topic=1707989> HELP FORUM
"""


def b64(text):
    return base64.urlsafe_b64encode(text.encode()).decode()


def gmail_message(from_header, body=GV_BODY, auth="mx.google.com; dkim=pass header.i=@google.com; spf=pass smtp.mailfrom=txt.voice.google.com"):
    return {
        "id": "m1",
        "threadId": "t1",
        "internalDate": "0",
        "payload": {
            "mimeType": "multipart/alternative",
            "headers": [
                {"name": "From", "value": from_header},
                {"name": "Subject", "value": "New text message from (917) 555-1234"},
                {"name": "Message-ID", "value": "<abc@google.com>"},
                {"name": "Authentication-Results", "value": auth},
            ],
            "parts": [
                {"mimeType": "text/plain", "body": {"data": b64(body)}},
                {"mimeType": "text/html", "body": {"data": b64("<p>clean kitchen</p>")}},
            ],
        },
    }


FROM = '"(917) 555-1234" <12125550000.19175551234.AbCdEf123@txt.voice.google.com>'


def settings(numbers):
    return Settings(allowed_numbers=set(numbers))


def test_extract_body_strips_footer():
    assert extract_body(GV_BODY) == "clean kitchen"


# Layout of a real Google Voice email (December 2026), with a link line above the text.
GV_BODY_2026 = """
<https://voice.google.com>
Clean kitchen and
living room please
YOUR ACCOUNT <https://voice.google.com> HELP CENTER
<https://support.google.com/voice#topic=1707989> HELP FORUM
<https://productforums.google.com/forum/#!forum/voice>
You received this message because you opted in to receive email notifications.
<https://voice.google.com/settings#messaging>.
Google LLC
"""


def test_extract_body_2026_layout():
    assert extract_body(GV_BODY_2026) == "Clean kitchen and living room please"


def test_extract_numbers():
    assert extract_numbers(FROM) == {"9175551234", "2125550000"}
    assert extract_numbers("New text message from +1 (917) 555-1234") == {"9175551234"}


def test_parse_and_allow():
    text = parse_gmail_message(gmail_message(FROM))
    assert text is not None
    assert text.body == "clean kitchen"
    assert text.reply_to == "12125550000.19175551234.AbCdEf123@txt.voice.google.com"
    assert text.rfc_message_id == "<abc@google.com>"
    assert is_allowed(text, settings({"9175551234"}))
    assert not is_allowed(text, settings({"6465559999"}))


def test_forged_sender_rejected():
    text = parse_gmail_message(gmail_message(FROM, auth="mx.google.com; dkim=fail; spf=fail"))
    assert not is_allowed(text, settings({"9175551234"}))


def test_non_google_voice_email_ignored():
    assert parse_gmail_message(gmail_message("Someone <someone@example.com>")) is None
