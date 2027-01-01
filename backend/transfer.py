"""JSON/CSV export and import, including a tolerant reader for older dashboard files."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import time
import uuid
from datetime import datetime

from .database import TABLES

FORMAT = "extensa-studio-export"

ALIASES = {
    "conv_id": ["conversation_id", "conversationId", "chat_id", "chatId", "session_id", "thread_id"],
    "title": ["conversation_title", "title", "chat_title", "chatTitle", "name"],
    "model": ["model", "model_id", "modelName", "model_name"],
    "time": ["started_at", "timestamp", "created_at", "createdAt", "date", "time", "create_time"],
    "duration_ms": ["duration_ms", "durationMs", "generation_ms", "response_time_ms"],
    "duration_s": ["duration", "duration_s", "duration_sec", "response_time", "total_duration_s"],
    "ttft_ms": ["ttft_ms", "ttftMs", "time_to_first_token_ms"],
    "prompt": ["prompt_tokens", "promptTokens", "input_tokens", "inputTokens", "tokens_in", "prompt_eval_count"],
    "completion": ["completion_tokens", "completionTokens", "output_tokens", "outputTokens", "tokens_out",
                   "eval_count"],
    "reasoning": ["reasoning_tokens", "reasoningTokens", "thinking_tokens"],
    "content": ["content", "text", "message"],
    "tid": ["turn_id", "turnId", "id", "message_id"],
}


def pick(d: dict, key: str):
    for scope in (d, d.get("usage"), d.get("metrics"), d.get("info"), d.get("stats")):
        if isinstance(scope, dict):
            for name in ALIASES[key]:
                if scope.get(name) not in (None, ""):
                    return scope[name]
    return None


def number(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if 0 <= f < 1e15 else None


def whole(v):
    f = number(v)
    return int(f) if f is not None else None


def timestamp(v):
    f = number(v)
    if f is not None and not isinstance(v, bool):
        if f > 1e17:
            return f / 1e9
        if f > 1e11:
            return f / 1e3
        return f if f > 1e8 else None
    if isinstance(v, str):
        try:
            return datetime.fromisoformat(v.strip().replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def find_records(doc):
    """Yield (conversation_dict, turn_dict) pairs from the common export shapes."""
    if isinstance(doc, dict):
        for key in ("conversations", "chats", "sessions", "threads", "turns", "records", "data", "logs", "history"):
            if isinstance(doc.get(key), (list, dict)):
                items = doc[key]
                yield from find_records(list(items.values()) if isinstance(items, dict) else items)
                return
        yield {}, doc
        return
    if not isinstance(doc, list):
        return
    for item in doc:
        if not isinstance(item, dict):
            continue
        nested = next((item[k] for k in ("turns", "messages", "records", "responses")
                       if isinstance(item.get(k), list)), None)
        if nested is None:
            yield {}, item
        else:
            conv = {"conv_id": item.get("id") or pick(item, "conv_id"), "title": pick(item, "title"),
                    "model": pick(item, "model")}
            for child in nested:
                if isinstance(child, dict):
                    yield conv, child


def import_legacy(db, doc, dry_run=False) -> dict:
    turns, convs, skipped, seen_fp = [], {}, 0, set()
    for parent, r in find_records(doc):
        role = r.get("role")
        ts = timestamp(pick(r, "time"))
        completion, prompt = whole(pick(r, "completion")), whole(pick(r, "prompt"))
        ms = number(pick(r, "duration_ms"))
        if ms is None and number(pick(r, "duration_s")) is not None:
            ms = number(pick(r, "duration_s")) * 1000
        if role in ("user", "system") or ts is None or (completion is None and prompt is None and ms is None):
            skipped += 1
            continue
        title = str(parent.get("title") or pick(r, "title") or "Imported chat")[:120]
        external = str(parent.get("conv_id") or pick(r, "conv_id") or title)
        cid = "imp-" + hashlib.sha256(external.encode()).hexdigest()[:24]
        model = parent.get("model") or pick(r, "model")
        think = whole(pick(r, "reasoning"))
        ttft = number(pick(r, "ttft_ms"))
        ident = [external, str(pick(r, "tid")), round(ts, 3), prompt, completion, ms]
        fp = hashlib.sha256(json.dumps(ident).encode()).hexdigest()
        if fp in seen_fp:
            skipped += 1
            continue
        seen_fp.add(fp)
        estimated = bool(r.get("estimated") or r.get("is_estimated")
                         or "estimat" in str(r.get("source", "") or r.get("provenance", "")).lower())
        est = None
        if estimated:
            est, completion, prompt, think = completion, None, None, None
        convs.setdefault(cid, {"id": cid, "title": title, "model": model, "created_at": ts,
                               "updated_at": ts, "source": "import"})
        convs[cid]["created_at"] = min(convs[cid]["created_at"], ts)
        convs[cid]["updated_at"] = max(convs[cid]["updated_at"], ts)
        turns.append({
            "id": uuid.uuid4().hex, "conversation_id": cid, "conversation_title": title, "model": model,
            "started_at": ts, "ended_at": ts + ms / 1000 if ms else None, "duration_ms": ms, "ttft_ms": ttft,
            "prompt_tokens": prompt, "completion_tokens": completion, "reasoning_tokens": think,
            "total_tokens": prompt + completion if prompt is not None and completion is not None else None,
            "tok_per_sec": completion / (ms / 1000) if completion is not None and ms else None,
            "estimated_completion_tokens": est, "status": "complete", "fingerprint": fp, "source": "import",
            "provenance": json.dumps({"tokens": "imported_estimate" if estimated else "imported",
                                      "timing": "imported"}),
        })
    existing = {r["fingerprint"] for r in db.all("SELECT fingerprint FROM turns WHERE fingerprint IS NOT NULL")}
    new = [t for t in turns if t["fingerprint"] not in existing]
    report = {"found": len(turns), "new": len(new), "duplicates": len(turns) - len(new),
              "skipped": skipped, "conversations": len({t["conversation_id"] for t in new}), "dry_run": dry_run}
    if not dry_run and new:
        with db.tx() as tx:
            for cid in {t["conversation_id"] for t in new}:
                db.insert("conversations", convs[cid], conn=tx, ignore=True)
            for t in new:
                db.insert("turns", t, conn=tx, ignore=True)
    return report


def export_json(db) -> dict:
    return {"format": FORMAT, "version": 1, "exported_at": time.time(),
            **{t: db.all(f"SELECT * FROM {t}") for t in TABLES}}


def import_json(db, doc, dry_run=False) -> dict:
    """Merge. Existing rows are never overwritten."""
    if not (isinstance(doc, dict) and doc.get("format") == FORMAT):
        return import_legacy(db, doc, dry_run)
    report = {"dry_run": dry_run, "format": "studio"}
    with db.lock:
        db.conn.execute("BEGIN IMMEDIATE")
        try:
            for table in TABLES:
                cols = {r[1] for r in db.conn.execute(f"PRAGMA table_info({table})")}
                added = 0
                for row in doc.get(table) or []:
                    clean = {k: v for k, v in row.items() if k in cols}
                    if clean:
                        added += db.insert(table, clean, conn=db.conn, ignore=True)
                report[table] = added
            db.conn.execute("ROLLBACK" if dry_run else "COMMIT")
        except BaseException:
            db.conn.execute("ROLLBACK")
            raise
    return report


def export_csv(db) -> str:
    rows = db.all("SELECT * FROM turns ORDER BY started_at")
    cols = [r["name"] for r in db.all("PRAGMA table_info(turns)")]
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(cols)
    for r in rows:
        # A leading =,+,-,@ would be run as a formula by spreadsheet programs.
        w.writerow([("'" + v) if isinstance(v, str) and v[:1] in "=+-@\t" else v for v in (r[c] for c in cols)])
    return out.getvalue()
