"""Cycle 20 security audit, part A: Update now installs from the release's own tag (never main), the app never
connects an AI app on its own (only Connect, talent connect-found or the installer, which says what it connected
and takes --no-connect), CI writes only when it publishes a release, and app.log has a size limit and no record
text from import errors."""
from __future__ import annotations

import io
import json
import logging
import os
import stat
import subprocess
import sys
import tarfile
import hashlib
import zipfile
from pathlib import Path

import pytest

from conftest import flash_of, local_client
from talent import __version__, cli, integrations, updates

ROOT = Path(__file__).resolve().parent.parent
INSTALL_SH = ROOT / "install.sh"
INSTALL_PS1 = ROOT / "install.ps1"
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="install.sh and file modes are for macOS and Linux")


def _newer() -> str:
    major, minor, patch = updates.parse(__version__)
    return f"{major}.{minor}.{patch + 1}"


# ------------------------------------------------------------ 1. Update now: the release's own installer
def test_the_installer_comes_from_the_release_tag_and_installs_that_tag():
    sh = updates.install_command("v9.9.9", "darwin")
    assert "https://raw.githubusercontent.com/RogerFlores3113/talent-tracker/v9.9.9/install.sh" in sh
    assert "--version v9.9.9" in sh and "--no-connect" in sh and "/main/" not in sh
    ps = updates.install_command("v9.9.9", "win32")
    assert "https://raw.githubusercontent.com/RogerFlores3113/talent-tracker/v9.9.9/install.ps1 | iex" in ps
    assert "$env:TALENT_VERSION='v9.9.9'" in ps and "$env:TALENT_NO_CONNECT='1'" in ps and "/main/" not in ps
    assert not hasattr(updates, "RAW")  # the old raw.githubusercontent.com/<repo>/main base is gone
    assert "/main" not in (ROOT / "src" / "talent" / "updates.py").read_text(encoding="utf-8")


@pytest.mark.parametrize("bad", ["", "main", "v1.2.3; rm -rf ~", "latest", None])
def test_no_tag_means_nothing_runs(bad):
    calls = []
    with pytest.raises(ValueError):
        updates.start_update("linux", popen=lambda *a, **k: calls.append(a), tag=bad)
    assert calls == []


def test_the_check_keeps_the_tag_github_named(store, monkeypatch):
    class Answer(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(updates.urllib.request, "urlopen",
                        lambda req, timeout=5.0: Answer(json.dumps({"tag_name": "v9.9.9"}).encode()))
    assert updates.fetch_latest() == "v9.9.9"
    assert updates.check(store) == "9.9.9"
    assert store.setting("update_latest") == "9.9.9" and store.setting("update_latest_tag") == "v9.9.9"
    assert updates.release_tag(store) == "v9.9.9"
    store.set_settings(update_latest="9.9.10")  # a tag for another version is never used
    assert updates.release_tag(store) is None


def test_without_a_known_tag_the_toast_links_to_the_download(store, monkeypatch):
    c = local_client(store)
    started = []
    monkeypatch.setattr(updates, "start_update", lambda **kw: started.append(kw))
    monkeypatch.setattr(updates, "can_update_here", lambda *a, **k: True)
    store.set_settings(update_latest=_newer())  # as an older version left it: no tag
    b = updates.banner(store)
    assert b["can_update"] is False and b["tag"] is None and b["command"] is None
    page = c.get("/").text
    assert 'action="/update/now"' not in page
    assert 'href="https://github.com/RogerFlores3113/talent-tracker/releases/latest"' in page
    assert "can't update itself" in flash_of(c.post("/update/now", follow_redirects=False), "flash_error")
    assert started == []
    store.set_settings(update_latest_tag=f"v{_newer()}")
    assert 'action="/update/now"' in c.get("/").text
    c.post("/update/now", follow_redirects=False)
    assert started and started[0]["tag"] == f"v{_newer()}"


def _fake_tools(folder: Path) -> Path:
    """A curl that records the address it was asked for and fails, so no network is used."""
    folder.mkdir(parents=True, exist_ok=True)
    curl = folder / "curl"
    curl.write_text('#!/bin/sh\nfor a in "$@"; do case "$a" in http*) echo "$a" >> "$CURL_LOG";; esac; done\nexit 22\n')
    curl.chmod(0o755)
    return folder


def _skip_if_unsupported():
    import platform

    if sys.platform == "darwin" and platform.machine() != "arm64":
        pytest.skip("install.sh refuses Intel Macs")
    if sys.platform.startswith("linux") and platform.machine() not in ("x86_64", "AMD64"):
        pytest.skip("install.sh only supports Linux x86_64")


@posix_only
def test_install_sh_downloads_the_tag_it_was_given(tmp_path):
    _skip_if_unsupported()
    tools, log = _fake_tools(tmp_path / "bin"), tmp_path / "curl.log"
    env = {**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", "CURL_LOG": str(log),
           "HOME": str(tmp_path / "home"), "TALENT_INSTALL_DIR": str(tmp_path / "inst")}
    env.pop("TALENT_INSTALL_FROM", None)
    r = subprocess.run(["sh", str(INSTALL_SH), "--no-open", "--version", "v9.9.9"], env=env, capture_output=True,
                       text=True, timeout=60)
    assert r.returncode != 0 and "Installing Talent Search v9.9.9" in r.stdout
    assert "/releases/download/v9.9.9/" in log.read_text() and "latest" not in log.read_text()
    log.unlink()
    r = subprocess.run(["sh", str(INSTALL_SH), "--no-open"], env={**env, "TALENT_VERSION": "v8.0.1"},
                       capture_output=True, text=True, timeout=60)
    assert "/releases/download/v8.0.1/" in log.read_text()
    for bad in ("main", "v1.2;id", "v1..2", "../v1"):
        r = subprocess.run(["sh", str(INSTALL_SH), "--version", bad], env=env, capture_output=True, text=True,
                           timeout=60)
        assert r.returncode == 2 and "Not a release tag" in r.stderr, bad


def test_install_ps1_takes_a_version_and_no_connect():
    ps1 = INSTALL_PS1.read_text(encoding="utf-8")
    assert "param([switch]$NoOpen, [switch]$NoConnect, [string]$Version)" in ps1
    assert "$env:TALENT_VERSION" in ps1 and "$env:TALENT_NO_CONNECT" in ps1
    assert '"$RepoUrl/releases/download/$Version"' in ps1 and "-notmatch '^v?\\d+(\\.\\d+)*\\z'" in ps1
    assert "& $console connect-found" in ps1 and "-NoConnect" in ps1


# ------------------------------------------------------------ 2. nothing connects on its own
def _apps(tmp_path, monkeypatch):
    monkeypatch.setattr(integrations, "is_frozen", lambda: True)
    monkeypatch.setattr(integrations, "launch_problem", lambda *a, **k: None)
    claude, codex = tmp_path / "claude", tmp_path / "codex"
    claude.mkdir()
    codex.mkdir()
    monkeypatch.setattr(integrations, "claude_config_path", lambda *a, **k: claude / "claude_desktop_config.json")
    monkeypatch.setattr(integrations, "codex_config_path", lambda *a, **k: codex / "config.toml")
    return claude / "claude_desktop_config.json", codex / "config.toml"


def test_starting_the_app_writes_no_ai_app_settings(tmp_path, monkeypatch):
    import uvicorn

    claude, codex = _apps(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "is_frozen", lambda: True)
    monkeypatch.setattr(cli, "_find_running", lambda *ports: None)
    monkeypatch.setattr(cli, "_pick_port", lambda port: port)
    monkeypatch.setattr(updates, "run_checks", lambda store, **kw: None)
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    cli.run_app(port=8799, open_browser=False)
    assert not claude.exists() and not codex.exists()


def test_connect_found_is_an_explicit_command_that_says_what_it_did(tmp_path, monkeypatch, capsys):
    claude, codex = _apps(tmp_path, monkeypatch)
    cli.main(["connect-found"])
    out = capsys.readouterr().out
    assert f"Connected Claude Desktop to Talent Search (added its entry to {claude})." in out
    assert "Connected: Claude Desktop and Codex." in out
    assert integrations.entry_for("claude") is not None and integrations.entry_for("codex") is not None
    cli.main(["connect-found"])  # again: both already have it, nothing rewritten
    out = capsys.readouterr().out
    assert "Claude Desktop already had Talent Search" in out and "No AI app was connected." in out


def test_the_welcome_screen_says_nothing_is_connected_yet(store, monkeypatch):
    for name in ("claude_connected", "codex_connected", "lmstudio_connected"):
        monkeypatch.setattr(integrations, name, lambda *a, **k: False)
    page = local_client(store).get("/").text
    assert "No AI app is connected yet. One click on the Connect page adds Talent Search to it." in page
    assert 'href="/connect"' in page
    monkeypatch.setattr(integrations, "codex_connected", lambda *a, **k: True)
    assert "No AI app is connected yet" not in local_client(store).get("/").text


FAKE_APP = """#!/bin/sh
echo "$*" >> "$HOME/ran.txt"
if [ "$1" = "connect-found" ]; then
  echo "Connected Claude Desktop to Talent Search (added its entry to /x/claude_desktop_config.json)."
  echo "Connected: Claude Desktop. Quit and reopen it to load Talent Search."
fi
"""


def _release(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    script = FAKE_APP.encode()
    if sys.platform == "darwin":
        name = "TalentSearch-mac.zip"
        with zipfile.ZipFile(folder / name, "w") as z:
            info = zipfile.ZipInfo("Talent Search.app/Contents/MacOS/Talent Search")
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o755) << 16
            z.writestr(info, script)
    else:
        name = "TalentSearch-linux.tar.gz"
        with tarfile.open(folder / name, "w:gz") as t:
            ti = tarfile.TarInfo("Talent Search/talent-search")
            ti.size, ti.mode = len(script), 0o755
            t.addfile(ti, io.BytesIO(script))
    (folder / "SHA256SUMS.txt").write_text(f"{hashlib.sha256((folder / name).read_bytes()).hexdigest()}  {name}\n")


def _install(tmp_path: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    e = {k: v for k, v in os.environ.items() if k not in ("TALENT_NO_CONNECT", "TALENT_VERSION")}
    e.update({"TALENT_INSTALL_FROM": str(tmp_path / "rel"), "TALENT_INSTALL_DIR": str(tmp_path / "inst"),
              "HOME": str(home), **(env or {})})
    return subprocess.run(["sh", str(INSTALL_SH), "--no-open", *args], env=e, capture_output=True, text=True,
                          timeout=120)


@posix_only
def test_install_sh_connects_and_says_which_apps_unless_no_connect(tmp_path):
    _skip_if_unsupported()
    _release(tmp_path / "rel")
    ran = tmp_path / "home" / "ran.txt"
    r = _install(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert ran.read_text().split() == ["connect-found"]
    assert "Run with --no-connect to skip this." in r.stdout
    assert "Connected: Claude Desktop." in r.stdout and "Test connection" in r.stdout
    ran.unlink()
    for args, env in ((["--no-connect"], None), ([], {"TALENT_NO_CONNECT": "1"})):
        r = _install(tmp_path, *args, env=env)
        assert r.returncode == 0, r.stdout + r.stderr
        assert not ran.exists()  # the app was never started to connect anything
        assert "Did not connect any AI app (--no-connect)" in r.stdout and 'press "Connect Claude"' in r.stdout


def test_docs_describe_what_connects_and_how_to_skip_it():
    for name in ("README.md", "INSTALL.md"):
        text = " ".join((ROOT / name).read_text(encoding="utf-8").split())
        assert "--no-connect" in text and "TALENT_NO_CONNECT" in text and "-NoConnect" in text, name
        assert "never connects an AI app on its own" in text, name
        assert "—" not in text


# ------------------------------------------------------------ 3. CI writes only to publish a release
def _permissions(text: str) -> tuple[str | None, dict[str, dict[str, str]]]:
    """(top-level contents permission, {job: {"contents": ..., "if": ...}}) read by indentation, since the
    workflows are plain block YAML (no YAML library is needed for this)."""
    top, jobs, job, block = None, {}, None, None
    in_jobs = False
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        line = raw.strip()
        if indent == 0:
            in_jobs, block = line == "jobs:", ("top" if line == "permissions:" else None)
            job = None
        elif in_jobs and indent == 2 and line.endswith(":"):
            job, block = line[:-1], None
            jobs[job] = {}
        elif job and indent == 4:
            block = "perm" if line == "permissions:" else None
            if line.startswith("if:"):
                jobs[job]["if"] = line[3:].strip()
        elif indent in (2, 6) and line.startswith("contents:"):
            value = line.split(":", 1)[1].strip()
            if block == "top" and indent == 2:
                top = value
            elif block == "perm" and job and indent == 6:
                jobs[job]["contents"] = value
    return top, jobs


def test_only_the_release_job_can_write():
    files = list((ROOT / ".github" / "workflows").glob("*.yml"))
    assert files
    for wf in files:
        top, jobs = _permissions(wf.read_text(encoding="utf-8"))
        assert top == "read", wf.name
        assert jobs
        for name, job in jobs.items():
            if name == "release":
                assert job.get("contents") == "write" and "refs/tags/v" in job.get("if", "")
            else:
                assert job.get("contents", top) == "read", f"{wf.name}: {name}"
    _, jobs = _permissions((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    assert jobs["build"]["contents"] == "read"  # the build job also runs on pull requests


# ------------------------------------------------------------ 4. app.log: a size limit, private, no record text
def test_app_log_rolls_over_at_one_megabyte(monkeypatch):
    seen = {}
    monkeypatch.setattr(logging, "basicConfig", lambda **kw: seen.update(kw))
    cli._setup_logging(to_stderr=False)
    handler = seen["handlers"][0]
    try:
        assert isinstance(handler, logging.handlers.RotatingFileHandler)
        assert handler.maxBytes == 1_000_000 and handler.backupCount == 3
        assert Path(handler.baseFilename).name == "app.log"
    finally:
        handler.close()


@posix_only
def test_rolled_over_logs_stay_private(tmp_path):
    old = os.umask(0o022)
    try:
        path = tmp_path / "app.log"
        handler = cli._PrivateRotatingHandler(path, maxBytes=300, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(message)s"))
        for i in range(40):
            handler.emit(logging.LogRecord("t", logging.INFO, __file__, 1, "line %s " + "x" * 40, (i,), None))
        handler.close()
    finally:
        os.umask(old)
    files = [path] + [Path(f"{path}.{i}") for i in (1, 2, 3)]
    assert all(f.exists() for f in files) and not Path(f"{path}.4").exists()
    for f in files:
        assert stat.S_IMODE(f.stat().st_mode) == 0o600, f.name


def test_import_row_errors_log_the_row_and_the_type_only(store, monkeypatch, caplog):
    from talent import importers

    real = store.upsert_candidate

    def flaky(**data):
        if data["name"] == "Zelda Quill":
            raise RuntimeError(f"cannot save {data['name']} <{data.get('email')}>")
        return real(**data)

    monkeypatch.setattr(store, "upsert_candidate", flaky)
    header, rows = importers.read_csv("Name,Email\nZelda Quill,zelda@quill.example\nFine Person,fine@x.example\n")
    with caplog.at_level(logging.WARNING, logger="talent.importers"):
        r = importers.import_rows(store, header, rows, ["name", "email"])
    assert r["added"] == 1 and r["skipped_rows"] == 1
    lines = [rec.getMessage() for rec in caplog.records if rec.name == "talent.importers"]
    assert lines == ["Import row 2: skipped (RuntimeError)"]
    for rec in caplog.records:
        text = rec.getMessage() + " ".join(map(str, rec.args or ()))
        assert "Zelda" not in text and "quill" not in text.lower() and "cannot save" not in text
