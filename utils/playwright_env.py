"""Cross-platform Playwright browser path helpers (macOS / Linux / Windows)."""

from __future__ import annotations

import os
import platform
from pathlib import Path

from utils.path_utils import get_app_dir


def default_playwright_cache_dir() -> Path:
    """Return the OS-native Playwright browser cache directory."""
    system = platform.system()
    home = Path.home()

    if system == "Darwin":
        return home / "Library" / "Caches" / "ms-playwright"
    if system == "Windows":
        local = os.getenv("LOCALAPPDATA")
        if local:
            return Path(local) / "ms-playwright"
        return home / "AppData" / "Local" / "ms-playwright"
    # Linux and others
    xdg = os.getenv("XDG_CACHE_HOME")
    if xdg:
        return Path(xdg) / "ms-playwright"
    return home / ".cache" / "ms-playwright"


def resolve_playwright_browsers_path(project_root: Path | None = None) -> Path:
    """
    Prefer project-local .browsers if present; otherwise use the OS cache dir.
    Always sets PLAYWRIGHT_BROWSERS_PATH.
    """
    root = project_root or get_app_dir()
    local_browsers = root / ".browsers"
    if local_browsers.exists():
        path = local_browsers
    else:
        path = default_playwright_cache_dir()
        path.mkdir(parents=True, exist_ok=True)

    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(path)
    return path


def chromium_launch_args() -> list[str]:
    """Browser args that work on macOS Apple Silicon and Intel."""
    args = [
        "--disable-blink-features=AutomationControlled",
        "--disable-notifications",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    # These help in CI/Linux; harmless on macOS desktop.
    if platform.system() != "Darwin":
        args.extend(
            [
                "--disable-gpu",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ]
        )
    return args
