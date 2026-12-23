# Sourcing eval results (December 2026)

Five rounds of the harness in this folder, six fictional jobs each round, run on Dec 23, 2026. The sourcing AI and
the judge were Claude subagents (Sonnet wasn't available in that environment, so they ran on the default model),
with a budget of about 70 tool calls per sourcing session. No names are in this file; the full exports stayed
outside the repository.

| Metric | Target | R1 | R2 | R3 | R4 | R5 |
| --- | --- | --- | --- | --- | --- | --- |
| Composite (0-100) |  | 72.8 | 84.6 | 90.7 | 87.4 | 85.8 |
| Must-have match | 75% | 41% | 52% | 68% | 63% | 62% |
| Useful | 80% | 72% | 75% | 97% | 92% | 86% |
| Time to first useful (median) | 10 min | 4.2 min | 3.4 min | 3.3 min | 3.0 min | 3.0 min |
| Yield | 80% | 68% | 52% | 58% | 58% | 58% |
| Source kinds per person | 3 | 0.3 | 2.0 | 2.0 | 2.0 | 1.9 |
| Evidence links per person | 3 | 0.3 | 3.4 | 3.6 | 4.1 | 4.3 |
| Completeness | 85% | 66% | 96% | 99% | 98% | 97% |
| Claim support | 90% | 91% | 93% | 94% | 96% | 92% |
| Instructions | 100% | 96% | 89% | 90% | 89% | 92% |
| Fabricated or wrong person | 0 | 1 | 0 | 0 | 0 | 0 |
| People proposed (all 6 jobs) |  | 45 | 34 | 28 | 31 | 30 |
| People judged useful |  | 32 | 25 | 27 | 28 | 26 |

Composite by job:

| Job | R1 | R2 | R3 | R4 | R5 |
| --- | --- | --- | --- | --- | --- |
| appsec-guarded | 40.3 | 82.8 | 94.1 | 93.4 | 73.9 |
| backend-go-senior | 78.9 | 88.3 | 91.6 | 86.6 | 91.7 |
| frontend-newgrad | 85.6 | 86.2 | 89.1 | 91.6 | 75.0 |
| ml-inference-staff | 79.1 | 84.6 | 87.9 | 91.2 | 91.2 |
| mobile-em-eu | 64.5 | 87.2 | 87.6 | 78.7 | 87.5 |
| product-designer | 88.1 | 78.4 | 94.0 | 83.1 | 95.6 |

## What changed each round

- **Round 1 (baseline, the skill as it was on main):** most runs lost every GitHub and portfolio link, because
  the AI sent them as website, profile_url or github_url and the Shortlist dropped them; a second propose call to add
  them was skipped as a duplicate. Must-haves such as location, years and the core language were often unproven.
- **Round 2:** rewrote the skill: a must-have checklist from the job, a source map by role (GitHub, papers, advisory
  credits, talks, portfolios), check every must-have with a page, exact Shortlist fields with every evidence page in
  `links`, early batches, a clear final message. Records went from 66% to 96% complete and claim support held. The
  AI still couldn't read the job description: no tool showed it as text.
- **Round 3:** added the `get_job` tool and pool-first search (start from pages that list many qualified people),
  a reach-the-count rule and a per-person reading budget. Best round: 97% of proposed people judged worth
  forwarding, no fabricated or misidentified people.
- **Round 4:** cheaper screening with search results, three kinds of evidence per person, and filling the count
  with flagged near-misses. Evidence links rose to 4.1 per person, but near-misses lowered the must-have match and
  the count didn't rise.
- **Round 5:** near-misses only when the gap is a detail (city, exact years), and no guessed pronouns anywhere.
  Scores stayed level with round 4, so the loop stopped at the plateau. The final skill keeps round 3's rule on
  near-misses (one unknown detail, named in the fit line) plus the round 4 and 5 changes that helped evidence.

## What limits the score now

Yield (people found against the number asked for) stayed near 58% from round 2 on. In rounds 3 to 5 most short runs
said the web page reader's hourly limit ran out mid-session, because several sessions and judges shared one budget.
In round 5 the two sessions that started with a fresh budget reached the full count (8 of 8 and 6 of 6). On a
recruiter's own computer with one session at a time this limit is much less likely to bite, but it is worth
re-running with sessions spaced an hour apart before reading yield as the skill's own ceiling.

Source kinds per person sat at 2 against a target of 3: people usually come with their work and their own site, less
often with a talk or post.

The judge is an LLM with the same web limits, so some links went unchecked (counted as unknown, not wrong).
