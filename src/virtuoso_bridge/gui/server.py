"""FastAPI server for the Virtuoso Bridge GUI.

Creates a FastAPI application with REST endpoints and a WebSocket endpoint
for real-time status updates.  Serves a single-page HTML frontend at ``/``.

Usage::

    from virtuoso_bridge.gui import make_app, run_server
    app = make_app()
    run_server(app, host="127.0.0.1", port=9080)
"""

from __future__ import annotations

import json
import logging
import traceback
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse

from virtuoso_bridge.gui.handlers import (
    ServerState,
    execute_skill_blocking,
    execute_skill_file_blocking,
    find_skill_blocking,
    get_full_status,
    get_settings_blocking,
    get_skill_info_blocking,
    run_in_thread,
    save_settings_blocking,
    shutdown_executor,
    take_screenshot_blocking,
)
from virtuoso_bridge.gui.websocket import manager

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Shared server state
# ---------------------------------------------------------------------------

_state = ServerState()


def get_state() -> ServerState:
    return _state


# ---------------------------------------------------------------------------
# FastAPI application factory
# ---------------------------------------------------------------------------

def make_app(profile: str | None = None, env_path: Path | None = None) -> FastAPI:
    """Create and configure the FastAPI application.

    Parameters
    ----------
    profile:
        Resolved connection profile name (or *None* for default).
    env_path:
        Explicit ``.env`` file path (already resolved).
    """
    # Suppress uvicorn access logs at INFO so they don't drown out
    # meaningful output, but keep WARNING+ for errors.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)

    app = FastAPI(
        title="Virtuoso Bridge GUI",
        version="0.7.0",
        docs_url=None,    # hide OpenAPI docs in production
        redoc_url=None,
    )

    # CORS — allow localhost origins (VS Code webview, browser tabs)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:*",
            "http://127.0.0.1:*",
            "vscode-webview://*",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Store resolved profile / env for handlers to use
    _state.profile = profile
    _state.env_path = env_path

    # Register the status callback on the WebSocket manager
    manager.set_status_callback(lambda: get_full_status(_state.profile))

    # -- exception handler ---------------------------------------------------

    @app.exception_handler(Exception)
    async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        """Catch-all: return structured error without leaking stack traces."""
        logger.error(f"Unhandled exception on {request.url}: {exc}")
        return JSONResponse(
            status_code=500,
            content={
                "status": "error",
                "message": str(exc),
                "detail": traceback.format_exc() if logger.isEnabledFor(logging.DEBUG) else None,
            },
        )

    # =======================================================================
    # REST endpoints
    # =======================================================================

    # -- health --------------------------------------------------------------

    @app.get("/api/health")
    async def health():
        return {"status": "ok"}

    # -- status --------------------------------------------------------------

    @app.get("/api/status")
    async def api_status():
        """Full health check: tunnel, daemon, spectre."""
        return await run_in_thread(get_full_status, _state.profile)

    # -- tunnel management ---------------------------------------------------

    @app.post("/api/start")
    async def api_start():
        """Start the SSH tunnel and deploy the daemon."""
        from virtuoso_bridge import SSHClient

        def _start():
            ssh = SSHClient.from_env(keep_remote_files=True, profile=_state.profile)
            ssh.warm()
            _state.ssh_client = ssh
            return {"status": "success", "message": "Tunnel started"}

        try:
            return await run_in_thread(_start)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))

    @app.post("/api/stop")
    async def api_stop():
        """Stop the SSH tunnel."""
        from virtuoso_bridge import SSHClient

        def _stop():
            if not SSHClient.is_running(_state.profile):
                return {"status": "success", "message": "No tunnel was running"}
            ssh = SSHClient.from_env(keep_remote_files=True, profile=_state.profile)
            ssh.stop()
            _state.ssh_client = None
            return {"status": "success", "message": "Tunnel stopped"}

        return await run_in_thread(_stop)

    @app.post("/api/restart")
    async def api_restart():
        """Restart the SSH tunnel."""
        from virtuoso_bridge import SSHClient

        def _restart():
            if SSHClient.is_running(_state.profile):
                ssh = SSHClient.from_env(keep_remote_files=True, profile=_state.profile)
                ssh.stop()
            ssh2 = SSHClient.from_env(keep_remote_files=True, profile=_state.profile)
            ssh2.warm()
            _state.ssh_client = ssh2
            return {"status": "success", "message": "Tunnel restarted"}

        return await run_in_thread(_restart)

    # -- SKILL execution -----------------------------------------------------

    @app.post("/api/eval")
    async def api_eval(request: Request):
        """Execute a SKILL expression."""
        body = await request.json()
        code = body.get("code", "")
        timeout = int(body.get("timeout", 30))

        if not code.strip():
            raise HTTPException(status_code=400, detail="code is required")

        result = await run_in_thread(execute_skill_blocking, code, _state.profile, timeout)

        # Log to activity
        _state.log_activity({
            "type": "eval",
            "code": code[:200],
            "status": result.get("status"),
            "execution_time": result.get("execution_time"),
        })

        return result

    @app.post("/api/load")
    async def api_load(request: Request):
        """Load and execute a SKILL .il file.

        Accepts either a ``file_path`` (string — path on the local machine)
        or a file upload (multipart).  The ``file_path`` form is simpler for
        local use; the upload form is for remote GUI access.
        """
        content_type = request.headers.get("content-type", "")
        if "multipart/form-data" in content_type:
            # File upload path
            form = await request.form()
            uploaded: UploadFile | None = form.get("file")  # type: ignore[assignment]
            if uploaded is None:
                raise HTTPException(status_code=400, detail="No file provided")
            import tempfile
            with tempfile.NamedTemporaryFile(suffix=".il", delete=False) as tmp:
                tmp.write(await uploaded.read())
                tmp_path = tmp.name
            timeout = int(form.get("timeout", 60))  # type: ignore[arg-type]
        else:
            body = await request.json()
            tmp_path = body.get("file_path", "")
            timeout = int(body.get("timeout", 60))

        result = await run_in_thread(execute_skill_file_blocking, tmp_path, _state.profile, timeout)

        _state.log_activity({
            "type": "load",
            "file": str(tmp_path),
            "status": result.get("status"),
        })

        return result

    # -- windows -------------------------------------------------------------

    @app.get("/api/windows")
    async def api_windows():
        """List open Virtuoso windows."""
        from virtuoso_bridge import VirtuosoClient

        def _list():
            client = VirtuosoClient.from_env(profile=_state.profile)
            return client.list_windows()

        try:
            return await run_in_thread(_list)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))

    # -- screenshot ----------------------------------------------------------

    @app.post("/api/screenshot")
    async def api_screenshot(request: Request):
        """Take a screenshot of a Virtuoso window. Returns base64 PNG."""
        body = await request.json()
        target = body.get("target", "ciw")

        result = await run_in_thread(take_screenshot_blocking, target, _state.profile)
        if result.get("status") == "error":
            raise HTTPException(status_code=500, detail=result.get("errors", ["screenshot failed"]))
        return result

    # -- SKILL Finder --------------------------------------------------------

    @app.get("/api/skill-find")
    async def api_skill_find(query: str = "", mode: str = "fuzzy",
                              limit: int = 50, include_desc: bool = False):
        """Search SKILL API documentation."""
        if not query.strip():
            raise HTTPException(status_code=400, detail="query is required")
        return await run_in_thread(
            find_skill_blocking, query, mode, limit, include_desc, _state.profile
        )

    @app.get("/api/skill-info/{func_name:path}")
    async def api_skill_info(func_name: str):
        """Get detailed documentation for a SKILL function."""
        result = await run_in_thread(get_skill_info_blocking, func_name, _state.profile)
        if result is None:
            raise HTTPException(status_code=404, detail=f"No info found for: {func_name}")
        return result

    # -- X11 dialog management -----------------------------------------------

    @app.get("/api/x11-windows")
    async def api_x11_windows():
        """List X11 windows related to Virtuoso."""
        import os
        from virtuoso_bridge.virtuoso import x11
        from virtuoso_bridge.transport.ssh import SSHRunner

        suffix = f"_{_state.profile}" if _state.profile else ""
        remote_host = os.getenv(f"VB_REMOTE_HOST{suffix}", "").strip()
        remote_user = os.getenv(f"VB_REMOTE_USER{suffix}", "").strip()
        jump_host = os.getenv(f"VB_JUMP_HOST{suffix}", "").strip() or None
        jump_user = os.getenv(f"VB_JUMP_USER{suffix}", remote_user).strip() or None

        if not remote_host:
            raise HTTPException(status_code=400, detail="VB_REMOTE_HOST not set")

        def _list():
            runner = SSHRunner(
                host=remote_host, user=remote_user,
                jump_host=jump_host, jump_user=jump_user,
            )
            return x11.list_windows(runner, remote_user, profile=_state.profile)

        return await run_in_thread(_list)

    @app.post("/api/dismiss-dialog")
    async def api_dismiss_dialog():
        """Dismiss blocking Virtuoso GUI dialogs."""
        import os
        from virtuoso_bridge.virtuoso import x11
        from virtuoso_bridge.transport.ssh import SSHRunner

        suffix = f"_{_state.profile}" if _state.profile else ""
        remote_host = os.getenv(f"VB_REMOTE_HOST{suffix}", "").strip()
        remote_user = os.getenv(f"VB_REMOTE_USER{suffix}", "").strip()
        jump_host = os.getenv(f"VB_JUMP_HOST{suffix}", "").strip() or None
        jump_user = os.getenv(f"VB_JUMP_USER{suffix}", remote_user).strip() or None

        if not remote_host:
            raise HTTPException(status_code=400, detail="VB_REMOTE_HOST not set")

        def _dismiss():
            runner = SSHRunner(
                host=remote_host, user=remote_user,
                jump_host=jump_host, jump_user=jump_user,
            )
            return x11.dismiss_dialogs(runner, remote_user, profile=_state.profile)

        return await run_in_thread(_dismiss)

    @app.post("/api/dismiss-window")
    async def api_dismiss_window(request: Request):
        """Dismiss a specific X11 window by ID."""
        body = await request.json()
        window_id = body.get("window_id", "")
        action = body.get("action", "enter")

        import os
        from virtuoso_bridge.virtuoso import x11
        from virtuoso_bridge.transport.ssh import SSHRunner

        suffix = f"_{_state.profile}" if _state.profile else ""
        remote_host = os.getenv(f"VB_REMOTE_HOST{suffix}", "").strip()
        remote_user = os.getenv(f"VB_REMOTE_USER{suffix}", "").strip()
        jump_host = os.getenv(f"VB_JUMP_HOST{suffix}", "").strip() or None
        jump_user = os.getenv(f"VB_JUMP_USER{suffix}", remote_user).strip() or None

        def _dismiss():
            runner = SSHRunner(
                host=remote_host, user=remote_user,
                jump_host=jump_host, jump_user=jump_user,
            )
            return x11.dismiss_window(
                runner, remote_user, window_id,
                action=action, profile=_state.profile,
            )

        return await run_in_thread(_dismiss)

    # -- settings ------------------------------------------------------------

    @app.get("/api/settings")
    async def api_get_settings():
        """Get current .env configuration and profile information."""
        return await run_in_thread(get_settings_blocking)

    @app.post("/api/settings")
    async def api_update_settings(request: Request):
        """Update .env values and write them to disk."""
        body = await request.json()
        result = await run_in_thread(save_settings_blocking, body)
        if result.get("status") == "error":
            raise HTTPException(status_code=400, detail=result.get("message", "Save failed"))
        return result

    # -- activity log --------------------------------------------------------

    @app.get("/api/activity")
    async def api_activity(limit: int = 50):
        """Get the recent activity log."""
        return _state.get_activity(limit)

    # -- AI Agent Chat (SSE streaming) ---------------------------------------

    @app.post("/api/chat")
    async def api_chat(request: Request):
        """Chat with the Master Agent. Returns SSE stream of agent responses.

        Request body: ``{"message": "分析当前运放电路"}``
        Response: Server-Sent Events stream with JSON chunks.
        """
        from fastapi.responses import StreamingResponse
        from virtuoso_bridge.agent.master import MasterAgent

        body = await request.json()
        message = body.get("message", "").strip()
        if not message:
            raise HTTPException(status_code=400, detail="message is required")

        # Lazy-init the master agent
        if _state._master_agent is None:
            _state._master_agent = MasterAgent()

        master: MasterAgent = _state._master_agent  # type: ignore[assignment]

        async def event_stream():
            import json as _json
            try:
                for chunk in await run_in_thread(lambda: list(master.chat_stream(message))):
                    yield f"data: {_json.dumps(chunk, ensure_ascii=False)}\n\n"
            except Exception as exc:
                logger.error(f"Chat error: {exc}")
                yield f"data: {_json.dumps({'type': 'error', 'content': str(exc)}, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/chat/reset")
    async def api_chat_reset():
        """Reset the Master Agent conversation history."""
        _state._master_agent = None
        return {"status": "success", "message": "Chat history cleared"}

    @app.get("/api/llm-info")
    async def api_llm_info():
        """Return current LLM configuration (provider, model, base URL)."""
        import os
        from virtuoso_bridge.agent.llm import _resolve_provider, _resolve_model, _resolve_base_url

        provider = _resolve_provider()
        return {
            "provider": provider,
            "model": _resolve_model(provider),
            "base_url": _resolve_base_url(provider),
            "api_key_set": bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("OPENAI_API_KEY") or os.getenv("VB_LLM_API_KEY")),
        }

    # =======================================================================
    # WebSocket
    # =======================================================================

    @app.websocket("/ws")
    async def ws_endpoint(websocket: WebSocket):
        client_id = await manager.connect(websocket)
        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    data = json.loads(raw)
                except json.JSONDecodeError:
                    await manager.send_to(client_id, {
                        "type": "error",
                        "message": "Invalid JSON",
                    })
                    continue
                await manager.handle_message(client_id, data)
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            logger.warning(f"WebSocket error [{client_id}]: {exc}")
        finally:
            await manager.disconnect(client_id)

    # =======================================================================
    # Frontend — serve the single-page HTML
    # =======================================================================

    @app.get("/")
    async def index():
        """Serve the GUI frontend."""
        from virtuoso_bridge.datafiles import read_resource
        try:
            html = read_resource("virtuoso_bridge.gui.resources", "gui.html")
        except Exception:
            html = """<!doctype html><html><body>
<h1>Virtuoso Bridge GUI</h1>
<p>The GUI frontend file (gui.html) has not been built yet. Run Phase 5.</p>
</body></html>"""
        return HTMLResponse(content=html)

    # -- shutdown ------------------------------------------------------------

    @app.on_event("shutdown")
    async def on_shutdown():
        """Clean up resources on server exit."""
        logger.info("Shutting down GUI server...")
        shutdown_executor()

    return app


# ---------------------------------------------------------------------------
# Convenience runner
# ---------------------------------------------------------------------------

def run_server(app: FastAPI, *, host: str = "127.0.0.1", port: int = 9080,
               log_level: str = "info") -> None:
    """Start the uvicorn server.  Does not return."""
    import uvicorn
    uvicorn.run(app, host=host, port=port, log_level=log_level)
