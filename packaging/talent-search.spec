# PyInstaller spec for Talent Search: macOS .app, Windows folder app, Linux folder.
#
# Windows gets two executables in one folder:
#   "Talent Search.exe"      windowed, what the user double-clicks
#   "talent-search-mcp.exe"  console, what Claude Desktop / Codex launch for MCP over stdio
# A windowed Windows exe has no usable stdin/stdout, so the MCP side needs its own console build.
# macOS and Linux use one binary for both (`... mcp`).
#
# Run from the repo root:  uv run pyinstaller packaging/talent-search.spec --noconfirm

import os
import sys
from PyInstaller.utils.hooks import collect_submodules

HERE = SPECPATH                       # .../packaging
ICONS = os.path.join(HERE, "icons")
ICO = os.path.join(ICONS, "talent-search.ico")        # Windows
ICNS = os.path.join(ICONS, "talent-search.icns")      # macOS
PNG = os.path.join(ICONS, "talent-search-256.png")    # Linux (the folder app has no embedded icon; install.sh uses the png)
SRC = os.path.join(HERE, "..", "src")

hidden = (
    collect_submodules("uvicorn")
    + collect_submodules("mcp", filter=lambda name: not name.startswith("mcp.cli"))
    + ["talent.web", "talent.mcp_server", "talent.sample_data", "talent.typesense_index",
       "talent.actions", "talent.skills", "talent.recipes", "talent.importers", "talent.mcp_views", "python_multipart"]
)

a = Analysis(
    [os.path.join(HERE, "entry.py")],
    pathex=[SRC],
    datas=[
        (os.path.join(SRC, "talent", "templates"), os.path.join("talent", "templates")),
        (os.path.join(SRC, "talent", "static"), os.path.join("talent", "static")),
        # Skills the Connect page installs for Claude Code / Codex (read by talent.skills.source_dir)
        (os.path.join(HERE, "..", "skills"), "skills"),
        # Starter slash commands (read by talent.skills.commands_dir)
        (os.path.join(HERE, "..", "commands"), "commands"),
    ],
    hiddenimports=hidden,
    excludes=["tkinter", "pytest", "mcp.cli", "typer"],
    noarchive=False,
)
pyz = PYZ(a.pure)

app_exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="Talent Search" if sys.platform != "linux" else "talent-search",
    console=sys.platform == "linux",
    upx=False,          # UPX breaks macOS codesign and trips Windows antivirus
    icon=ICO if sys.platform == "win32" else ICNS if sys.platform == "darwin" else None,
)

executables = [app_exe]
if sys.platform == "win32":
    mcp_exe = EXE(
        pyz, a.scripts, [],
        exclude_binaries=True,
        name="talent-search-mcp",
        console=True,
        upx=False,
        icon=ICO,
    )
    executables.append(mcp_exe)

coll = COLLECT(*executables, a.binaries, a.datas, upx=False, name="Talent Search")

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Talent Search.app",
        bundle_identifier="dev.rogerflores.talentsearch",
        version="0.3.0",
        icon=ICNS,
        info_plist={"NSHighResolutionCapable": True, "LSUIElement": False},
    )
