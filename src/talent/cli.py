"""Entry point.

Double-clicking the app runs with no arguments: start the local server and open
the browser. AI apps launch it with `mcp` to talk over stdio.
"""
from __future__ import annotations

import argparse
import hmac
import logging
import logging.handlers
import os
import secrets
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

import httpx

from .paths import DEFAULT_PORT, app_key, data_dir, db_path, health_proof, is_frozen, launch_url, port_file


def _private(path: Path) -> Path:
    """Create the file readable by this user only (0600), and tighten an existing one. Not on Windows."""
    if os.name != "nt":
        try:
            os.close(os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600))
            os.chmod(path, 0o600)
        except OSError:
            pass
    return path


def _write_port_file(port: int) -> None:
    try:  # so the AI app's "Open in Talent Search" links point at the right port
        _private(port_file()).write_text(str(port))
    except OSError:
        pass


def _tighten(path: Path) -> None:
    """Make an existing file readable by this user only (0600). Creates nothing. Not on Windows."""
    if os.name != "nt":
        try:
            if path.exists():
                os.chmod(path, 0o600)
        except OSError:
            pass


LOG_MAX_BYTES = 1_000_000  # app.log rolls over at about 1 MB
LOG_BACKUPS = 3  # app.log.1 to app.log.3 are kept, the oldest dropped


class _PrivateRotatingHandler(logging.handlers.RotatingFileHandler):
    """app.log with a size limit. Every file it writes, the rolled-over copies too, is owner-only on Mac and
    Linux. When another Talent Search process holds the log open (Windows can't rename it then), it keeps
    writing to the same file and tries again at the next line, instead of losing lines."""

    def _open(self):
        _private(Path(self.baseFilename))
        return super()._open()

    def doRollover(self) -> None:
        try:
            super().doRollover()
        except OSError:
            if self.stream is None:
                self.stream = self._open()
        for i in range(1, self.backupCount + 1):
            _tighten(Path(f"{self.baseFilename}.{i}"))


def _log_handler(path: Path) -> logging.Handler:
    for i in range(1, LOG_BACKUPS + 1):  # copies rolled over by an earlier run
        _tighten(Path(f"{path}.{i}"))
    return _PrivateRotatingHandler(path, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8")


def _setup_logging(to_stderr: bool) -> None:
    handlers: list[logging.Handler] = [_log_handler(data_dir() / "app.log")]
    if to_stderr and sys.stderr is not None:
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=handlers)


def _probe(port: int) -> str:
    """Who answers on this port: "ours" (this install's app, proven with an HMAC of a fresh nonce under the
    app key), "other" (something else is listening there) or "free"."""
    nonce = secrets.token_urlsafe(24)
    try:
        r = httpx.get(f"http://127.0.0.1:{port}/api/health", params={"nonce": nonce}, timeout=0.5)
        body = r.json()
    except (httpx.HTTPError, ValueError):
        return "free" if _port_free(port) else "other"
    proof = body.get("proof") if isinstance(body, dict) else None
    # Bound to the port dialed here: a program on this port that passes the nonce on to the real app
    # elsewhere gets back a proof for the real app's port, which doesn't match.
    if r.status_code == 200 and isinstance(proof, str) and hmac.compare_digest(proof, health_proof(app_key(), nonce, port)):
        return "ours"
    return "other"


def _already_running(port: int) -> bool:
    """This install's app answers on the port. Only then does a launcher send it a launch code."""
    return _probe(port) == "ours"


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def _pick_port(preferred: int) -> int:
    if _port_free(preferred):
        return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _recorded_port() -> int | None:
    try:
        return int(port_file().read_text().strip())
    except (OSError, ValueError):
        return None


PORT_GRACE = 30  # seconds a just-written port file is trusted while its app is still starting


def _forget_port(port: int) -> None:
    """The recorded port didn't answer as this app (a killed run, or another program there now): drop it, so
    the AI app's links stop pointing at it. A file written in the last few seconds stays (that app may still
    be starting)."""
    path = port_file()
    try:
        if _recorded_port() == port and time.time() - path.stat().st_mtime > PORT_GRACE:
            path.unlink()
    except OSError:
        pass


def _find_running(*ports: int) -> int | None:
    """The port this install's app answers on: the recorded one first, then these. A recorded port that
    doesn't answer as ours isn't trusted: it's rewritten when the app is found elsewhere, else dropped."""
    recorded = _recorded_port()
    for port in dict.fromkeys(p for p in (recorded, *ports) if p):
        if _already_running(port):
            if port != recorded:
                _write_port_file(port)
            return port
    if recorded:
        _forget_port(recorded)
    return None


def open_window() -> bool:
    """Open (and unlock) the app window of the running app. False when it isn't running."""
    port = _find_running(DEFAULT_PORT)
    if port is None:
        return False
    webbrowser.open(launch_url(port))  # a one-time code, never the key itself
    return True


def run_app(port: int = DEFAULT_PORT, open_browser: bool = True) -> None:
    import uvicorn

    from . import updates
    from .store import Store
    from .web import create_app

    say = logging.getLogger(__name__)
    running = _find_running(port, DEFAULT_PORT)  # the recorded port first: the app may be on another one
    if running is not None:
        port = running
        # Second double-click: just bring the window back.
        if open_browser:
            webbrowser.open(launch_url(port))
        say.info("Talent Search is already running at http://127.0.0.1:%s/, so this copy didn't start another. %s",
                 port, "Opened its window." if open_browser else "Run talent open to open its window.")
        return
    wanted = port
    port = _pick_port(port)
    if port != wanted:
        say.warning("Port %s is in use by another program that isn't this Talent Search, so no launch code was sent "
                    "to it. Starting on port %s instead.", wanted, port)
    try:  # a moved or updated app leaves a stale entry behind; fix it, but never stop the app starting
        from . import integrations

        for target in integrations.repair_if_packaged():
            say.info("Pointed %s's Talent Search entry at this copy of the app, because the old path was gone.", target)
    except Exception:
        pass
    # No AI app is connected here: that waits for Connect on the Connect page, talent connect-found or the installer.
    try:  # skills this app installed before follow it to the new version; never stop the app starting
        from . import skills

        for label in skills.refresh_installed():
            say.info("Updated the Talent Search skills in %s to this version.", label)
    except Exception:
        pass
    try:  # automatic backups older than 30 days go (the newest stays); never stop the app starting
        from .importers import prune_old_backups

        gone = prune_old_backups()
        if gone:
            say.info("Removed %s automatic backup%s older than 30 days.", gone, "" if gone == 1 else "s")
    except Exception:
        pass
    store = Store(db_path())
    app = create_app(store)
    updates.run_checks(store)  # once a day, in the background, unless turned off in Settings
    _write_port_file(port)
    url = f"http://127.0.0.1:{port}/"
    if open_browser:
        threading.Timer(1.2, lambda: webbrowser.open(launch_url(port))).start()
    logging.getLogger(__name__).info("Talent Search running at %s (data: %s)", url, data_dir())
    logging.getLogger(__name__).info("If the window says it's locked, open Talent Search from its app icon "
                                     "or run: talent open")
    # log_config=None: the frozen windowed build has no console for uvicorn's default handlers.
    try:
        uvicorn.run(app, host="127.0.0.1", port=port, log_config=None, access_log=False)
    finally:  # stopped: the port file no longer says where the app is (a killed run is caught on the next start)
        if _recorded_port() == port:
            try:
                port_file().unlink()
            except OSError:
                pass


def _sync(args: argparse.Namespace) -> None:
    """talent sync FILE: read the export the way it was read last time, show what will change, then apply it
    as one import (one row on Changes, undoable while nothing else changes)."""
    from . import backups, importers
    from .store import Store

    path = Path(args.file)
    try:
        raw = path.read_bytes()
        header, rows = importers.read_csv(importers.decode(raw))
    except (OSError, ValueError) as exc:
        sys.exit(f"Couldn't read {path.name}: {exc}")
    if note := importers.encoding_note(raw):
        print(note)
    store = Store(db_path())
    mapping, prof = importers.mapping_for(store, header, rows)
    prof = prof or {}
    try:
        mapping = importers.apply_map(header, mapping, args.map)
    except ValueError as exc:
        sys.exit(str(exc))
    if not any(m in ("name", "first_name", "last_name") for m in mapping):
        sys.exit("Couldn't find a name column. Use --map, or the app's Import page to match columns by hand.")
    source = args.source or prof.get("source") or importers.default_source(header)
    client = args.client if args.client is not None else prof.get("client") or ""
    opts = {"source": source, "add_stages": bool(prof.get("add_stages", True)), "move_stages": not args.no_move,
            "profile": {**prof, "client": client}, "reopen_jobs": bool(args.reopen),
            "replace_stages": not args.keep_default_stages and bool(prof.get("replace_stages", True))}
    print((f"Using the saved matches for exports like {prof['file']}." if prof.get("file")
           else "Using the saved matches for this export.")
          if prof else "No saved profile for these columns yet, so the columns were guessed.")
    print("Columns: " + ", ".join(f"{h} -> {importers.TARGET_LABELS.get(m, m)}" for h, m in zip(header, mapping) if m))
    preview = importers.preview_import(store, header, rows, mapping, **opts)
    for line in importers.diff_lines(preview):
        print(line)
    if preview.get("closed_jobs") and not args.reopen:
        print("To sync a closed job's rows, open it again in the app, or run this with --reopen.")
    if args.dry_run:
        print("Nothing was changed (dry run).")
        return
    if not args.yes:
        try:
            answer = input("Apply these changes? [y/N] ")
        except EOFError:
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            print("Nothing was changed.")
            return
    r = importers.import_rows(store, header, rows, mapping, file_name=path.name, **opts)
    importers.save_sync_profile(store, header, mapping, r, file_name=path.name, source=source,
                                add_stages=opts["add_stages"], move_stages=opts["move_stages"], client=client,
                                replace_stages=opts["replace_stages"])
    backups.record_import(store, r, path.name, len(rows))
    print(f"Added {r['added']}, updated {r['updated']}, moved {len(r['moved'])}, unchanged {r['unchanged']}, "
          f"skipped {r['skipped_rows']}.")
    if r.get("date_note"):
        print(r["date_note"])
    if r["backup"]:
        print("Saved as one row on Changes. Undo it there while nothing else has changed.")
    else:
        print("Nothing changed, so no backup was needed.")
    asks = [i for i in r.get("new_job_ids") or [] if i in importers.openings_to_ask(store)]
    if asks:
        print(f"{len(asks)} new job(s) made. Set their openings in the app, under Import, or on Today.")


def _import_stage_opts(args: argparse.Namespace, prof: dict | None) -> dict[str, bool]:
    """import-csv keeps the file's own stages the way sync does: a Status the job has no stage for becomes its
    own stage, unless --fold-stages says to fold it into the closest one."""
    prof = prof or {}
    return {"add_stages": not args.fold_stages,
            "replace_stages": not args.keep_default_stages and bool(prof.get("replace_stages", True))}


def _skill_targets(args: argparse.Namespace, default_all: bool = True, detected: bool = False) -> list[str]:
    from . import skills

    targets = [t for t, on in (("claude-code", args.claude_code), ("codex", args.codex)) if on]
    if not targets and default_all:
        targets = skills.detected_targets() if detected else list(skills.TARGETS)
    return targets


def _install_skills(args: argparse.Namespace) -> None:
    from . import skills

    plugin = args.plugin if args.plugin is not None else args.zip  # --zip is the old name for --plugin
    targets = _skill_targets(args, default_all=plugin is None, detected=True)
    if plugin is None and not targets:
        print("No Claude Code or Codex found on this computer, so nothing was installed.\n"
              "Use --claude-code or --codex to install anyway, or --plugin to get the file for the Claude app.")
        return
    plans = [skills.plan_install(t) for t in targets]

    def _counts(plan):
        return {k: sum(1 for v in plan["labels"].values() if v == k) for k in ("new", "updated", "unchanged")}

    current = bool(plans) and all(not _counts(p)["new"] and not _counts(p)["updated"] for p in plans)
    no_one_to_ask = bool(targets) and not args.yes and not sys.stdin.isatty()
    if no_one_to_ask and not current:  # an agent or a script has no one to ask: say first that nothing happened
        print("Nothing installed yet. Run again with --yes to install.")
    for plan in plans:
        counts = _counts(plan)
        print(f"{plan['label']}: {len(plan['items'])} skills in {plan['base']} "
              f"({counts['new']} new files, {counts['updated']} updated, {counts['unchanged']} unchanged, "
              f"{len(plan['edited'])} edited by you and kept)")
        quiet: dict[str, int] = {}  # unchanged files are one short line per skill, not one line per file
        for f in plan["files"]:
            label = plan["labels"].get(f, "new")
            if label == "unchanged":
                folder = f.rsplit("/", 1)[0] + "/"
                quiet[folder] = quiet.get(folder, 0) + 1
            else:
                print(f"  {label} {f}")
        for folder, n in quiet.items():
            print(f"  unchanged {folder} ({n} file{'' if n == 1 else 's'})")
        for f in plan["edited"]:
            print(f"  edited by you, kept: {f}")
        for sk in plan["skipped"]:
            print(f"  left alone {sk['path']}: {sk['reason']}")
    if current and not any(p["skipped"] for p in plans):
        print("Already up to date. Nothing to install.")
    if targets and not args.yes and not current:
        # An agent or a script has no one to ask, so it has to say yes on purpose with --yes.
        if no_one_to_ask:
            sys.exit(1)  # it refused to install without a yes
        if input("Install these? Type yes to go ahead: ").strip().lower() not in ("y", "yes"):
            sys.exit("Nothing installed.")
    if not current:
        for target, plan in zip(targets, plans):
            res = skills.install(target)
            counts = _counts(plan)
            print(f"{res['label']}: {len(res['items'])} skills ({res['base']}): {counts['new']} files added, "
                  f"{counts['updated']} updated, {counts['unchanged']} unchanged, {len(plan['edited'])} kept because you edited them")
        if targets:
            print("Start a new chat (or restart Claude Code) so it picks up the skills.")
    if plugin is not None:
        path = skills.write_plugin(Path(plugin) if plugin else None)
        print(f"Wrote {path}. Connected AI apps already get these skills with the connection; this file is only "
              "for apps that install Claude plugins from a file.")


def _remove_skills(args: argparse.Namespace) -> None:
    from . import skills

    targets = _skill_targets(args)
    plans = [skills.plan_remove(t) for t in targets]
    if not any(p["folders"] or p["left"] for p in plans):
        print("There are no Talent Search skills to remove.")
        return
    for p in plans:
        print(f"{p['label']} ({p['base']}):")
        for f in p["folders"]:
            print(f"  remove {f}")
        for f in p["edited"]:
            print(f"  edited by you, kept: {f}")
        for left in p["left"]:
            print(f"  stays, because you changed or added files in it: {left['folder']}")
    if not args.yes:
        if not sys.stdin.isatty():
            sys.exit("Nothing removed. Run again with --yes to remove these, or from a terminal to be asked.")
        if input("Remove these? Type yes to go ahead: ").strip().lower() not in ("y", "yes"):
            print("Nothing removed.")
            return
    for target in targets:
        res = skills.remove(target)
        for f in res["removed"]:
            print(f"Removed {f}")
        for f in res["kept"]:
            print(f"Kept {f} (it holds files that aren't ours or that you edited; it is yours now)")
    print("Done. Only files Talent Search installed, and you hadn't changed, were removed.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="talent", description="Talent Search")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("app", help="start the app and open it in your browser (default)")
    serve = sub.add_parser("serve", help="start the web server and open the app window")
    serve.add_argument("--port", type=int, default=DEFAULT_PORT)
    serve.add_argument("--no-browser", action="store_true", help="don't open the window (run talent open later)")
    sub.add_parser("open", help="open the window of the running app (unlocks it in this browser)")
    sub.add_parser("mcp", help="run the MCP server over stdio (AI apps start this)")
    sub.add_parser("sample-data", help="load made-up candidates to try the app")
    sub.add_parser("tour-reset", help="forget that the first-run tour ran, so it starts again on an empty database")
    sub.add_parser("reindex", help="rebuild the optional Typesense index from SQLite")
    cc = sub.add_parser("connect-claude", help="add Talent Search to Claude Desktop")
    cc.add_argument("--restart", action="store_true",
                    help="then quit Claude Desktop (if open) and open it again so it loads Talent Search (Mac and Windows)")
    sub.add_parser("connect-codex", help="add Talent Search to Codex")
    sub.add_parser("connect-lmstudio", help="add Talent Search to LM Studio")
    sub.add_parser("connect-found", help="add Talent Search to Claude Desktop and Codex where they are installed and "
                                         "don't have it yet (the installer runs this unless told --no-connect)")
    sub.add_parser("check-claude", help="check that Claude Desktop can start Talent Search")
    sub.add_parser("check-codex", help="check that Codex can start Talent Search")
    sub.add_parser("check-lmstudio", help="check that LM Studio can start Talent Search")
    inst = sub.add_parser("install-skills", help="add the Talent Search skills to every AI app found here, or write the Claude plugin file")
    inst.add_argument("--claude-code", action="store_true", help="install into ~/.claude/skills")
    inst.add_argument("--codex", action="store_true", help="install into ~/.agents/skills")
    inst.add_argument("--yes", action="store_true", help="don't ask first (needed when no one can be asked)")
    inst.add_argument("--plugin", nargs="?", const="", default=None, metavar="PATH",
                      help="write talent-search.plugin, the skills as a Claude plugin file (default: your Downloads folder)")
    inst.add_argument("--zip", metavar="PATH", help=argparse.SUPPRESS)  # old name for --plugin
    rem = sub.add_parser("remove-skills", help="remove the Talent Search skills this app installed (only those)")
    rem.add_argument("--claude-code", action="store_true", help="only from ~/.claude/skills")
    rem.add_argument("--codex", action="store_true", help="only from ~/.agents/skills")
    rem.add_argument("--yes", action="store_true", help="don't ask first")
    imp = sub.add_parser("import-csv", help="import candidates from a CSV file (columns guessed from the header)")
    imp.add_argument("file")
    imp.add_argument("--dry-run", action="store_true", help="show what would change, and change nothing")
    imp.add_argument("--source", default=None, help='where these people came from (default "CSV import")')
    imp.add_argument("--map", default="", metavar="SPEC",
                     help='match columns by hand, like "Stage Entered=stage_changed_at, Recruiter=tag_column, Owner=skip"')
    imp.add_argument("--fold-stages", action="store_true",
                     help="put a Status the job has no stage for in the closest stage, instead of adding it")
    imp.add_argument("--keep-default-stages", action="store_true",
                     help="keep the empty default stages on new jobs that bring their own stages")
    syn = sub.add_parser("sync", help="re-import this week's ATS export: shows what will change, then applies it")
    syn.add_argument("file")
    syn.add_argument("--yes", action="store_true", help="apply without asking")
    syn.add_argument("--dry-run", action="store_true", help="show what would change, and change nothing")
    syn.add_argument("--map", default="", metavar="SPEC", help="match columns by hand (see import-csv --map)")
    syn.add_argument("--client", default=None, help="the client for jobs in a file with no client column")
    syn.add_argument("--source", default=None, help="where these people came from")
    syn.add_argument("--no-move", action="store_true", help="don't move people already in a job")
    syn.add_argument("--reopen", action="store_true",
                     help="open jobs you closed here again and sync their rows (else their rows are left alone)")
    syn.add_argument("--keep-default-stages", action="store_true",
                     help="keep the empty default stages on new jobs that bring their own stages")
    exp = sub.add_parser("export-csv", help="write every candidate to a CSV file")
    exp.add_argument("file")
    args = parser.parse_args(argv)
    cmd = args.cmd or "app"

    # stdout belongs to the MCP protocol; never log there.
    _setup_logging(to_stderr=cmd != "app" or not is_frozen())

    if cmd == "mcp":
        from .mcp_server import run_stdio
        from .store import Store

        run_stdio(Store(db_path()))
    elif cmd == "app":
        run_app()
    elif cmd == "serve":
        run_app(port=args.port, open_browser=not args.no_browser)
    elif cmd == "open":
        if not open_window():
            sys.exit("Talent Search isn't running. Start it from its app icon or with: talent serve")
    elif cmd == "sample-data":
        from .sample_data import load_sample_data
        from .store import Store

        print(f"Added {load_sample_data(Store(db_path()))} sample candidates.")
    elif cmd == "tour-reset":
        from . import tour
        from .store import Store

        tour.reset(Store(db_path()))
        print("The first-run tour will start again the next time the app opens with no candidates or jobs.")
    elif cmd == "reindex":
        from .store import Store
        from .typesense_index import TypesenseIndex

        from .typesense_index import env_status

        status = env_status()
        if status and status["refused"]:
            sys.exit(f"TYPESENSE_URL {status['url']} must use https unless it's on this computer.")
        index = TypesenseIndex.from_env()
        if index is None:
            sys.exit("Set TYPESENSE_URL and TYPESENSE_API_KEY first. Built-in search needs no index.")
        print(f"Indexed {index.rebuild(Store(db_path()))} candidates.")
    elif cmd == "sync":
        _sync(args)
    elif cmd == "install-skills":
        _install_skills(args)
    elif cmd == "remove-skills":
        _remove_skills(args)
    elif cmd in ("import-csv", "export-csv"):
        from pathlib import Path

        from . import importers
        from .store import Store

        store = Store(db_path())
        if cmd == "export-csv":
            Path(args.file).write_bytes(importers.export_csv_bytes(store, include_private=True))
            print(f"Wrote {store.count_candidates()} candidates to {args.file}.")
        else:
            try:
                raw = Path(args.file).read_bytes()
                header, rows = importers.read_csv(importers.decode(raw))
            except (OSError, ValueError) as exc:
                sys.exit(f"Couldn't read {Path(args.file).name}: {exc}")
            if note := importers.encoding_note(raw):
                print(note)
            mapping, prof = importers.mapping_for(store, header, rows)
            try:
                mapping = importers.apply_map(header, mapping, args.map)
            except ValueError as exc:
                sys.exit(str(exc))
            if not any(m in ("name", "first_name", "last_name") for m in mapping):
                sys.exit("Couldn't find a name column. Use the app's Import page to match columns by hand.")
            source = args.source or importers.default_source(header)
            stages = _import_stage_opts(args, prof)
            print("Columns: " + ", ".join(f"{h} -> {importers.TARGET_LABELS.get(m, m)}" for h, m in zip(header, mapping)
                                          if m))
            if args.dry_run:
                r = importers.preview_import(store, header, rows, mapping, source=source, **stages)
                for line in importers.preview_lines(r):
                    print(line)
                for line in importers.stage_fold_lines(r):
                    print(line)
                details = r["changes"] + r["skipped"] + r["possible_duplicates"] + r["warnings"]
                for line in details[:20]:
                    print("  " + line)
                print("Nothing was changed (dry run).")
            else:
                from . import backups

                r = importers.import_rows(store, header, rows, mapping, source=source, file_name=Path(args.file).name,
                                          **stages)
                importers.save_sync_profile(store, header, mapping, r, file_name=Path(args.file).name, source=source,
                                            **stages)
                backups.record_import(store, r, Path(args.file).name, len(rows))
                print(f"Added {r['added']}, updated {r['updated']}, unchanged {r['unchanged']}, "
                      f"skipped {r['skipped_rows']}, {r['notes']} note{'' if r['notes'] == 1 else 's'} added.")
                if r["pipelines_added"] or r["jobs_created"]:
                    print(f"Put {r['pipelines_added']} in job pipelines"
                          + (f", made {len(r['jobs_created'])} new job(s): " + ", ".join(r["jobs_created"])
                             if r["jobs_created"] else "") + ".")
                if r.get("date_note"):
                    print(r["date_note"])
                for line in importers.stage_fold_lines(r):
                    print(line)
                for p in importers.result_panels(r):
                    if p["key"] in ("changes", "stage_fallbacks"):  # the folds were just printed, with counts
                        continue
                    print(f"{p['title']} ({p['count']}):")
                    for line in (p["groups"] or p["lines"])[:importers.PANEL_LINES]:
                        print("  " + line)
                if r["not_imported"]:
                    print("Not imported: " + ", ".join(r["not_imported"]))
                if r["backup"]:
                    print(f"Backup from before this import: {r['backup']}")
                else:
                    print("Nothing changed, so no backup was needed.")
    elif cmd == "connect-found":
        from . import integrations

        for line in integrations.found_lines(integrations.connect_found()):
            print(line)
    elif cmd in ("connect-claude", "connect-codex", "connect-lmstudio"):
        from . import integrations

        fn = {"connect-claude": integrations.connect_claude, "connect-codex": integrations.connect_codex,
              "connect-lmstudio": integrations.connect_lmstudio}[cmd]
        try:
            result = fn()
        except Exception as exc:
            integrations.log_failure(exc)
            sys.exit(integrations.friendly_error(exc))
        if not result.get("installed", True):
            sys.exit(result["message"])
        if result.get("ok") is False:
            sys.exit(result["problem"])
        if result.get("already_connected"):
            print(f"Already set up. Talent Search's entry in {result['path']} is correct, so nothing was rewritten.")
        else:
            print(f"Updated {result['path']}.")
        target = cmd.removeprefix("connect-")
        if result.get("quarantine"):
            print(result["quarantine"])
        tested_ok = True
        if target in ("claude", "lmstudio") and result.get("entry"):
            try:
                test = integrations.test_launch(result["entry"], timeout=45)
            except Exception as exc:
                integrations.log_failure(exc)
                sys.exit(integrations.friendly_error(exc))
            print(integrations.result_line(test))
            tested_ok = test["ok"]
            if not tested_ok:
                for line in test["stderr_tail"][-5:]:
                    print(f"  {line}")
                sys.exit(1)
            if target == "claude" and not result.get("already_connected"):
                print(integrations.HEALTHY_LINE)
        # The one next step, said once.
        if target == "claude" and getattr(args, "restart", False):
            if integrations.restart_supported():
                print("Restarting Claude Desktop...")
                print(integrations.restart_claude()["message"])
            else:
                print("There is no Claude Desktop to restart on this computer. "
                      + integrations.quit_instruction())
        else:
            print(result.get("next_step") or "Restart the app to load talent-search.")
    elif cmd in ("check-claude", "check-codex", "check-lmstudio"):
        from . import integrations

        target = cmd.removeprefix("check-")
        try:
            if target == "claude":
                status = integrations.claude_status()
                test = integrations.test_launch(status["entry"]) if status["entry"] else None
                try:
                    from . import recipes
                    from .store import Store

                    private = recipes.report_private(Store(db_path()))
                except Exception:  # noqa: BLE001  fall back to the generic scrubbers
                    private = None
                text = integrations.claude_report(status, test, private=private)
                ok = status["connected"] and bool(test and test["ok"])
                if sys.stdout is None:  # the windowed Windows app has no console to print to
                    out = data_dir() / "connect-report.txt"
                    out.write_text(text + "\n", encoding="utf-8")
                    sys.exit(0 if ok else 1)
                print(text)
                sys.exit(0 if ok else 1)
            path = integrations._config_path_for(target)
            entry = integrations.entry_for(target, path)
            print(f"Settings file: {path}")
            if entry is None:
                sys.exit("Talent Search isn't in that file. Run: talent connect-" + target)
            print(f"Entry: {entry.get('command')} {' '.join(map(str, entry.get('args') or []))}")
            problems = integrations.check_entry(entry)
            for problem in problems:
                print(f"Problem: {problem}")
            test = integrations.test_launch(entry)
            print(integrations.result_line(test))
            if not test["ok"]:
                for line in test["stderr_tail"][-5:]:
                    print(f"  {line}")
            if test["stray_stdout"]:
                print("It also printed text that isn't part of the protocol: " + test["stray_stdout"][0][:160])
            sys.exit(0 if test["ok"] and not problems else 1)
        except SystemExit:
            raise
        except Exception as exc:
            integrations.log_failure(exc)
            sys.exit(integrations.friendly_error(exc))
