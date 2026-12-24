<p align="center">
  <img src="docs/assets/icon.png" alt="Talent Search app icon" width="128" height="128">
</p>

<h1 align="center">Talent Search</h1>

<p align="center">
  A candidate database for recruiters that lives on your own computer.<br>
  Search it fast, track every job's pipeline, and let your AI app do the typing.
</p>

<p align="center">
  <a href="https://github.com/RogerFlores3113/talent-tracker/actions/workflows/ci.yml"><img src="https://github.com/RogerFlores3113/talent-tracker/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status"></a>
  <a href="https://github.com/RogerFlores3113/talent-tracker/releases/latest"><img src="https://img.shields.io/github/v/release/RogerFlores3113/talent-tracker?label=release" alt="Latest release"></a>
  <img src="https://img.shields.io/badge/macOS-Apple%20Silicon-lightgrey" alt="macOS on Apple Silicon">
  <img src="https://img.shields.io/badge/Windows-10%20and%2011-lightgrey" alt="Windows 10 and 11">
  <img src="https://img.shields.io/badge/Linux-x86__64-lightgrey" alt="Linux x86_64">
  <img src="https://img.shields.io/badge/telemetry-none-2f6b3b" alt="No telemetry">
</p>

<p align="center">
  <a href="https://github.com/RogerFlores3113/talent-tracker/releases/latest"><b>Download</b></a>
  &nbsp;·&nbsp;
  <a href="#install">Install</a>
  &nbsp;·&nbsp;
  <a href="#connect-claude">Connect Claude</a>
  &nbsp;·&nbsp;
  <a href="#privacy">Privacy</a>
</p>

---

Talent Search keeps your candidates, jobs and clients in one file on your computer. You use it
in your web browser. Connect Claude Desktop, ChatGPT desktop, Codex or a local model in LM Studio
and you can ask in plain English: *"Who do I have in Austin with Rust experience?"* Or paste a
LinkedIn link and say *"Save this person to Talent Search."*

- **Download, install, done.** No terminal needed, no accounts, no servers.
- **Free to use.** No paywall.
- **Your data stays yours.** One file on your computer, no telemetry. The AI can never delete anything.

**Requirements:** macOS on Apple Silicon (M1 or later) for now, Windows 10 or 11 (64-bit),
or Linux x86_64.

## Features

**Search**
- Fast search across names, titles, companies, locations and each person's "about" summary.
- Shorthand like `sf`, `nyc` and `swe` just works.
- Saved searches, and filters for skill, source, client and stage.

**Jobs and pipeline**
- A board and a table for each job, with stages you name yourself.
- A Today page that shows what needs you: follow-ups, stuck candidates, feedback owed.
- Shortlists and outreach tracking (messaged, replied, reply rate) for each job.

**Interviews and offers**
- An interview calendar by month or week, with a plan of sessions for each job.
- Finalists side by side, with the offer or pass decision in one place.
- Export interviews to your calendar as `.ics`.

**Clients and reports**
- A page for each client with its jobs, upcoming interviews and funnel.
- A client update you can copy, export and mark as sent.
- A Companies list of everyone who works, or used to work, at each company.

**Works with your AI app**
- One button connects Claude Desktop, ChatGPT desktop, Codex or LM Studio.
- Six playbooks (sourcing, triage, interviews, outreach, pipeline reviews, feedback and decisions) and seven starter commands come with the connection.
- Cards and tables show right in the chat. The AI has no way to delete anything.

**Import and export**
- Import people from a CSV, or paste a resume.
- Export candidates as CSV, and download a full backup any time.

See [CHANGELOG.md](CHANGELOG.md) for everything in each version.

## Install

Pick whichever is easiest. All three put the app somewhere permanent, which matters:
if you run it from Downloads, from inside a zip or from a disk image, your computer runs
a temporary copy, and AI apps such as Claude Desktop can't find it later.

### 1. Ask Claude to install it

In the Claude desktop app (the **Code** tab or **Cowork**) or in Claude Code, paste this:

> Install Talent Search from https://github.com/RogerFlores3113/talent-tracker

Claude reads [INSTALL.md](INSTALL.md), runs the installer and tells you what to press next.

### 2. One line in a terminal

Mac or Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/RogerFlores3113/talent-tracker/main/install.sh | sh
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/RogerFlores3113/talent-tracker/main/install.ps1 | iex
```

The script downloads the latest release, checks it against `SHA256SUMS.txt`, installs it
(Mac: Applications; Windows: `%LOCALAPPDATA%\Programs\Talent Search`; Linux:
`~/.local/share/talent-search-app`), and opens it. If Talent Search is already installed it
is closed and replaced, and your data is kept. Afterwards the app is in your
Applications folder (Mac), your Start menu (Windows) or your applications menu, or run
`talent-search` (Linux). Files downloaded this way are not flagged
by macOS as coming from the internet, so on a Mac you normally skip the "can't be checked
for malware" window that the manual download below shows. Add `--no-open` (`-NoOpen` on
Windows) to install without opening it. You can read the scripts first:
[install.sh](install.sh) and [install.ps1](install.ps1).

The script also connects Claude Desktop and Codex if they are installed and don't have
Talent Search yet, and prints which apps it connected (quit and reopen those apps so they
load it). To skip that, add `--no-connect`: `curl -fsSL ... | sh -s -- --no-connect`
on Mac or Linux, or run `$env:TALENT_NO_CONNECT = '1'` before the one-liner on Windows
(`-NoConnect` when you run `install.ps1` yourself). Talent Search itself never connects
an AI app on its own: without the script, nothing is connected until you press
**Connect** in the app.

### 3. Download it yourself

Get the file for your computer from the
[latest release](https://github.com/RogerFlores3113/talent-tracker/releases/latest). Each
release also lists `SHA256SUMS.txt` so you can check your download.

| Computer | File |
|---|---|
| Mac | `TalentSearch-mac.dmg` (or `TalentSearch-mac.zip`) |
| Windows | `TalentSearch-windows.zip` |
| Linux | `TalentSearch-linux.tar.gz` |

**Mac:** open the `.dmg`, drag **Talent Search** onto **Applications**, eject the disk
image and open it from Applications. The first time, macOS says it can't be checked for
malware because the app isn't notarized yet: right-click the app, choose **Open**, then
**Open** again (on newer macOS, **System Settings > Privacy & Security > Open Anyway**).
Do this once **before** you connect Claude, so macOS trusts it.

**Windows:** right-click the zip, choose **Extract All**, move the **Talent Search** folder
somewhere permanent (such as Documents), and open **Talent Search.exe**. If SmartScreen
appears, choose **More info**, then **Run anyway**. Keep both exe files in the folder
together; `talent-search-mcp.exe` is the one AI apps start.

**Linux:**

```bash
tar -xzf TalentSearch-linux.tar.gz
cd "Talent Search"
./talent-search
```

## Connect Claude

Talent Search opens in your web browser. Unless the install script already connected
Claude Desktop (it says so when it does), one button there finishes the setup: press
**Connect Claude** (Codex, LM Studio and other apps have their own button on the same
page). The app connects nothing until you press it. On Mac and Windows it quits and reopens Claude Desktop for you so the link takes
effect (save your work there first). Linux has no restart: reopen
Claude Desktop yourself. The skills come with the connection, so there is nothing else
to add.

More detail, Codex and LM Studio, and other ways in are under
[Connect Claude Desktop](#connect-claude-desktop) and
[Skills for your AI app](#skills-for-your-ai-app) below.

## First run

Talent Search opens in your web browser at http://127.0.0.1:8765. It only listens on
your own computer. No candidates yet? Press **Try it with sample data**. Sample people
and jobs are marked Sample, and **Remove sample data** (on Today and in Settings)
deletes exactly those. A first-time tour walks you through connecting your AI app and
the main pages, using demo people it clears at the end; skip it any time, and replay a
shorter version from **Settings** (**Take the tour**).

Your data is one file, `talent.db`, in `~/Library/Application Support/Talent Search`
(Mac), `%LOCALAPPDATA%\Talent Search` (Windows) or `~/.local/share/Talent Search`
(Linux). **Settings** shows the exact path.

## Connect Claude Desktop

1. Install [Claude Desktop](https://claude.ai/download) and open it once. (If you
   downloaded Talent Search yourself on a Mac, also open it once with right-click >
   **Open**, as in Install above.)
2. In Talent Search, open **Connect AI** and press **Connect Claude**. It writes Claude
   Desktop's settings, checks that Talent Search starts, and, if Claude Desktop is open,
   quits and reopens it for you (save anything you're typing in Claude first). It never
   forces Claude to close: if Claude doesn't quit, the page says how to quit it yourself.
3. In Claude, start a new chat and ask *"What should I do today in Talent Search?"*
   Talent Search's tools are under the **+** menu, and **Settings > Developer** lists
   **talent-search** as running.

If something looks off, press **Test connection** on the Connect AI page. **Show full
report** copies a report you can paste into a bug report.

**Codex and LM Studio:** press **Connect Codex** or **Connect LM Studio** on the same
page, then quit and reopen that app.

### Where the cards show

Cards and tables show in the Claude desktop app and the ChatGPT desktop app. Claude asks once to display them: choose Always allow. Claude Code, the Codex command line and claude.ai in a browser show the same answers as text. After you update Talent Search, quit and reopen the app so it picks up the new views (in Claude, Developer > Reload MCP Configuration also works).

**ChatGPT desktop app:** pressing **Connect Codex** on the Connect AI page also connects the ChatGPT desktop app, because
both read the same settings file. Or, in ChatGPT, go to Settings > MCP servers > Add server > STDIO and enter the command
and arguments shown on that page. The ChatGPT website and the ChatGPT phone app can't reach apps on this computer.

## Skills for your AI app

Talent Search ships six short skills (sourcing, triage, interviews, outreach, pipeline
reviews, feedback and decisions) that teach your AI app how to use it well. They come
with the connection: once an app is connected, Talent Search lists them to it as
playbooks, hands over the one a request needs (the `get_playbook` tool) and offers each
as a prompt. Nothing to add or upload, and they update with the app. To check, start a
new chat and ask "What Talent Search playbooks do you have?"

Optional: Claude Code and Codex can also keep them as skill files. On the Connect AI
page, open **Also want them as skill files?** and press **Add skill files**. It adds them
to whichever of the two it finds (only folders named `talent-search-*` that the app made
are ever updated, and a skill file you edited is kept), and Talent Search brings them up
to date each time it starts. Or, in Claude Code, as a plugin:
`claude plugin marketplace add RogerFlores3113/talent-tracker`, then
`claude plugin install talent-search@talent-tracker`.

From a terminal: `talent install-skills [--claude-code] [--codex] [--plugin [PATH]]` and
`talent remove-skills [--claude-code] [--codex] [--yes]` (they list what changes and ask first). A skill file you edit yourself is never overwritten or deleted.

Ask Claude Code or Codex: "install the skills in skills/ by following
skills/INSTALL-SKILLS.md".

**Starter commands.** The same plugin also brings seven slash commands. In Claude Code
they are `/find-talent` and so on. Other connected apps list them as prompts (in Claude
desktop, the + menu under the Talent Search connection). Codex has no slash commands for
them, so ask for the job in words.

- `/find-talent`: find new people for an open job and put them on its Shortlist.
- `/match-job`: rank the people you already have against one job.
- `/add-candidate`: save one person from a link, a resume or pasted text.
- `/pipeline-review`: a short status update, ready to paste.
- `/follow-ups`: what is due, with drafts ready to send.
- `/today`: plan your recruiting day.
- `/write-outreach`: draft a message to a candidate.

## Troubleshooting

**Claude Desktop doesn't show Talent Search.**
Press **Connect Claude** again, or fully quit Claude Desktop and open it again. Then press **Test
connection** on the Connect AI page. If the entry disappeared, Claude was probably open
while you connected and wrote over the file: quit Claude, press **Connect Claude
Desktop** again, then reopen Claude. For a full report, run this.

Mac (in Terminal):

```bash
"/Applications/Talent Search.app/Contents/MacOS/Talent Search" check-claude
```

Windows (in PowerShell, using the folder you extracted; the windowed `Talent Search.exe`
prints nothing, so use the other one):

```powershell
"<folder>\Talent Search\talent-search-mcp.exe" check-claude
```

It exits cleanly when everything is healthy and says what to fix when it isn't.

**Claude says Talent Search failed to start.**
Look at Claude's log for it:

- Mac: `~/Library/Logs/Claude/mcp-server-talent-search.log`
- Windows: `%APPDATA%\Claude\logs\mcp-server-talent-search.log`
- Windows, Claude from the Microsoft Store: `%LOCALAPPDATA%\Packages\Claude_...\LocalCache\Roaming\Claude\logs`

If you moved the app, press **Connect Claude** again so it points at the new
place. On a Mac, also open the app once with right-click > **Open** so macOS trusts it.

**I installed Claude Desktop from the Microsoft Store.**
Talent Search finds that settings file by itself. The Connect page shows which file it
used.

**Mac says "Talent Search can't be opened."**
Right-click the app and choose **Open**, then **Open** again, or use **Open Anyway** in
**System Settings > Privacy & Security**.

**Windows SmartScreen blocks it.**
Choose **More info**, then **Run anyway**.

**The page says "locked".**
The window is locked by a key so other websites can't read your data. Open Talent
Search again from Applications (Mac) or from the Start menu or its folder (Windows),
and it unlocks in your browser.

**The port is already in use.**
Talent Search picks a free port by itself. Use whatever address it opens in your browser.

**Where is my data, and how do I back it up?**
See First run for the folder. **Settings > Download a backup** saves a complete copy
while the app is running. **Export candidates as CSV** gives a spreadsheet copy.

**How do I update?**
Run the one-line install command again (see [Install](#install) above), which closes the app and
replaces it. Or download the new version and replace the app yourself (drag the new one
onto Applications and choose Replace, or replace the folder). Your data is kept in its own folder. Press
**Connect** again if you moved the app.

**How do I move to a new computer?**
Install the app there, open it once, then quit it. Copy your backup into the data folder
and rename it to `talent.db`, replacing the empty one. Open the app and press **Connect**
for each AI app.

**How do I uninstall?**
Quit the app and delete it. To remove your data too, delete the data folder (take a
backup first if you might want it back). If you connected an AI app, remove the
`talent-search` entry from its settings: `claude_desktop_config.json` (Claude Desktop),
`~/.codex/config.toml` (Codex) or `~/.lmstudio/mcp.json` (LM Studio).

## Privacy

Short version: your data stays on your computer. The app itself only asks GitHub for the newest
version number, and anything else leaves only through an AI app you use or a bug report you submit.

**Where your data lives.** In one SQLite file on your computer. It is not encrypted, so turn on
disk encryption (FileVault, BitLocker or LUKS) if the computer holds anything sensitive. The app
only listens on your own computer (127.0.0.1) and has no accounts.

**Backups and deleted people.** The app makes automatic backups in the `backups` folder inside the
data folder, before imports, deletes, merges and an AI session's first change. A person you delete
stays in those backups for up to 30 days: backups older than that are removed when a new backup is
made and when the app starts (the newest backup is always kept). To remove them now, press
**Settings > Automatic backups > Delete old backups**, or quit the app and delete the files in the
`backups` folder.

**What the app does not do.** No telemetry, no analytics, no crash reporting. The app never calls
an AI service by itself.

**What can leave your computer:**

1. **The update check.** When it starts, and every 6 hours after, the app asks GitHub for the
   latest release. GitHub sees your IP address and the app version. Turn it off in **Settings**.
2. **Your AI app.** When you connect Claude Desktop, ChatGPT desktop or Codex, whatever the AI
   reads from Talent Search (names, contact details, notes, work history, offer terms) goes to that
   AI provider, under your own account and their terms. LM Studio runs on your computer, so it stays here. The app never
   connects an AI app on its own: you press Connect, or the installer connects Claude Desktop and
   Codex where they are installed and says so (skip it with `--no-connect`). The research prompts
   and bundled AI skills also ask your AI app to search the web, sending job titles, skills,
   locations and saved profile links to its web search.
3. **Bug reports.** Nothing is sent unless you open the prefilled GitHub issue and press Submit.
   Before that, the app takes emails, phone numbers, links, saved people's names, job titles,
   client and company names, note text, your username in file paths, keys and tokens, and AI
   message contents out of the logs. It shows you exactly what will be sent.
4. **Typesense (optional).** Off unless you set it up yourself.

The app has its own **Privacy** page (open it from the footer). The full
[Data Protection Notice](docs/PRIVACY.md) covers what the app keeps, every way data can leave,
backups, deleting data and who to ask.

## For developers

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync --all-groups
uv run talent      # start the app and open the browser
uv run pytest -q   # run the tests
```

Dev data lives in `./data/` (override with `TALENT_DATA_DIR`). The full command list, how to
build the desktop app, how to make a release, the optional Typesense mirror and a tour of the code
are in [docs/DEVELOPING.md](docs/DEVELOPING.md). How the app should look and read is in
[docs/STYLE.md](docs/STYLE.md).

## Contributing

Issues and pull requests are welcome. Run `uv sync` and `uv run pytest -q` before you open a pull
request. Found a bug while using the app? Report it from the app (**Settings** or the **Report a
problem** page), so the report is scrubbed of your data before it goes anywhere.

## License

Talent Search is free to download and use, and there is no plan to charge for it. See the
[Data Protection Notice](docs/PRIVACY.md) for how it handles your data.
