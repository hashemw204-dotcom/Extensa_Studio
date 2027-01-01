"""Checks your real Extensa server: run VERIFY_EXTENSA.bat (Extensa must be running)."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import config, hardware  # noqa: E402
from backend.database import Database  # noqa: E402
from backend.extensa_client import ExtensaClient, ExtensaError  # noqa: E402
from backend.telemetry import TurnMeter  # noqa: E402

results = []


def report(name, ok, detail=""):
    results.append(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail else ""))


async def generate(client, model, max_tokens, stop_after=None):
    meter, text, think, events = TurnMeter(), [], [], 0
    stream = client.stream_chat({
        "model": model, "stream": True, "stream_options": {"include_usage": True}, "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": "Count from 1 to 60, one number per line."}]})
    try:
        async for chunk in stream:
            if chunk.get("usage"):
                meter.usage = chunk["usage"]
            for c in chunk.get("choices") or []:
                d = c.get("delta") or {}
                for key, sink in (("content", text), ("reasoning_content", think)):
                    if d.get(key):
                        meter.token()
                        sink.append(d[key])
                        events += 1
            if stop_after and events >= stop_after:
                break
    finally:
        await stream.aclose()
    return meter.record("complete", "".join(text), "".join(think)), events


async def main() -> int:
    cfg = config.load()
    url = cfg["extensa_url"]
    db_file = config.data_dir() / "studio.db"
    if db_file.exists():
        db = Database(db_file)
        url = (db.get_setting("app") or {}).get("extensa_url", url)
        db.close()
    client = ExtensaClient(url, cfg.get("api_key", ""), 5, 600)
    print(f"Checking Extensa at {url}\n{config.describe_key(cfg)}\n")
    try:
        models = await client.models()
    except ExtensaError as exc:
        report("Connection", False, str(exc))
        if "API key" in str(exc) and cfg["api_key"]:
            print("\nExtensa rejected this key. It must equal one line of the file you gave to --api-key-file.\n"
                  "The number of characters above should match the length of that line.")
        return 1
    report("Connection", True)
    if not models:
        report("Model discovery", False, "no models listed")
        return 1
    model = models[0]["id"]
    report("Model discovery", True, f"{model}, context {models[0].get('max_model_len', 'not reported')}")
    for path in ("/health", "/metrics"):
        try:
            report(path, True, json.dumps(await client.get_json(path))[:160])
        except ExtensaError as exc:
            report(path, False, str(exc))
    try:
        r, events = await generate(client, model, 256)
        report("Chat and streaming", events > 1, f"{events} stream events")
        report("Time to first token", r["ttft_ms"] is not None, f"{r['ttft_ms']:.0f} ms" if r["ttft_ms"] else "")
        report("Duration", True, f"{r['duration_ms'] / 1000:.2f} s")
        report("Token usage", r["completion_tokens"] is not None,
               f"prompt {r['prompt_tokens']}, completion {r['completion_tokens']}, reasoning {r['reasoning_tokens']}")
        report("Throughput", r["tok_per_sec"] is not None,
               f"{r['tok_per_sec']:.1f} tok/s end to end" if r["tok_per_sec"] else "not measurable")
        await generate(client, model, 2048, stop_after=3)
        r2, _ = await asyncio.wait_for(generate(client, model, 16), 60)
        report("Stop (disconnect, then a new request is served)", r2["completion_tokens"] is not None,
               f"next request took {r2['duration_ms'] / 1000:.1f} s")
    except (ExtensaError, asyncio.TimeoutError) as exc:
        report("Generation", False, str(exc) or "timed out")
    hw = await hardware.sample()
    report("GPU readings (nvidia-smi)", hw.get("gpu_util") is not None,
           f"{hw.get('gpu_name')}, {hw.get('gpu_mem_used')} MiB used" if hw.get("gpu_name") else "unavailable")
    print(f"\n{sum(results)} of {len(results)} checks passed.")
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
