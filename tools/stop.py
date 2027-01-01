"""Stops EXTENSA STUDIO through its own API. Never touches Extensa or any other process."""
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend import config  # noqa: E402

url = f"http://127.0.0.1:{config.load()['port']}"
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
try:
    with opener.open(url + "/api/health", timeout=3) as r:
        if json.load(r).get("app") != config.APP_ID:
            raise ValueError
except Exception:
    print("EXTENSA STUDIO is not running.")
    raise SystemExit(0)
opener.open(urllib.request.Request(url + "/api/shutdown", method="POST"), timeout=15).read()
print("EXTENSA STUDIO stopped. Extensa is still running.")
