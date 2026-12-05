# Talent Search: style and working choices

Roger made these choices while building the app. Follow them in new work so they don't have to be made again. When a change goes against one, say so in the PR and update this file in the same PR.

## How we design

Ask of every element: does it earn its keep? Is it obvious without being explained? If not, change it or cut it.

- **Only what's needed, by default.** A page shows the features that are necessary and used often. Everything else is one click away (a menu, a tab, an edit page) or cut.
- **Features explain themselves.** No instruction paragraphs, hint lines or "how this works" text. If something needs explaining, change the control, its label or the layout until it doesn't.
- **Lists lead to details.** A list shows only the few facts that matter, and the whole row opens a details page that holds the rest.
- **People are a table, jobs are a list.** Candidates is a table you sort, filter and select in. Jobs is a list of rows with the key facts. Detail pages (a job, a person, a client) hold everything else.
- **Hide empty states.** A section with nothing in it doesn't show ("None yet", "0 ticked" rows go). An empty page gets one line and one action.
- **Mark demo data once,** with a banner, not a badge on every row.
- **The nav is for daily places only:** Today, Candidates, Jobs, Interviews, Companies, Clients, Settings. Setup pages (Connect AI, AI recipes) live under Settings; Add is a button on Candidates.

## Look

- Color marks state only: the primary action, the current place (nav, section index), focus, selection, and errors or warnings. Metadata is muted text separated by middots, never a colored pill or badge per category.
- No gradients, glows, emoji or decorative icons on new elements. The header gradient is the theme's and stays the one exception; buttons are solid.
- AI actions ("Find people with AI", "Refresh with AI") use `.btn.ai`: solid violet (`--ai`), the only violet in the app. Only AI actions get it, so a person can tell at a glance which buttons hand work to their AI app. Don't put a "Copy prompt" button beside it on pages; copying a prompt lives on AI recipes.
- At most one primary button per view.
- The app icon source is `packaging/icons/talent-search.svg`; rebuild the .ico, .icns and .png outputs with `scripts/make_icons.py`. The icon is for the app and the browser tab, never a visible element in the UI.
- Use the CSS tokens in `static/style.css` so every theme follows. Never hard-code a color, size, space or corner:
  - Type: `--fs-xs` 12 (the smallest), `--fs-sm` 13 for secondary and dense text, `--fs-md` 15 for text you read first and anything typed, `--fs-lg` 17, `--fs-xl` 22. No 14px.
  - Space: `--space-*` for every gap, margin and padding. rem only for widths and breakpoints.
  - Corners: `--radius-xs` (3, title chips and search highlights), `--radius-sm` (8, controls), `--radius` (12, panels and cards), `--radius-pill`.
  - No fallbacks on our own tokens (`var(--space-2)`, not `var(--space-2, 8px)`), and only tokens defined at the top of the stylesheet. A token exists only if something uses it.
- A floating element (Saved note, update toast) is a plain panel: `--surface` background, `--line` border, `--shadow-up`. It sits in the bottom right, `var(--space-5)` from the edges, and spans the width on screens 640px wide or less.

## Components

Reuse these; don't style a one-off.

- **One control size.** Buttons, search fields, text fields and dropdowns are all 36px tall (28px small), with `--radius-sm` corners and the `--input-line` border, so any of them line up in a row.
- **Buttons:** default (outline), primary (solid accent), AI (solid violet), ghost (quiet, like Snooze), icon (square, like ⋯, always with an `aria-label`).
- **Badges:** one pill shape. Neutral by default; ok, warn, bad and accent only for state.
- **Links:** one style, accent and underlined, including buttons that look like links.
- **Page head:** the title (with a muted count, like "Candidates 16") on the left; on the right at most one primary button and a few actions.
- **Toolbar:** filters and search in one row under the page head, the search field taking the spare width. A Go button only where results don't update by themselves (Enter also searches).
- **Menus for rare actions:** a ▾ button (Export ▾) or a ⋯ icon button (on a pipeline card). Anything you can do by dragging also has a keyboard path in a menu.
- **In-chat views** follow the same rules. Nearly every button there works by messaging Claude, so violet marks only the ones that ask Claude to think or act on its own ("Ask Claude about…", "What next?", "Send to Claude"). Plain actions (Done, Snooze, Move, Reject) stay plain buttons.
- **Tabs vs switches:** section tabs (`.tabs`) for parts of one thing, like a job's Pipeline and Shortlist; a segmented switch (`.seg`) for views and filters, like Board and Table or Open and Closed.
- **Detail pages:** a breadcrumb (`Jobs /`) over the page head. A person or client page has two columns: the work (timeline, update) on the left, facts and related lists in panels on the right. Every tab of a job shares one header.
- **Empty cells stay blank.** No dash or "none" in a table cell; no em-dashes anywhere on a page.

## Words on screen

- Cut text that does not change what the person does next. Taglines, restatements of a setting ("Set up for hiring for clients"), and reassurance lines don't earn their place.
- Name things by what the person sees, not by how they are built: **History**, not "AI changes". Names say what a thing is: **Finalists**, not "Decide"; **Interview plan**, not "Loop".
- Labels and titles are short and plain: "Stuck 20 days", not "has been in Sourced for 20 days".
- One short sentence per message. A notice says what happened and, only if needed, the one next step.
- The footer is two centered lines: `Talent Search vX.Y.Z`, then the links.

## Patterns

- **Notifications are toasts.** Something the person can act on later (a new version) shows as a toast in the bottom right with a close X and its actions as buttons, never as a line of page text. X hides it for the browser session. A "Not now" action hides it until something new comes.
- **Settings save themselves.** Every change saves at once, with a short Saved. note in the bottom right. No Save buttons, no save bar.
- **Long setup lists get their own page.** Settings shows a button for them (Tags and skills), not the whole list.
- **Long pages get a section index.** Settings lists its sections on the left, like tabs in Google Docs. The section in view is bright with an accent bar, the rest are faded, hover brightens one, and a click jumps there. On narrow screens the list wraps above the page.
- **Demo data is for exploring.** The tour can load made-up people. They stay after the tour, and **Clear demo data** (in the demo banner on Today and in Settings) removes all of them after a backup. The person's own records are never touched.
- **One connect step.** Connecting an AI app is one click per app, picked from a menu in the tour. Anything the AI app needs (skills, playbooks, prompts) comes with the connection. Never send the person to upload or copy files by hand.

## Setup and updates

- A person who isn't technical installs by pointing Claude or Codex at the repo, or by running the one-line install command. Each release carries downloadable app files for Mac, Windows and Linux plus `SHA256SUMS.txt`, built by CI from the tag.
- The app checks GitHub for a new version when it starts and every six hours, so the notice never names an old one, on by default, with a switch in Settings to turn it off. Privacy text says exactly what the check sends.
- **Update** reruns the official installer. It must work hands-off on every platform. Test it from inside the installed app, not only from a terminal.

## Working on this repo

- Coding runs in poteto mode (`/poteto-mode`).
- Each change goes through a PR. A PR whose checks all pass may be merged without asking.
- A release is a separate PR that bumps the version in `pyproject.toml`, `src/talent/__init__.py`, `uv.lock` and `packaging/talent-search.spec` and turns `## [Unreleased]` in `CHANGELOG.md` into the new version heading. After it merges, push the `vX.Y.Z` tag. Tag only when Roger asks for the release.
- Verify UI changes in a real browser against the running app (headless Chrome through Playwright works), not only with template tests.
