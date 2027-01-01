"""Deterministic progression, recomputed from the turn ledger.

XP formula (only turns with status 'complete' count):
  10 XP per completed response
  25 XP per active day (at least one completed response)
  5 XP x min(streak length on that day, 30) per active day
  200 XP per month with 100 or more completed responses
  +2 XP per response with measured end-to-end throughput >= 40 tok/s and >= 100 tokens
Level L starts at 100 x (L-1)^2 XP.
"""
from __future__ import annotations

import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from .models import DEFAULT_QUESTS

TIERS = [(100_000, "Bronze"), (1_000_000, "Silver"), (10_000_000, "Gold"),
         (50_000_000, "Platinum"), (100_000_000, "Mythic")]


def day_of(ts: float) -> date:
    return datetime.fromtimestamp(ts).date()  # local time of this PC


def streaks(days: set[date], today: date) -> tuple[int, int]:
    longest = run = 0
    previous = None
    for d in sorted(days):
        run = run + 1 if previous and d - previous == timedelta(days=1) else 1
        longest, previous = max(longest, run), d
    # A streak stays alive until a whole day has been missed.
    current, d = 0, today if today in days else today - timedelta(days=1)
    while d in days:
        current, d = current + 1, d - timedelta(days=1)
    return current, longest


def level_for(xp: int) -> dict:
    level = int((xp / 100) ** 0.5) + 1
    start, nxt = 100 * (level - 1) ** 2, 100 * level ** 2
    return {"level": level, "xp": xp, "level_start": start, "next_level": nxt,
            "progress": (xp - start) / (nxt - start)}


def tier_for(total: int) -> dict:
    current = next((n for t, n in reversed(TIERS) if total >= t), "Unranked")
    upcoming = next(((t, n) for t, n in TIERS if total < t), None)
    return {"total": total, "tier": current,
            "next_tier": upcoming[1] if upcoming else None,
            "next_at": upcoming[0] if upcoming else None,
            "remaining": upcoming[0] - total if upcoming else 0,
            "progress": total / upcoming[0] if upcoming else 1.0,
            "tiers": [{"name": n, "at": t, "reached": total >= t} for t, n in TIERS]}


def xp_for(turns: list[dict]) -> int:
    done = [t for t in turns if t["status"] == "complete"]
    days = {day_of(t["started_at"]) for t in done}
    xp = 10 * len(done)
    run, previous = 0, None
    for d in sorted(days):
        run = run + 1 if previous and d - previous == timedelta(days=1) else 1
        previous = d
        xp += 25 + 5 * min(run, 30)
    months = Counter((day_of(t["started_at"]).year, day_of(t["started_at"]).month) for t in done)
    xp += 200 * sum(1 for n in months.values() if n >= 100)
    xp += 2 * sum(1 for t in done if (t["tok_per_sec"] or 0) >= 40 and (t["completion_tokens"] or 0) >= 100)
    return xp


ACHIEVEMENTS = [
    ("first_1m", "First 1M", "Process 1,000,000 measured tokens in total", 1_000_000),
    ("marathon", "Marathon Thread", "50 completed responses in one conversation", 50),
    ("speed", "Speed Demon", "Measured 50+ tok/s end to end on a response of 200+ tokens", 50),
    ("grinder", "Monthly Grinder", "200 completed responses in one calendar month", 200),
    ("owl", "Night Owl", "10 completed responses between 00:00 and 05:00", 10),
    ("diver", "Context Diver", "One response with a measured prompt of 16,000+ tokens", 16_000),
]


def _achievement_progress(turns: list[dict]) -> dict[str, tuple[float, float | None]]:
    """For each achievement: (best progress so far, time it was first met)."""
    out = {a[0]: [0.0, None] for a in ACHIEVEMENTS}
    total, night = 0, 0
    per_conv, per_month = Counter(), Counter()

    def hit(key, value, target, ts):
        out[key][0] = max(out[key][0], value)
        if value >= target and out[key][1] is None:
            out[key][1] = ts

    targets = {a[0]: a[3] for a in ACHIEVEMENTS}
    for t in sorted(turns, key=lambda x: x["started_at"]):
        ts = t["ended_at"] or t["started_at"]
        total += t["total_tokens"] or 0
        hit("first_1m", total, targets["first_1m"], ts)
        hit("diver", t["prompt_tokens"] or 0, targets["diver"], ts)
        if t["status"] != "complete":
            continue
        local = datetime.fromtimestamp(t["started_at"])
        per_conv[t["conversation_id"]] += 1
        per_month[(local.year, local.month)] += 1
        night += local.hour < 5
        hit("marathon", per_conv[t["conversation_id"]], targets["marathon"], ts)
        hit("grinder", per_month[(local.year, local.month)], targets["grinder"], ts)
        hit("owl", night, targets["owl"], ts)
        if (t["completion_tokens"] or 0) >= 200:
            hit("speed", t["tok_per_sec"] or 0, targets["speed"], ts)
    return {k: tuple(v) for k, v in out.items()}


def summary(db, now: float | None = None) -> dict:
    now = now or time.time()
    today = day_of(now)
    turns = db.all("SELECT * FROM turns")
    done = [t for t in turns if t["status"] == "complete"]
    total = sum(t["total_tokens"] or 0 for t in turns)
    current, longest = streaks({day_of(t["started_at"]) for t in done}, today)

    progress = _achievement_progress(turns)
    stored = {r["id"]: r["unlocked_at"] for r in db.all("SELECT * FROM achievements")}
    achievements = []
    for key, name, condition, target in ACHIEVEMENTS:
        value, when = progress[key]
        if when and key not in stored:
            db.run("INSERT OR IGNORE INTO achievements VALUES(?,?)", (key, when))
            stored[key] = when
        achievements.append({"id": key, "name": name, "condition": condition, "target": target,
                             "value": target if key in stored else min(value, target),
                             "unlocked_at": stored.get(key)})

    quests = DEFAULT_QUESTS | (db.get_setting("quests") or {})
    month = [t for t in turns if (day_of(t["started_at"]).year, day_of(t["started_at"]).month)
             == (today.year, today.month)]
    values = {
        "monthly_tokens": sum(t["total_tokens"] or 0 for t in month),
        "monthly_turns": sum(t["status"] == "complete" for t in month),
        "daily_turns": sum(day_of(t["started_at"]) == today for t in done),
        "streak_days": current,
    }
    names = {"monthly_tokens": "Monthly tokens", "monthly_turns": "Completed responses this month",
             "daily_turns": "Responses today", "streak_days": "Day streak"}
    return {
        "milestones": tier_for(total), "level": level_for(xp_for(turns)),
        "streak": {"current": current, "longest": longest},
        "achievements": achievements,
        "quests": [{"id": k, "name": names[k], "value": values[k], "target": quests[k],
                    "progress": min(1.0, values[k] / quests[k]) if quests[k] else 0} for k in names],
    }
