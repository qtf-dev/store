"""Standalone module and PyInstaller entry point for Bulk Suffix Renamer."""

import sys


def _configure_stdio() -> None:
    """Ensure UTF-8 stdio on Windows when stdout/stderr are redirected or non-UTF-8."""
    if sys.platform != "win32":
        return
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                if not stream.isatty():
                    stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


_configure_stdio()

from renamer.cli import app  # noqa: E402


def main() -> None:
    """Run the CLI application."""
    app()


if __name__ == "__main__":
    main()
