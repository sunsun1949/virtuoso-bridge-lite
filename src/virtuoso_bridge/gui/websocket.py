"""WebSocket connection manager for the GUI server.

Manages WebSocket client connections and runs a background status-poller
that broadcasts tunnel/daemon/spectre status to all subscribed clients.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger(__name__)


class ConnectionManager:
    """Track connected WebSocket clients and fan-out status updates.

    A single background task polls the Virtuoso/SSH bridge status
    periodically and broadcasts to every client that has subscribed
    via ``{"type": "subscribe_status", "interval_seconds": N}``.
    """

    def __init__(self) -> None:
        self._connections: dict[str, WebSocket] = {}  # client_id -> WebSocket
        self._subscriptions: dict[str, int] = {}  # client_id -> interval_seconds
        self._counter = 0
        self._poller_task: asyncio.Task | None = None
        self._status_callback = None  # callable() -> dict — set by server

    def set_status_callback(self, cb) -> None:
        """Register a callable that returns the current status dict."""
        self._status_callback = cb

    async def connect(self, websocket: WebSocket) -> str:
        await websocket.accept()
        self._counter += 1
        client_id = f"ws-{self._counter}"
        self._connections[client_id] = websocket
        logger.info(f"WebSocket connected: {client_id} (total: {len(self._connections)})")

        # Start the poller if this is the first connection
        if self._poller_task is None or self._poller_task.done():
            self._poller_task = asyncio.create_task(self._status_poller())

        return client_id

    async def disconnect(self, client_id: str) -> None:
        ws = self._connections.pop(client_id, None)
        self._subscriptions.pop(client_id, None)
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass
        logger.info(f"WebSocket disconnected: {client_id} (total: {len(self._connections)})")

        # Stop the poller if no clients remain
        if not self._connections and self._poller_task is not None:
            self._poller_task.cancel()
            self._poller_task = None

    async def send_to(self, client_id: str, data: dict[str, Any]) -> bool:
        """Send a JSON message to a specific client. Returns True on success."""
        ws = self._connections.get(client_id)
        if ws is None:
            return False
        try:
            await ws.send_json(data)
            return True
        except Exception:
            await self.disconnect(client_id)
            return False

    async def broadcast(self, data: dict[str, Any]) -> None:
        """Send a JSON message to all connected clients."""
        dead: list[str] = []
        for cid, ws in self._connections.items():
            try:
                await ws.send_json(data)
            except Exception:
                dead.append(cid)
        for cid in dead:
            await self.disconnect(cid)

    async def broadcast_status(self) -> None:
        """Poll status and broadcast to all subscribed clients."""
        if self._status_callback is None:
            return
        try:
            status = await self._run_status_check()
            msg = {"type": "status_update", **status}
            await self.broadcast(msg)
        except Exception as exc:
            logger.error(f"Status poll failed: {exc}")

    async def _run_status_check(self) -> dict[str, Any]:
        """Run the status callback in a thread to avoid blocking the event loop."""
        if self._status_callback is None:
            return {}
        # The callback may itself be async or sync; handle both.
        cb = self._status_callback
        if asyncio.iscoroutinefunction(cb):
            return await cb()
        else:
            return await asyncio.get_running_loop().run_in_executor(None, cb)

    async def _status_poller(self) -> None:
        """Background loop: poll status every few seconds and broadcast."""
        while True:
            try:
                # Determine the shortest requested interval among subscribers,
                # defaulting to 10 s.
                intervals = list(self._subscriptions.values())
                delay = min(intervals) if intervals else 10
                await asyncio.sleep(delay)

                if not self._connections:
                    break

                await self.broadcast_status()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error(f"Status poller error: {exc}")
                await asyncio.sleep(10)

    async def handle_message(self, client_id: str, data: dict[str, Any]) -> None:
        """Process an incoming WebSocket message from a client."""
        msg_type = data.get("type", "")

        if msg_type == "subscribe_status":
            interval = int(data.get("interval_seconds", 10))
            interval = max(2, min(interval, 60))  # clamp 2-60s
            self._subscriptions[client_id] = interval
            await self.send_to(client_id, {
                "type": "subscribed",
                "interval_seconds": interval,
            })
        elif msg_type == "unsubscribe_status":
            self._subscriptions.pop(client_id, None)
            await self.send_to(client_id, {"type": "unsubscribed"})
        elif msg_type == "ping":
            await self.send_to(client_id, {"type": "pong"})
        else:
            await self.send_to(client_id, {
                "type": "error",
                "message": f"Unknown message type: {msg_type}",
            })


# Singleton
manager = ConnectionManager()
