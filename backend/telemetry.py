"""Turn timing and token accounting. Never derives token counts from stream chunks."""
from __future__ import annotations

import json
import time


def estimate_tokens(text: str) -> int:
    """Rough estimate (about 4 characters per token). Always labelled as an estimate."""
    return (len(text) + 3) // 4 if text else 0


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


class TurnMeter:
    def __init__(self, clock=time.perf_counter, wall=time.time):
        self.clock, self.wall = clock, wall
        self.t0 = clock()
        self.started_at = wall()
        self.t_prefill = self.t_first = self.t_end = None
        self.first_token_at = None
        self.usage: dict = {}

    def prefill_done(self):
        if self.t_prefill is None:
            self.t_prefill = self.clock()

    def token(self):
        if self.t_first is None:
            self.t_first = self.clock()
            self.first_token_at = self.wall()

    def finish(self):
        if self.t_end is None:
            self.t_end = self.clock()

    def elapsed_ms(self) -> float:
        return ((self.t_end or self.clock()) - self.t0) * 1000

    def record(self, status: str, text: str, reasoning: str) -> dict:
        self.finish()
        duration = (self.t_end - self.t0) * 1000
        u = self.usage
        prompt = _int(u.get("prompt_tokens"))
        completion = _int(u.get("completion_tokens"))
        think = _int((u.get("completion_tokens_details") or {}).get("reasoning_tokens"))
        cached = _int((u.get("prompt_tokens_details") or {}).get("cached_tokens"))
        # Reasoning tokens are already inside completion_tokens: never add them again.
        total = prompt + completion if prompt is not None and completion is not None else None
        tps = completion / (duration / 1000) if completion is not None and duration > 0 else None
        decode = None
        if completion and completion > 1 and self.t_first is not None:
            span = self.t_end - self.t_first
            if span >= 0.05:
                decode = (completion - 1) / span
        return {
            "started_at": self.started_at,
            "first_token_at": self.first_token_at,
            "ended_at": self.wall(),
            "duration_ms": duration,
            "ttft_ms": (self.t_first - self.t0) * 1000 if self.t_first is not None else None,
            "prefill_ms": (self.t_prefill - self.t0) * 1000 if self.t_prefill is not None else None,
            "prompt_tokens": prompt, "completion_tokens": completion, "reasoning_tokens": think,
            "cached_tokens": cached, "total_tokens": total,
            "tok_per_sec": tps, "decode_tok_per_sec": decode,
            "estimated_completion_tokens": None if completion is not None else estimate_tokens(text + reasoning),
            "status": status,
            "provenance": json.dumps({
                "tokens": "extensa_usage" if completion is not None else "unavailable",
                "timing": "studio_monotonic_clock",
            }),
        }
