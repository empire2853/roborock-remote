"""Settings, read from environment variables (set as secrets in Cloud Run)."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field


def _digits(number: str) -> str:
    """Normalise a phone number to its last 10 digits (US numbers)."""
    d = re.sub(r"\D", "", number)
    return d[-10:]


def _parse_room_names(raw: str) -> dict[int, str]:
    """Parse ROOM_NAMES like '16=Kitchen, 17=Bedroom' into {16: 'Kitchen', ...}."""
    result: dict[int, str] = {}
    for part in raw.split(","):
        if "=" not in part:
            continue
        key, _, name = part.partition("=")
        key, name = key.strip(), name.strip()
        if key.isdigit() and name:
            result[int(key)] = name
    return result


@dataclass
class Settings:
    # Roborock
    roborock_email: str = ""
    roborock_user_data: dict = field(default_factory=dict)
    roborock_device_name: str = ""  # optional: pick a robot by name if you have several
    room_names: dict[int, str] = field(default_factory=dict)  # optional overrides

    # Laptop page
    web_password: str = ""
    session_secret: str = ""

    # Texting (Google Voice -> Gmail)
    allowed_numbers: set[str] = field(default_factory=set)
    gmail_client_id: str = ""
    gmail_client_secret: str = ""
    gmail_refresh_token: str = ""
    gmail_pubsub_topic: str = ""  # projects/<project>/topics/<topic>
    task_token: str = ""  # shared secret for the Pub/Sub push + scheduler URLs

    @property
    def texting_enabled(self) -> bool:
        return bool(self.gmail_refresh_token and self.allowed_numbers)

    @classmethod
    def from_env(cls) -> "Settings":
        def env(name: str, default: str = "") -> str:
            value = os.environ.get(name, default)
            return "" if value == "-" else value  # "-" is the deploy script's placeholder for "not set"

        user_data_raw = env("ROBOROCK_USER_DATA", "").strip()
        return cls(
            roborock_email=env("ROBOROCK_EMAIL", "").strip(),
            roborock_user_data=json.loads(user_data_raw) if user_data_raw else {},
            roborock_device_name=env("ROBOROCK_DEVICE_NAME", "").strip(),
            room_names=_parse_room_names(env("ROOM_NAMES", "")),
            web_password=env("WEB_PASSWORD", ""),
            session_secret=env("SESSION_SECRET", ""),
            allowed_numbers={_digits(n) for n in env("ALLOWED_NUMBERS", "").split(",") if _digits(n)},
            gmail_client_id=env("GMAIL_CLIENT_ID", ""),
            gmail_client_secret=env("GMAIL_CLIENT_SECRET", ""),
            gmail_refresh_token=env("GMAIL_REFRESH_TOKEN", ""),
            gmail_pubsub_topic=env("GMAIL_PUBSUB_TOPIC", ""),
            task_token=env("TASK_TOKEN", ""),
        )
