# Talent Search: Data Protection Notice

Last updated December 23, 2026.

This notice describes what Talent Search does with data, based on the app's code as of version
0.3.0. It is written in plain language and is not legal advice.

## In short

Talent Search keeps your candidate database on your own computer, and its developer never
receives it.

- **It's free.** There is no paywall, and none is planned.
- **No tracking.** The app has no telemetry, analytics, ads or crash reporting, and it never calls
  an AI service on its own.
- **Your data stays local.** Everything you save is one file on your computer. Nothing is uploaded
  to the developer or any server of ours, because there isn't one.
- **Bug reports are scrubbed and opt in.** Nothing is sent unless you open a report and press
  Submit on GitHub, and personal details are taken out first.

Three other things can carry data off your computer, all covered below: the update check, the AI
app you connect (Claude, ChatGPT or Codex), and an optional search mirror you would have to set up
yourself.

## Who is responsible for what

You are in charge of the people you save. Talent Search is software you run yourself, so you
decide what goes in it, who you share it with and when it is deleted. If privacy law (such as GDPR
or CCPA) applies to your recruiting, you are the controller of that data, and the usual duties (a
lawful reason to keep it, answering requests to see or erase it) stay with you.

The developer, Roger Flores, publishes the app and never receives your database. He is not a
processor of your candidates' data, because no copy of it reaches him. The one exception is a bug
report you choose to submit: that goes to a public GitHub issue, scrubbed as described below.

## What the app keeps, and where

All of it lives in one folder on your computer: `~/Library/Application Support/Talent Search` on
a Mac, `%LOCALAPPDATA%\Talent Search` on Windows and `~/.local/share/Talent Search` on Linux.
Settings shows the exact path.

| What | Where | Notes |
| --- | --- | --- |
| Candidates, jobs, clients, notes, interviews, offers, your settings | `talent.db` | One SQLite file, not encrypted |
| Automatic backups | `backups/` | A copy before each import, delete, merge, restore and AI session; the newest 10 of each kind are kept, and copies older than 30 days are removed |
| Files you import | `imports/` | CSV files, 10 MB at most |
| App log | `app.log` | Errors and start-up messages, only on your computer |
| Sign-in key for the app's window | `app.key` | Lets only your browser open the app |

On Mac and Linux the folder is readable only by your user account. The app's window is a web page
served only to your own computer (127.0.0.1); other devices and websites can't reach it.

## What leaves your computer

These are every way data can leave, found by reading the app's code. Nothing else does.

| Where it goes | What goes | When | Your control |
| --- | --- | --- | --- |
| GitHub (update check) | Your IP address and the app's version number. No candidate data. | When the app starts, then every 6 hours | On by default; Settings > Updates turns it off |
| GitHub (Update now) | Your IP address; the new version is downloaded | Only when you press Update now | Your click |
| GitHub (bug report) | The scrubbed report you see in the preview | Only when you press Submit on GitHub | Opt in, with a preview |
| Your AI app's provider (Anthropic for Claude, OpenAI for ChatGPT and Codex) | Whatever the AI reads from Talent Search while you chat: names, emails, phone numbers, notes, work history, interview feedback, offers, client reports | Whenever you chat with a connected AI app | You choose to connect and chat; the app never connects on its own, and the installer connects Claude Desktop and Codex where installed, says so, and can skip it |
| Your AI app's web search | Job titles, skills, locations and saved profile links, when the bundled skills ask the AI to research | When the AI researches | Controlled in your AI app |
| A Typesense server you run | Names, titles, companies, locations, About text, tags and searches | Only if you set it up | Off unless you set it up |

LM Studio runs the AI on your own computer, so with it the AI row stays local.

## Bug reports

A bug report never leaves on its own. The app builds a prefilled GitHub issue, shows you every
word of it, and nothing is posted until you press Submit on GitHub, which needs a GitHub account.
GitHub issues are public, so anyone can read a report you submit.

Before you see the preview, the app takes out:

- email addresses and phone numbers, even when written out ("ana at acme dot com")
- links and street addresses
- the names of people you saved (and, in a report your AI app writes, any other name it can spot)
- job titles, client and company names
- any run of five or more words copied from a saved note, profile or job description
- your username inside file paths, and your computer's name
- passwords, API keys, tokens and other secrets
- IP addresses
- the content of messages between the app and your AI app, when a report includes Claude
  Desktop's log (the message type stays, so the problem can still be found)

The report adds the app version, your operating system's name and the Python version, so the
problem can be reproduced. The app's own log is never sent.

The scrubbing removes what it can recognize, so read the preview before you submit, and don't
type anything private into the report yourself.

## Your AI app

Connecting an AI app is how Talent Search becomes useful in chat, and it is also the biggest way
data leaves your computer. When Claude, ChatGPT or Codex reads candidates from Talent Search, that
text goes to Anthropic or OpenAI under your own account and their privacy terms, not ours. Read
what your plan allows (for example, whether chats are used for training) before you connect. The
AI can't delete anything in Talent Search, every change it makes is logged and can be undone, and
Cautious mode in Settings makes it ask before it changes anything.

The app never connects an AI app on its own. You connect one with the Connect page, or the
installer adds Talent Search to Claude Desktop and Codex where they are installed, prints which
ones it connected, and skips this with `--no-connect` (`-NoConnect` on Windows). It never changes
an entry that is already there and restarts nothing. To undo it, remove the `talent-search` entry from that app's settings
(`claude_desktop_config.json` for Claude Desktop, `~/.codex/config.toml` for Codex). Until you
chat with the AI app, nothing is sent.

## Price

Talent Search is free to download and use, and its source code is public on GitHub. There is no
paid tier, account or sign-up, and no plan to put any feature behind a paywall.

## Keeping and deleting data

Your data stays until you delete it. Deleting a person removes them from the database, but the
automatic backups made before that delete still hold them for up to 30 days: backups older than
that are removed when a new backup is made and when the app starts (the newest backup is always
kept). To remove someone completely now, press Delete old backups in Settings or delete the older
files in the `backups` folder. To remove everything, quit the app and delete
its data folder (Settings shows where it is).

## Security

The database and backups are not encrypted, so anyone or anything that can sign in as you can read
them. Turn on your computer's disk encryption (FileVault on a Mac, BitLocker on Windows). The app
only answers to your own computer, uses a private sign-in key for its window, and blocks other
websites from reaching it.

## Your part

Only save people you have a lawful reason to keep, honor requests to see or delete someone's data,
and check your AI provider's terms before you share candidate data with it.

## Changes and contact

This notice changes when the app does; the date at the top says when it was last updated.
Questions about privacy go to the project's
[GitHub issues](https://github.com/RogerFlores3113/talent-tracker/issues). Issues are public, so
describe the question without including anyone's personal details.
