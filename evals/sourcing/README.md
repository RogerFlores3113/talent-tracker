# Sourcing evals

These evals check how well the source-for-a-role skill (and the `/find-talent` command) turns a job description into
useful candidates. An AI runs the real skill against a throwaway Talent Search database, a second AI judges the
Shortlist it produced by opening each person's links, and `harness.py` turns that into scores.

Nothing here sends data anywhere. Each run gets its own data folder; your real Talent Search data is never touched.

## What is measured

| Metric | What it means | Target |
| --- | --- | --- |
| Must-have match | Share of proposed people who meet every must-have, shown by a page the judge read | 75% |
| Useful | Share the judge would forward to the hiring manager | 80% |
| Time to first useful candidate | From the session's first tool call to the first Shortlist batch holding a useful person | 10 min |
| Yield | Useful people divided by the number the recruiter asked for (capped at 100%) | 80% |
| Source kinds | Distinct kinds of source per person: code, papers, talks, security advisories, design portfolio, profile, community, personal or company site | 3 |
| Evidence links | Distinct links per person (reported, not in the composite) | 3 |
| Completeness | Share of record fields filled: title, company, location, profile link, evidence link, fit, about, tags, work history, source | 85% |
| Claim support | Share of the claims in fit and about that a linked page backs up (halved in the composite if anyone is fabricated or misidentified) | 90% |
| Instructions | The recruiter's own instructions (count, exclusions, required links) plus process rules: searched saved people first, checked the passed list, saved nobody directly, didn't re-propose a passed person, named the saved person who fits, stayed off guarded sites | 100% |

The composite score (0 to 100) weights them: must-have 20, useful 15, claim support 15, and 10 each for time,
yield, source kinds, completeness and instructions.

## The scenarios

`scenarios/` holds six fictional jobs across roles and seniority: a senior Go backend engineer, a staff LLM inference
engineer, a new-grad frontend engineer, an iOS engineering manager in the EU, an application security engineer with
Stricter site guards on, and a senior product designer. Each has must-haves, the recruiter's request with extra
instructions, two saved people (one fits, one doesn't) and one person the recruiter already passed on. Every seeded
person is made up.

## Running it

From the repo root, for each scenario:

```
uv run python evals/sourcing/harness.py setup backend-go-senior runs/r1/backend-go-senior
uv run python evals/sourcing/harness.py executor-prompt runs/r1/backend-go-senior > prompt.md
```

Give `prompt.md` to an AI agent with a shell, WebSearch and WebFetch (a Claude Code session or subagent). It reaches
Talent Search only through `harness.py call` and ends with `harness.py say`. With a signed-in Claude Code CLI,
`harness.py run-claude <scenario> <run_dir>` does this step for you.

Then:

```
uv run python evals/sourcing/harness.py export runs/r1/backend-go-senior
uv run python evals/sourcing/harness.py judge-prompt runs/r1/backend-go-senior > judge.md   # give to a second agent
uv run python evals/sourcing/harness.py score runs/r1/backend-go-senior
uv run python evals/sourcing/harness.py aggregate runs/r1/summary.json runs/r1/*/
```

`runs/` is ignored by git. Exports and judge files name real people found on the public web, so keep them out of
the repository; only the aggregate summary (no names) is safe to share.

Keep the judge, the scenarios and the agent's tool budget the same between rounds, or the scores won't compare.
Run at most three or four sessions at a time: each one reads many web pages, and web fetch tools have hourly limits.
