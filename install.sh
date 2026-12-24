#!/bin/sh
# Talent Search installer for macOS (Apple Silicon) and Linux (x86_64).
#
#   curl -fsSL https://raw.githubusercontent.com/RogerFlores3113/talent-tracker/main/install.sh | sh
#
# It installs the app, then connects Claude Desktop and Codex where they are installed and don't have Talent
# Search yet (it says which), unless --no-connect. The app itself never connects anything on its own.
#
# Options:  --no-open        install but do not open the app
#           --no-connect     do not connect Claude Desktop or Codex (connect later with the app's Connect button)
#           --version TAG    install this release (like v0.2.1) instead of the latest one
# Options through the one-liner:  curl -fsSL .../install.sh | sh -s -- --no-connect
# The same by environment:  TALENT_VERSION=<tag>  TALENT_NO_CONNECT=1
# Testing:  TALENT_INSTALL_FROM=<folder or base URL holding the release files>
#           TALENT_INSTALL_DIR=<folder to install into>
set -eu

REPO_URL="https://github.com/RogerFlores3113/talent-tracker"
OPEN_APP=1
CONNECT=1
UPGRADE=0
VERSION="${TALENT_VERSION:-}"
case "${TALENT_NO_CONNECT:-}" in
  1|yes|true) CONNECT=0 ;;
esac
while [ "$#" -gt 0 ]; do
  case "$1" in
    --no-open) OPEN_APP=0 ;;
    --no-connect) CONNECT=0 ;;
    --version)
      [ "$#" -ge 2 ] || { echo "--version needs a release tag, like v0.2.1" >&2; exit 2; }
      VERSION="$2"
      shift
      ;;
    --version=*) VERSION="${1#--version=}" ;;
    -h|--help)
      echo "Usage: install.sh [--no-open] [--no-connect] [--version TAG]"
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
  shift
done

if [ -n "$VERSION" ]; then
  # Only a version tag: digits and dots, with or without a leading v.
  case "$VERSION" in
    v[0-9]*|[0-9]*) ;;
    *) echo "Not a release tag: $VERSION (expected something like v0.2.1)" >&2; exit 2 ;;
  esac
  case "${VERSION#v}" in
    *[!0-9.]*|*..*|.*|*.) echo "Not a release tag: $VERSION (expected something like v0.2.1)" >&2; exit 2 ;;
  esac
  BASE_URL="$REPO_URL/releases/download/$VERSION"
else
  BASE_URL="$REPO_URL/releases/latest/download"
fi

say() { printf '%s\n' "$*"; }
fail() {
  printf '\nTalent Search was not installed.\n%s\n' "$*" >&2
  exit 1
}

SOURCE="${TALENT_INSTALL_FROM:-$BASE_URL}"
OVERRIDE_DIR="${TALENT_INSTALL_DIR:-}"

OS="$(uname -s)"
ARCH="$(uname -m)"
case "$OS" in
  Darwin)
    case "$ARCH" in
      arm64) ;;
      *) fail "This Mac has an Intel processor. Talent Search is only built for Apple Silicon Macs (M1 or later) for now." ;;
    esac
    ASSET="TalentSearch-mac.zip"
    ;;
  Linux)
    case "$ARCH" in
      x86_64|amd64) ;;
      *) fail "This computer is $ARCH. Talent Search is only built for Linux x86_64 for now." ;;
    esac
    ASSET="TalentSearch-linux.tar.gz"
    ;;
  *)
    fail "This script supports macOS and Linux. On Windows, use install.ps1 (see INSTALL.md)."
    ;;
esac

WORK="$(mktemp -d "${TMPDIR:-/tmp}/talent-install.XXXXXX")"
cleanup() { rm -rf "$WORK"; }
trap cleanup EXIT INT TERM

fetch() { # fetch <name> <dest>
  case "$SOURCE" in
    http://*|https://*)
      curl -fsSL "${SOURCE%/}/$1" -o "$2" || return 1
      ;;
    *)
      [ -f "$SOURCE/$1" ] || return 1
      cp "$SOURCE/$1" "$2" || return 1
      ;;
  esac
}

if [ -n "$VERSION" ]; then
  say "Installing Talent Search $VERSION..."
else
  say "Installing Talent Search..."
fi

CONNECTED=0
connect_apps() { # connect_apps <installed executable>: connect Claude Desktop and Codex, unless --no-connect
  if [ "$CONNECT" != "1" ]; then
    say "Did not connect any AI app (--no-connect). Press Connect in Talent Search when you want to."
    return 0
  fi
  say "Connecting the AI apps found on this computer (Claude Desktop, Codex). Run with --no-connect to skip this."
  CONNECT_OUT="$("$1" connect-found 2>/dev/null)" || CONNECT_OUT=""
  if [ -n "$CONNECT_OUT" ]; then
    printf '%s\n' "$CONNECT_OUT"
  else
    say "Could not connect any AI app from here. Press Connect in Talent Search instead."
  fi
  case "$CONNECT_OUT" in
    *"Connected: "*) CONNECTED=1 ;;
  esac
}

say "Downloading $ASSET"
fetch "$ASSET" "$WORK/$ASSET" || fail "Could not download $ASSET. Check your internet connection and try again."
fetch "SHA256SUMS.txt" "$WORK/SHA256SUMS.txt" || fail "Could not download SHA256SUMS.txt, so the download cannot be checked. Check your internet connection and try again."

say "Checking the download"
if command -v shasum >/dev/null 2>&1 && [ "$OS" = "Darwin" ]; then
  ACTUAL="$(shasum -a 256 "$WORK/$ASSET" | awk '{print $1}')"
elif command -v sha256sum >/dev/null 2>&1; then
  ACTUAL="$(sha256sum "$WORK/$ASSET" | awk '{print $1}')"
elif command -v shasum >/dev/null 2>&1; then
  ACTUAL="$(shasum -a 256 "$WORK/$ASSET" | awk '{print $1}')"
else
  fail "No tool found to check the download (sha256sum or shasum)."
fi
EXPECTED="$(awk -v n="$ASSET" '{f=$2; sub(/^\*/, "", f); if (f == n) {print $1; exit}}' "$WORK/SHA256SUMS.txt" | tr 'A-F' 'a-f')"
[ -n "$EXPECTED" ] || fail "SHA256SUMS.txt does not list $ASSET, so the download cannot be checked."
if [ "$ACTUAL" != "$EXPECTED" ]; then
  fail "The download does not match its checksum, so it was not installed. Expected $EXPECTED but got $ACTUAL. Try again later, and tell the Talent Search maintainer if it keeps happening."
fi
say "Download verified"

mkdir -p "$WORK/unpacked"
if [ "$OS" = "Darwin" ]; then
  ditto -x -k "$WORK/$ASSET" "$WORK/unpacked" || fail "Could not unpack $ASSET."
  [ -d "$WORK/unpacked/Talent Search.app" ] || fail "The download did not contain Talent Search.app."
else
  tar -xzf "$WORK/$ASSET" -C "$WORK/unpacked" || fail "Could not unpack $ASSET."
  [ -d "$WORK/unpacked/Talent Search" ] || fail "The download did not contain the Talent Search folder."
fi

if [ "$OS" = "Darwin" ]; then
  if [ -n "$OVERRIDE_DIR" ]; then
    TARGET_DIR="$OVERRIDE_DIR"
  elif [ -w /Applications ]; then
    TARGET_DIR="/Applications"
  else
    TARGET_DIR="$HOME/Applications"
  fi
  mkdir -p "$TARGET_DIR" || fail "Could not create $TARGET_DIR."
  APP="$TARGET_DIR/Talent Search.app"

  if [ -z "$OVERRIDE_DIR" ] && pgrep -f "Talent Search.app/Contents/MacOS" >/dev/null 2>&1; then
    say "Closing Talent Search so it can be updated. Your candidates and settings are stored elsewhere and are kept."
    osascript -e 'tell application "Talent Search" to quit' >/dev/null 2>&1 || true
    i=0
    while pgrep -f "Talent Search.app/Contents/MacOS" >/dev/null 2>&1 && [ "$i" -lt 20 ]; do
      sleep 1
      i=$((i + 1))
    done
    if pgrep -f "Talent Search.app/Contents/MacOS" >/dev/null 2>&1; then
      fail "Talent Search is still open. Please quit it (Talent Search menu, then Quit) and run this again. Your data is safe."
    fi
  fi

  if [ -e "$APP" ]; then
    UPGRADE=1
    say "Replacing the existing copy. Your candidates and settings are kept."
    rm -rf "$APP" || fail "Could not remove the old copy at $APP."
  fi
  ditto "$WORK/unpacked/Talent Search.app" "$APP" || fail "Could not copy the app into $TARGET_DIR."
  chmod +x "$APP/Contents/MacOS/"* 2>/dev/null || true
  say "Installed to $APP"
  connect_apps "$APP/Contents/MacOS/Talent Search"

  if [ "$OPEN_APP" = "1" ]; then
    say "Opening Talent Search"
    open "$APP" || say "Could not open it automatically. Open Talent Search from $TARGET_DIR."
  fi
else
  if [ -n "$OVERRIDE_DIR" ]; then
    TARGET_DIR="$OVERRIDE_DIR"
  else
    TARGET_DIR="$HOME/.local/share/talent-search-app"
  fi
  mkdir -p "$TARGET_DIR" || fail "Could not create $TARGET_DIR."
  APP_DIR="$TARGET_DIR/Talent Search"
  EXE="$APP_DIR/talent-search"

  if [ -z "$OVERRIDE_DIR" ] && pgrep -f "$EXE" >/dev/null 2>&1; then
    say "Closing Talent Search so it can be updated. Your candidates and settings are stored elsewhere and are kept."
    pkill -TERM -f "$EXE" >/dev/null 2>&1 || true
    sleep 2
    if pgrep -f "$EXE" >/dev/null 2>&1; then
      fail "Talent Search is still open. Please close it and run this again. Your data is safe."
    fi
  fi

  if [ -e "$APP_DIR" ]; then
    UPGRADE=1
    say "Replacing the existing copy. Your candidates and settings are kept."
    rm -rf "$APP_DIR" || fail "Could not remove the old copy at $APP_DIR."
  fi
  cp -R "$WORK/unpacked/Talent Search" "$APP_DIR" || fail "Could not copy the app into $TARGET_DIR."
  chmod +x "$EXE" 2>/dev/null || true
  say "Installed to $APP_DIR"

  if [ -z "$OVERRIDE_DIR" ]; then
    mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications"
    if [ ! -e "$HOME/.local/bin/talent-search" ] || [ -L "$HOME/.local/bin/talent-search" ]; then
      ln -sf "$EXE" "$HOME/.local/bin/talent-search"
    else
      say "Note: $HOME/.local/bin/talent-search already exists and is not a link, so I left it alone."
    fi
    cat > "$HOME/.local/share/applications/talent-search.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Talent Search
Comment=A candidate database for recruiters
Exec="$EXE"
Terminal=false
Categories=Office;
Icon=talent-search
DESKTOP
    # The icon: PyInstaller 6 keeps bundled data under _internal, so look for it rather than assume a path.
    ICON_SRC="$(find "$APP_DIR" -name icon-256.png 2>/dev/null | head -n 1 || true)"
    if [ -n "$ICON_SRC" ] && [ -f "$ICON_SRC" ]; then
      ICON_DIR="$HOME/.local/share/icons/hicolor/256x256/apps"
      mkdir -p "$ICON_DIR" 2>/dev/null && cp "$ICON_SRC" "$ICON_DIR/talent-search.png" 2>/dev/null || true
    fi
    say "Added a Talent Search entry to your applications menu, and the command talent-search"
  fi
  connect_apps "$EXE"

  if [ "$OPEN_APP" = "1" ]; then
    say "Opening Talent Search"
    nohup "$EXE" >/dev/null 2>&1 &
  fi
fi

say ""
say "Done. Your candidates and settings live in their own folder and are never touched by installs or updates."
if [ "$OS" = "Darwin" ]; then
  say "Talent Search is in your Applications folder (or ~/Applications)."
  CLAUDE_CFG="$HOME/Library/Application Support/Claude/claude_desktop_config.json"
else
  say "Talent Search is in your applications menu, or run talent-search."
  CLAUDE_CFG="$HOME/.config/Claude/claude_desktop_config.json"
fi
if [ "$OPEN_APP" = "1" ]; then
  say "Talent Search should now be open in your web browser."
fi
if [ "$CONNECTED" = "1" ]; then
  say "Its skills come with the connection. To check it, press Test connection on Talent Search's Connect page."
elif [ "$UPGRADE" = "1" ] && [ -f "$CLAUDE_CFG" ] && grep -q "talent-search" "$CLAUDE_CFG" 2>/dev/null; then
  say "Already connected. Restart Claude Desktop to use the new version."
elif [ "$OPEN_APP" = "1" ]; then
  say "Next: press \"Connect Claude\". Its skills come with the connection."
else
  say "Next: open Talent Search, then press \"Connect Claude\". Its skills come with the connection."
fi
if [ "$OS" = "Darwin" ] && [ "$CONNECTED" != "1" ]; then
  say "Connect Claude quits and reopens Claude Desktop, so save anything you are typing there first."
fi
