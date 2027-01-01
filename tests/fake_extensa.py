"""A stand-in that reproduces the response shapes in Extensa's server source. Not a model."""
import asyncio
import json

from starlette.applications import Starlette
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

MODEL = "qwen4-35b-a3b"


def make_app(state=None):
    state = state if state is not None else {}
    state.setdefault("mode", "ok")
    state.setdefault("requests", [])
    state.setdefault("cancelled", 0)

    async def health(_):
        return JSONResponse({"status": "ok", "sleeping": False, "model": MODEL, "max_ctx": 32768})

    async def models(_):
        return JSONResponse({"object": "list", "data": [
            {"id": MODEL, "object": "model", "owned_by": "extensa", "max_model_len": 32768}]})

    async def metrics(_):
        return JSONResponse({"status": "awake", "model": MODEL, "max_ctx": 32768, "current_pos": 120,
                             "requests_total": len(state["requests"]), "prefix_cache_hit_ratio": 0.5,
                             "expert_cache": {"decode_hit_rate_pct": 91.2},
                             "speculative": {"enabled": True, "avg_tokens_per_round": 2.4}})

    async def chat(request):
        payload = await request.json()
        state["requests"].append(payload)
        mode = state["mode"]
        if mode == "http500":
            return JSONResponse({"error": {"message": "cuda out of memory", "type": "server_error"}}, 500)
        prompt = sum(len(m["content"]) for m in payload["messages"]) // 4 + 10
        pieces = ["Here ", "is **code**:\n\n", "```python\n", "print('hi')\n", "```\n", "Done."]
        if mode == "slow":
            pieces = [f"word{i} " for i in range(400)]

        def event(delta, finish=None, usage=None):
            obj = {"id": "chatcmpl-extensa-1", "object": "chat.completion.chunk", "model": MODEL,
                   "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            if usage:
                obj["usage"] = usage
            return f"data: {json.dumps(obj)}\n\n"

        async def stream():
            try:
                yield ": keepalive\n\n"
                await asyncio.sleep(0.05)
                yield event({"role": "assistant"})
                yield event({"reasoning_content": "Thinking about it. "})
                for i, p in enumerate(pieces):
                    await asyncio.sleep(0.05)
                    if i == 2 and mode == "malformed":
                        yield "data: {not json\n\n"
                    if i == 2 and mode == "drop":
                        return
                    if i == 2 and mode == "error":
                        yield 'data: {"error":{"message":"generation error","type":"server_error"}}\n\n'
                        return
                    yield event({"content": p})
                usage = None
                if mode != "nousage":
                    usage = {"prompt_tokens": prompt, "completion_tokens": 40,
                             "completion_tokens_details": {"reasoning_tokens": 5},
                             "total_tokens": prompt + 40, "prompt_tokens_details": {"cached_tokens": 3}}
                yield event({}, "stop", usage)
                yield "data: [DONE]\n\n"
            except asyncio.CancelledError:
                state["cancelled"] += 1
                raise

        return StreamingResponse(stream(), media_type="text/event-stream")

    return Starlette(routes=[Route("/health", health), Route("/v1/models", models), Route("/metrics", metrics),
                             Route("/v1/chat/completions", chat, methods=["POST"])])
