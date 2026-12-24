"""Is there a newer Talent Search? A look at GitHub's latest release at start and every few hours: the one thing the
app fetches itself.

It asks GitHub's public API for the newest release's version number and sends nothing about the person or their
candidates. The Settings switch turns it off (update_check). The packaged app checks in a background thread
(run_checks, started by cli.run_app), and pages only read the answer kept in settings, so none waits on GitHub.

Update now runs the installer in its own process: it downloads the release, checks it against SHA256SUMS.txt,
closes this copy, replaces it and opens the new one. The installer comes from the tag of the release being
installed (never from main), and is told to install that same tag and to connect no AI app. Only when this copy
is where the installer puts it and the release's tag is known; otherwise the banner links to the release page.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from . import __version__
from .store import Store, now_iso

REPO = "RogerFlores3113/talent-tracker"
LATEST_API = f"https://api.github.com/repos/{REPO}/releases/latest"
RAW_ROOT = f"https://raw.githubusercontent.com/{REPO}"  # + "/<tag>": a release's own installer, never main
CHECK_EVERY = timedelta(hours=6)

log = logging.getLogger(__name__)


def parse(version: str | None) -> tuple[int, ...] | None:
    """'v0.2.3' or '0.2.3' as (0, 2, 3); None for anything else."""
    parts = str(version or "").strip().removeprefix("v").split(".")
    return tuple(int(p) for p in parts) if parts and all(p.isdigit() for p in parts) else None


def newer(version: str | None, than: str = __version__) -> bool:
    a, b = parse(version), parse(than)
    return bool(a and b and a > b)


def enabled(store: Store) -> bool:
    return store.setting("update_check") != "0"


def fetch_latest(timeout: float = 5.0) -> str | None:
    """The newest release's tag name from GitHub ("v0.2.3"), or None when it can't be reached or isn't a version."""
    req = urllib.request.Request(LATEST_API, headers={"Accept": "application/vnd.github+json",
                                                      "User-Agent": f"talent-search/{__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            tag = json.loads(r.read().decode("utf-8")).get("tag_name")
    except Exception as exc:  # offline, rate limited, GitHub down: try again tomorrow
        log.info("Could not check for a new version: %s", exc)
        return None
    return str(tag) if parse(tag) else None


def check(store: Store, fetch: Callable[[], str | None] | None = None) -> str | None:
    """Ask GitHub now and remember the answer: the version, and the release's tag name as GitHub gave it (Update
    now installs from that tag). The time is kept even when it fails, so an offline computer isn't asked again
    on every start. Returns the version ("0.2.3")."""
    tag = (fetch or fetch_latest)()
    tag = str(tag).strip() if tag and parse(str(tag)) else None
    latest = tag.removeprefix("v") if tag else None
    store.set_settings(update_checked_at=now_iso(),
                       **({"update_latest": latest, "update_latest_tag": tag} if tag else {}))
    return latest


def due(store: Store, now: datetime | None = None) -> bool:
    last = store.setting("update_checked_at") or ""
    try:
        when = datetime.fromisoformat(last)
    except ValueError:
        return True
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return (now or datetime.now(timezone.utc)) - when >= CHECK_EVERY


def run_checks(store: Store, *, every: float = 3600.0) -> threading.Thread:
    """The packaged app's check: a daemon thread that asks at start, since a release can come out within hours of the
    last answer, then looks once an hour whether CHECK_EVERY has passed."""
    def loop() -> None:
        first = True
        while True:
            try:
                if enabled(store) and (first or due(store)):
                    check(store)
            except Exception:  # never take the app down over an update check
                log.exception("update check failed")
            first = False
            time.sleep(every)
    t = threading.Thread(target=loop, name="update-check", daemon=True)
    t.start()
    return t


def notes_url(version: str) -> str:
    return f"https://github.com/{REPO}/releases/tag/v{version}"


def release_tag(store: Store) -> str | None:
    """The tag of the newest release GitHub named, when it is known and is the version the banner offers."""
    tag = (store.setting("update_latest_tag") or "").strip()
    latest = store.setting("update_latest") or ""
    return tag if parse(tag) and parse(tag) == parse(latest) else None


def install_command(tag: str, platform: str | None = None) -> str:
    """The installer of the release tagged `tag`, fetched from that tag (never main), told to install that same
    release and to connect no AI app (an update only replaces the app). Raises ValueError for anything that
    isn't a version tag, so nothing else ever reaches the command line."""
    if not parse(tag):
        raise ValueError("No release tag is known, so there is no installer to run.")
    raw = f"{RAW_ROOT}/{tag}"
    if (platform or sys.platform) == "win32":
        return f"$env:TALENT_VERSION='{tag}'; $env:TALENT_NO_CONNECT='1'; irm {raw}/install.ps1 | iex"
    return (f'curl -fsSL {raw}/install.sh -o "${{TMPDIR:-/tmp}}/talent-install.sh" && '
            f'sh "${{TMPDIR:-/tmp}}/talent-install.sh" --version {tag} --no-connect')


def installer_home(platform: str | None = None, env: dict[str, str] | None = None) -> Path | None:
    """Where the installer puts the app: the folder holding the executable (Windows, Linux) or the .app (Mac)."""
    platform = platform or sys.platform
    env = os.environ if env is None else env
    if platform == "win32":
        local = env.get("LOCALAPPDATA")
        return Path(local) / "Programs" / "Talent Search" if local else None
    if platform == "darwin":
        apps = Path("/Applications") if os.access("/Applications", os.W_OK) else Path.home() / "Applications"
        return apps / "Talent Search.app"
    return Path.home() / ".local" / "share" / "talent-search-app" / "Talent Search"


def can_update_here(executable: str | None = None, frozen: bool | None = None, platform: str | None = None) -> bool:
    """Update now works for the packaged app the installer put in its usual place (it replaces that copy)."""
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    home = installer_home(platform)
    if not frozen or home is None:
        return False
    try:
        return Path(executable or sys.executable).resolve().is_relative_to(home.resolve())
    except OSError:
        return False


def start_update(platform: str | None = None, popen: Callable[..., Any] = subprocess.Popen,
                 log_path: Path | None = None, *, tag: str | None = None) -> None:
    """Run the installer of release `tag` in its own process, so it outlives this copy when the installer closes
    it. Without a known tag nothing runs (ValueError)."""
    platform = platform or sys.platform
    command = install_command(tag or "", platform)  # raises before anything is opened or started
    out = open(log_path, "ab") if log_path else subprocess.DEVNULL  # the child process writes to it
    outside = tempfile.gettempdir()  # never the app's own folder: Windows can't replace a folder a process stands in
    if platform == "win32":
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
              stdin=subprocess.DEVNULL, stdout=out, stderr=out, creationflags=flags, close_fds=True, cwd=outside)
    else:
        popen(["/bin/sh", "-c", command], stdin=subprocess.DEVNULL, stdout=out, stderr=out,
              start_new_session=True, close_fds=True, cwd=outside)


def dismiss(store: Store, version: str) -> None:
    """Not now: hide the banner until a version newer than this one is out."""
    if parse(version):
        store.set_settings(update_dismissed=version)


def banner(store: Store) -> dict[str, Any] | None:
    """The quiet update line for Today and Settings, or None."""
    latest = store.setting("update_latest") or ""
    if not enabled(store) or not newer(latest) or latest == (store.setting("update_dismissed") or ""):
        return None
    tag = release_tag(store)
    return {"version": latest, "current": __version__, "notes_url": notes_url(latest), "tag": tag,
            "can_update": bool(tag) and can_update_here(), "command": install_command(tag) if tag else None}
