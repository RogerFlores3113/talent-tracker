# Developing Talent Search

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync --all-groups
uv run talent                # start the app and open the browser (http://127.0.0.1:8765)
uv run talent serve --port 8800   # pick the port (add --no-browser for the server only)
uv run talent open           # open and unlock the running app's window in your browser
uv run talent sample-data    # load made-up candidates
uv run talent mcp            # MCP server over stdio (AI apps run this)
uv run talent connect-claude # or connect-codex / connect-lmstudio: write the AI app's MCP config
uv run talent check-claude   # full report on the Claude Desktop connection (exit 0 when healthy)
uv run talent import-csv people.csv   # or export-csv out.csv
uv run pytest -q
```

Dev data lives in `./data/` (override with `TALENT_DATA_DIR`).

See also [STYLE.md](STYLE.md) (how the app looks and reads) and [DESIGN.md](DESIGN.md) (architecture, data model, roadmap).

## Build the desktop app

On the target OS:

```bash
uv run pyinstaller packaging/talent-search.spec --noconfirm
```

On a Mac, make the disk image the same way CI does:

```bash
codesign --force --deep -s - "dist/Talent Search.app"
mkdir dmg-staging && cp -R "dist/Talent Search.app" dmg-staging/ && ln -s /Applications dmg-staging/Applications
hdiutil create -volname "Talent Search" -srcfolder dmg-staging -ov -format UDZO TalentSearch-mac.dmg
```

CI (`.github/workflows/ci.yml`) runs tests on Linux, Windows and macOS, builds the
Mac `.app` (as a `.dmg` and a zip), the Windows folder (zip) and the Linux folder
(`.tar.gz`), smoke-tests the MCP server and the one-click connect inside each build,
runs `install.sh` / `install.ps1` against each fresh build and smoke-tests the installed copy,
and publishes a GitHub Release when you push a `v*` tag.

## Making a release

1. Add a `## [X.Y.Z] - date` section to `CHANGELOG.md` (it becomes the release notes).
2. Bump the version in `pyproject.toml`, `src/talent/__init__.py` and
   `packaging/talent-search.spec`, then run `uv lock`.
3. Commit, then `git tag vX.Y.Z && git push origin main vX.Y.Z`.
4. CI builds every download and attaches them to the release.
   `python packaging/release_notes.py vX.Y.Z` previews the notes and fails if the
   changelog section is missing.

## Optional: Typesense

Built-in search (SQLite FTS5) needs nothing extra. To mirror into Typesense for
typo tolerance and facets, set `TYPESENSE_URL` and `TYPESENSE_API_KEY`, then run
`uv run talent reindex`. If Typesense goes down, search falls back to built-in.

## Layout

```
src/talent/
  store.py            SQLite schema, migrations, candidates/jobs/stages/timeline, FTS5 search
  actions.py          Today's action items (computed on read, toggled in Settings)
  importers.py        CSV import/export and the local paste-a-resume parser
  recipes.py          ready-made AI prompts, Claude deep link, GitHub issue links
  mcp_views.py        MCP Apps in-chat views (candidate, results, board, today)
  typesense_index.py  optional Typesense mirror (outbox drain) + search fallback
  mcp_server.py       MCP tools, prompts and view resources (no delete tools)
  web.py              FastAPI app (HTMX pages + JSON API), localhost-only guard
  integrations.py     one-click Claude Desktop / Codex / LM Studio config
  cli.py              entry point: app (default), serve, mcp, sample-data, import/export, reindex
packaging/            PyInstaller spec, entry script, MCP smoke test, release notes script
docs/DESIGN.md        architecture, data model, roadmap, hosting research
```
