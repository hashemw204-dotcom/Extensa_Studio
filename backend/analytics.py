"""Aggregations for the Overview, Chats and Monthly pages."""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime

from . import gamification


def percentile(values: list[float], p: float):
    """Linear interpolation between closest ranks."""
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def mean(values):
    return sum(values) / len(values) if values else None


def _sum(rows, key):
    return sum(r[key] or 0 for r in rows)


def overview(db) -> dict:
    turns = db.all("SELECT * FROM turns")
    done = [t for t in turns if t["status"] == "complete"]
    tps = [t["tok_per_sec"] for t in done if t["tok_per_sec"] is not None]
    decode = [t["decode_tok_per_sec"] for t in done if t["decode_tok_per_sec"] is not None]
    dur = [t["duration_ms"] for t in done if t["duration_ms"] is not None]
    g = gamification.summary(db)
    return {
        "total_tokens": _sum(turns, "total_tokens"), "prompt_tokens": _sum(turns, "prompt_tokens"),
        "completion_tokens": _sum(turns, "completion_tokens"),
        "reasoning_tokens": _sum(turns, "reasoning_tokens"), "cached_tokens": _sum(turns, "cached_tokens"),
        "estimated_tokens": _sum(turns, "estimated_completion_tokens"),
        "unmeasured_turns": sum(t["completion_tokens"] is None for t in turns),
        "avg_tps": mean(tps), "p50_tps": percentile(tps, 50), "p95_tps": percentile(tps, 95),
        "p50_decode_tps": percentile(decode, 50),
        "median_ms": percentile(dur, 50), "mean_ms": mean(dur),
        "total_ms": sum(t["duration_ms"] or 0 for t in turns),
        "chats": db.one("SELECT COUNT(*) n FROM conversations WHERE deleted_at IS NULL")["n"],
        "turns": len(done), "all_turns": len(turns),
        "current_streak": g["streak"]["current"], "longest_streak": g["streak"]["longest"],
    }


def conversations(db) -> list[dict]:
    return db.all("""
        SELECT c.id, c.title, c.model, c.created_at, c.updated_at, c.source,
          (SELECT COUNT(*) FROM messages m WHERE m.conversation_id=c.id AND m.active=1) message_count,
          (SELECT COUNT(*) FROM messages m WHERE m.conversation_id=c.id AND m.active=1
             AND m.role='assistant') response_count,
          SUM(t.total_tokens) total_tokens,
          AVG(CASE WHEN t.status='complete' THEN t.tok_per_sec END) avg_tps,
          SUM(t.duration_ms) total_ms
        FROM conversations c LEFT JOIN turns t ON t.conversation_id=c.id
        WHERE c.deleted_at IS NULL GROUP BY c.id ORDER BY c.updated_at DESC""")


def context_trend(turns: list[dict]) -> dict:
    """Correlation between prompt size and decode speed. Correlation only, no cause."""
    pts = [(t["prompt_tokens"], t["decode_tok_per_sec"]) for t in turns
           if t["status"] == "complete" and t["prompt_tokens"] is not None and t["decode_tok_per_sec"] is not None]
    n = len(pts)
    if n < 5 or len({p[0] for p in pts}) < 3:
        return {"enough": False, "n": n, "points": pts}
    mx, my = mean([p[0] for p in pts]), mean([p[1] for p in pts])
    sxx = sum((x - mx) ** 2 for x, _ in pts)
    syy = sum((y - my) ** 2 for _, y in pts)
    sxy = sum((x - mx) * (y - my) for x, y in pts)
    return {"enough": True, "n": n, "points": pts,
            "slope_per_1k": sxy / sxx * 1000, "r": sxy / math.sqrt(sxx * syy) if syy else 0.0}


def inspector(db, cid: str) -> dict:
    turns = db.all("SELECT * FROM turns WHERE conversation_id=? ORDER BY started_at", (cid,))
    return {"turns": turns, "context": context_trend(turns)}


LATENCY_BINS = [(0, "<2s"), (2, "2-5s"), (5, "5-10s"), (10, "10-20s"), (20, "20-40s"), (40, "40-80s"), (80, "80s+")]


def monthly(db, month: str | None = None) -> dict:
    turns = db.all("SELECT * FROM turns ORDER BY started_at")
    for t in turns:
        t["_local"] = datetime.fromtimestamp(t["started_at"])
    months = sorted({t["_local"].strftime("%Y-%m") for t in turns})
    chosen = [t for t in turns if not month or t["_local"].strftime("%Y-%m") == month]

    def bucket(rows, fmt):
        groups = defaultdict(list)
        for t in rows:
            groups[t["_local"].strftime(fmt)].append(t)
        out = []
        for key, items in sorted(groups.items()):
            think = _sum(items, "reasoning_tokens")
            tps = [t["tok_per_sec"] for t in items if t["status"] == "complete" and t["tok_per_sec"] is not None]
            out.append({"key": key, "input": _sum(items, "prompt_tokens"),
                        "output": max(0, _sum(items, "completion_tokens") - think),
                        "reasoning": think, "total": _sum(items, "total_tokens"),
                        "turns": len(items), "median_tps": percentile(tps, 50)})
        return out

    bins = [0] * len(LATENCY_BINS)
    heat = [[0] * 24 for _ in range(7)]
    daily_count = defaultdict(int)
    for t in chosen:
        heat[t["_local"].weekday()][t["_local"].hour] += 1
        daily_count[t["_local"].strftime("%Y-%m-%d")] += 1
        if t["status"] == "complete" and t["duration_ms"] is not None:
            s = t["duration_ms"] / 1000
            bins[max(i for i, (lo, _) in enumerate(LATENCY_BINS) if s >= lo)] += 1
    return {
        "months": months, "month": month,
        "daily": bucket(chosen, "%Y-%m-%d"), "monthly": bucket(turns, "%Y-%m"),
        "latency": {"labels": [b[1] for b in LATENCY_BINS], "counts": bins},
        "scatter": [[t["completion_tokens"], t["duration_ms"] / 1000] for t in chosen
                    if t["status"] == "complete" and t["completion_tokens"] is not None
                    and t["duration_ms"] is not None],
        "heatmap": heat, "hours": [sum(heat[d][h] for d in range(7)) for h in range(24)],
        "days": daily_count,
    }


def performance(db) -> dict:
    rows = db.all("""SELECT started_at, decode_tok_per_sec, tok_per_sec, prompt_tokens, duration_ms,
                     gpu_util_avg, gpu_mem_used_max, gpu_temp_max, gpu_power_avg, ram_used_max
                     FROM turns WHERE status='complete' AND source='studio' ORDER BY started_at DESC LIMIT 1000""")
    rows.reverse()
    return {"rows": rows, "with_gpu": sum(r["gpu_util_avg"] is not None for r in rows)}
