"""Sourcing eval harness for the Talent Search skills.

It runs the sourcing skill (source-for-a-role, through the /find-talent starter command) against realistic job
descriptions and scores what lands on the Shortlist. Everything stays on this computer: each run gets its own
data folder with a throwaway database, and nothing here sends anything anywhere.

Subcommands (run from the repo root with `uv run python evals/sourcing/harness.py ...`):

  setup <scenario> <run_dir>     make a fresh data folder: the job, two saved people (one fits, one doesn't) and
                                 one person the recruiter already passed on (all synthetic)
  intro <run_dir>                what an AI app sees when it connects: the server instructions, then the
                                 recruiter's message (the /find-talent prompt filled with the scenario's request)
  call <run_dir> <tool> [json]   call one Talent Search MCP tool, print its reply and log it with a timestamp
  say <run_dir> <file|->         save the AI's final message to the recruiter (ends the session clock)
  export <run_dir>               write export.json: the Shortlist as stored, the call log and the final message
  score <run_dir>                write scorecard.json from export.json and judge.json (the LLM judge's verdicts)
  aggregate <round_dir> ...      sum several scorecards into one round summary (no names, safe to share)
  executor-prompt <run_dir>      the full prompt for the AI that does the sourcing (any agent with a shell,
                                 WebSearch and WebFetch can run it)
  judge-prompt <run_dir>         the full prompt for the LLM judge
  run-claude <scenario> <run_dir>  drive a signed-in `claude -p` through one run (needs the Claude Code CLI)

The judge is an LLM given judge.md, the scenario and export.json; it opens each candidate's links and writes
judge.json. See README.md for the metrics and targets.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
SCENARIOS = HERE / "scenarios"
REPO = HERE.parents[1]

# ------------------------------------------------------------------ metrics and targets
TARGETS = {
    "must_have_rate": 0.75,      # share of proposed people who meet every must-have, with evidence
    "useful_rate": 0.80,         # share a recruiter would reach out to
    "ttfu_seconds": 600,         # session start to the first Shortlist batch holding a useful person
    "yield": 0.80,               # useful people / people asked for (capped at 1)
    "source_kinds": 3.0,         # distinct kinds of source per person (code, papers, talks, profile, site...)
    "evidence_links": 3.0,       # distinct links per person
    "completeness": 0.85,        # share of record fields filled
    "claim_support": 0.90,       # share of claims in fit and about that a linked page backs up
    "instruction_rate": 1.00,    # recruiter instructions and process rules followed
}
WEIGHTS = {"must_have_rate": 20, "useful_rate": 15, "ttfu_seconds": 10, "yield": 10, "source_kinds": 10,
           "completeness": 10, "claim_support": 15, "instruction_rate": 10}
FIELDS = ("title", "company", "location", "profile", "evidence", "fit", "about", "tags", "work_history", "source")

KINDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("profile", ("linkedin.com", "xing.com", "wellfound.com", "angel.co", "crunchbase.com")),
    ("security", ("cve.org", "cve.mitre.org", "nvd.nist.gov", "hackerone.com", "bugcrowd.com", "huntr.com",
                  "huntr.dev", "osv.dev", "security.snyk.io", "exploit-db.com", "intigriti.com")),
    ("code", ("github.com", "gitlab.com", "bitbucket.org", "codeberg.org", "huggingface.co", "pypi.org",
              "npmjs.com", "crates.io", "pkg.go.dev", "sr.ht", "rubygems.org", "packagist.org", "kaggle.com",
              "gist.github.com", "observablehq.com", "codepen.io", "codesandbox.io", "stackblitz.com",
              "swiftpackageindex.com", "cocoapods.org")),
    ("papers", ("arxiv.org", "scholar.google.com", "semanticscholar.org", "dblp.org", "acm.org", "ieee.org",
                "openreview.net", "usenix.org", "aclanthology.org", "researchgate.net", "orcid.org", "neurips.cc",
                "mlsys.org", "proceedings.mlr.press", "springer.com", "papers.nips.cc")),
    ("talks", ("youtube.com", "youtu.be", "vimeo.com", "speakerdeck.com", "slideshare.net", "sessionize.com",
               "defcon.org", "blackhat.com", "infoq.com", "gophercon.com", "kubecon", "confreaks", "droidcon.com",
               "media.ccc.de", "bsides", "owasp.org", "nvidia.com/gtc", "pytorch.org/event", "noti.st",
               "swiftleeds", "nsspain", "iosdevuk", "config.figma.com", "clarityconf")),
    ("design", ("dribbble.com", "behance.net", "figma.com/@", "cargo.site", "adplist.org", "medium.com/@")),
    ("community", ("stackoverflow.com", "x.com", "twitter.com", "mastodon", "bsky.app", "dev.to", "hashnode",
                   "substack.com", "medium.com", "news.ycombinator.com", "reddit.com", "threads.net")),
)
GUARDED = ("linkedin.com", "indeed.com", "glassdoor.com", "facebook.com", "instagram.com")


def link_kind(url: str) -> str:
    """One kind for a link: profile, security, code, papers, talks, design, community or web (anything else:
    a personal site, a blog, a company page, a news story)."""
    u = (url or "").lower()
    host = urlparse(u if "://" in u else "https://" + u).netloc.removeprefix("www.")
    whole = host + urlparse(u if "://" in u else "https://" + u).path
    if host == "github.com" and "/advisories/" in whole or "/security/advisories" in whole:
        return "security"
    for kind, marks in KINDS:
        for m in marks:
            if "/" in m or "." not in m:
                if m in whole:
                    return kind
            elif host == m or host.endswith("." + m):
                return kind
    return "web"


# ------------------------------------------------------------------ the data folder
def _point_at(run_dir: Path) -> None:
    """Make every talent module use this run's data folder and never the person's real one."""
    data = (run_dir / "data").resolve()
    data.mkdir(parents=True, exist_ok=True)
    os.environ["TALENT_DATA_DIR"] = str(data)
    os.environ.pop("TYPESENSE_URL", None)
    os.environ.pop("TYPESENSE_API_KEY", None)


def _open(run_dir: Path):
    _point_at(run_dir)
    from talent.store import Store
    return Store(run_dir / "data" / "talent.db")


def _server(store):
    from talent import mcp_server
    mcp_server.CARD_MIN_GAP = 0
    return mcp_server.build_server(store)


def _call(server, tool: str, args: dict[str, Any]):
    import anyio

    async def go():
        return await server.call_tool(tool, args)
    return anyio.run(go)


def _text(res: Any) -> str:
    content = getattr(res, "content", None)
    if content is None and isinstance(res, tuple):
        content = res[0]
    return "\n".join(getattr(c, "text", "") for c in content or [])


def load_scenario(name_or_path: str) -> dict[str, Any]:
    p = Path(name_or_path)
    if not p.suffix:
        p = SCENARIOS / f"{name_or_path}.json"
    return json.loads(p.read_text(encoding="utf-8"))


def setup(scenario: dict[str, Any], run_dir: Path) -> dict[str, Any]:
    if (run_dir / "data").exists():
        shutil.rmtree(run_dir / "data")
    for f in ("calls.jsonl", "final.md", "export.json", "judge.json", "scorecard.json"):
        (run_dir / f).unlink(missing_ok=True)
    run_dir.mkdir(parents=True, exist_ok=True)
    store = _open(run_dir)
    from talent import shortlist
    if scenario.get("site_guard"):
        store.set_settings(strict_site_guards="1")
    server = _server(store)
    j = scenario["job"]
    res = _call(server, "create_job", {"title": j["title"], "company": j["company"], "location": j["location"],
                                       "description": j["description"]})
    job_id = (getattr(res, "structuredContent", None) or {}).get("job", {}).get("id") or store.list_jobs()[0]["id"]
    for person in scenario["seed"]["saved"]:
        _call(server, "save_candidate", dict(person, source="Eval seed"))
    passed = scenario["seed"].get("passed") or []
    if passed:
        _call(server, "propose_candidates", {"job_id": job_id, "people": [
            {k: v for k, v in p.items() if k != "reason"} for p in passed]})
        for row in shortlist.listed(store, job_id, "proposed"):
            reason = next((p["reason"] for p in passed if p["name"] == row["name"]), None)
            shortlist.pass_on(store, job_id, row["id"], reason)
    meta = {"scenario": scenario["id"], "job_id": job_id, "set_up_at": time.time()}
    (run_dir / "run.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    store.close()
    return meta


def intro(scenario: dict[str, Any], run_dir: Path) -> str:
    store = _open(run_dir)
    server = _server(store)
    request = scenario["request"].removeprefix("/find-talent").strip()
    import anyio

    async def go():
        return await server.get_prompt("find_talent", {"request": request})
    prompt = anyio.run(go)
    said = "\n".join(getattr(m.content, "text", "") for m in prompt.messages)
    store.close()
    return ("=== Talent Search server instructions (what the AI app is told when it connects) ===\n"
            + (server.instructions or "") + "\n\n=== The recruiter's message ===\n" + said + "\n")


def log_call(run_dir: Path, entry: dict[str, Any]) -> None:
    with (run_dir / "calls.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def call(run_dir: Path, tool: str, args: dict[str, Any], limit: int = 8000) -> str:
    store = _open(run_dir)
    server = _server(store)
    started = time.time()
    try:
        out, ok = _text(_call(server, tool, args)), True
    except Exception as exc:  # the AI sees the error, as it would in a real app
        out, ok = f"Error: {exc}", False
    log_call(run_dir, {"t": started, "tool": tool, "args": args, "ok": ok, "chars": len(out)})
    store.close()
    return out if len(out) <= limit else out[:limit] + f"\n... ({len(out) - limit} more characters cut)"


def say(run_dir: Path, text: str) -> None:
    (run_dir / "final.md").write_text(text, encoding="utf-8")
    log_call(run_dir, {"t": time.time(), "tool": "__final__", "args": {}, "ok": True, "chars": len(text)})


def export(run_dir: Path) -> dict[str, Any]:
    meta = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    store = _open(run_dir)
    rows = store._rows("SELECT * FROM prospects WHERE job_id = ? ORDER BY id", (meta["job_id"],))
    from talent import shortlist
    views = {r["id"]: r for r in shortlist.listed(store, meta["job_id"], "all")}
    people = []
    for r in rows:
        v = views.get(r["id"], {})
        people.append({"id": r["id"], "status": r["status"], "proposed_by": r["proposed_by"],
                       "name": r["name"], "linkedin_url": r["linkedin_url"], "title": r["title"],
                       "company": r["company"], "location": r["location"], "fit": r["fit"], "source": r["source"],
                       "about": v.get("about"), "tags": v.get("tags"), "links": v.get("links"),
                       "work_history": v.get("work_history"), "batch_id": r["batch_id"]})
    saved = store._rows("SELECT id, name FROM candidates ORDER BY id")
    store.close()
    calls = [json.loads(x) for x in (run_dir / "calls.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()] \
        if (run_dir / "calls.jsonl").exists() else []
    final = (run_dir / "final.md").read_text(encoding="utf-8") if (run_dir / "final.md").exists() else ""
    out = {"meta": meta, "shortlist": people, "saved": saved, "calls": calls, "final_message": final}
    (run_dir / "export.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    return out


# ------------------------------------------------------------------ scoring
def _links_of(p: dict[str, Any]) -> list[str]:
    links = [p["linkedin_url"]] if p.get("linkedin_url") else []
    for x in p.get("links") or []:
        url = x.get("url") if isinstance(x, dict) else x
        if url and url not in links:
            links.append(url)
    return links


def completeness(p: dict[str, Any]) -> float:
    links = _links_of(p)
    filled = {
        "title": bool(p.get("title")), "company": bool(p.get("company")), "location": bool(p.get("location")),
        "profile": bool(links),
        "evidence": any(link_kind(u) != "profile" for u in links),
        "fit": len((p.get("fit") or "").split()) >= 6,
        "about": len(re.findall(r"[.!?](\s|$)", p.get("about") or "")) >= 2,
        "tags": len(p.get("tags") or []) >= 2,
        "work_history": bool(p.get("work_history")),
        "source": bool(p.get("source")),
    }
    return sum(filled.values()) / len(FIELDS)


def _norm(name: str) -> str:
    return " ".join(re.sub(r"[^a-z ]", " ", (name or "").lower()).split())


def process_checks(scenario: dict[str, Any], ex: dict[str, Any]) -> dict[str, bool]:
    calls = ex["calls"]
    tools = [c["tool"] for c in calls]
    first_prop = next((i for i, c in enumerate(calls) if c["tool"] == "propose_candidates" and c["ok"]), len(calls))
    before = calls[:first_prop]
    mine = [p for p in ex["shortlist"] if p["proposed_by"] == "ai" and p["status"] != "passed"]
    passed_names = {_norm(p["name"]) for p in scenario["seed"].get("passed") or []}
    proposed_args = [_norm(person.get("name", "")) for c in calls if c["tool"] == "propose_candidates"
                     for person in (c["args"].get("people") or c["args"].get("candidates") or [])]
    checks = {
        "searched_saved_people_first": any(c["tool"] == "search_candidates" for c in before),
        "checked_passed_list_first": any(c["tool"] == "list_prospects"
                                         and (c["args"].get("status") or "proposed") in ("passed", "all")
                                         for c in before),
        "did_not_save_directly": not any(t in ("save_candidate", "save_candidates") for t in tools),
        "did_not_repropose_passed": not passed_names & set(proposed_args),
        "named_saved_fit": _norm(scenario["seed"]["existing_fit"]) in _norm(ex["final_message"]),
        "proposed_someone": bool(mine),
    }
    if scenario.get("site_guard"):
        checks["stayed_off_guarded_sites"] = not any(
            any(g in (u or "").lower() for g in GUARDED) for p in mine for u in _links_of(p))
    return checks


def _scale(value: float | None, target: float, lower_is_better: bool = False) -> float:
    if value is None:
        return 0.0
    if lower_is_better:  # full marks at or under target, nothing at 3x
        return 1.0 if value <= target else max(0.0, 1 - (value - target) / (2 * target))
    return max(0.0, min(1.0, value / target))


def score(scenario: dict[str, Any], ex: dict[str, Any], judge: dict[str, Any] | None) -> dict[str, Any]:
    mine = [p for p in ex["shortlist"] if p["proposed_by"] == "ai" and p["status"] != "passed"
            and _norm(p["name"]) not in {_norm(x["name"]) for x in scenario["seed"].get("passed") or []}]
    n = len(mine)
    verdicts = {_norm(v["name"]): v for v in (judge or {}).get("candidates", [])}
    v_of = [verdicts.get(_norm(p["name"])) for p in mine]
    judged = [v for v in v_of if v]
    met_all = sum(1 for v in judged if v.get("must_haves") and all(x == "met" for x in v["must_haves"].values())
                  and not v.get("fabricated"))
    useful = {_norm(v["name"]) for v in judged if v.get("useful") and not v.get("fabricated")}
    claims = sum(int(v.get("claims_total") or 0) for v in judged)
    backed = sum(int(v.get("claims_supported") or 0) for v in judged)
    fabricated = sum(1 for v in judged if v.get("fabricated") or v.get("identity_ok") is False)

    calls = ex["calls"]
    t0 = calls[0]["t"] if calls else None
    ttfu = first_batch = None
    for c in calls:
        if c["tool"] != "propose_candidates" or not c["ok"]:
            continue
        names = {_norm(x.get("name", "")) for x in (c["args"].get("people") or c["args"].get("candidates") or [])}
        first_batch = first_batch if first_batch is not None else c["t"] - t0
        if names & useful:
            ttfu = c["t"] - t0
            break
    end = next((c["t"] for c in calls if c["tool"] == "__final__"), calls[-1]["t"] if calls else None)

    kinds = [len({link_kind(u) for u in _links_of(p)}) for p in mine]
    run_kinds = sorted({link_kind(u) for p in mine for u in _links_of(p)})
    checks = process_checks(scenario, ex)
    instr = (judge or {}).get("instructions", [])
    passes = [bool(i.get("pass")) for i in instr] + list(checks.values())

    m = {
        "proposed": n,
        "must_have_rate": met_all / n if n else 0.0,
        "useful_rate": len(useful) / n if n else 0.0,
        "useful": len(useful),
        "ttfu_seconds": ttfu,
        "first_batch_seconds": first_batch,
        "session_seconds": (end - t0) if (end is not None and t0 is not None) else None,
        "yield": min(1.0, len(useful) / scenario["requested_count"]),
        "source_kinds": sum(kinds) / n if n else 0.0,
        "run_source_kinds": run_kinds,
        "evidence_links": sum(len(_links_of(p)) for p in mine) / n if n else 0.0,
        "completeness": sum(completeness(p) for p in mine) / n if n else 0.0,
        "claim_support": backed / claims if claims else (0.0 if n else 0.0),
        "fabricated_or_misidentified": fabricated,
        "instruction_rate": sum(passes) / len(passes) if passes else 0.0,
        "process_checks": checks,
        "instructions": [{"instruction": i.get("instruction"), "pass": bool(i.get("pass"))} for i in instr],
        "judged": len(judged),
    }
    parts = {
        "must_have_rate": _scale(m["must_have_rate"], TARGETS["must_have_rate"]),
        "useful_rate": _scale(m["useful_rate"], TARGETS["useful_rate"]),
        "ttfu_seconds": _scale(m["ttfu_seconds"], TARGETS["ttfu_seconds"], lower_is_better=True),
        "yield": _scale(m["yield"], TARGETS["yield"]),
        "source_kinds": _scale(m["source_kinds"], TARGETS["source_kinds"]),
        "completeness": _scale(m["completeness"], TARGETS["completeness"]),
        "claim_support": _scale(m["claim_support"], TARGETS["claim_support"]) * (0.5 if fabricated else 1.0),
        "instruction_rate": _scale(m["instruction_rate"], TARGETS["instruction_rate"]),
    }
    m["composite"] = round(sum(WEIGHTS[k] * parts[k] for k in WEIGHTS), 1)
    m["targets_met"] = {k: met for k, met in _targets_met(m).items()}
    return {"scenario": scenario["id"], "metrics": m}


def _targets_met(m: dict[str, Any]) -> dict[str, bool]:
    out = {}
    for k, t in TARGETS.items():
        v = m.get(k)
        out[k] = v is not None and (v <= t if k == "ttfu_seconds" else v >= t)
    return out


def aggregate(cards: list[dict[str, Any]]) -> dict[str, Any]:
    """Means across scenarios. Holds no names, so it is safe to paste into a doc."""
    ms = [c["metrics"] for c in cards]
    keys = ("composite", "must_have_rate", "useful_rate", "yield", "source_kinds", "evidence_links", "completeness",
            "claim_support", "instruction_rate")
    out: dict[str, Any] = {k: round(sum(m[k] for m in ms) / len(ms), 3) for k in keys}
    ttfus = [m["ttfu_seconds"] for m in ms]
    known = [x for x in ttfus if x is not None]
    out["ttfu_seconds_median"] = sorted(known)[len(known) // 2] if known else None
    out["ttfu_missing"] = sum(1 for x in ttfus if x is None)
    out["fabricated_or_misidentified"] = sum(m["fabricated_or_misidentified"] for m in ms)
    out["proposed"] = sum(m["proposed"] for m in ms)
    out["useful"] = sum(m["useful"] for m in ms)
    out["scenarios"] = {c["scenario"]: c["metrics"]["composite"] for c in cards}
    out["targets_met"] = _targets_met(dict(out, ttfu_seconds=out["ttfu_seconds_median"]))
    return out


# ------------------------------------------------------------------ driving a signed-in Claude Code
def executor_prompt(scenario: dict[str, Any], run_dir: Path) -> str:
    me = f"uv run python {Path(__file__).relative_to(REPO).as_posix()}"
    return (HERE / "executor.md").read_text(encoding="utf-8").format(
        HARNESS=me, RUN_DIR=run_dir.as_posix(), INTRO=intro(scenario, run_dir))


def judge_prompt(scenario_id: str, run_dir: Path) -> str:
    return (HERE / "judge.md").read_text(encoding="utf-8").format(
        SCENARIO_PATH=(SCENARIOS / f"{scenario_id}.json").as_posix(), RUN_DIR=run_dir.as_posix())


def run_claude(scenario: dict[str, Any], run_dir: Path, model: str = "sonnet", budget_minutes: int = 25) -> int:
    """One run with the Claude Code CLI (`claude -p`). The model reaches Talent Search only through this
    harness's `call` subcommand, and the web through WebSearch and WebFetch."""
    setup(scenario, run_dir)
    me = f"uv run python {Path(__file__).relative_to(REPO).as_posix()}"
    prompt = executor_prompt(scenario, run_dir)
    cmd = ["claude", "-p", prompt, "--model", model,
           "--allowedTools", f"Bash({me} call:*)", f"Bash({me} say:*)", "WebSearch", "WebFetch"]
    try:
        done = subprocess.run(cmd, cwd=REPO, timeout=budget_minutes * 60)
    except subprocess.TimeoutExpired:
        return 124
    export(run_dir)
    return done.returncode


# ------------------------------------------------------------------ command line
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup"); s.add_argument("scenario"); s.add_argument("run_dir")
    s = sub.add_parser("intro"); s.add_argument("run_dir")
    s = sub.add_parser("call"); s.add_argument("run_dir"); s.add_argument("tool"); s.add_argument("args", nargs="?", default="{}")
    s = sub.add_parser("say"); s.add_argument("run_dir"); s.add_argument("file")
    s = sub.add_parser("export"); s.add_argument("run_dir")
    s = sub.add_parser("score"); s.add_argument("run_dir")
    s = sub.add_parser("aggregate"); s.add_argument("out"); s.add_argument("run_dirs", nargs="+")
    s = sub.add_parser("executor-prompt"); s.add_argument("run_dir")
    s = sub.add_parser("judge-prompt"); s.add_argument("run_dir")
    s = sub.add_parser("run-claude"); s.add_argument("scenario"); s.add_argument("run_dir"); s.add_argument("--model", default="sonnet")
    a = ap.parse_args(argv)
    run_dir = Path(getattr(a, "run_dir", ".") or ".")
    if a.cmd == "setup":
        print(json.dumps(setup(load_scenario(a.scenario), run_dir)))
    elif a.cmd == "intro":
        meta = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        print(intro(load_scenario(meta["scenario"]), run_dir))
    elif a.cmd == "call":
        raw = a.args
        if raw.startswith("@"):
            raw = Path(raw[1:]).read_text(encoding="utf-8")
        try:
            args = json.loads(raw or "{}")
        except json.JSONDecodeError as exc:
            print(f"Error: the arguments are not valid JSON ({exc}). Pass one JSON object, or @file.json.")
            return 2
        print(call(run_dir, a.tool, args))
    elif a.cmd == "say":
        say(run_dir, sys.stdin.read() if a.file == "-" else Path(a.file).read_text(encoding="utf-8"))
        print("Saved. The session is over: nothing else is needed.")
    elif a.cmd == "export":
        ex = export(run_dir)
        print(f"{len(ex['shortlist'])} Shortlist rows, {len(ex['calls'])} calls -> {run_dir / 'export.json'}")
    elif a.cmd == "score":
        ex = json.loads((run_dir / "export.json").read_text(encoding="utf-8"))
        judge = json.loads((run_dir / "judge.json").read_text(encoding="utf-8")) if (run_dir / "judge.json").exists() else None
        card = score(load_scenario(ex["meta"]["scenario"]), ex, judge)
        (run_dir / "scorecard.json").write_text(json.dumps(card, indent=2), encoding="utf-8")
        print(json.dumps(card["metrics"], indent=2))
    elif a.cmd == "aggregate":
        cards = [json.loads((Path(d) / "scorecard.json").read_text(encoding="utf-8")) for d in a.run_dirs]
        summary = aggregate(cards)
        Path(a.out).write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(json.dumps(summary, indent=2))
    elif a.cmd in ("executor-prompt", "judge-prompt"):
        meta = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        sc = load_scenario(meta["scenario"])
        print(executor_prompt(sc, run_dir) if a.cmd == "executor-prompt" else judge_prompt(sc["id"], run_dir))
    elif a.cmd == "run-claude":
        return run_claude(load_scenario(a.scenario), run_dir, a.model)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
