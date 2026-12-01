## KDE AI Usage Rings

Taskbar widget visual to help maximize your AI subscription usage :)

### Account selectors

Claude shows weekly and model-specific usage, plus a 5-hour bar and inner ring
when the selected account reports a 5-hour limit. Claude and Codex have
independent account dropdowns above their rings. Choices come from `$XDG_CONFIG_HOME/ai-usage/accounts.json` (normally
`~/.config/ai-usage/accounts.json`), which contains only email labels and the
native login directories, never tokens:

```json
{
  "claude": [{"email": "you@example.com", "home": "~/.config/ai-usage/accounts/claude-personal"}],
  "codex": [{"email": "you@example.com", "home": "~/.config/ai-usage/accounts/codex-personal"}]
}
```

Use separate native logins (`CLAUDE_CONFIG_DIR=... claude auth login --claudeai`
and `CODEX_HOME=... codex -c 'cli_auth_credentials_store="file"' login`), or point
at an existing native CLI directory. A provider omitted from this file keeps its
native CLI lookup. Without a saved choice, the first listed account is selected;
Plasma remembers the selection per widget. Every configured lookup verifies the
signed-in email before reading quotas. A missing or mismatched login shows an
error, not another account's readings or local transcript quota. If a directory
is shared with a CLI, logging that CLI out or switching it to a different account
makes that dropdown choice unavailable until its intended login is restored.

The old ring clears immediately when switching; selectors stay usable during
refreshes. A response for an outdated selection is discarded, then the latest
selection is fetched. Quota caches, pacing history, lookup failures, and Codex reset
observations are account-separated. Quotas are account-wide across computers;
API-equivalent costs below remain local provider totals, not per-account costs.

Tests: `python -m unittest discover -s tests`, plus the real Qt dropdown test:
`dbus-run-session -- env QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software /usr/lib/qt6/bin/qmltestrunner -input tests/qml`.

The title refreshes every five seconds with working/idle counts for main Pi,
Claude Code, and Codex CLI agents attached to Konsole, plus verified VPS main Pi
agents when enabled. Linux process ancestry
excludes subagents, headless agents, orphaned processes, and non-Konsole sessions.
Waiting for user input or permission counts as idle. A process missing live state is
excluded from the working/idle counts and reported in the bottom-right error area;
other agents still count without warning labels in the title. A failed lookup also
reports there and shows “agent counts unavailable” in the title rather than
invented or stale totals.

Local Pi activity uses the existing Pi Dashboard at `http://127.0.0.1:8040/api/sessions`,
not Intercom membership: a messaging disconnect must not erase a running agent.
When that endpoint forwards a VPS dashboard, configure the exact laptop origin in
`~/.config/ai-usage/agents.json` (or `$XDG_CONFIG_HOME/ai-usage/agents.json`):

```json
{"dashboard_origin":"<registered laptop-origin ID>","include_vps":true}
```

Relayed Pi rows are joined to local native `all-model/members` session-control
identities, validating local process ancestry and rejecting metadata older than
its process birth. VPS PIDs are never inspected in local `/proc`. The default
without this file remains a local dashboard and no remote source.

VPS counts use Communication Manager’s existing read-only session D-Bus
`GetState`, with no autostart, new SSH transport, or task execution. Only its
verified, live, interactive VPS rows count; IDs are machine-scoped, workers are
not counted independently, and an idle parent with an active worker is working.
An unavailable host is reported in the error area while the other host’s verified
counts remain usable; unknown states are not silently called idle. `source_counts`
reports the per-host breakdown (an unavailable local source is `null`, not zero).
This changes agent counts, not account quotas, API costs or token-log imports.
Streaming and compaction count as working; user-question tools count as idle.
Dashboard failures or missing live state remain explicit errors. Claude Code uses
its native `sessions/<pid>.json` presence files (including busy, idle, and waiting
states). The installer adds
metadata-only lifecycle hooks to `~/.codex/hooks.json`, preserving existing hooks
and backing up the original before changes. **Approve the new AI Usage command
in Codex `/hooks` and restart existing Codex sessions.** The hook stores only
PID, process start time, session ID, event name, and working/idle state in
`$XDG_CACHE_HOME/ai-usage/agents/codex` (normally `~/.cache/ai-usage/agents/codex`);
it never stores prompts or tool arguments. Codex must run locally in Konsole:
remote/daemon-owned hooks cannot identify the local terminal agent and produce
an explicit missing-state error. No model or provider settings are changed.

<img width="893" height="697" alt="image" src="https://github.com/user-attachments/assets/cf362d17-ac09-420f-bcfc-4d21e4a9bf6c" />

Codex's center number turns light cyan while a fresh reset announcement is active.
Every usage lookup is logged per provider (with the full error text) to
`~/.cache/ai-usage/lookup-log.jsonl` for 7 days; ongoing errors show the 24h failure count.

API-equivalent costs include native client logs and Pi session usage, grouped by
provider. Pi's recorded costs include cache warming and compaction; response/entry
IDs prevent forks and imported Claude copies from being counted twice. Codex's
external-import registry excludes replayed conversations from Codex usage entirely:
importing a transcript is not a new API call. Missing pricing or billing counters
appear in the bottom-right error area rather than as a zero-dollar estimate.
When only some costs are known, a trailing `+` marks the known subtotal; cost labels
never include “(partial)”.

Local weekly quota reset tracking starts after installation and records a reset when
usage drops and the weekly reset deadline advances by more than a minute. The widget
shows the interval between the two successful API readings, normally about ten minutes
apart, under “Last reset.” Sleep and failed requests widen that interval; resets with no observed usage
drop can be missed. In the saved history, “early” means the change was observed before the previous deadline;
“scheduled window” means the observation interval includes that deadline, so the cause
is still uncertain. The cause in parentheses comes from the banked reset-credit count: “banked
credit” when it dropped across the interval (a `/usage` redemption), “free reset” when it did
not and the change was early, “weekly rollover or free reset” when the scheduled deadline
fell inside the interval, and “cause unknown” when the banked count was unavailable.
Account-separated observations and reset events are saved in
`$XDG_DATA_HOME/ai-usage/codex-resets.json` (normally
`~/.local/share/ai-usage/codex-resets.json`) for later timing analysis. Cached readings
are excluded; no historical landing times are inferred from announcements.
