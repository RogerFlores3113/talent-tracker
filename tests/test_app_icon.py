from pathlib import Path

from conftest import local_client

ROOT = Path(__file__).resolve().parent.parent
ICONS = ROOT / "packaging" / "icons"


def test_icon_files_are_valid():
    assert (ICONS / "talent-search.ico").read_bytes()[:4] == b"\x00\x00\x01\x00"
    assert (ICONS / "talent-search.icns").read_bytes()[:4] == b"icns"
    for name in ("talent-search-256.png", "talent-search-512.png", "talent-search-mac-1024.png"):
        assert (ICONS / name).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n", name
    assert b"<svg" in (ICONS / "talent-search.svg").read_bytes()


def test_spec_uses_the_icons():
    spec = (ROOT / "packaging" / "talent-search.spec").read_text(encoding="utf-8")
    assert "talent-search.ico" in spec and "talent-search.icns" in spec
    assert "icon=None" not in spec
    assert spec.count("icon=") >= 3  # main exe, mcp exe, mac bundle


def test_pages_link_the_favicon():
    for name in ("base.html", "locked.html"):
        html = (ROOT / "src" / "talent" / "templates" / name).read_text(encoding="utf-8")
        assert 'rel="icon"' in html and "/static/icon.svg" in html, name
        assert "apple-touch-icon" in html and "/static/icon-256.png" in html, name


def test_icon_is_served_and_allowed_by_csp(store):
    c = local_client(store)
    r = c.get("/static/icon.svg")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")
    assert c.get("/static/icon-256.png").headers["content-type"] == "image/png"
    page = c.get("/")
    assert "/static/icon.svg" in page.text
    assert "img-src 'self'" in page.headers["content-security-policy"]


def test_install_sh_desktop_entry_has_icon():
    sh = (ROOT / "install.sh").read_text(encoding="utf-8")
    assert "Icon=talent-search" in sh
    assert "hicolor/256x256/apps" in sh and "talent-search.png" in sh


def test_icon_copies_match_source():
    static = ROOT / "src" / "talent" / "static"
    assert (static / "icon.svg").read_bytes() == (ICONS / "talent-search.svg").read_bytes()
    assert (static / "icon-256.png").read_bytes() == (ICONS / "talent-search-256.png").read_bytes()
