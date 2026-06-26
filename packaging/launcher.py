"""Entry point for the PyInstaller-bundled executable.

Double-click → auto-launches GUI in desktop window mode.
"""

import sys


def _main() -> int:
    from virtuoso_bridge.cli import main

    # Double-click: no args → auto-launch GUI desktop
    if len(sys.argv) <= 1:
        sys.argv = [sys.argv[0], "gui", "--desktop"]

    return main()


if __name__ == "__main__":
    sys.exit(_main())
