"""Paths and startup configuration (file < environment variables)."""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
APP_ID = "extensa-studio"
VERSION = "1.0.0"


def data_dir() -> Path:
    d = Path(os.environ.get("STUDIO_DATA_DIR") or ROOT / "data")
    d.mkdir(parents=True, exist_ok=True)
    return d


def unquote(value: str) -> str:
    v = value.strip()
    return v[1:-1].strip() if len(v) > 1 and v[0] == v[-1] and v[0] in "\"'" else v


def clean_key(value) -> str:
    v = unquote(str(value))
    return v[7:].strip() if v.lower().startswith("bearer ") else v


def describe_key(cfg: dict) -> str:
    """Says what was read without revealing the key."""
    if not cfg["api_key"]:
        found = f"{cfg['env_file']} was read but has no EXTENSA_API_KEY=... line" if cfg["env_file"] \
            else f"no .env file in {ROOT}"
        return f"No API key loaded: {found}."
    warn = "" if cfg["api_key"].isascii() and " " not in cfg["api_key"] else \
        " It contains spaces or unusual characters, which is probably a paste mistake."
    return f"API key loaded from {cfg['key_source']}: {len(cfg['api_key'])} characters.{warn}"


def load() -> dict:
    cfg = {"host": "127.0.0.1", "port": 8787, "extensa_url": "http://127.0.0.1:8087", "api_key": ""}
    path = ROOT / "config" / "config.json"
    if path.exists():
        try:
            cfg.update(json.loads(path.read_text(encoding="utf-8-sig")))
        except (ValueError, OSError) as exc:
            raise SystemExit(f"config/config.json is not valid JSON: {exc}")
    # Windows editors often save ".env" as ".env.txt", so that name is accepted too.
    env_file = next((ROOT / n for n in (".env", ".env.txt") if (ROOT / n).exists()), None)
    env: dict[str, str] = {}
    if env_file:
        raw = env_file.read_bytes()
        # Older PowerShell writes UTF-16.
        text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", "replace")
        for line in text.splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = unquote(v)
    cfg["env_file"] = env_file.name if env_file else None
    cfg["key_source"] = "config.json" if cfg["api_key"] else None
    if env.get("EXTENSA_API_KEY"):
        cfg["key_source"] = env_file.name
    if os.environ.get("EXTENSA_API_KEY"):
        cfg["key_source"] = "a Windows environment variable (it overrides .env)"
    env.update({k: v for k, v in os.environ.items() if v})
    for key, name in (("host", "STUDIO_HOST"), ("port", "STUDIO_PORT"),
                      ("extensa_url", "EXTENSA_URL"), ("api_key", "EXTENSA_API_KEY")):
        if env.get(name):
            cfg[key] = env[name]
    cfg["api_key"] = clean_key(cfg["api_key"])
    try:
        cfg["port"] = int(cfg["port"])
        if not 0 < cfg["port"] < 65536:
            raise ValueError
    except (TypeError, ValueError):
        raise SystemExit("Configuration error: port must be a number between 1 and 65535.")
    return cfg
