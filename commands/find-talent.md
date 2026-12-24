---
description: Find new people for an open job and put them on its Shortlist in Talent Search.
argument-hint: "[job id or role, e.g. senior backend engineer in Austin]"
---

Find new candidates in Talent Search for: $ARGUMENTS

Follow the Talent Search playbook source-for-a-role (call `get_playbook` with `source-for-a-role` if you have not read it).

1. Find the job with `list_jobs` and read it in full, description included, with `get_job`. If nothing was given above, or it matches more than one job, ask which job first.
2. Check who is already saved with `search_candidates` (the role title, skills and location) and tell me who fits, so nobody is researched twice.
3. Call `list_prospects` with status all so you skip people already proposed or passed on.
4. Turn the job and anything I asked for above into a checklist of must-haves, then research new people from real pages only (GitHub, personal sites, papers, talks and other public work), checking every must-have with a page that shows it.
5. Put them on the job's Shortlist with `propose_candidates`, the first few as soon as they are checked, with every evidence page in `links`. Do not save anyone directly.

End with who I already had that fits, how many you proposed with one line each, what you could not check, and a reminder to keep or pass each one on the Shortlist in the app.
