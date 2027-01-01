"""Settings defaults and request validation."""
from __future__ import annotations

from urllib.parse import urlsplit

DEFAULT_SETTINGS = {
    "extensa_url": "http://127.0.0.1:8087",
    "model": "",
    "connect_timeout": 5.0,
    "request_timeout": 600.0,
    "system_prompt": "",
    # None means "do not send; Extensa's own server default applies".
    "temperature": None,
    "top_p": None,
    "top_k": None,
    "max_tokens": None,
    "repetition_penalty": None,
    "reasoning_effort": "",
    "max_thinking_tokens": None,
}
DEFAULT_QUESTS = {"monthly_tokens": 500_000, "monthly_turns": 200, "daily_turns": 5, "streak_days": 7}
EFFORTS = ["", "off", "minimal", "low", "medium", "high", "xhigh"]
RANGES = {
    "temperature": (float, 0.0, 5.0),
    "top_p": (float, 0.000001, 1.0),
    "top_k": (int, 0, 1_000_000),
    "max_tokens": (int, 1, 1_000_000),
    "repetition_penalty": (float, 0.01, 5.0),
    "max_thinking_tokens": (int, 0, 1_000_000),
}


class Invalid(ValueError):
    pass


def clean_settings(patch: dict) -> dict:
    out = {}
    for key, value in patch.items():
        if key not in DEFAULT_SETTINGS:
            raise Invalid(f"Unknown setting: {key}")
        if key in RANGES:
            if value in (None, ""):
                value = None
            else:
                kind, lo, hi = RANGES[key]
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    raise Invalid(f"{key} must be a number")
                if not lo <= number <= hi or (kind is int and number != int(number)):
                    raise Invalid(f"{key} must be {'a whole number ' if kind is int else ''}between {lo} and {hi}")
                value = kind(number)
        elif key in ("connect_timeout", "request_timeout"):
            try:
                value = float(value)
            except (TypeError, ValueError):
                raise Invalid(f"{key} must be a number of seconds")
            if not 0.2 <= value <= 7200:
                raise Invalid(f"{key} must be between 0.2 and 7200 seconds")
        elif key == "extensa_url":
            value = str(value).strip().rstrip("/")
            if value.endswith("/v1"):
                value = value[:-3]
            parts = urlsplit(value)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                raise Invalid("Extensa URL must look like http://127.0.0.1:8087")
        elif key == "reasoning_effort":
            if value not in EFFORTS:
                raise Invalid("Unknown reasoning effort")
        else:
            value = str(value)
        out[key] = value
    return out
