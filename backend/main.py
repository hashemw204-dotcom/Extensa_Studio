"""HTTP API, static files and startup."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import analytics, config, gamification, hardware, transfer
from .chat import ChatService, active_messages, new_id
from .database import Database
from .events import Bus
from .extensa_client import ExtensaClient, ExtensaError
from .models import DEFAULT_QUESTS, DEFAULT_SETTINGS, Invalid, clean_settings

log = logging.getLogger("studio")
MAX_UPLOAD = 512 * 1024 * 1024


def create_app(cfg: dict | None = None, data: Path | None = None) -> Starlette:
    cfg = cfg or config.load()
    data = data or config.data_dir()
    db = Database(data / "studio.db")
    bus = Bus()
    # Answers left "generating" by a crash or power cut are marked honestly.
    db.run("UPDATE messages SET status='interrupted' WHERE status='generating'")

    def settings() -> dict:
        base = DEFAULT_SETTINGS | {"extensa_url": cfg["extensa_url"]}
        return base | (db.get_setting("app") or {})

    def client(s: dict | None = None) -> ExtensaClient:
        s = s or settings()
        return ExtensaClient(s["extensa_url"], cfg.get("api_key", ""), s["connect_timeout"], s["request_timeout"])

    chat = ChatService(db, bus, settings, client)
    tasks: set[asyncio.Task] = set()

    async def body(request: Request) -> dict:
        try:
            value = await request.json()
        except ValueError:
            raise Invalid("Request body must be JSON")
        if not isinstance(value, dict):
            raise Invalid("Request body must be a JSON object")
        return value

    async def index(_):
        return FileResponse(config.FRONTEND / "index.html")

    async def health(_):
        return JSONResponse({"app": config.APP_ID, "version": config.VERSION, "pid": os.getpid()})

    async def status(request):
        s = settings()
        if "url" in request.query_params:
            s = s | clean_settings({"extensa_url": request.query_params["url"]})
        c = client(s)
        out = {"url": c.base_url, "connected": False, "models": [], "selected": s["model"]}
        try:
            out["models"] = await c.models()
            out["connected"] = True
        except ExtensaError as exc:
            out["error"], out["error_kind"] = str(exc), exc.kind
            return JSONResponse(out)
        for name in ("health", "metrics"):
            try:
                out[name] = await c.get_json("/" + name)
            except ExtensaError as exc:
                out[name] = None
                out[name + "_error"] = str(exc)
        ids = [m["id"] for m in out["models"]]
        if not s["model"] and len(ids) == 1:
            out["selected"] = ids[0]
        out["model_ok"] = out["selected"] in ids
        with db.tx() as tx:
            for m in out["models"]:
                tx.execute("INSERT OR REPLACE INTO models VALUES(?,?,?,?)",
                           (m["id"], m.get("max_model_len"), m.get("owned_by"), time.time()))
        return JSONResponse(out)

    async def get_settings(_):
        return JSONResponse({"settings": settings(), "quests": DEFAULT_QUESTS | (db.get_setting("quests") or {}),
                             "data_dir": str(data)})

    async def put_settings(request):
        patch = await body(request)
        db.set_setting("app", (db.get_setting("app") or {}) | clean_settings(patch))
        return await get_settings(request)

    async def put_quests(request):
        patch = await body(request)
        quests = DEFAULT_QUESTS | (db.get_setting("quests") or {})
        for k, v in patch.items():
            if k not in DEFAULT_QUESTS or not isinstance(v, int) or not 1 <= v <= 10**10:
                raise Invalid("Quest targets must be whole numbers of at least 1")
            quests[k] = v
        db.set_setting("quests", quests)
        bus.publish("data")
        return JSONResponse(quests)

    async def list_conversations(request):
        q = request.query_params.get("q", "").strip()
        sql = "SELECT c.* FROM conversations c WHERE deleted_at IS NULL"
        args = []
        if q:
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            sql += (" AND (title LIKE ? ESCAPE '\\' OR EXISTS(SELECT 1 FROM messages m WHERE "
                    "m.conversation_id=c.id AND m.active=1 AND m.content LIKE ? ESCAPE '\\'))")
            args = [like, like]
        return JSONResponse(db.all(sql + " ORDER BY pinned DESC, updated_at DESC", args))

    async def create_conversation(_):
        cid, now = new_id(), time.time()
        db.insert("conversations", {"id": cid, "title": "New chat", "created_at": now, "updated_at": now})
        bus.publish("data", conversation_id=cid)
        return JSONResponse({"id": cid}, status_code=201)

    def need(cid: str) -> dict:
        row = db.one("SELECT * FROM conversations WHERE id=? AND deleted_at IS NULL", (cid,))
        if not row:
            raise Invalid("Conversation not found")
        return row

    async def get_conversation(request):
        conv = need(request.path_params["cid"])
        msgs = active_messages(db, conv["id"])
        turns = {t["id"]: t for t in db.all("SELECT * FROM turns WHERE conversation_id=?", (conv["id"],))}
        for m in msgs:
            m["turn"] = turns.get(m["turn_id"])
        return JSONResponse({**conv, "messages": msgs, "generating": conv["id"] in chat.running})

    async def patch_conversation(request):
        cid = need(request.path_params["cid"])["id"]
        patch = await body(request)
        if "title" in patch:
            title = str(patch["title"]).strip()[:120]
            if not title:
                raise Invalid("Title cannot be empty")
            db.run("UPDATE conversations SET title=? WHERE id=?", (title, cid))
        if "pinned" in patch:
            db.run("UPDATE conversations SET pinned=? WHERE id=?", (int(bool(patch["pinned"])), cid))
        if "system_prompt" in patch:
            db.run("UPDATE conversations SET system_prompt=? WHERE id=?", (str(patch["system_prompt"]), cid))
        bus.publish("data", conversation_id=cid)
        return JSONResponse({"ok": True})

    async def delete_conversation(request):
        cid = need(request.path_params["cid"])["id"]
        chat.stop(cid)
        with db.tx() as tx:  # messages are removed; anonymous usage numbers stay in the ledger
            tx.execute("DELETE FROM messages WHERE conversation_id=?", (cid,))
            tx.execute("UPDATE conversations SET deleted_at=?, title='(deleted)', system_prompt='' WHERE id=?",
                       (time.time(), cid))
            tx.execute("UPDATE turns SET conversation_title='(deleted)' WHERE conversation_id=?", (cid,))
        bus.publish("data", conversation_id=cid)
        return JSONResponse({"ok": True})

    async def clear_conversation(request):
        cid = need(request.path_params["cid"])["id"]
        if cid in chat.running:
            raise Invalid("Stop the response before clearing")
        db.run("DELETE FROM messages WHERE conversation_id=?", (cid,))
        bus.publish("data", conversation_id=cid)
        return JSONResponse({"ok": True})

    async def send(request):
        data_in = await body(request)
        cid = request.path_params["cid"]
        conv, history = chat.prepare(cid, data_in.get("mode", "send"), str(data_in.get("content", "")),
                                     data_in.get("message_id"))
        queue: asyncio.Queue = asyncio.Queue()
        # Runs independently of the browser connection: a page refresh does not lose the answer.
        task = asyncio.create_task(chat.generate(conv, history, queue.put_nowait))
        tasks.add(task)

        def finished(t):
            tasks.discard(t)
            if not t.cancelled() and t.exception():
                log.error("Generation task failed", exc_info=t.exception())
                queue.put_nowait({"type": "done", "status": "error", "turn": None,
                                  "error": f"Could not save the response: {t.exception()}"})

        task.add_done_callback(finished)

        async def stream():
            while True:
                item = await queue.get()
                yield f"data: {json.dumps(item)}\n\n"
                if item["type"] == "done":
                    return

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    async def stop(request):
        return JSONResponse({"stopping": chat.stop(request.path_params["cid"])})

    async def events(_):
        q = bus.subscribe()

        async def stream():
            try:
                yield ": connected\n\n"
                while not bus.closing:
                    try:
                        item = await asyncio.wait_for(q.get(), 1.0)
                        yield f"data: {json.dumps(item)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": ping\n\n"
            finally:
                bus.unsubscribe(q)

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    def view(fn):
        async def handler(request):
            return JSONResponse(fn(request))
        return handler

    async def live_hardware(_):
        return JSONResponse(await hardware.sample())

    def download(content, name, media):
        return Response(content, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})

    stamp = lambda: time.strftime("%Y%m%d-%H%M%S")

    async def export_json(_):
        return download(json.dumps(transfer.export_json(db)), f"extensa-studio-{stamp()}.json", "application/json")

    async def export_csv(_):
        return download("\ufeff" + transfer.export_csv(db), f"extensa-studio-turns-{stamp()}.csv", "text/csv")

    async def backup(_):
        target = Path(tempfile.gettempdir()) / f"studio-backup-{new_id()}.db"
        db.backup_to(target)
        return FileResponse(target, filename=f"extensa-studio-backup-{stamp()}.db",
                            background=BackgroundTask(target.unlink, missing_ok=True))

    async def upload(request) -> bytes:
        buf = bytearray()
        async for part in request.stream():
            buf += part
            if len(buf) > MAX_UPLOAD:
                raise Invalid("File is too large")
        return bytes(buf)

    async def import_data(request):
        try:
            doc = json.loads((await upload(request)).decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError):
            raise Invalid("That file is not valid JSON")
        dry = request.query_params.get("dry_run") == "1"
        try:
            report = transfer.import_json(db, doc, dry)
        except (sqlite3.Error, AttributeError, TypeError) as exc:
            raise Invalid(f"Could not import this file: {exc}")
        if not dry:
            bus.publish("data")
        return JSONResponse(report)

    def require_idle():
        if chat.running:
            raise Invalid("Wait for the current response to finish, or stop it first")

    async def restore(request):
        content = await upload(request)
        require_idle()
        tmp = data / f"restore-upload-{new_id()}.tmp"
        tmp.write_bytes(content)
        try:
            safety = db.restore_from(tmp)
        except ValueError as exc:
            raise Invalid(str(exc))
        finally:
            tmp.unlink(missing_ok=True)
        bus.publish("data")
        return JSONResponse({"ok": True, "safety_copy": str(safety)})

    async def clear(request):
        if (await body(request)).get("confirm") != "DELETE":
            raise Invalid('Type DELETE to confirm')
        require_idle()
        safety = data / f"before-clear-{stamp()}-{new_id()[:6]}.db"
        db.backup_to(safety)
        with db.tx() as tx:
            for table in ("messages", "conversations", "turns", "achievements"):
                tx.execute(f"DELETE FROM {table}")
        bus.publish("data")
        return JSONResponse({"ok": True, "safety_copy": str(safety)})

    async def shutdown(_):
        for cid in list(chat.running):
            chat.stop(cid)
        if tasks:
            await asyncio.wait(list(tasks), timeout=5)
        bus.close()
        server = getattr(app.state, "server", None)
        if server:
            server.should_exit = True
        return JSONResponse({"ok": True})

    routes = [
        Route("/", index),
        Route("/api/health", health),
        Route("/api/status", status),
        Route("/api/settings", get_settings),
        Route("/api/settings", put_settings, methods=["PUT"]),
        Route("/api/quests", put_quests, methods=["PUT"]),
        Route("/api/conversations", list_conversations),
        Route("/api/conversations", create_conversation, methods=["POST"]),
        Route("/api/conversations/{cid}", get_conversation),
        Route("/api/conversations/{cid}", patch_conversation, methods=["PATCH"]),
        Route("/api/conversations/{cid}", delete_conversation, methods=["DELETE"]),
        Route("/api/conversations/{cid}/clear", clear_conversation, methods=["POST"]),
        Route("/api/conversations/{cid}/chat", send, methods=["POST"]),
        Route("/api/conversations/{cid}/stop", stop, methods=["POST"]),
        Route("/api/events", events),
        Route("/api/overview", view(lambda r: analytics.overview(db))),
        Route("/api/explorer", view(lambda r: analytics.conversations(db))),
        Route("/api/explorer/{cid}", view(lambda r: analytics.inspector(db, r.path_params["cid"]))),
        Route("/api/monthly", view(lambda r: analytics.monthly(db, r.query_params.get("month") or None))),
        Route("/api/performance", view(lambda r: analytics.performance(db))),
        Route("/api/hardware", live_hardware),
        Route("/api/gamification", view(lambda r: gamification.summary(db))),
        Route("/api/export.json", export_json),
        Route("/api/export.csv", export_csv),
        Route("/api/backup", backup),
        Route("/api/import", import_data, methods=["POST"]),
        Route("/api/restore", restore, methods=["POST"]),
        Route("/api/clear", clear, methods=["POST"]),
        Route("/api/shutdown", shutdown, methods=["POST"]),
        Mount("/static", StaticFiles(directory=config.FRONTEND)),
    ]

    async def on_invalid(_, exc):
        return JSONResponse({"error": str(exc)}, status_code=400)

    async def on_db(_, exc):
        log.error("Database error", exc_info=exc)
        return JSONResponse({"error": f"Database error: {exc}"}, status_code=500)

    app = Starlette(routes=routes, middleware=[Middleware(Guard, host=cfg["host"])],
                    exception_handlers={Invalid: on_invalid, sqlite3.Error: on_db})
    app.state.db, app.state.chat = db, chat
    return app


class Guard:
    """Blocks other websites from driving this local server, and sets a strict CSP."""

    def __init__(self, app, host):
        self.app = app
        self.local_only = host in ("127.0.0.1", "localhost", "::1")

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin1"): v.decode("latin1") for k, v in scope["headers"]}
        host = headers.get("host", "")
        name = host.rsplit(":", 1)[0]
        origin = headers.get("origin")
        bad = (self.local_only and name not in ("127.0.0.1", "localhost", "[::1]")) or (
            origin is not None and origin != f"http://{host}")
        if bad:
            return await JSONResponse({"error": "Request blocked"}, status_code=403)(scope, receive, send)

        async def wrapped(message):
            if message["type"] == "http.response.start":
                message["headers"] = list(message.get("headers", [])) + [
                    (b"content-security-policy", b"default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                                 b"img-src 'self' data:; frame-ancestors 'none'"),
                    (b"x-content-type-options", b"nosniff"),
                ]
                if scope["path"].startswith("/static") or scope["path"] == "/":
                    message["headers"].append((b"cache-control", b"no-cache"))
            await send(message)

        await self.app(scope, receive, wrapped)


def already_running(url: str) -> bool:
    import httpx
    try:
        return httpx.get(url + "/api/health", timeout=2, trust_env=False).json().get("app") == config.APP_ID
    except Exception:
        return False


def main() -> int:
    import uvicorn

    cfg = config.load()
    url = f"http://127.0.0.1:{cfg['port']}"
    open_browser = "--no-browser" not in sys.argv
    if already_running(url):
        print(f"EXTENSA STUDIO is already running at {url}")
        if open_browser:
            webbrowser.open(url)
        return 0
    sock = socket.socket()
    if sys.platform != "win32":
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    else:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        sock.bind((cfg["host"], cfg["port"]))
    except OSError:
        print(f"\nERROR: port {cfg['port']} is used by another program.\n"
              f"Change \"port\" in config\\config.json (see config\\config.example.json), then start again.")
        return 2
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        app = create_app(cfg)
    except (sqlite3.Error, RuntimeError, OSError) as exc:
        print(f"\nERROR: could not open the database: {exc}\n"
              f"Your file was not changed. See README.md, 'Troubleshooting'.")
        return 3

    saved = app.state.db.get_setting("app") or {}
    extensa = saved.get("extensa_url", cfg["extensa_url"])
    try:
        models = asyncio.run(ExtensaClient(extensa, cfg.get("api_key", ""), 2.0).models())
        print(f"Extensa connected at {extensa}: {', '.join(m['id'] for m in models)}")
    except ExtensaError as exc:
        print(f"WARNING: {exc}\nThe app will still open and connect once Extensa is running.")

    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=5))
    app.state.server = server
    print(f"\nEXTENSA STUDIO is running at {url}\nKeep this window open. "
          f"Close it, or run STOP_EXTENSA_STUDIO.bat, to stop.\n")
    if open_browser:
        threading.Timer(1.0, webbrowser.open, (url,)).start()
    server.run(sockets=[sock])
    print("EXTENSA STUDIO stopped. Extensa was not touched.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
