"""Resource file access — works both from source and inside PyInstaller bundles.

In a PyInstaller one-file build, ``importlib.resources.files()`` may not
resolve correctly.  This module provides a single helper that falls back
to ``sys._MEIPASS`` when the normal resolution fails.
"""

from __future__ import annotations

import os
import sys
from importlib.resources import files as _files
from pathlib import Path


def _is_frozen() -> bool:
    """True when running inside a PyInstaller / cx_Freeze bundle."""
    return getattr(sys, 'frozen', False)


def read_resource(package: str, filename: str) -> str:
    """Read a text resource file, handling both source and frozen modes.

    Parameters
    ----------
    package:
        Dotted package path, e.g. ``"virtuoso_bridge.gui.resources"``.
    filename:
        Filename within the package, e.g. ``"gui.html"``.

    Returns
    -------
    File contents as a string (UTF-8).
    """
    # Try importlib.resources first (works in dev and some PyInstaller configs)
    try:
        return _files(package).joinpath(filename).read_text(encoding="utf-8")
    except (FileNotFoundError, TypeError, ModuleNotFoundError):
        pass

    # Fallback: sys._MEIPASS (PyInstaller one-file)
    meipass = getattr(sys, '_MEIPASS', None)
    if meipass:
        # Convert dotted package to path segments
        parts = package.split('.')
        path = Path(meipass, *parts, filename)
        if path.is_file():
            return path.read_text(encoding="utf-8")

    # Last resort: try relative to this file (source checkout)
    local = Path(__file__).resolve().parent
    parts = package.split('.')
    # Strip "virtuoso_bridge" prefix since we're already inside it
    if parts[0] == 'virtuoso_bridge':
        parts = parts[1:]
    path = Path(local, *parts, filename)
    if path.is_file():
        return path.read_text(encoding="utf-8")

    raise FileNotFoundError(f"Cannot find resource: {package}/{filename}")
