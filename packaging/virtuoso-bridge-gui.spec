# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for virtuoso-bridge-gui standalone executable."""

import sys
from pathlib import Path

# Project root (one level up from packaging/)
# SPECPATH is set by PyInstaller to the directory containing the .spec file
_ROOT = Path(SPECPATH).resolve().parent
_SRC = _ROOT / "src"

a = Analysis(
    [
        str(_ROOT / "packaging" / "launcher.py"),
    ],
    pathex=[str(_SRC)],
    binaries=[],
    datas=[
        # GUI resources (HTML frontend)
        (str(_SRC / "virtuoso_bridge" / "gui" / "resources"), "virtuoso_bridge/gui/resources"),
        # Agent prompts
        (str(_SRC / "virtuoso_bridge" / "agent" / "prompts"), "virtuoso_bridge/agent/prompts"),
        # .env template
        (str(_SRC / "virtuoso_bridge" / "resources" / ".env_template"), "virtuoso_bridge/resources"),
        # SKILL daemon scripts
        (str(_SRC / "virtuoso_bridge" / "virtuoso" / "basic" / "resources"), "virtuoso_bridge/virtuoso/basic/resources"),
        # Snapshot filter config
        (str(_SRC / "virtuoso_bridge" / "virtuoso" / "maestro" / "snapshot_filter.yaml"), "virtuoso_bridge/virtuoso/maestro"),
    ],
    hiddenimports=[
        "fastapi",
        "uvicorn",
        "uvicorn.logging",
        "uvicorn.loops",
        "uvicorn.loops.auto",
        "uvicorn.protocols",
        "uvicorn.protocols.http",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.websockets",
        "uvicorn.protocols.websockets.auto",
        "starlette",
        "websockets",
        "anthropic",
        "openai",
        "pydantic",
        "dotenv",
        "yaml",
        "markdownify",
        "importlib.resources",
        "virtuoso_bridge",
        "virtuoso_bridge.gui",
        "virtuoso_bridge.gui.server",
        "virtuoso_bridge.gui.handlers",
        "virtuoso_bridge.gui.websocket",
        "virtuoso_bridge.gui.desktop",
        "virtuoso_bridge.agent",
        "virtuoso_bridge.agent.base",
        "virtuoso_bridge.agent.master",
        "virtuoso_bridge.agent.llm",
        "virtuoso_bridge.agent.tools",
        "virtuoso_bridge.agent.schemas",
        "virtuoso_bridge.virtuoso",
        "virtuoso_bridge.virtuoso.basic",
        "virtuoso_bridge.virtuoso.schematic",
        "virtuoso_bridge.virtuoso.layout",
        "virtuoso_bridge.virtuoso.maestro",
        "virtuoso_bridge.spectre",
        "virtuoso_bridge.transport",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "matplotlib",
        "numpy",
        "scipy",
        "pandas",
        "PIL",
        "cv2",
        "jinja2",
        "sqlalchemy",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=None,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=None)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="virtuoso-bridge-gui",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,          # No console — signal handler fix in desktop.py
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)
