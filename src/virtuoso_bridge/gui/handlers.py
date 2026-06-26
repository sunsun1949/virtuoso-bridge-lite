"""Async handlers that wrap blocking VirtuosoClient / SSHClient calls.

All Virtuoso and SSH operations are synchronous and blocking (socket I/O,
SSH subprocess, file transfer).  This module runs them in a dedicated
thread pool so FastAPI's event loop never blocks.

.. note::

   ``VirtuosoClient`` creates a fresh TCP socket per call, and ``SSHClient``
   serialises mutating operations under a re-entrant lock.  Together these
   make concurrent access safe without per-call client instantiation.
"""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import logging
import threading
import tempfile
from pathlib import Path
from typing import Any

from virtuoso_bridge import VirtuosoClient, SSHClient, SpectreSimulator
from virtuoso_bridge.env import resolve_env_path, load_vb_env
from virtuoso_bridge.profile import resolve_profile, resolve_profile_info

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Thread pool — shared across all handlers
# ---------------------------------------------------------------------------

_MAX_WORKERS = 4
_executor: concurrent.futures.ThreadPoolExecutor | None = None
_lock = threading.RLock()


def _get_executor() -> concurrent.futures.ThreadPoolExecutor:
    global _executor
    if _executor is None:
        _executor = concurrent.futures.ThreadPoolExecutor(max_workers=_MAX_WORKERS)
    return _executor


async def run_in_thread(fn, *args, **kwargs):
    """Run a blocking callable in the shared thread pool."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_get_executor(), lambda: fn(*args, **kwargs))


# ---------------------------------------------------------------------------
# Shared state — lazily-initialised clients, one per profile
# ---------------------------------------------------------------------------

class ServerState:
    """Per-server mutable state, shared across REST and WebSocket handlers."""

    def __init__(self) -> None:
        self.profile: str | None = None
        self.env_path: Path | None = None
        self.ssh_client: SSHClient | None = None
        self.virtuoso_client: VirtuosoClient | None = None
        self.spectre_simulator: SpectreSimulator | None = None
        self._master_agent = None  # lazily initialised MasterAgent
        self.activity_log: list[dict[str, Any]] = []  # ring of last 200 entries
        self._max_activity = 200

    # -- activity log --------------------------------------------------------

    def log_activity(self, entry: dict[str, Any]) -> None:
        entry.setdefault("timestamp", None)  # caller can set a real timestamp
        self.activity_log.append(entry)
        if len(self.activity_log) > self._max_activity:
            self.activity_log = self.activity_log[-self._max_activity:]

    def get_activity(self, limit: int = 50) -> list[dict[str, Any]]:
        return list(reversed(self.activity_log[-limit:]))


# ---------------------------------------------------------------------------
# Status helpers
# ---------------------------------------------------------------------------

def _tunnel_status(profile: str | None) -> dict[str, Any]:
    """Check SSH tunnel liveness and return a status dict."""
    running = SSHClient.is_running(profile)
    state = SSHClient.read_state(profile)
    result: dict[str, Any] = {
        "running": running,
        "mode": state.get("mode") if state else None,
        "port": state.get("port") if state else None,
        "remote_host": state.get("remote_host") if state else None,
        "setup_path": state.get("setup_path") if state else None,
        "started_at": state.get("started_at") if state else None,
    }
    return result


def _daemon_status(vc: VirtuosoClient | None, profile: str | None) -> dict[str, Any]:
    """Check Virtuoso daemon connectivity."""
    result: dict[str, Any] = {"ok": False, "hostname": "", "version": "", "time": "", "workdir": ""}
    if vc is None:
        return result
    try:
        ok = vc.test_connection(timeout=5)
        result["ok"] = ok
        if ok:
            for skill_expr, key in [
                ("getHostName()", "hostname"),
                ("getVersion()", "version"),
                ("getCurrentTime()", "time"),
                ("getWorkingDir()", "workdir"),
            ]:
                try:
                    r = vc.execute_skill(skill_expr, timeout=5)
                    val = (r.output or "").strip().strip('"')
                    if val:
                        result[key] = val
                except Exception:
                    pass
    except Exception as exc:
        result["error"] = str(exc)
    return result


def _spectre_status(ssh_client: SSHClient | None, profile: str | None) -> dict[str, Any]:
    """Check Spectre simulator availability."""
    import os
    import shutil
    import subprocess

    result: dict[str, Any] = {"ok": False, "path": "", "version": ""}

    suffix = f"_{profile}" if profile else ""
    configured_host = os.getenv(f"VB_REMOTE_HOST{suffix}", "").strip() if profile is not None else os.getenv("VB_REMOTE_HOST", "").strip()

    from virtuoso_bridge.transport.tunnel import _is_localhost
    is_local = _is_localhost(configured_host) if configured_host else False

    if is_local:
        try:
            spectre_bin = (
                os.getenv(f"VB_SPECTRE_BIN{suffix}", "").strip()
                or os.getenv("VB_SPECTRE_BIN", "").strip()
            )
            spectre_path = spectre_bin or shutil.which("spectre")
            if spectre_path:
                result["ok"] = True
                result["path"] = spectre_path
                try:
                    proc = subprocess.run([spectre_path, "-V"], capture_output=True, text=True, timeout=10)
                    for line in (proc.stdout + proc.stderr).splitlines():
                        if line.strip().startswith("@(#)$CDS:"):
                            result["version"] = line.strip()
                            break
                except Exception:
                    pass
        except Exception as exc:
            result["error"] = str(exc)
    elif ssh_client is not None:
        try:
            # Reuse existing SSHClient's runner
            from virtuoso_bridge.spectre.runner import SpectreSimulator
            sim = SpectreSimulator.from_env(profile=profile, ssh_runner=ssh_client.ssh_runner)
            info = sim.check_license()
            result["ok"] = info.get("ok", False)
            result["path"] = info.get("spectre_path", "")
            result["version"] = info.get("version", "")
            result["licenses"] = info.get("licenses", [])
        except Exception as exc:
            result["error"] = str(exc)

    return result


def get_full_status(profile: str | None) -> dict[str, Any]:
    """Run a complete status check and return a structured dict."""
    import datetime

    from virtuoso_bridge import __version__

    load_vb_env()
    resolved = resolve_profile(profile) if profile else resolve_profile(None)

    tunnel = _tunnel_status(resolved)
    daemon: dict[str, Any] = {"ok": False}
    spectre: dict[str, Any] = {"ok": False}

    # Only check daemon/spectre if we have a path to connect
    if tunnel["running"] or tunnel.get("mode") == "local":
        try:
            vc = VirtuosoClient.from_env(profile=resolved)
            daemon = _daemon_status(vc, resolved)
        except Exception as exc:
            daemon["error"] = str(exc)

        try:
            ssh_client = SSHClient.from_env(keep_remote_files=True, profile=resolved)
            spectre = _spectre_status(ssh_client, resolved)
        except Exception as exc:
            spectre["error"] = str(exc)

    return {
        "version": __version__,
        "profile": resolved,
        "tunnel": tunnel,
        "daemon": daemon,
        "spectre": spectre,
        "checked_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }


# ---------------------------------------------------------------------------
# SKILL execution
# ---------------------------------------------------------------------------

def execute_skill_blocking(code: str, profile: str | None = None, timeout: int = 30) -> dict[str, Any]:
    """Execute a SKILL expression synchronously.  Call via ``run_in_thread``."""
    from virtuoso_bridge import VirtuosoClient
    from virtuoso_bridge.models import ExecutionStatus

    load_vb_env()
    resolved = resolve_profile(profile)

    # Wrap multi-statement input in progn(...) — mirrors cli_eval().
    wrapped = f"progn(\n{code}\n)"
    client = VirtuosoClient.from_env(profile=resolved)
    result = client.execute_skill(wrapped, timeout=timeout)

    return {
        "status": result.status.value if isinstance(result.status, ExecutionStatus) else str(result.status),
        "output": result.output or "",
        "errors": result.errors,
        "warnings": result.warnings,
        "execution_time": result.execution_time,
        "metadata": result.metadata,
    }


def execute_skill_file_blocking(file_path: str, profile: str | None = None, timeout: int = 60) -> dict[str, Any]:
    """Load and execute a SKILL .il file synchronously."""
    from virtuoso_bridge import VirtuosoClient
    from virtuoso_bridge.models import ExecutionStatus

    p = Path(file_path)
    if not p.is_file():
        return {"status": "error", "errors": [f"File not found: {file_path}"]}

    load_vb_env()
    resolved = resolve_profile(profile)
    client = VirtuosoClient.from_env(profile=resolved)
    result = client.execute_skill(p.read_text(encoding="utf-8"), timeout=timeout)

    return {
        "status": result.status.value if isinstance(result.status, ExecutionStatus) else str(result.status),
        "output": result.output or "",
        "errors": result.errors,
        "warnings": result.warnings,
        "execution_time": result.execution_time,
        "file": str(p),
    }


# ---------------------------------------------------------------------------
# Screenshot
# ---------------------------------------------------------------------------

def take_screenshot_blocking(target: str = "ciw", profile: str | None = None) -> dict[str, Any]:
    """Take a screenshot of a Virtuoso window. Returns base64-encoded PNG."""
    import tempfile

    from virtuoso_bridge import VirtuosoClient

    load_vb_env()
    resolved = resolve_profile(profile)
    client = VirtuosoClient.from_env(profile=resolved)

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        tmp_path = tmp.name

    try:
        # Resolve target: ciw, current, or window number
        resolved_target: str | int = target
        if target.isdigit():
            resolved_target = int(target)

        result = client.screenshot(output=tmp_path, target=resolved_target)
        if result.status.value != "success":
            return {"status": "error", "errors": result.errors or ["screenshot failed"]}

        data = Path(tmp_path).read_bytes()
        b64 = base64.b64encode(data).decode("ascii")
        return {"status": "success", "data": b64, "output": result.output}
    finally:
        try:
            Path(tmp_path).unlink(missing_ok=True)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# SKILL Finder
# ---------------------------------------------------------------------------

def find_skill_blocking(query: str, mode: str = "fuzzy", limit: int = 50,
                        include_desc: bool = False,
                        profile: str | None = None) -> list[dict[str, Any]]:
    """Search SKILL API documentation."""
    from virtuoso_bridge import VirtuosoClient

    load_vb_env()
    resolved = resolve_profile(profile)
    client = VirtuosoClient.from_env(profile=resolved)
    return client.find_skill(query, mode=mode, limit=limit, include_desc=include_desc)


def get_skill_info_blocking(func_name: str, profile: str | None = None) -> dict[str, Any] | None:
    """Get 'More Info' documentation for a SKILL function."""
    from virtuoso_bridge import VirtuosoClient

    load_vb_env()
    resolved = resolve_profile(profile)
    client = VirtuosoClient.from_env(profile=resolved)
    return client.get_skill_more_info(func_name)


# ---------------------------------------------------------------------------
# Profile / Settings
# ---------------------------------------------------------------------------

def get_settings_blocking() -> dict[str, Any]:
    """Read .env configuration and profile information."""
    import os
    from dotenv import dotenv_values

    load_vb_env()
    info = resolve_profile_info()
    env_path = resolve_env_path()

    variables: dict[str, str] = {}
    if env_path and env_path.exists():
        variables = dict(dotenv_values(env_path))

    # Mask sensitive values for display
    safe_vars: dict[str, str] = {}
    for k, v in variables.items():
        if any(s in k.upper() for s in ("KEY", "PASSWORD", "SECRET", "TOKEN")):
            safe_vars[k] = "********" if v else ""
        else:
            safe_vars[k] = v

    return {
        "env_path": str(env_path) if env_path else None,
        "profile": info.profile,
        "profile_source": info.source,
        "profile_path": str(info.path) if info.path else None,
        "variables": safe_vars,
    }


def save_settings_blocking(updates: dict[str, str]) -> dict[str, Any]:
    """Write updated .env values back to the resolved .env file."""
    import os
    from dotenv import dotenv_values, set_key

    load_vb_env()
    env_path = resolve_env_path()
    if env_path is None:
        return {"status": "error", "message": "No .env file found. Run `virtuoso-bridge init` first."}

    for key, value in updates.items():
        set_key(str(env_path), key, value)
        if value:
            os.environ[key] = value
        elif key in os.environ:
            del os.environ[key]

    return {"status": "success", "env_path": str(env_path)}


# ---------------------------------------------------------------------------
# Cleanup
# ---------------------------------------------------------------------------

def shutdown_executor() -> None:
    """Shut down the shared thread pool.  Called on server shutdown."""
    global _executor
    if _executor is not None:
        _executor.shutdown(wait=True)
        _executor = None
