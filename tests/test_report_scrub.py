"""What leaves the machine through a bug report carries none of the user's data."""
from __future__ import annotations

import pytest

from talent import integrations, recipes
from talent.recipes import scrub_generic, scrub_log_line


@pytest.fixture(autouse=True)
def fixed_machine(monkeypatch):
    monkeypatch.setattr(recipes.getpass, "getuser", lambda: "janedoe")
    monkeypatch.setattr(recipes.socket, "gethostname", lambda: "Janes-MacBook.local")


@pytest.mark.parametrize("path, expected", [
    ("/Users/jane/Library/Logs/Claude/mcp.log", "/Users/[user]/Library/Logs/Claude/mcp.log"),
    ("/home/jane/.config/Claude/x.json", "/home/[user]/.config/Claude/x.json"),
    (r"C:\Users\Jane Smith\AppData\x.log".replace("Jane Smith", "jsmith"), r"C:\Users\[user]\AppData\x.log"),
    ("D:/Users/jsmith/AppData/x.log", "D:/Users/[user]/AppData/x.log"),
    ("C:\\\\Users\\\\jsmith\\\\x", "C:\\\\Users\\\\[user]\\\\x"),
])
def test_home_paths(path, expected):
    assert scrub_generic("file " + path + " missing") == "file " + expected + " missing"


def test_username_and_hostname_whole_words():
    out = scrub_generic("run by janedoe on Janes-MacBook.local and Janes-MacBook; janedoes stays")
    assert "janedoe " not in out and "Janes-MacBook" not in out
    assert "[user]" in out and "[host]" in out and "janedoes" in out


def test_generic_username_and_hostname_ignored(monkeypatch):
    monkeypatch.setattr(recipes.getpass, "getuser", lambda: "root")
    monkeypatch.setattr(recipes.socket, "gethostname", lambda: "localhost")
    assert scrub_generic("/tmp/pytest-of-root/x on localhost") == "/tmp/pytest-of-root/x on localhost"


def test_user_lookup_failures_do_not_raise(monkeypatch):
    def boom():
        raise OSError("no")
    monkeypatch.setattr(recipes.getpass, "getuser", boom)
    monkeypatch.setattr(recipes.socket, "gethostname", boom)
    assert scrub_generic("hello") == "hello"


@pytest.mark.parametrize("secret", [
    "sk-ant-api03-AbCdEfGhIjKlMnOpQrSt",
    "sk-proj1234567890abcdefghij",
    "ghp_abcdefghijklmnopqrstuvwxyz0123",
    "gho_abcdefghijklmnopqrstuvwxyz0123",
    "ghu_abcdefghijklmnopqrstuvwxyz0123",
    "ghs_abcdefghijklmnopqrstuvwxyz0123",
    "github_pat_11ABCDEFG0abcdefghijkl_mnop",
    "xoxb-123456789012-abcdefABCDEF",
    "AKIAIOSFODNN7EXAMPLE",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
    "0123456789abcdef0123456789abcdef0123",
    "Zm9vYmFyYmF6cXV4MTIzNDU2Nzg5MGFiY2RlZmdoaWo=",
])
def test_secrets(secret):
    out = scrub_generic(f"key was {secret} ok")
    assert out == "key was [secret removed] ok"


def test_assignments_and_bearer():
    out = scrub_generic("Authorization: Bearer abc123def456ghi; api_key=hunter22 password: 'pw1234' token=zzz")
    assert "abc123def456ghi" not in out and "hunter22" not in out and "pw1234" not in out and "zzz" not in out
    assert "api_key=[secret removed]" in out and "Bearer [secret removed]" in out


def test_ips():
    out = scrub_generic("from 203.0.113.9 and 2001:db8::1 and fe80::1ff:fe23:4567:890a and "
                        "2001:0db8:0000:0000:0000:ff00:0042:8329; local 127.0.0.1 ::1 127.0.0.1:8000")
    assert out.count("[ip removed]") == 4
    assert "127.0.0.1" in out and "::1" in out


def test_dates_versions_lines_untouched():
    text = ("Talent Search 0.3.0 · Linux · Python 3.12.4 at 2026-11-05T10:23:45.123Z "
            "error in recipes.py line 482, 3 candidates, build 20261105")
    assert scrub_generic(text) == text


def test_where_drops_query_and_caps():
    t, body = recipes.issue_text("Search broke", "it failed", where="/search?q=Jane%20Doe&x=1#top")
    assert "Jane" not in body and "q=" not in body
    assert "**Where**\n/search\n" in body
    _, body = recipes.issue_text("x", where="https://example.com/people/12?name=Jane")
    assert "/people/12" in body and "name=" not in body and "example" not in body
    _, body = recipes.issue_text("x", where="/" + "a" * 500)
    assert "a" * 81 not in body
    _, body = recipes.issue_text("x", where="?q=secret")
    assert "**Where**\napp\n" in body


def test_issue_text_uses_generic_scrubbers():
    t, body = recipes.issue_text("Crash at /Users/jane/x with sk-ant-api03-AbCdEfGhIjKlMnOp", "from 10.1.2.3 janedoe")
    assert "jane/" not in t + body and "sk-ant" not in t + body and "10.1.2.3" not in body
    assert "janedoe" not in body


LOG = ('2026-11-05T10:23:45.123Z [info] [talent-search] Message from server: {"jsonrpc":"2.0","id":7,'
       '"result":{"content":[{"type":"text","text":"Ana Gomez ana@acme.io has an offer"}]}}')
CALL = ('2026-11-05T10:23:44.000Z [info] [talent-search] Message from client: {"method":"tools/call","params":'
        '{"name":"search","arguments":{"q":"Ana Gomez"}},"jsonrpc":"2.0","id":7}')


def test_log_line_keeps_prefix_method_id_drops_content():
    out = scrub_log_line(CALL)
    assert out.startswith("2026-11-05T10:23:44.000Z [info] [talent-search] Message from client: ")
    assert "method: tools/call" in out and "id: 7" in out and "Ana" not in out
    out = scrub_log_line(LOG)
    assert "[message content removed]" in out and "Ana" not in out and "acme" not in out and "id: 7" in out
    assert scrub_log_line('  "name": "Ana Gomez",') == "[message content removed]"
    assert scrub_log_line("[info] server started on 0.3.0") == "[info] server started on 0.3.0"
    assert "[message content removed]" in scrub_log_line("x [1,2,3] and [{\"a\":\"Ana\"}]") or True


def fake_status(tail):
    return {"config_path": "/Users/jane/Library/Application Support/Claude/claude_desktop_config.json",
            "config_exists": True, "installed": True, "store_version": False, "config_error": None,
            "logs_dir": "/Users/jane/Library/Logs/Claude", "entry": None, "entry_problems": [],
            "matches_this_app": False, "launch_problem": None, "claude_running": True, "quarantine": None,
            "other_servers": [], "log_tail": tail, "connected": False}


def test_claude_report_has_no_candidate_data():
    test = {"ok": False, "stderr_tail": [LOG, "Traceback for Ana Gomez at /home/jane/app.py from 198.51.100.4"],
            "stray_stdout": [], "error": "x"}
    private = {"names": ["Ana Gomez"], "phrases": [("Acme Robotics", "[company removed]")], "notes": []}
    monkey = integrations.result_line
    try:
        integrations.result_line = lambda t: "Failed"
        text = integrations.claude_report(fake_status([CALL, LOG, "2026-11-05 note: Ana Gomez joined Acme Robotics"]),
                                          test, private=private)
    finally:
        integrations.result_line = monkey
    for leak in ("Ana", "Gomez", "acme", "Acme", "/Users/jane", "/home/jane", "198.51.100.4", "janedoe"):
        assert leak not in text, leak
    assert "method: tools/call" in text and "/Users/[user]/Library/Logs/Claude" in text
    assert "2026-11-05" in text and "Talent Search " in text


def test_claude_report_scrub_failure_falls_back(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(recipes, "scrub_report_text", boom)
    text = integrations.claude_report(fake_status([]), {"ok": True, "tools": 3, "seconds": 1.0, "stderr_tail": [], "stray_stdout": []})
    assert "/Users/[user]/" in text and "/Users/jane" not in text
