"""Desktop window launcher for Virtuoso Bridge GUI.

Wraps the FastAPI web server in a native desktop window using pywebview,
so users get a standalone app experience without a browser.
"""

from __future__ import annotations

import logging
import threading
import time

logger = logging.getLogger(__name__)


def run_desktop(app, *, host: str = "127.0.0.1", port: int = 9088,
                title: str = "Virtuoso Bridge", width: int = 1280,
                height: int = 860) -> None:
    """Start the FastAPI server in a background thread and open a desktop window.

    The server runs on ``host:port`` and the pywebview window loads that URL.
    When the window is closed the server shuts down automatically.

    Parameters
    ----------
    app:
        FastAPI application instance.
    host:
        Listen address (127.0.0.1 for local-only).
    port:
        Listen port.
    title:
        Window title.
    width, height:
        Window dimensions in pixels.
    """
    import uvicorn
    import socket

    # Try ports starting from `port`, incrementing if occupied
    actual_port = port
    for offset in range(10):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        in_use = sock.connect_ex((host, actual_port)) == 0
        sock.close()
        if not in_use:
            break
        actual_port = port + offset + 1
    else:
        raise RuntimeError(f"No available port in range {port}-{port+10}")

    if actual_port != port:
        logger.info(f"Port {port} in use, using port {actual_port}")

    # Start server in background thread
    server_started = threading.Event()
    startup_error: Exception | None = None

    def _run_server():
        nonlocal startup_error
        try:
            config = uvicorn.Config(
                app, host=host, port=actual_port,
                log_level="warning",
                log_config=None,         # Disable uvicorn log config (needs console)
                lifespan="on",
            )
            server = uvicorn.Server(config)
            # Patch: don't install signal handlers (needs console)
            server.install_signal_handlers = lambda: None

            _original_startup = server.startup
            def _startup_with_signal(*args, **kwargs):
                result = _original_startup(*args, **kwargs)
                server_started.set()
                return result
            server.startup = _startup_with_signal  # type: ignore[method-assign]

            server.run()
        except Exception as exc:
            startup_error = exc
            server_started.set()  # unblock the waiter

    t = threading.Thread(target=_run_server, daemon=True)
    t.start()

    # Wait for server to be ready
    if not server_started.wait(timeout=30):
        raise RuntimeError(f"Server failed to start on port {actual_port} within 30 seconds")
    if startup_error is not None:
        raise RuntimeError(f"Server startup error: {startup_error}")

    logger.info(f"Desktop server ready at http://{host}:{actual_port}")

    # Open desktop window
    import webview

    webview.create_window(
        title=title,
        url=f"http://{host}:{actual_port}",
        width=width,
        height=height,
        resizable=True,
        min_size=(900, 600),
    )
    webview.start()

    # Window closed — server thread is daemon, will exit with process
    logger.info("Desktop window closed")
