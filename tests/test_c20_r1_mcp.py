"""Cycle 20, round 1 must-fixes on the AI app side (panel: Sam #2 and #3, Jordan #1 and #2).

1. The Claude Code command on the Connect page puts the server name before the --env pairs (a variadic --env
   swallowed it: "Invalid environment variable format: talent-search"), quoted for a POSIX shell or PowerShell.
2. get_playbook (and the playbook and starter-command prompts) hand out the skill text word for word: the reply
   rewrite that turns "the recruiter" into "you" never touches it.
3. Bug reports take out private tags, name parts in any case, pay figures, contact details and short note runs, say
   what was taken out only when something was, and build the GitHub link only from the scrubbed text.
4. A saved email like x@b.com?bcc=... never becomes a mail link (candidate page and in-chat views), and saving one
   warns without refusing.
"""
from __future__ import annotations

import json
import re
import shlex
import shutil
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import anyio
import pytest
from conftest import flash_of, local_client

from talent import recipes, skills
from talent.integrations import LaunchSpec, claude_code_command
from talent.links import mail_href
from talent.mcp_server import build_server

ROOT = Path(__file__).resolve().parent.parent
KIT = ROOT / "src" / "talent" / "static" / "mcp_views" / "kit.js"
BCC = "x@b.com?bcc=evil%40attacker.example&subject=hi"


def call(server, tool, **args):
    return anyio.run(server.call_tool, tool, args)


def text_of(res) -> str:
    content = res.content if hasattr(res, "content") else res[0]
    return "\n".join(c.text for c in content)


def data_of(res):
    return res.structuredContent if hasattr(res, "structuredContent") else res[1]


# --------------------------------------------------------------------------- 1. the Claude Code command
MAC = LaunchSpec("/Applications/Talent Search.app/Contents/MacOS/talent-search", ["mcp"],
                 {"TALENT_DATA_DIR": "/Users/ana/Library/Application Support/Talent Search"})
WIN = LaunchSpec(r"C:\Program Files\Talent Search\talent-search-mcp.exe", ["mcp"],
                 {"TALENT_DATA_DIR": r"C:\Users\Ana O'Neil\AppData\Local\Talent Search"})


def _claude_mcp_add(argv: list[str]) -> dict:
    """How `claude mcp add` reads its words: --env takes every value up to the next option or '--'; the first
    other word before '--' is the server name."""
    assert argv[:3] == ["claude", "mcp", "add"]
    rest, name, env, opts = argv[3:], None, [], {}
    i = 0
    while i < len(rest) and rest[i] != "--":
        w = rest[i]
        if w == "--env":
            i += 1
            while i < len(rest) and not rest[i].startswith("-"):
                env.append(rest[i])
                i += 1
            continue
        if w in ("--transport", "--scope"):
            opts[w] = rest[i + 1]
            i += 2
            continue
        name = name or w
        i += 1
    for e in env:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", e, re.S):
            raise ValueError(f"Invalid environment variable format: {e}")
    return {"name": name, "env": env, "opts": opts, "command": rest[i + 1:]}


def test_the_server_name_comes_before_the_env_pairs():
    argv = shlex.split(claude_code_command(MAC, windows=False))
    assert argv[:8] == ["claude", "mcp", "add", "--transport", "stdio", "--scope", "user", "talent-search"]
    assert argv.index("talent-search") < argv.index("--env") < argv.index("--")
    got = _claude_mcp_add(argv)
    assert got["name"] == "talent-search"
    assert got["env"] == ["TALENT_DATA_DIR=/Users/ana/Library/Application Support/Talent Search"]
    assert got["command"] == ["/Applications/Talent Search.app/Contents/MacOS/talent-search", "mcp"]


def test_the_old_order_is_what_claude_code_refused():
    """The parser above reproduces Claude Code's answer to the old command, so the test above means something."""
    old = ["claude", "mcp", "add", "--transport", "stdio", "--scope", "user", "--env", "TALENT_DATA_DIR=/x",
           "talent-search", "--", "/bin/talent", "mcp"]
    with pytest.raises(ValueError, match="Invalid environment variable format: talent-search"):
        _claude_mcp_add(old)


def test_posix_quoting_survives_spaces_quotes_and_dollars():
    spec = LaunchSpec("/opt/my apps/talent", ["mcp"], {"TALENT_DATA_DIR": "/home/o'neil/$HOME `x` data"})
    argv = shlex.split(claude_code_command(spec, windows=False))
    assert _claude_mcp_add(argv)["env"] == ["TALENT_DATA_DIR=/home/o'neil/$HOME `x` data"]
    assert argv[-2:] == ["/opt/my apps/talent", "mcp"]


def _powershell_split(line: str) -> list[str]:
    """Words of a PowerShell command line made only of bare words and single-quoted strings ('' is one quote)."""
    out, i = [], 0
    while i < len(line):
        if line[i] == " ":
            i += 1
            continue
        if line[i] == "'":
            j, buf = i + 1, []
            while True:
                if line[j] == "'" and j + 1 < len(line) and line[j + 1] == "'":
                    buf.append("'")
                    j += 2
                elif line[j] == "'":
                    break
                else:
                    buf.append(line[j])
                    j += 1
            out.append("".join(buf))
            i = j + 1
        else:
            j = line.find(" ", i)
            j = len(line) if j < 0 else j
            word = line[i:j]
            assert not re.search(r"[\s'\"$`,;(){}@&|<>#]", word), word  # nothing PowerShell would read itself
            out.append(word)
            i = j
    return out


def test_the_windows_command_is_quoted_for_powershell():
    cmd = claude_code_command(WIN, windows=True)
    assert cmd.startswith("claude mcp add --transport stdio --scope user talent-search --env ")
    assert "'--'" in cmd.split()  # Windows PowerShell 5.1 drops a bare --
    assert '"' not in cmd  # no double quotes: PowerShell would expand $ and ` inside them
    argv = _powershell_split(cmd)
    got = _claude_mcp_add(argv)
    assert got["name"] == "talent-search"
    assert got["env"] == [r"TALENT_DATA_DIR=C:\Users\Ana O'Neil\AppData\Local\Talent Search"]
    assert got["command"] == [r"C:\Program Files\Talent Search\talent-search-mcp.exe", "mcp"]


@pytest.mark.parametrize("word, want", [
    ("claude", "claude"), ("--scope", "--scope"), ("--", "'--'"), ("C:\\a b\\c.exe", "'C:\\a b\\c.exe'"),
    ("it's", "'it''s'"), ("a\u2019b", "'a\u2019\u2019b'"), ("$env:X", "'$env:X'"), ("a,b", "'a,b'"), ("", "''"),
    ("@x", "'@x'"), ("TALENT_DATA_DIR=C:\\data", "TALENT_DATA_DIR=C:\\data"),
])
def test_powershell_quote(word, want):
    from talent.integrations import powershell_quote
    assert powershell_quote(word) == want


def test_the_connect_page_shows_the_fixed_command(store):
    html = local_client(store).get("/connect").text
    block = html.split('id="claude-code-cmd">', 1)[1].split("</pre>", 1)[0]
    assert block.startswith("claude mcp add --transport stdio --scope user talent-search --env ")


# --------------------------------------------------------------------------- 2. playbooks word for word
def test_every_playbook_comes_back_exactly_as_the_skill_file_says(store):
    server = build_server(store)
    books = skills.playbooks()
    assert books
    rewritten_somewhere = False
    for book in books:
        res = call(server, "get_playbook", name=book["name"])
        got = text_of(res)
        assert got == book["body"], book["name"]
        raw = (skills.source_dir() / (skills.PREFIX + book["name"]) / "SKILL.md").read_text(encoding="utf-8")
        assert got in raw  # the file's own words, frontmatter aside
        rewritten_somewhere |= "the recruiter" in got
    assert rewritten_somewhere  # the playbooks do say "the recruiter", so a rewrite would have shown


def test_the_write_outreach_playbook_keeps_who_sends(store):
    got = text_of(call(build_server(store), "get_playbook", name="write-outreach"))
    assert "you send them from their own mail" not in got
    assert "anything you have not told you" not in got


def test_playbook_and_command_prompts_are_word_for_word(store):
    server = build_server(store)
    prompts = {p.name for p in anyio.run(server.list_prompts)}
    for book in skills.playbooks():
        pname = book["name"].replace("-", "_")
        if pname not in prompts:
            continue
        res = anyio.run(server.get_prompt, pname, {})
        body = "\n".join(m.content.text for m in res.messages)
        if pname in {c["name"].replace("-", "_") for c in skills.starter_commands()}:
            continue  # a starter command of the same name; checked below
        assert body == book["body"], pname
    for cmd in skills.starter_commands():
        res = anyio.run(server.get_prompt, cmd["name"].replace("-", "_"), {"request": "x"})
        body = "\n".join(m.content.text for m in res.messages)
        assert body == cmd["body"].replace("$ARGUMENTS", "x"), cmd["name"]


# --------------------------------------------------------------------------- 3. bug report scrubbing
@pytest.fixture
def jordan_world(store):
    maya = store.add_candidate(name="Maya Lindqvist", email="maya@example.com",
                               private_tags="PRIVATE-TAG, dnc-relocating-spouse")
    arjun = store.add_candidate(name="Arjun Mehta", email="arjun.m@example.com")
    store.log(arjun["id"], "note", "comp 180k base")
    store.log(maya["id"], "note", "Wants remote only")
    return {"maya": maya, "arjun": arjun}


JORDAN = "Filtering by dnc-relocating-spouse shows arjun with comp 180k base; the private-tag filter dropped people"


def _all_text(report: dict) -> str:
    """Title, body and the decoded GitHub link."""
    link = report["url"]
    q = parse_qs(urlsplit(link).query)
    return "\n".join([report["preview"]["title"], report["preview"]["body"], unquote(link),
                      q["title"][0], q["body"][0]])


def test_jordans_report_loses_the_tag_the_name_and_the_comp(store, jordan_world):
    res = data_of(call(build_server(store), "report_problem", summary=JORDAN, area="search"))
    everything = _all_text(res).casefold()
    for leak in ("dnc-relocating-spouse", "arjun", "180k", "comp 180k base", "mehta"):
        assert leak not in everything, leak
    assert "[private tag removed]" in res["preview"]["title"] and "[name removed]" in res["preview"]["title"]
    assert {"private tags", "names"} <= set(res["removed"])
    assert "Taken out:" in res["tell_the_user"] and "private tags" in res["tell_the_user"]


def test_the_link_is_built_only_from_the_preview(store, jordan_world):
    res = data_of(call(build_server(store), "report_problem", summary=JORDAN, area="search"))
    q = parse_qs(urlsplit(res["url"]).query)
    assert q["title"] == [res["preview"]["title"]] and q["body"] == [res["preview"]["body"]]


def test_a_clean_report_does_not_claim_anything_was_removed(store, jordan_world):
    res = data_of(call(build_server(store), "report_problem", summary="the search button does nothing", area="search"))
    assert res["removed"] == []
    assert "Taken out" not in res["tell_the_user"] and "taken out" not in res["tell_the_user"]
    assert "Nothing private was found" in res["tell_the_user"]
    assert res["preview"]["title"] == "the search button does nothing"


def test_the_web_report_page_scrubs_and_tells_the_truth(store, jordan_world):
    c = local_client(store)
    page = c.post("/report", data={"summary": "my filter dnc-relocating-spouse is slow",
                                   "details": "arjun said comp 300k and 90/hr, mail arjun.m@example.com", "where": "/candidates"}).text
    low = page.casefold()
    for leak in ("dnc-relocating-spouse", "arjun", "300k", "90/hr", "example.com"):
        assert leak not in low, leak
    assert "Taken out:" in page and "private tags" in page
    clean = c.post("/report", data={"summary": "the export button is slow", "details": "", "where": "/candidates"}).text
    assert "Nothing private was found" in clean and "were taken out" not in clean and "Taken out:" not in clean


def test_a_tag_on_the_remembered_list_goes_even_when_nobody_has_it(store):
    store.make_tag_private("flight-risk")
    title, _ = recipes.issue_text("list filtered by Flight-Risk is empty", private=recipes.report_private(store))
    assert "flight-risk" not in title.casefold() and "[private tag removed]" in title


@pytest.mark.parametrize("figure", ["180k", "$150,000", "150,000 USD", "90/hr", "€85k", "120 an hour", "1.2M dollars",
                                    "salary: 150000"])
def test_money_and_comp_figures_go(figure):
    title, body = recipes.issue_text(f"offer view shows {figure} wrong")
    digits = re.sub(r"\D", "", figure)
    happened = body.split("**Where**")[0]
    assert digits not in title and digits not in happened
    assert "[amount removed]" in title


def test_plain_numbers_stay():
    title, _ = recipes.issue_text("export of 25 people fails on v0.3.0 after 2 tries")
    assert title == "export of 25 people fails on v0.3.0 after 2 tries"


def test_names_go_in_any_case_and_as_whole_words(store):
    store.add_candidate(name="Arjun Mehta")
    store.add_candidate(name="Mary-Jane Li")
    private = recipes.report_private(store)
    title, _ = recipes.issue_text("arjun and MEHTA and jane and Li broke; arjunx and margin stay", private=private)
    assert title == "[name removed] and [name removed] and [name removed] and [name removed] broke; arjunx and margin stay"


def test_contacts_go(store):
    title, body = recipes.issue_text("call 303-555-0100 or a@b.example, see https://acme.example/jobs/42?token=abc ok",
                                     private=recipes.report_private(store), strict=True)
    for leak in ("303", "0100", "a@b", "acme", "/jobs/42", "token", "abc"):
        assert leak not in title and leak not in body, leak
    assert "removed].example" not in title


def test_three_words_from_a_note_go_but_plain_runs_stay(store, jordan_world):
    private = recipes.report_private(store)
    title, _ = recipes.issue_text("they wants remote only now", private=private)
    assert "remote only" not in title.casefold() and "[note removed]" in title
    title, _ = recipes.issue_text("clicking on the page does nothing", private=private)
    assert title == "clicking on the page does nothing"


def test_removed_kinds_only_counts_new_labels():
    assert recipes.removed_kinds("a [name removed] b", "a [name removed] b") == []
    assert recipes.removed_kinds("arjun", "[name removed]") == ["names"]


# --------------------------------------------------------------------------- 4. a Bcc hidden in a saved email
def test_mail_href_refuses_the_bcc_value():
    assert mail_href(BCC) == ""


def test_the_candidate_page_never_links_the_bcc_email_saved_on_the_web(store):
    c = local_client(store)
    r = c.post("/candidates", data={"name": "Bea Bcc", "email": BCC}, follow_redirects=False)
    assert r.status_code == 303
    cid = int(re.search(r"/candidates/(\d+)", r.headers["location"]).group(1))
    assert store.get_candidate(cid)["email"].casefold() == BCC.casefold()  # warned, not refused
    assert "isn't one plain address" in flash_of(r)
    page = c.get(f"/candidates/{cid}").text
    assert "mailto:x@b.com" not in page and 'href="mailto:x@b.com?' not in page
    assert "bcc=evil%40attacker.example" in page  # shown as text


def test_the_edit_form_warns_too(store):
    cand = store.add_candidate(name="Eve Edit", email="eve@example.com")
    r = local_client(store).post(f"/candidates/{cand['id']}", data={"name": "Eve Edit", "email": BCC},
                                 follow_redirects=False)
    assert r.status_code == 303 and "isn't one plain address" in flash_of(r)


def test_a_plain_email_gets_no_warning(store):
    r = local_client(store).post("/candidates", data={"name": "Pat Plain", "email": "pat@example.com"},
                                 follow_redirects=False)
    assert "isn't one plain address" not in flash_of(r)


def test_save_candidate_over_mcp_warns_and_the_page_shows_text(store):
    server = build_server(store)
    res = call(server, "save_candidate", name="Bea Bcc", email=BCC)
    d = data_of(res)
    assert d["created"] is True and "isn't one plain address" in d["email_warning"]
    assert "isn't one plain address" in text_of(res)
    page = local_client(store).get(f"/candidates/{d['id']}").text
    assert "mailto:x@b.com" not in page
    plain = data_of(call(server, "save_candidate", name="Pat Plain", email="pat@example.com"))
    assert "email_warning" not in plain


def test_kit_mail_href_regex_refuses_the_bcc_value():
    src = KIT.read_text(encoding="utf-8")
    m = re.search(r'function mailHref\(v\)\{.*?\.test\(a\)', src, re.S)
    assert m
    pattern = re.search(r"/(\^.*?\$)/\.test\(a\)", m.group(0)).group(1)
    assert re.fullmatch(pattern, "maya@example.com") and not re.fullmatch(pattern, BCC)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_kit_mail_helpers_in_node(tmp_path):
    src = KIT.read_text(encoding="utf-8")
    fns = []
    for n in ("mailHref",):
        m = re.search(r"^function " + n + r"\(.*?(?=^function |^/\*|^const |^let )", src, re.S | re.M)
        fns.append(m.group(0))
    f = tmp_path / "mail.js"
    f.write_text("\n".join(fns) + f"\nconsole.log(JSON.stringify([mailHref({json.dumps(BCC)}), "
                 "mailHref('maya@example.com')]));\n", encoding="utf-8")
    got = json.loads(subprocess.run(["node", str(f)], capture_output=True, text=True, check=True).stdout)
    assert got == [None, "mailto:maya@example.com"]
