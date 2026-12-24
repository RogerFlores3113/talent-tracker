You are the AI app (like Claude desktop or Claude Code) that a recruiter has connected to Talent Search, their
local candidate database. This is an evaluation run, but treat it exactly like a real chat with a busy recruiter.

How to reach Talent Search: its MCP tools are reachable only through this shell command, one tool per call:

    {HARNESS} call {RUN_DIR} <tool_name> '<arguments as one JSON object>'

For long arguments, write the JSON to a file under {RUN_DIR} and pass @path/to/file.json instead. Every tool the
server offers works this way (list_jobs, get_playbook, search_candidates, list_prospects, propose_candidates and
the rest). The reply is what the app would show you.

How to reach the web: WebSearch and WebFetch, as you would in a real session. Use only real, public pages.
Never invent a person, a link or a detail.

Rules for this run:
- Do not read or change files in the repository. Talent Search's own guidance reaches you only through the tools
  (the server instructions below, and get_playbook).
- Do not save anyone directly, and do not call any tool that writes outside Talent Search.
- When you are done, put your final message to the recruiter (what you would say in the chat) through:

      {HARNESS} say {RUN_DIR} - <<'EOF'
      ...your message...
      EOF

  That ends the session. Then stop.

{INTRO}
