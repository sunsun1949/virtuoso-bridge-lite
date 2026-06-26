"""GUI server for virtuoso-bridge — FastAPI web dashboard.

Provides a browser-based GUI for managing tunnels, executing SKILL code,
viewing Virtuoso windows, searching SKILL docs, and configuring settings.

Usage::

    virtuoso-bridge gui              # start on http://127.0.0.1:9080
    virtuoso-bridge gui -p worker1   # use a specific profile
"""

from __future__ import annotations

from virtuoso_bridge.gui.server import make_app, run_server

__all__ = ["make_app", "run_server"]
