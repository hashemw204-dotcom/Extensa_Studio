"""Runs one generation: persist, stream, measure, record."""
from __future__ import annotations

import asyncio
import json
import time
import uuid

from . import hardware
from .extensa_client import ExtensaError
from .models import Invalid
from .telemetry import TurnMeter

SAMPLING = ["temperature", "top_p", "top_k", "max_tokens", "repetition_penalty", "max_thinking_tokens"]


def new_id() -> str:
    return uuid.uuid4().hex


def active_messages(db, cid: str) -> list[dict]:
    return db.all("SELECT * FROM messages WHERE conversation_id=? AND active=1 ORDER BY seq", (cid,))


def build_payload(settings: dict, model: str, system_prompt: str, history: list[dict]) -> dict:
    messages = []
    if system_prompt.strip():
        messages.append({"role": "system", "content": system_prompt})
    for m in history:
        if m["role"] == "assistant":
            if not m["content"]:
                continue
            item = {"role": "assistant", "content": m["content"]}
            if m["reasoning"]:
                item["reasoning_content"] = m["reasoning"]
        else:
            item = {"role": m["role"], "content": m["content"]}
        messages.append(item)
    payload = {"model": model, "messages": messages, "stream": True,
               "stream_options": {"include_usage": True}}
    for key in SAMPLING:
        if settings.get(key) is not None:
            payload[key] = settings[key]
    if settings.get("reasoning_effort"):
        payload["reasoning_effort"] = settings["reasoning_effort"]
    return payload


class ChatService:
    def __init__(self, db, bus, settings_fn, client_fn):
        self.db, self.bus = db, bus
        self.settings = settings_fn
        self.client = client_fn
        self.running: dict[str, asyncio.Event] = {}  # conversation id -> stop flag

    def stop(self, cid: str) -> bool:
        ev = self.running.get(cid)
        if ev:
            ev.set()
        return bool(ev)

    def prepare(self, cid: str, mode: str, content: str, message_id: str | None):
        """Validate and write the user side of the turn. Returns the history to send."""
        db = self.db
        conv = db.one("SELECT * FROM conversations WHERE id=? AND deleted_at IS NULL", (cid,))
        if not conv:
            raise Invalid("Conversation not found")
        if cid in self.running:
            raise Invalid("A response is already being generated in this conversation")
        rows = active_messages(db, cid)
        now = time.time()
        with db.tx() as tx:
            if mode == "send":
                if not content.strip():
                    raise Invalid("Message is empty")
                self._add_user(tx, cid, content, now)
                if conv["title"] == "New chat" and not rows:
                    title = " ".join(content.split())[:60]
                    tx.execute("UPDATE conversations SET title=? WHERE id=?", (title, cid))
            elif mode in ("regenerate", "edit"):
                target = next((m for m in rows if m["id"] == message_id), None)
                wanted = "assistant" if mode == "regenerate" else "user"
                if not target or target["role"] != wanted:
                    raise Invalid(f"Choose a {wanted} message to {mode}")
                # Superseded messages are hidden, not deleted.
                tx.execute("UPDATE messages SET active=0 WHERE conversation_id=? AND seq>=?", (cid, target["seq"]))
                if mode == "edit":
                    if not content.strip():
                        raise Invalid("Message is empty")
                    self._add_user(tx, cid, content, now)
            elif mode == "continue":
                if not rows or rows[-1]["role"] != "assistant":
                    raise Invalid("There is no response to continue")
                self._add_user(tx, cid, "Continue from where you stopped.", now)
            else:
                raise Invalid("Unknown chat mode")
            tx.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, cid))
        history = active_messages(db, cid)
        if not history or history[-1]["role"] != "user":
            raise Invalid("Nothing to answer")
        self.running[cid] = asyncio.Event()
        return db.one("SELECT * FROM conversations WHERE id=?", (cid,)), history

    def _add_user(self, tx, cid, content, now):
        seq = tx.execute("SELECT COALESCE(MAX(seq),0)+1 FROM messages WHERE conversation_id=?", (cid,)).fetchone()[0]
        self.db.insert("messages", {"id": new_id(), "conversation_id": cid, "seq": seq, "role": "user",
                                    "content": content, "created_at": now}, conn=tx)

    async def generate(self, conv: dict, history: list[dict], emit):
        cid = conv["id"]
        stop = self.running[cid]
        try:
            await self._generate(conv, history, emit, stop)
        finally:
            self.running.pop(cid, None)
            self.bus.publish("data", conversation_id=cid)

    async def _generate(self, conv, history, emit, stop: asyncio.Event):
        db, cid = self.db, conv["id"]
        settings = self.settings()
        client = self.client()
        turn_id, msg_id = new_id(), new_id()
        text, reasoning = [], []
        finish_reason = error = fingerprint = None
        status = "complete"
        model, max_ctx, cold = settings["model"], None, None
        sampler = hardware.Sampler()
        meter = None
        seq = history[-1]["seq"] + 1
        seq = max(seq, db.one("SELECT COALESCE(MAX(seq),0)+1 n FROM messages WHERE conversation_id=?", (cid,))["n"])
        # The placeholder survives a crash, so an interrupted answer is never silently lost.
        db.insert("messages", {"id": msg_id, "conversation_id": cid, "seq": seq, "role": "assistant",
                               "status": "generating", "created_at": time.time(), "turn_id": turn_id})
        emit({"type": "start", "message_id": msg_id, "turn_id": turn_id})
        payload = None
        try:
            available = await client.models()
            ids = [m["id"] for m in available]
            if not model and len(ids) == 1:
                model = ids[0]
            if model not in ids:
                raise ExtensaError(f"Model '{model or '(none selected)'}' is not served by Extensa. "
                                   f"Available: {', '.join(ids) or 'none'}. Pick one in Settings.", "model")
            max_ctx = next((m.get("max_model_len") for m in available if m["id"] == model), None)
            try:
                cold = bool((await client.get_json("/health")).get("sleeping"))
            except ExtensaError:
                cold = None
            payload = build_payload(settings, model, conv["system_prompt"] or settings["system_prompt"], history)
            meter = TurnMeter()
            sampler.start()
            last_save = last_beat = time.monotonic()

            async def consume():
                nonlocal finish_reason, fingerprint, last_save, last_beat
                async for chunk in client.stream_chat(payload):
                    if chunk.get("usage"):
                        meter.usage = chunk["usage"]
                    fingerprint = chunk.get("system_fingerprint") or fingerprint
                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        if delta.get("role"):
                            meter.prefill_done()  # Extensa sends this when prefill finishes
                            emit({"type": "prefill", "ms": meter.elapsed_ms()})
                        for key, sink, name in (("reasoning_content", reasoning, "reasoning"),
                                                ("content", text, "content")):
                            piece = delta.get(key)
                            if piece:
                                meter.token()
                                sink.append(piece)
                                emit({"type": name, "text": piece, "elapsed_ms": meter.elapsed_ms()})
                        finish_reason = choice.get("finish_reason") or finish_reason
                    if time.monotonic() - last_save > 2:
                        last_save = time.monotonic()
                        db.run("UPDATE messages SET content=?, reasoning=? WHERE id=?",
                               ("".join(text), "".join(reasoning), msg_id))

            job = asyncio.create_task(consume())
            stopper = asyncio.create_task(stop.wait())
            try:
                await asyncio.wait({job, stopper}, return_when=asyncio.FIRST_COMPLETED)
                if job.done():
                    job.result()
                else:
                    status = "stopped"
            finally:
                stopper.cancel()
                if not job.done():
                    job.cancel()  # closes the socket, which cancels generation inside Extensa
                    try:
                        await job
                    except (asyncio.CancelledError, ExtensaError):
                        pass
        except ExtensaError as exc:
            status, error = ("interrupted" if exc.kind in ("interrupted", "timeout") and text else "error"), str(exc)
        except asyncio.CancelledError:
            status = "interrupted"
            raise
        except Exception as exc:  # recorded and shown; never silently dropped
            status, error = "error", f"Unexpected error: {exc.__class__.__name__}: {exc}"
        finally:
            answer, think = "".join(text), "".join(reasoning)
            meter = meter or TurnMeter()
            record = meter.record(status, answer, think)
            record.update(sampler.stop())
            record.update({
                "id": turn_id, "conversation_id": cid,
                "conversation_title": db.one("SELECT title FROM conversations WHERE id=?", (cid,))["title"],
                "model": model or None, "finish_reason": finish_reason, "error": error,
                "context_limit": max_ctx, "cold_start": None if cold is None else int(cold),
                "params": json.dumps({k: v for k, v in (payload or {}).items()
                                      if k not in ("messages", "model", "stream", "stream_options")}
                                     | ({"seed_fingerprint": fingerprint} if fingerprint else {})),
            })
            with db.tx() as tx:
                db.insert("turns", record, conn=tx)
                tx.execute("UPDATE messages SET content=?, reasoning=?, status=? WHERE id=?",
                           (answer, think, status, msg_id))
                tx.execute("UPDATE conversations SET updated_at=?, model=COALESCE(?,model) WHERE id=?",
                           (time.time(), model or None, cid))
            emit({"type": "done", "status": status, "error": error, "turn": record})
