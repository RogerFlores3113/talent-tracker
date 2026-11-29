"""In-chat views follow docs/STYLE.md: violet only for asking Claude, one main button, icon buttons in the header,
no how-to lines, every size from a token, and the status update in the view's own colors."""
import re
from pathlib import Path

from talent.mcp_views import URIS, theme_blocks, theme_css, view_html

VIEWS = Path(__file__).resolve().parent.parent / "src" / "talent" / "static" / "mcp_views"
STYLE = Path(__file__).resolve().parent.parent / "src" / "talent" / "static" / "style.css"


def src(name: str) -> str:
    return (VIEWS / name).read_text(encoding="utf-8")


def test_every_theme_gives_views_the_ai_colors():
    css = theme_css()
    assert css.count("--ai:") == css.count("--page:") and css.count("--ai-text:") == css.count("--page:")
    assert css.count("--warn:") == css.count("--page:")  # the Stuck rows' edge
    for name, tokens in theme_blocks().items():
        assert tokens["--ai"].lower() != tokens["--accent"].lower(), name


def test_ai_buttons_are_solid_violet_and_only_for_asking_claude():
    kit_css = src("kit.css")
    assert ".btn.ai{background:var(--ai)" in kit_css and "color:var(--ai-text)" in kit_css
    kit = src("kit.js")
    assert 'class:"btn ai",type:"button",needs:"message","aria-label":"Ask Claude about "' in kit
    assert 'class:"btn ai askbtn"' in kit and 'class:"btn ai",type:"button",onclick:sendAsk},"Send to Claude"' in kit
    assert 'label==="What next?"?" ai"' in src("agenda.js")
    # Plain actions that go through Claude (Done, Snooze, Move, Reschedule, Make an offer, Pass) stay plain buttons
    for name in ("agenda.js", "compare.js", "jobs.js", "shortlist.js", "status.js"):
        js = src(name)
        assert len(re.findall(r'class:"btn[^"]*\bai\b', js)) == 0, name  # violet only via the one What next? switch
    assert 'label==="Snooze"?" ghost"' in src("agenda.js")


def test_header_buttons_are_named_icons():
    kit = src("kit.js")
    assert '"aria-label":"Refresh",title:"Refresh",onclick:ev=>refresh(ev.currentTarget)},"↻"' in kit
    assert 'function fsLabel(b)' in kit and '"Full screen"},"⤢")' in kit
    people = src("people.js")
    for label in ("Previous person", "Next person", '"Show as cards":"Show as table"'):
        assert label in people, label


def test_no_how_to_lines_in_views():
    gone = ("Click here, then use the arrow keys", "Each card is one person who may be saved",
            "Nothing is merged from here", "You can undo this whole batch", "Keep saves them and adds them",
            "Advance and Reject send your request", "This is what the client sees", "A star means the stage",
            "Add work history on a profile", "if you already messaged them", "Nice and quiet",
            "click a name for their summary", "Talent Search sends nothing. Copy the text",
            "Ask Claude to compare any of them", "this line is not part of the update")
    for name in URIS:
        html = view_html(name)
        for line in gone:
            assert line not in html, (name, line)


def test_one_main_button_per_view():
    for name in ("agenda.js", "jobs.js", "compare.js"):
        assert "primary" not in src(name), name  # their actions repeat per row: all plain
    assert src("status.js").count('" primary"') == 1  # Copy update
    assert 'class:"btn small primary keep-all"' in src("shortlist.js")  # Keep all
    assert 'else box.append(keep("Keep",{},false));' in src("shortlist.js")


def test_sizes_spaces_and_corners_are_tokens():
    for name in ("kit.css", "jobs.css", "compare.css"):
        css = src(name)
        body = css.split("}", 1)[1] if name == "kit.css" else css  # kit.css's first rule defines the tokens
        assert not re.findall(r"font-size:\s*[\d.]+(px|rem|em)", body), name
        assert not re.findall(r"border-radius:\s*[\d.]+px", body), name
        assert not re.findall(r"(?:margin|padding|gap):(?:[^;}]*?\s)?[1-9][\d.]*px", body), name  # (the screen-reader-only -1px is not a space)
    # the token scale and the label colors are the app's own (style.css), in step
    style = STYLE.read_text(encoding="utf-8")
    kit = src("kit.css")
    for tok in ("--space-1", "--space-4", "--fs-xs", "--fs-sm", "--fs-lg", "--radius-sm", "--radius", "--radius-pill",
                "--tag-red", "--tag-blue", "--tag-yellow"):
        theirs = re.search(re.escape(tok) + r":\s*([^;]+);", style).group(1).strip()
        mine = re.search(re.escape(tok) + r":([^;]+);", kit).group(1).strip()
        assert theirs == mine, tok


def test_people_colors_are_the_soft_label_colors():
    kit = src("kit.css")
    for i, tag in enumerate(("blue", "orange", "green", "purple", "red", "yellow"), 1):
        assert f"--p{i}:color-mix(in oklab,var(--tag-{tag}) 72%,var(--muted))" in kit
    assert ".ini{" in kit and "border:2px solid var(--c" in kit and "background:var(--page)" in kit  # hollow circles


def test_status_update_uses_the_view_colors():
    kit_css = src("kit.css")
    paper = re.search(r"\.paper\{[^}]*\}", kit_css).group(0)
    assert "#fff" not in paper and "var(--chip)" in paper
    assert 'class:"paper preview"' in src("status.js")
