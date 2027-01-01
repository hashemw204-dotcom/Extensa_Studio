"""Client for Extensa's HTTP API.

Written against dialectmaterial/extensa (src/server): GET /health, GET /v1/models,
GET /metrics, POST /v1/chat/completions (SSE). Closing the connection cancels
generation. The chat endpoint does not validate the "model" field, so the app
checks the identifier against /v1/models itself.
"""
from __future__ import annotations

import json

import httpx


class ExtensaError(Exception):
    def __init__(self, message: str, kind: str = "error"):
        super().__init__(message)
        self.kind = kind


class ExtensaClient:
    def __init__(self, base_url: str, api_key: str = "", connect_timeout=5.0, request_timeout=600.0):
        self.base_url = base_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.connect_timeout = connect_timeout
        self.request_timeout = request_timeout

    def _client(self, read: float) -> httpx.AsyncClient:
        # trust_env=False: a system proxy must never intercept loopback traffic.
        return httpx.AsyncClient(base_url=self.base_url, headers=self.headers, trust_env=False,
                                 timeout=httpx.Timeout(read, connect=self.connect_timeout))

    def _explain(self, exc: Exception) -> ExtensaError:
        if isinstance(exc, httpx.ConnectTimeout):
            return ExtensaError(f"Connection to Extensa at {self.base_url} timed out.", "timeout")
        if isinstance(exc, httpx.ConnectError):
            return ExtensaError(f"Extensa is not reachable at {self.base_url}. Start Extensa, then retry.", "offline")
        if isinstance(exc, httpx.TimeoutException):
            return ExtensaError("Extensa did not answer within the request timeout.", "timeout")
        return ExtensaError(f"Connection to Extensa failed: {exc.__class__.__name__}: {exc}", "interrupted")

    @staticmethod
    def _http_error(status: int, body: bytes) -> ExtensaError:
        try:
            msg = json.loads(body)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            msg = body[:300].decode("utf-8", "replace")
        if status == 401:
            msg = "Extensa requires an API key. Set EXTENSA_API_KEY in the .env file."
        return ExtensaError(f"Extensa returned HTTP {status}: {msg}", "http")

    async def get_json(self, path: str) -> dict:
        try:
            async with self._client(self.connect_timeout) as c:
                r = await c.get(path)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise self._explain(exc) from exc
        if r.status_code != 200:
            raise self._http_error(r.status_code, r.content)
        try:
            data = r.json()
        except ValueError as exc:
            raise ExtensaError(f"{path} did not return JSON. Is this really an Extensa server?", "malformed") from exc
        if not isinstance(data, dict):
            raise ExtensaError(f"{path} returned an unexpected shape.", "malformed")
        return data

    async def models(self) -> list[dict]:
        data = (await self.get_json("/v1/models")).get("data")
        if not isinstance(data, list):
            raise ExtensaError("/v1/models returned no model list.", "malformed")
        return [m for m in data if isinstance(m, dict) and m.get("id")]

    async def stream_chat(self, payload: dict):
        """Yield parsed SSE JSON objects. Raises ExtensaError on any failure."""
        done = False
        try:
            async with self._client(self.request_timeout) as c:
                async with c.stream("POST", "/v1/chat/completions", json=payload) as r:
                    if r.status_code != 200:
                        raise self._http_error(r.status_code, await r.aread())
                    async for line in r.aiter_lines():
                        if not line.startswith("data:"):
                            continue  # blank lines and ": keepalive" comments
                        data = line[5:].strip()
                        if data == "[DONE]":
                            done = True
                            break
                        try:
                            obj = json.loads(data)
                            if not isinstance(obj, dict):
                                raise ValueError
                        except ValueError as exc:
                            raise ExtensaError("Extensa sent a malformed stream event.", "malformed") from exc
                        if obj.get("error"):
                            err = obj["error"]
                            raise ExtensaError(str(err.get("message", err) if isinstance(err, dict) else err), "server")
                        yield obj
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise self._explain(exc) from exc
        if not done:
            raise ExtensaError("The stream ended before Extensa finished the response.", "interrupted")
