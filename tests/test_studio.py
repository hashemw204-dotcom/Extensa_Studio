import json
import sqlite3
import sys
import threading
import time
from datetime import date, datetime
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from backend import analytics, gamification, hardware, transfer  # noqa: E402
from backend.database import Database  # noqa: E402
from backend.main import create_app  # noqa: E402
from backend.telemetry import TurnMeter  # noqa: E402
from fake_extensa import make_app  # noqa: E402
from helpers import Server, free_port  # noqa: E402


@pytest.fixture
def env(tmp_path):
    state = {}
    fake = Server(make_app(state))
    cfg = {"host": "127.0.0.1", "port": 0, "extensa_url": fake.url, "api_key": ""}
    studio = Server(create_app(cfg, tmp_path))
    client = httpx.Client(base_url=studio.url + "/api", timeout=20, trust_env=False)
    yield {"state": state, "client": client, "cfg": cfg, "dir": tmp_path, "studio": studio, "fake": fake}
    client.close()
    studio.stop()
    fake.stop()


def new_chat(c):
    return c.post("/conversations").json()["id"]


def say(c, cid, text="hello", **extra):
    r = c.post(f"/conversations/{cid}/chat", json={"content": text, **extra})
    assert r.status_code == 200, r.text
    return [json.loads(x[6:]) for x in r.text.split("\n\n") if x.startswith("data: ")]


def test_connection_and_models(env):
    s = env["client"].get("/status").json()
    assert s["connected"] and s["selected"] == "qwen4-35b-a3b" and s["model_ok"]
    assert s["models"][0]["max_model_len"] == 32768 and s["metrics"]["current_pos"] == 120


def test_chat_streams_progressively_and_records(env):
    c = env["client"]
    cid = new_chat(c)
    stamps = []
    with c.stream("POST", f"/conversations/{cid}/chat", json={"content": "Write code"}) as r:
        for line in r.iter_lines():
            if '"type": "content"' in line:
                stamps.append(time.perf_counter())
    assert len(stamps) == 6 and stamps[-1] - stamps[0] > 0.15
    conv = c.get(f"/conversations/{cid}").json()
    assert conv["title"] == "Write code"
    a = conv["messages"][1]
    t = a["turn"]
    assert a["status"] == "complete" and "```python" in a["content"] and a["reasoning"]
    assert (t["completion_tokens"], t["reasoning_tokens"], t["cached_tokens"]) == (40, 5, 3)
    assert t["total_tokens"] == t["prompt_tokens"] + 40  # reasoning not added twice
    assert t["tok_per_sec"] == pytest.approx(40 / (t["duration_ms"] / 1000))
    assert 0 < t["prefill_ms"] <= t["ttft_ms"] < t["duration_ms"]


def test_context_edit_regenerate_continue(env):
    c, state = env["client"], env["state"]
    cid = new_chat(c)
    say(c, cid, "one")
    say(c, cid, "two")
    msgs = c.get(f"/conversations/{cid}").json()["messages"]
    say(c, cid, "", mode="regenerate", message_id=msgs[3]["id"])
    assert [m["role"] for m in state["requests"][-1]["messages"]] == ["user", "assistant", "user"]
    say(c, cid, "one edited", mode="edit", message_id=msgs[0]["id"])
    assert [m["content"] for m in state["requests"][-1]["messages"]] == ["one edited"]
    say(c, cid, "", mode="continue")
    assert len(state["requests"][-1]["messages"]) == 3
    assert len(c.get(f"/conversations/{cid}").json()["messages"]) == 4
    assert c.get("/overview").json()["all_turns"] == 5  # replaced answers stay in the ledger


def test_only_set_parameters_are_sent(env):
    c, state = env["client"], env["state"]
    cid = new_chat(c)
    say(c, cid)
    assert "temperature" not in state["requests"][-1]
    assert c.put("/settings", json={"temperature": "0.3", "top_k": "20", "reasoning_effort": "low"}).status_code == 200
    say(c, cid)
    p = state["requests"][-1]
    assert (p["temperature"], p["top_k"], p["reasoning_effort"]) == (0.3, 20, "low")
    assert c.put("/settings", json={"top_p": 4}).status_code == 400


def test_stop_cancels_upstream(env):
    c, state = env["client"], env["state"]
    state["mode"] = "slow"
    cid = new_chat(c)
    out = {}
    th = threading.Thread(target=lambda: out.update(ev=say(c, cid)))
    th.start()
    time.sleep(0.8)
    assert c.post(f"/conversations/{cid}/stop").json()["stopping"]
    th.join(5)
    turn = out["ev"][-1]["turn"]
    assert turn["status"] == "stopped" and turn["completion_tokens"] is None
    assert turn["tok_per_sec"] is None and turn["estimated_completion_tokens"] > 0
    time.sleep(0.3)
    assert state["cancelled"] == 1
    assert c.get(f"/conversations/{cid}").json()["messages"][1]["content"].startswith("word0")


@pytest.mark.parametrize("mode,status,needle", [
    ("http500", "error", "cuda out of memory"), ("malformed", "error", "malformed"),
    ("drop", "interrupted", "ended before"), ("error", "error", "generation error"),
    ("nousage", "complete", None)])
def test_bad_upstream(env, mode, status, needle):
    c = env["client"]
    env["state"]["mode"] = mode
    turn = say(c, new_chat(c))[-1]["turn"]
    assert turn["status"] == status and turn["completion_tokens"] is None
    if needle:
        assert needle in turn["error"]
    assert c.get("/overview").json()["all_turns"] == 1


def test_offline_bad_model_timeout(env):
    c = env["client"]
    c.put("/settings", json={"model": "nope"})
    assert "not served" in say(c, new_chat(c))[-1]["error"]
    c.put("/settings", json={"model": "", "extensa_url": f"http://127.0.0.1:{free_port()}"})
    assert "not reachable" in say(c, new_chat(c))[-1]["error"]
    assert c.get("/status").json()["connected"] is False
    c.put("/settings", json={"extensa_url": env["fake"].url, "request_timeout": 0.2, "connect_timeout": 0.2})
    import socket
    silent = socket.socket()
    silent.bind(("127.0.0.1", 0))
    silent.listen()
    c.put("/settings", json={"extensa_url": f"http://127.0.0.1:{silent.getsockname()[1]}"})
    assert "did not answer" in say(c, new_chat(c))[-1]["error"]
    silent.close()


def test_conversation_management_and_analytics(env):
    c = env["client"]
    cid = new_chat(c)
    say(c, cid, "findme please")
    c.patch(f"/conversations/{cid}", json={"title": "Renamed", "pinned": True})
    assert c.get("/conversations", params={"q": "findme"}).json()[0]["pinned"] == 1
    assert c.get("/conversations", params={"q": "%zzz"}).json() == []
    assert c.get("/explorer").json()[0]["response_count"] == 1
    assert len(c.get(f"/explorer/{cid}").json()["turns"]) == 1
    month = datetime.now().strftime("%Y-%m")
    m = c.get("/monthly", params={"month": month}).json()
    assert sum(m["hours"]) == 1 and m["daily"][0]["reasoning"] == 5
    g = c.get("/gamification").json()
    assert g["level"]["xp"] == 40 and g["streak"]["current"] == 1  # 10 + 25 + 5
    assert c.put("/quests", json={"daily_turns": 1}).status_code == 200
    assert c.get("/gamification").json()["quests"][2]["progress"] == 1
    total = c.get("/overview").json()["total_tokens"]
    c.delete(f"/conversations/{cid}")
    assert c.get("/conversations").json() == []
    assert c.get("/overview").json()["total_tokens"] == total  # usage survives deletion


def test_persistence_backup_restore_clear(env, tmp_path):
    c = env["client"]
    cid = new_chat(c)
    say(c, cid, "keep me")
    backup = c.get("/backup").content
    env["studio"].stop()
    env["studio"] = again = Server(create_app(env["cfg"], env["dir"]))
    try:
        c2 = httpx.Client(base_url=again.url + "/api", trust_env=False)
        assert len(c2.get(f"/conversations/{cid}").json()["messages"]) == 2
        assert c2.post("/clear", json={"confirm": "no"}).status_code == 400
        assert c2.post("/clear", json={"confirm": "DELETE"}).status_code == 200
        assert c2.get("/conversations").json() == []
        assert c2.post("/restore", content=b"junk").status_code == 400
        r = c2.post("/restore", content=backup)
        assert r.status_code == 200 and Path(r.json()["safety_copy"]).exists()
        assert c2.get(f"/conversations/{cid}").json()["messages"][0]["content"] == "keep me"
        dump = c2.get("/export.json").json()
        assert c2.post("/import", json=dump).json()["turns"] == 0  # nothing duplicated
        c2.post("/clear", json={"confirm": "DELETE"})
        assert c2.post("/import", json=dump).json()["turns"] == 1
        assert "completion_tokens" in c2.get("/export.csv").text
    finally:
        again.stop()


def test_legacy_import(tmp_path):
    db = Database(tmp_path / "x.db")
    doc = {"conversations": [{"id": "a", "title": "Old", "turns": [
        {"timestamp": "2026-11-02T10:00:00Z", "prompt_tokens": 10, "completion_tokens": 100, "duration_ms": 2000},
        {"timestamp": 1793700000000, "usage": {"input_tokens": 5, "output_tokens": 7}},
        {"timestamp": 1793700100, "completion_tokens": 9, "estimated": True}, {"junk": 1}]}]}
    assert transfer.import_json(db, doc, dry_run=True)["new"] == 3
    assert db.all("SELECT * FROM turns") == []
    assert transfer.import_json(db, doc)["new"] == 3
    assert transfer.import_json(db, doc)["duplicates"] == 3
    o = analytics.overview(db)
    assert o["completion_tokens"] == 107 and o["estimated_tokens"] == 9 and o["p50_tps"] == 50


def test_maths_and_rules(tmp_path):
    assert analytics.percentile([1, 2, 3, 4], 50) == 2.5
    assert analytics.percentile([], 95) is None
    d = lambda n: date(2026, 1, n)
    assert gamification.streaks({d(1), d(2), d(3), d(7)}, d(8)) == (1, 3)
    assert gamification.streaks({d(1)}, d(5)) == (0, 1)
    assert gamification.level_for(400)["level"] == 3
    assert gamification.tier_for(1_000_000)["tier"] == "Silver"
    clock = iter([0.0, 1.0, 3.0]).__next__
    m = TurnMeter(clock=clock)
    m.token()
    m.usage = {"prompt_tokens": 4, "completion_tokens": 21}
    r = m.record("complete", "x", "")
    assert (r["ttft_ms"], r["duration_ms"], r["tok_per_sec"], r["decode_tok_per_sec"]) == (1000, 3000, 7, 10)
    db = Database(tmp_path / "g.db")
    base = datetime(2026, 3, 1, 2, 0).timestamp()
    for i in range(10):
        db.insert("turns", {"id": str(i), "conversation_id": "c", "started_at": base + i, "status": "complete",
                            "provenance": "{}", "prompt_tokens": 20000, "completion_tokens": 300,
                            "total_tokens": 20300, "tok_per_sec": 60})
    got = {a["id"]: a for a in gamification.summary(db, base + 100)["achievements"]}
    assert got["owl"]["unlocked_at"] and got["speed"]["unlocked_at"] and got["diver"]["unlocked_at"]
    assert not got["marathon"]["unlocked_at"] and got["marathon"]["value"] == 10


def test_database_errors(tmp_path):
    bad = tmp_path / "studio.db"
    bad.write_bytes(b"not a database at all" * 100)
    with pytest.raises(sqlite3.DatabaseError):
        create_app({"host": "127.0.0.1", "extensa_url": "http://127.0.0.1:1", "port": 1}, tmp_path)
    assert bad.read_bytes().startswith(b"not a database")


def test_security_and_port_conflict(env, monkeypatch, capsys):
    url = env["studio"].url
    get = lambda **h: httpx.get(url + "/api/settings", headers=h, trust_env=False).status_code
    assert get() == 200 and get(Origin="http://evil.example") == 403 and get(Host="evil.example") == 403
    from backend import config, main
    monkeypatch.setattr(config, "load", lambda: env["cfg"] | {"port": env["fake"].port})
    monkeypatch.setattr(sys, "argv", ["x", "--no-browser"])
    assert main.main() == 2
    assert "used by another program" in capsys.readouterr().out
    monkeypatch.setattr(config, "load", lambda: env["cfg"] | {"port": env["studio"].port})
    assert main.main() == 0 and "already running" in capsys.readouterr().out


def test_nvidia_parsing():
    r = hardware.parse_smi("37, 6144, 8188, 61, [N/A], NVIDIA GeForce RTX 4060 Laptop GPU")
    assert r["gpu_mem_used"] == 6144 and r["gpu_power"] is None


def test_shutdown_leaves_extensa(env):
    assert env["client"].post("/shutdown").status_code == 200
    env["studio"].thread.join(8)
    assert not env["studio"].thread.is_alive()
    assert httpx.get(env["fake"].url + "/health", trust_env=False).status_code == 200


@pytest.mark.parametrize("name,content", [
    (".env", b"EXTENSA_API_KEY=abc123\n"), (".env.txt", b'\xef\xbb\xbfEXTENSA_API_KEY="abc123"\r\n'),
    (".env", "EXTENSA_API_KEY=Bearer abc123\r\n".encode("utf-16"))])
def test_api_key_formats(tmp_path, monkeypatch, name, content):
    from backend import config
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.delenv("EXTENSA_API_KEY", raising=False)
    (tmp_path / name).write_bytes(content)
    cfg = config.load()
    assert cfg["api_key"] == "abc123" and "abc123" not in config.describe_key(cfg)
