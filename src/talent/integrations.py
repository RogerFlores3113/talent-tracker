"""One-click hookup to AI desktop apps.

The app writes its own entry into Claude Desktop's and Codex's MCP config so a
recruiter never edits JSON or TOML. Existing config is kept, one backup is saved
next to it first (name.bak, kept from before the first connect), the file keeps its permissions,
and we only ever touch our own `talent-search` entry. If the app isn't installed
(its settings folder doesn't exist) we create nothing and say so.
"""
from __future__ import annotations

import json
import os
import re
import queue
import shutil
import shlex
import stat
import subprocess
import sys
import threading
import time
import tomllib
import traceback
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import recipes
from .paths import data_dir, is_frozen

SERVER_KEY = "talent-search"


@dataclass
class LaunchSpec:
    command: str
    args: list[str]
    env: dict[str, str]

    def as_json_entry(self) -> dict[str, Any]:
        return {"command": self.command, "args": self.args, "env": self.env}


def mcp_launch_spec() -> LaunchSpec:
    """How an AI app should start our MCP server on this machine."""
    env = {"TALENT_DATA_DIR": str(data_dir().resolve())}
    if is_frozen():
        exe = Path(sys.executable)
        if sys.platform == "win32":
            # Windows ships a separate console build for stdio; the main exe is windowed.
            console = exe.with_name("talent-search-mcp.exe")
            return LaunchSpec(str(console if console.exists() else exe), ["mcp"], env)
        return LaunchSpec(str(exe), ["mcp"], env)
    return LaunchSpec(sys.executable, ["-m", "talent", "mcp"], env)


# ----------------------------------------------------------------- Claude
def _msix_claude_dirs(env: dict[str, str] | None = None, home: Path | None = None) -> list[Path]:
    """Claude Desktop from the Microsoft Store keeps (and reads) its settings in a virtualized copy under
    %LOCALAPPDATA%\\Packages\\Claude_*\\LocalCache\\Roaming\\Claude. Existing ones, most recently changed first."""
    env = os.environ if env is None else env
    local = env.get("LOCALAPPDATA")
    base = Path(local) if local else (home or Path.home()) / "AppData" / "Local"
    try:
        found = [d for d in (base / "Packages").glob("Claude_*") if (d / "LocalCache" / "Roaming" / "Claude").is_dir()]
    except OSError:
        return []
    dirs = [d / "LocalCache" / "Roaming" / "Claude" for d in found]
    dirs.sort(key=lambda d: d.stat().st_mtime, reverse=True)
    return dirs


def claude_config_dir(platform: str | None = None, env: dict[str, str] | None = None,
                      home: Path | None = None) -> Path:
    """The folder Claude Desktop keeps its settings in on this computer."""
    platform = platform or sys.platform
    env = os.environ if env is None else env
    if platform == "darwin":
        return (home or Path.home()) / "Library" / "Application Support" / "Claude"
    if platform == "win32":
        if store := _msix_claude_dirs(env, home):
            return store[0]
        appdata = env.get("APPDATA")
        return (Path(appdata) if appdata else (home or Path.home()) / "AppData" / "Roaming") / "Claude"
    return (home or Path.home()) / ".config" / "Claude"


def claude_config_path(platform: str | None = None, env: dict[str, str] | None = None,
                       home: Path | None = None) -> Path:
    return claude_config_dir(platform, env, home) / "claude_desktop_config.json"


def is_store_claude(path: Path) -> bool:
    """True when this settings file is the Microsoft Store copy of Claude Desktop's."""
    parts = [p.lower() for p in path.parts]
    return "localcache" in parts and any(p.startswith("claude_") for p in parts)


def quit_instruction(platform: str | None = None) -> str:
    """How to really quit Claude Desktop. Closing its window leaves it running, so it never rereads its settings."""
    platform = platform or sys.platform
    if platform == "darwin":
        return ("Quit Claude Desktop completely (Claude menu > Quit Claude, or Cmd+Q). Closing the window isn't "
                "enough, because Claude keeps running in the menu bar. Then open it again.")
    if platform == "win32":
        return ("Quit Claude Desktop completely (right-click the Claude icon by the clock and choose Quit). Closing "
                "the window isn't enough, because Claude keeps running in the system tray. Then open it again.")
    return "Open Claude and start a new chat. Linux has no restart step."


def claude_where_to_look() -> str:
    return ("Then open Settings > Developer: look for talent-search, which should be listed there as running. "
            "Its tools are under the + button (Search and tools) in a chat.")


# Where to look once connected, per app.
NEXT_STEPS = {
    "Claude Desktop": f"{quit_instruction()} {claude_where_to_look()}",
    "Codex": "Restart Codex, then type /mcp to see talent-search in the list.",
    "LM Studio": "Restart LM Studio, then open the Program tab on the right of a chat and turn on mcp/talent-search.",
}


def _next_step(app_name: str) -> str:
    if app_name == "Claude Desktop":
        return f"{quit_instruction()} {claude_where_to_look()}"
    return NEXT_STEPS.get(app_name, f"Restart {app_name} to load Talent Search.")


# ------------------------------------------------- where is the app running from
def launch_problem(spec: LaunchSpec | None = None, *, platform: str | None = None,
                   frozen: bool | None = None, exe: str | None = None) -> str | None:
    """A plain-English problem with where the app runs from (so another app couldn't start it later), or None."""
    platform = platform or sys.platform
    frozen = is_frozen() if frozen is None else frozen
    if not frozen:
        return None
    if platform == "darwin":
        where = (exe or (spec.command if spec else None) or sys.executable).replace("\\", "/")
        if "/AppTranslocation/" in where:
            return ("macOS is running Talent Search from a temporary copy, so Claude Desktop wouldn't be able to "
                    "start it later. Quit Talent Search, drag it into your Applications folder in Finder, open it "
                    "from there, then press Connect again.")
        if where.startswith("/Volumes/"):
            return ("Talent Search is running straight from a disk image or drive, so Claude Desktop wouldn't be "
                    "able to start it later. Quit Talent Search, drag it into your Applications folder in Finder, "
                    "open it from there, then press Connect again.")
    elif platform == "win32":
        main_exe = Path(exe or sys.executable)
        if not main_exe.with_name("talent-search-mcp.exe").exists():
            return ("This copy of Talent Search is incomplete: talent-search-mcp.exe is missing next to it. "
                    "Download it again and unzip the whole folder before opening it.")
    return None


def quarantine_note(platform: str | None = None, exe: str | None = None) -> str | None:
    """Best effort (Mac, frozen): downloaded apps carry a quarantine mark that can stop Claude Desktop starting them."""
    platform = platform or sys.platform
    if platform != "darwin" or not (is_frozen() or exe):
        return None
    path = exe or sys.executable
    bundle = path.split(".app/")[0] + ".app" if ".app/" in path else path
    try:
        done = subprocess.run(["xattr", "-p", "com.apple.quarantine", bundle], capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return ("Before opening Claude Desktop, open Talent Search once from Applications with right-click > Open, "
            "so macOS lets Claude start it.")


# Claude Desktop on Windows lives under one of these folders. The Claude Code command line is also called
# claude.exe, but it lives elsewhere (npm, ~/.local, a winget folder), so it must never count or be closed.
_DESKTOP_PATH_MARKERS = ("\\anthropicclaude\\", "\\programs\\claude\\", "\\windowsapps\\")
_PS_LIST_CLAUDE = ["powershell", "-NoProfile", "-Command",
                   "Get-Process -Name claude -ErrorAction SilentlyContinue | Select-Object Id,Path | ConvertTo-Json"]


def _is_desktop_path(path: Any) -> bool:
    where = str(path or "").replace("/", "\\").lower()
    return any(m in where for m in _DESKTOP_PATH_MARKERS)


def _powershell_claude_processes() -> str:
    return subprocess.run(_PS_LIST_CLAUDE, capture_output=True, text=True, timeout=10).stdout


def windows_desktop_pids(read=None) -> list[int] | None:
    """Process ids of Claude Desktop on Windows (by where the program file is, never by name alone), or None when
    we can't tell. read returns PowerShell's JSON text; injectable for tests."""
    try:
        text = (read or _powershell_claude_processes)().strip()
        if not text:
            return []
        data = json.loads(text)
        rows = data if isinstance(data, list) else [data]
        return [int(r["Id"]) for r in rows if isinstance(r, dict) and r.get("Id") is not None
                and _is_desktop_path(r.get("Path"))]
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
        return None


def app_running(app: str = "claude") -> bool | None:
    """Is that app running right now? Best effort, never raises. None when we can't tell."""
    try:
        if app != "claude":
            return None
        if sys.platform == "darwin":
            return subprocess.run(["pgrep", "-x", "Claude"], capture_output=True, timeout=5).returncode == 0
        if sys.platform == "win32":
            pids = windows_desktop_pids()
            return None if pids is None else bool(pids)
        return None  # no official Claude Desktop here, and a process called "claude" is usually Claude Code
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


CLAUDE_DONE = "Done. In Claude, start a new chat and ask: What should I do today in Talent Search?"


def restart_supported(platform: str | None = None) -> bool:
    """Only Mac and Windows have a Claude Desktop we can quit and reopen."""
    return (platform or sys.platform) in ("darwin", "win32")


def _run_quiet(cmd: list[str], timeout: float = 10.0) -> int:
    return subprocess.run(cmd, capture_output=True, timeout=timeout).returncode


def _launch_detached(cmd: list[str]) -> None:
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def restart_claude(*, platform: str | None = None, running=None, run=None, launch=None, command: list[str] | None = None,
                   sleep=None, clock=None, wait: float | None = None, pids=None) -> dict[str, Any]:
    """Quit Claude Desktop so it rereads its settings, then open it. Never raises. Mac quits it gracefully only.
    On Windows closing the window just hides Claude in the tray, so if it is still running after the graceful
    quit its own processes are force-closed (an unsaved draft there is lost, which the Connect button warns about).

    Returns {supported, ok, was_running, quit, opened, message}. ok means Claude is open again. message is the one
    line to show: CLAUDE_DONE on success, otherwise what to do by hand. Everything that touches a process is
    injectable (running, run, launch, sleep, clock, pids) so tests never start or stop anything."""
    platform = platform or sys.platform
    out: dict[str, Any] = {"supported": restart_supported(platform), "ok": False, "was_running": None, "quit": False,
                           "opened": False, "message": ""}
    if not out["supported"]:
        return out
    try:
        from . import skills

        running = running or app_running
        run = run or _run_quiet
        launch = launch or _launch_detached
        sleep = sleep or time.sleep
        clock = clock or time.monotonic
        cmd = command if command is not None else skills.claude_app_command(platform)
        limit = 15.0 if platform == "darwin" else 10.0
        if wait is not None:
            limit = wait
        was = running("claude")
        out["was_running"] = was
        if was:
            if platform == "darwin":
                quit_cmds = [["osascript", "-e", 'tell application "Claude" to quit']]
            else:  # by process id, only Claude Desktop's (never the Claude Code command line)
                quit_cmds = [["taskkill", "/PID", str(pid)] for pid in ((pids or windows_desktop_pids)() or [])]

            def close_and_wait(cmds: list[list[str]], seconds: float) -> bool:
                for quit_cmd in cmds:
                    try:
                        run(quit_cmd)
                    except Exception:
                        pass
                deadline = clock() + seconds
                while running("claude") and clock() < deadline:
                    sleep(0.5)
                return not running("claude")

            gone = close_and_wait(quit_cmds, limit)
            if not gone and platform == "win32":  # the tray keeps Claude alive after a polite quit
                force = [["taskkill", "/F", "/T", "/PID", str(pid)] for pid in ((pids or windows_desktop_pids)() or [])]
                gone = close_and_wait(force, 5.0)
            if not gone:
                out["message"] = "Connected, but Claude is still open. " + quit_instruction(platform)
                return out
            out["quit"] = True
        if not cmd:
            out["message"] = "Connected. Open Claude Desktop to finish, then start a new chat."
            return out
        launch(cmd)
        out["opened"] = True
        out["ok"] = True
        out["message"] = CLAUDE_DONE
    except Exception as exc:  # whatever happens, the connection itself is already saved
        log_failure(exc)
        out["ok"] = False
        out["message"] = "Connected. " + quit_instruction(platform)
    return out


def _not_installed(path: Path, app_name: str) -> dict[str, Any] | None:
    """The app keeps its settings in path.parent; if that folder is missing the app isn't set up here."""
    if path.parent.is_dir():
        return None
    return {"path": str(path), "installed": False, "backup": None,
            "message": f"{app_name} doesn't seem to be installed on this computer. Install it, open it once, "
                       "then try again."}


def _backup(path: Path) -> Path | None:
    """One backup next to the file (config.json.bak), made only when there isn't one yet. An existing .bak is
    the copy from before Talent Search first touched the file, so it is never overwritten."""
    if not path.exists():
        return None
    dest = path.with_name(f"{path.name}.bak")
    if not dest.exists():
        shutil.copy2(path, dest)  # copy2 keeps the original permissions
    return dest


def locked_message(path: Path) -> str:
    return (f"Couldn't save Claude Desktop's settings file ({path}): it's locked or read-only. "
            "Quit Claude Desktop and try again.")


def _write(path: Path, text: str) -> None:
    """Replace the file in one step, keeping its permissions (new files are owner-only). No BOM."""
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o600
    tmp = path.with_name(path.name + ".tmp")
    try:
        fd = os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, mode)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        if os.name != "nt":
            os.chmod(tmp, mode)  # os.open's mode is filtered by the umask
        tmp.replace(path)
    except PermissionError as exc:
        raise OSError(locked_message(path)) from exc
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass


def friendly_error(exc: BaseException) -> str:
    """What to tell a person about a failed connect or check. ValueError and OSError text is already plain."""
    if isinstance(exc, ValueError):
        return str(exc)
    if isinstance(exc, PermissionError):
        return "Couldn't save the settings file: it's locked or read-only. Quit the app and try again."
    if isinstance(exc, OSError):
        return f"Couldn't read or save the settings file: {exc.strerror or exc}."
    return "Something unexpected went wrong, so nothing more was changed. Use the settings under \u201cDetails for technical users\u201d instead."


def log_failure(exc: BaseException) -> None:
    """Put the full traceback in app.log (never on screen). Never raises."""
    try:
        with open(data_dir() / "app.log", "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S") + " ERROR connect: "
                    + "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
    except Exception:
        pass


def _done(path: Path, backup: Path | None, app_name: str, **extra: Any) -> dict[str, Any]:
    return {"path": str(path), "installed": True, "backup": str(backup) if backup else None,
            "ok": True, "next_step": _next_step(app_name), **extra}


def _refused(path: Path, problem: str) -> dict[str, Any]:
    return {"path": str(path), "installed": True, "ok": False, "problem": problem, "backup": None}


def _read_json_config(path: Path, app_name: str) -> dict[str, Any]:
    """The settings file as a dict ({} when missing or empty). Reads past a BOM. Raises ValueError, with a plain
    message, for anything we shouldn't touch."""
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8-sig")
    if not text.strip():
        return {}
    try:
        config = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"{app_name}'s settings file isn't valid JSON, so we left it alone ({exc.msg}, line {exc.lineno})."
        ) from exc
    if not isinstance(config, dict):
        raise ValueError(f"{app_name}'s settings file has an unexpected shape, so we left it alone.")
    if "mcpServers" in config and not isinstance(config["mcpServers"], dict):
        raise ValueError(f"{app_name}'s settings file has mcpServers in an unexpected shape, so we left it alone.")
    return config


def _connect_json(path: Path, spec: LaunchSpec, app_name: str) -> dict[str, Any]:
    """Add or refresh our entry in an `mcpServers` JSON file, keeping everything else. Reads it back to check."""
    if missing := _not_installed(path, app_name):
        return missing
    if problem := launch_problem(spec):
        return _refused(path, problem)
    config = _read_json_config(path, app_name)  # validated before anything is touched
    servers = config.setdefault("mcpServers", {})
    want = spec.as_json_entry()
    already = servers.get(SERVER_KEY) == want
    backup = None
    if already:
        backup = path.with_name(f"{path.name}.bak") if path.with_name(f"{path.name}.bak").exists() else None
    else:
        backup = _backup(path)
        servers[SERVER_KEY] = want
        _write(path, json.dumps(config, indent=2) + "\n")
    try:
        back = json.loads(path.read_text(encoding="utf-8-sig"))["mcpServers"][SERVER_KEY]
    except (OSError, ValueError, KeyError, TypeError):
        back = None
    if back != want:
        raise ValueError(f"We wrote {app_name}'s settings file, but when we read it back Talent Search's entry "
                         "wasn't what we meant to write. Nothing more was changed. Use the settings under "
                         "\u201cDetails for technical users\u201d instead.")
    return _done(path, backup, app_name, already_connected=already, read_back=True, entry=want,
                 running=app_running("claude") if app_name == "Claude Desktop" else None,
                 quarantine=quarantine_note() if app_name == "Claude Desktop" else None)


def _json_entry(path: Path) -> dict[str, Any] | None:
    """Our entry in an `mcpServers` JSON file, or None (missing file, broken JSON, no entry)."""
    try:
        entry = json.loads(path.read_text(encoding="utf-8-sig")).get("mcpServers", {}).get(SERVER_KEY)
    except (OSError, ValueError, AttributeError):
        return None
    return entry if isinstance(entry, dict) else None


def connect_claude(path: Path | None = None, spec: LaunchSpec | None = None) -> dict[str, Any]:
    return _connect_json(path or claude_config_path(), spec or mcp_launch_spec(), "Claude Desktop")


def claude_connected(path: Path | None = None) -> bool:
    """Our entry is there and its command exists and looks right."""
    entry = _json_entry(path or claude_config_path())
    return entry is not None and not check_entry(entry)


def claude_needs_restart(path: Path | None = None, logs: Path | None = None) -> bool:
    """Our entry is in Claude's settings but Claude hasn't started our server since they were written, judged
    by its own log for the server being missing or older than the settings file. File stats only: it runs on
    every page."""
    if not restart_supported():
        return False
    path = path or claude_config_path()
    if not claude_connected(path):
        return False
    try:
        log = (logs or claude_logs_dir()) / f"mcp-server-{SERVER_KEY}.log"
        return not log.is_file() or log.stat().st_mtime < path.stat().st_mtime
    except OSError:
        return False


# -------------------------------------------------------------- LM Studio
def lmstudio_config_path() -> Path:
    """LM Studio (0.3.17+) reads MCP servers from ~/.lmstudio/mcp.json, same shape as Claude's."""
    home = os.environ.get("LMSTUDIO_HOME")
    return (Path(home) if home else Path.home() / ".lmstudio") / "mcp.json"


def connect_lmstudio(path: Path | None = None, spec: LaunchSpec | None = None) -> dict[str, Any]:
    return _connect_json(path or lmstudio_config_path(), spec or mcp_launch_spec(), "LM Studio")


def lmstudio_connected(path: Path | None = None) -> bool:
    entry = _json_entry(path or lmstudio_config_path())
    return entry is not None and not check_entry(entry)


# ------------------------------------------------------------------ Claude Code
# A word PowerShell passes on as it is, unquoted: no spaces, quotes, $, backtick, comma, semicolon, braces, @ etc.
_PS_BARE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_+=:./\\-]*|--?[A-Za-z][A-Za-z0-9-]*")
# PowerShell takes the curly quotes as single quotes too, so each is doubled inside a single-quoted word.
_PS_QUOTES = "'\u2018\u2019\u201a\u201b"


def powershell_quote(word: str) -> str:
    """One word for a PowerShell command line: as it is when that is safe, else in single quotes (nothing inside
    single quotes is expanded; a quote is written twice). '--' is quoted too, as Windows PowerShell 5.1 drops a
    bare '--' on its way to a program."""
    if word and word != "--" and _PS_BARE.fullmatch(word):
        return word
    return "'" + "".join(ch * 2 if ch in _PS_QUOTES else ch for ch in word) + "'"


def claude_code_command(spec: LaunchSpec | None = None, windows: bool | None = None) -> str:
    """The one terminal command that adds our MCP server to Claude Code for every project (user scope).

    The server name comes before the --env pairs: --env takes any number of values and would read the name as
    one more (Claude Code then answers "Invalid environment variable format"). Quoted for the shell the person
    pastes it into: POSIX shells on Mac and Linux, PowerShell on Windows.

    Claude Code keeps its own MCP list and reads no file we could safely write, so the person runs this once."""
    spec = spec or mcp_launch_spec()
    parts = ["claude", "mcp", "add", "--transport", "stdio", "--scope", "user", SERVER_KEY]
    for k, v in spec.env.items():
        parts += ["--env", f"{k}={v}"]
    parts += ["--", spec.command, *spec.args]
    if sys.platform == "win32" if windows is None else windows:
        return " ".join(powershell_quote(p) for p in parts)
    return shlex.join(parts)


def claude_code_shell(windows: bool | None = None) -> str:
    """Where the Claude Code command is pasted, as the Connect page says it."""
    return "PowerShell" if (sys.platform == "win32" if windows is None else windows) else "a terminal"


# ------------------------------------------------------------------ Codex
def codex_config_path() -> Path:
    home = os.environ.get("CODEX_HOME")
    return (Path(home) if home else Path.home() / ".codex") / "config.toml"


def codex_snippet(spec: LaunchSpec | None = None) -> str:
    spec = spec or mcp_launch_spec()
    # JSON string escaping is valid TOML basic-string escaping (handles Windows backslashes).
    args = ", ".join(json.dumps(a) for a in spec.args)
    env = ", ".join(f"{k} = {json.dumps(v)}" for k, v in spec.env.items())
    return (
        f"[mcp_servers.{SERVER_KEY}]\n"
        f"command = {json.dumps(spec.command)}\n"
        f"args = [{args}]\n"
        f"env = {{ {env} }}\n"
    )


# Matches our table and any sub-table of it, e.g. [mcp_servers.talent-search.env].
_SECTION_RE = re.compile(rf"^\[mcp_servers\.(?:{re.escape(SERVER_KEY)}|\"{re.escape(SERVER_KEY)}\")(?:\.[^\]]+)?\]\s*$")


def _strip_our_section(text: str) -> str:
    out, skipping = [], False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if _SECTION_RE.match(stripped):
            skipping = True
            continue
        if skipping and stripped.startswith("["):
            skipping = False
        if not skipping:
            out.append(line)
    return "".join(out)


def connect_codex(path: Path | None = None, spec: LaunchSpec | None = None) -> dict[str, Any]:
    path = path or codex_config_path()
    if missing := _not_installed(path, "Codex"):
        return missing
    if problem := launch_problem(spec or mcp_launch_spec()):
        return _refused(path, problem)
    original = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    if original.strip():
        try:
            tomllib.loads(original)
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(f"Codex's settings file isn't valid TOML, so we left it alone ({exc}).") from exc
    backup = _backup(path)
    base = _strip_our_section(original).rstrip()
    text = (base + "\n\n" if base else "") + codex_snippet(spec)
    tomllib.loads(text)  # never write something Codex can't read
    _write(path, text)
    want = (spec or mcp_launch_spec()).as_json_entry()
    try:
        back = tomllib.loads(path.read_text(encoding="utf-8-sig"))["mcp_servers"][SERVER_KEY]
    except (OSError, ValueError, KeyError):
        back = None
    if not back or {k: back.get(k) for k in ("command", "args", "env")} != want:
        raise ValueError("We wrote Codex's settings file, but when we read it back Talent Search's entry wasn't "
                         "what we meant to write. Use the settings under \u201cDetails for technical users\u201d instead.")
    return _done(path, backup, "Codex", read_back=True, entry=want)


def _codex_entry(path: Path) -> dict[str, Any] | None:
    try:
        entry = tomllib.loads(path.read_text(encoding="utf-8-sig")).get("mcp_servers", {}).get(SERVER_KEY)
    except (OSError, tomllib.TOMLDecodeError, AttributeError):
        return None
    return dict(entry) if isinstance(entry, dict) else None


def codex_connected(path: Path | None = None) -> bool:
    entry = _codex_entry(path or codex_config_path())
    return entry is not None and not check_entry(entry)


def generic_json_snippet(spec: LaunchSpec | None = None) -> str:
    """For any other MCP app that uses the common `mcpServers` JSON shape (Cursor, LM Studio...)."""
    spec = spec or mcp_launch_spec()
    return json.dumps({"mcpServers": {SERVER_KEY: spec.as_json_entry()}}, indent=2)


# ------------------------------------------------------- checking an entry
def check_entry(entry: dict[str, Any]) -> list[str]:
    """Plain-English problems with a config entry (ours, as found in an app's settings file)."""
    problems: list[str] = []
    command = entry.get("command")
    if not isinstance(command, str) or not command.strip():
        problems.append("The entry has no command to start.")
    else:
        looks_abs = os.path.isabs(command) or bool(re.match(r"^[A-Za-z]:[\\/]", command))
        if not looks_abs:
            problems.append(f"The command isn't a full path ({command}), so the app may not find it.")
        elif not os.path.isfile(command):
            problems.append(f"The program isn't there any more: {command}")
        elif not os.access(command, os.X_OK):
            problems.append(f"The program can't be run (no permission): {command}")
    if not isinstance(entry.get("args"), list):
        problems.append("The entry's arguments are missing or not a list.")
    env = entry.get("env")
    folder = env.get("TALENT_DATA_DIR") if isinstance(env, dict) else None
    if not folder:
        problems.append("The entry doesn't say which data folder to use (TALENT_DATA_DIR).")
    else:
        try:
            same = Path(folder).resolve() == data_dir().resolve()
        except OSError:
            same = False
        if not same:
            problems.append(f"The entry uses a different data folder than this app ({folder}).")
    return problems


_MINIMAL_KEYS = ("HOME", "USERPROFILE", "USER", "USERNAME", "TMPDIR", "TEMP", "TMP", "SYSTEMROOT", "APPDATA",
                 "LOCALAPPDATA")


def _minimal_env(extra: dict[str, Any] | None) -> dict[str, str]:
    """The small environment a desktop app hands its servers (no shell profile, no venv, short PATH)."""
    env = {k: os.environ[k] for k in _MINIMAL_KEYS if k in os.environ}
    if os.name != "nt":
        env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
    env.update({str(k): str(v) for k, v in (extra or {}).items()})
    return env


def _stop(proc: subprocess.Popen) -> None:
    for stream in (proc.stdin,):
        try:
            if stream:
                stream.close()
        except OSError:
            pass
    if proc.poll() is None:
        try:
            proc.kill() if os.name == "nt" else proc.terminate()
            proc.wait(timeout=2)
        except (OSError, subprocess.SubprocessError):
            pass
    if proc.poll() is None:
        try:
            proc.kill()
            proc.wait(timeout=2)
        except (OSError, subprocess.SubprocessError):
            pass


def test_launch(entry: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
    """Start an entry the way a desktop app does and speak MCP to it by hand. Never raises."""
    out: dict[str, Any] = {"ok": False, "seconds": 0.0, "server_name": None, "server_version": None, "tools": 0,
                           "error": None, "stderr_tail": [], "stray_stdout": []}
    started = time.monotonic()
    command = entry.get("command") if isinstance(entry, dict) else None
    if not isinstance(command, str) or not command:
        out["error"] = "The entry has no command to start."
        return out
    argv = [command, *[str(a) for a in (entry.get("args") or [])]]
    stderr_lines: deque[str] = deque(maxlen=200)
    lines: queue.Queue[str | None] = queue.Queue()
    proc: subprocess.Popen | None = None

    def finish() -> dict[str, Any]:
        out["seconds"] = round(time.monotonic() - started, 2)
        out["stderr_tail"] = list(stderr_lines)[-20:]
        return out

    try:
        try:
            proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    cwd=str(Path.home()), env=_minimal_env(entry.get("env")), shell=False,
                                    text=True, encoding="utf-8", errors="replace", bufsize=1)
        except FileNotFoundError:
            out["error"] = f"The program isn't there any more: {command}"
            return finish()
        except PermissionError:
            out["error"] = f"The program can't be run (no permission): {command}"
            return finish()
        except OSError as exc:
            out["error"] = f"The program couldn't be started: {exc}"
            return finish()

        def pump_out() -> None:
            try:
                for line in proc.stdout:  # type: ignore[union-attr]
                    lines.put(line.rstrip("\r\n"))
            except (OSError, ValueError):
                pass
            lines.put(None)

        def pump_err() -> None:
            try:
                for line in proc.stderr:  # type: ignore[union-attr]
                    stderr_lines.append(line.rstrip("\r\n"))
            except (OSError, ValueError):
                pass

        threading.Thread(target=pump_out, daemon=True).start()
        threading.Thread(target=pump_err, daemon=True).start()
        deadline = started + timeout

        def send(message: dict[str, Any]) -> bool:
            try:
                proc.stdin.write(json.dumps(message) + "\n")  # type: ignore[union-attr]
                proc.stdin.flush()  # type: ignore[union-attr]
                return True
            except (OSError, ValueError):
                return False

        def failure(waiting_for: str) -> str:
            code = proc.poll()
            if code is None:
                try:
                    code = proc.wait(timeout=1)
                except subprocess.SubprocessError:
                    code = None
            if code is not None:
                return f"It stopped right away (exit code {code}), before it said hello."
            msg = (f"It started but didn't answer within {timeout:g} seconds ({waiting_for}). The first start "
                   "after installing can be slow while macOS checks the app. Press Test connection again.")
            if out["stray_stdout"]:
                msg += (" It printed text that isn't part of the protocol, which gets in Claude Desktop's way: "
                        + out["stray_stdout"][0][:160])
            return msg

        def reply_for(request_id: int, waiting_for: str) -> dict[str, Any] | None:
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    out["error"] = failure(waiting_for)
                    return None
                try:
                    line = lines.get(timeout=min(left, 0.5))
                except queue.Empty:
                    continue
                if line is None:
                    out["error"] = failure(waiting_for)
                    return None
                try:
                    msg = json.loads(line)
                except ValueError:
                    if line.strip():
                        out["stray_stdout"].append(line)
                    continue
                if isinstance(msg, dict) and msg.get("id") == request_id:
                    if "error" in msg:
                        out["error"] = f"The program answered with an error: {msg['error']}"
                        return None
                    return msg.get("result") or {}

        if not send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                     "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "talent-search-check", "version": "1"}}}):
            out["error"] = failure("starting up")
            return finish()
        init = reply_for(1, "saying hello")
        if init is None:
            return finish()
        info = init.get("serverInfo") or {}
        out["server_name"], out["server_version"] = info.get("name"), info.get("version")
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tools = reply_for(2, "listing its tools")
        if tools is None:
            return finish()
        out["tools"] = len(tools.get("tools") or [])
        out["ok"] = out["tools"] > 0
        if not out["ok"]:
            out["error"] = "It started and answered, but it offered no tools."
        return finish()
    except Exception as exc:  # never let a check crash the app
        out["error"] = f"The check itself hit a problem: {exc}"
        return finish()
    finally:
        if proc is not None:
            _stop(proc)


HEALTHY_LINE = "Claude Desktop is connected to Talent Search, and we tested it: it starts and answers."
ALREADY_HEALTHY_LINE = "Claude Desktop was already connected to Talent Search, and we tested it again: it starts and answers."
TEST_OK_LINE = "Talent Search answers. Claude Desktop's settings already point at it."


def result_line(result: dict[str, Any]) -> str:
    """One sentence for a test_launch result."""
    if result.get("ok"):
        return (f"Checked: Talent Search started and answered with {result['tools']} tools in "
                f"{result['seconds']:.1f} s.")
    return f"The check failed. {result.get('error') or 'Talent Search did not answer.'}"


# ------------------------------------------------------------- Claude's logs
def claude_logs_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Logs" / "Claude"
    if sys.platform == "win32" and (local := os.environ.get("LOCALAPPDATA")):
        if (current := Path(local) / "Claude" / "Logs").is_dir():  # where Claude Desktop writes them now
            return current
    return claude_config_dir() / "logs"  # Windows (Store copy included) and Linux keep logs beside the settings


def claude_log_tail(lines: int = 15) -> list[str]:
    """The end of Claude Desktop's own log for our server, if it wrote one. Never raises."""
    try:
        folder = claude_logs_dir()
        own = folder / f"mcp-server-{SERVER_KEY}.log"
        if own.is_file():
            return own.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]
        general = folder / "mcp.log"
        if general.is_file():
            hits = [ln for ln in general.read_text(encoding="utf-8", errors="replace").splitlines()
                    if SERVER_KEY in ln]
            return hits[-lines:]
    except OSError:
        pass
    return []


# --------------------------------------------------------------- the whole picture
def _config_path_for(target: str) -> Path:
    return {"claude": claude_config_path, "lmstudio": lmstudio_config_path,
            "codex": codex_config_path}[target]()


def entry_for(target: str, path: Path | None = None) -> dict[str, Any] | None:
    """Our entry as found in that app's settings file, as a dict with command/args/env. None if absent."""
    path = path or _config_path_for(target)
    return _codex_entry(path) if target == "codex" else _json_entry(path)


def claude_status(path: Path | None = None, spec: LaunchSpec | None = None) -> dict[str, Any]:
    """Everything the page and the CLI say about Claude Desktop, gathered in one place."""
    path = path or claude_config_path()
    spec = spec or mcp_launch_spec()
    entry = _json_entry(path)
    others: list[str] = []
    config_error = None
    try:
        others = sorted(k for k in _read_json_config(path, "Claude Desktop").get("mcpServers", {}) if k != SERVER_KEY)
    except ValueError as exc:
        config_error = str(exc)
    except OSError:
        pass
    problems = check_entry(entry) if entry is not None else []
    return {
        "config_path": str(path), "config_exists": path.exists(), "installed": path.parent.is_dir(),
        "store_version": is_store_claude(path), "config_error": config_error, "logs_dir": str(claude_logs_dir()),
        "entry": entry, "entry_problems": problems,
        "matches_this_app": entry == spec.as_json_entry() if entry is not None else False,
        "launch_problem": launch_problem(spec), "claude_running": app_running("claude"),
        "quarantine": quarantine_note(),
        "other_servers": others, "log_tail": claude_log_tail(),
        "connected": entry is not None and not problems,
    }


def claude_report(status: dict[str, Any] | None = None, test: dict[str, Any] | None = None,
                  private: dict[str, list] | None = None) -> str:
    """Everything we know about the Claude Desktop hookup as plain text to paste into a bug report. Runs a fresh
    launch test unless one is given. The web page and `check-claude` print this same text."""
    from . import __version__

    status = status or claude_status()
    entry = status["entry"]
    if test is None:
        test = test_launch(entry) if entry else None
    yes = lambda v: "yes" if v else "no"  # noqa: E731
    lines = [f"Talent Search {__version__} on {sys.platform}, {'packaged app' if is_frozen() else 'developer run'}",
             f"Claude Desktop settings file: {status['config_path']}"
             + (" (Microsoft Store copy of Claude Desktop)" if status["store_version"] else ""),
             f"File exists: {yes(status['config_exists'])}. Claude Desktop folder exists: {yes(status['installed'])}."]
    if status.get("config_error"):
        lines.append(f"Settings file problem: {status['config_error']}")
    if entry is None:
        lines.append("talent-search entry: not in the settings file")
    else:
        lines += ["talent-search entry:", f"  command: {entry.get('command')}",
                  f"  args: {' '.join(map(str, entry.get('args') or []))}",
                  f"  data folder: {(entry.get('env') or {}).get('TALENT_DATA_DIR') if isinstance(entry.get('env'), dict) else None}",
                  f"  same as this app would write now: {yes(status['matches_this_app'])}"]
    for problem in status["entry_problems"]:
        lines.append(f"Problem: {problem}")
    if status["launch_problem"]:
        lines.append(f"Where the app runs from: {status['launch_problem']}")
    running = status["claude_running"]
    lines.append("Claude Desktop is open right now." if running else "Claude Desktop is not open."
                 if running is False else "Couldn't tell whether Claude Desktop is open.")
    lines.append("Other servers in the file: " + (", ".join(status["other_servers"]) or "none"))
    if status["quarantine"]:
        lines.append(status["quarantine"])
    lines.append(f"Claude's logs folder: {status['logs_dir']}")
    if status["log_tail"]:
        lines += ["End of Claude Desktop's log for talent-search:",
                  *[f"  {_log_line(ln)}" for ln in status["log_tail"]]]
    if test is None:
        lines.append("Launch test: not run (no entry to start).")
    else:
        lines.append("Launch test: " + result_line(test))
        if not test["ok"]:
            lines += [f"  {_log_line(ln)}" for ln in test["stderr_tail"][-10:]]
        if test["stray_stdout"]:
            lines.append("It also printed text that isn't part of the protocol: "
                         + _log_line(test["stray_stdout"][0][:160]))
    text = "\n".join(lines)
    try:  # a report must never fail because scrubbing failed; fall back to the generic scrubbers
        return recipes.scrub_report_text(text, private)
    except Exception:  # noqa: BLE001
        try:
            return recipes.scrub_generic(text)
        except Exception:  # noqa: BLE001
            return "The report could not be cleaned of private details, so it was left out."


def _log_line(line: str) -> str:
    try:
        return recipes.scrub_log_line(line)
    except Exception:  # noqa: BLE001
        return "[message content removed]"


# ---------------------------------------------------------- self-repair at start
def repair_stale_entries() -> list[str]:
    """If an AI app has our entry but its program is gone (the app was moved or updated), point it at this
    copy. Never adds an entry that isn't there, and never when this copy runs from a temporary place."""
    fixed: list[str] = []
    if launch_problem():
        return fixed
    spec = mcp_launch_spec()
    for target, writer in (("claude", connect_claude), ("lmstudio", connect_lmstudio), ("codex", connect_codex)):
        try:
            entry = entry_for(target)
            command = entry.get("command") if entry else None
            if not isinstance(command, str) or os.path.exists(command):
                continue
            if writer(spec=spec).get("ok"):
                fixed.append(target)
        except Exception:  # starting the app must never fail because of this
            continue
    return fixed


def repair_if_packaged() -> list[str]:
    """Startup self-repair, only for the packaged app: a developer run must never point an installed app's
    entry at a dev environment."""
    return repair_stale_entries() if is_frozen() else []


FOUND_APPS = ("Claude Desktop", "Codex")


def connect_found() -> list[dict[str, Any]]:
    """The explicit "connect what is installed" step (talent connect-found, which the installer runs unless told
    --no-connect): add our entry to Claude Desktop and Codex where the app is installed and has none. The app
    never calls this on its own. An existing entry is never touched and nothing is restarted. One result per app:
    {"app", "status": connected | already | not_installed | failed, "path", "problem"}."""
    out: list[dict[str, Any]] = []
    for label, path_fn, entry_fn, writer in (("Claude Desktop", claude_config_path, _json_entry, connect_claude),
                                             ("Codex", codex_config_path, _codex_entry, connect_codex)):
        path: Path | None = None
        try:
            path = path_fn()
            if not path.parent.is_dir():
                status, problem = "not_installed", ""
            elif entry_fn(path) is not None:
                status, problem = "already", ""
            else:
                result = writer(path)
                status = "connected" if result.get("ok") else "failed"
                problem = "" if result.get("ok") else str(result.get("problem") or result.get("message") or "")
        except Exception as exc:  # one app failing never stops the other
            log_failure(exc)
            status, problem = "failed", friendly_error(exc)
        out.append({"app": label, "status": status, "path": str(path) if path else "", "problem": problem})
    return out


def found_lines(results: list[dict[str, Any]]) -> list[str]:
    """What connect-found prints: plainly which apps it connected, and which it left alone and why."""
    lines = []
    for r in results:
        if r["status"] == "connected":
            lines.append(f"Connected {r['app']} to Talent Search (added its entry to {r['path']}).")
        elif r["status"] == "already":
            lines.append(f"{r['app']} already had Talent Search, so it was left as it was.")
        elif r["status"] == "failed":
            lines.append(f"Could not connect {r['app']}: {r['problem'] or 'something went wrong'}")
        else:
            lines.append(f"{r['app']} is not installed here, so it was not connected.")
    done = [r["app"] for r in results if r["status"] == "connected"]
    if done:
        lines.append("Connected: " + " and ".join(done) + ". Quit and reopen "
                     + ("it" if len(done) == 1 else "them") + " to load Talent Search.")
    else:
        lines.append("No AI app was connected. Open Talent Search and press Connect when you want to.")
    return lines
