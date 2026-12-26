# claude-code-terminal-signals

Tell your [Claude Code](https://claude.com/claude-code) sessions apart at a glance — straight from the terminal tab bar.

Four small, independent features:

1. **Attention glyphs** — a glyph prefix tells you what each session wants from you, alongside the **conversation name** (not the folder):
   - `✦ <name>` — Claude is asking a clarifying question (`AskUserQuestion`)
   - `✿ <name>` — Claude is waiting for you to approve a tool/permission
   - `⧗ <name>` — Claude finished replying but left work running in the background (a shell or a subagent), so it isn't your turn yet (replaces the native `✳`)
   - `◎ <name>` — Claude is finished, but a shell nothing is waiting on is still running (a dev server, a forgotten `sleep`): one left behind by a subagent that already ended, or one Claude started in an earlier turn; kill it from `/tasks` when you're done with it (check first: a long build from an earlier turn also lands here, and Claude still wakes when it finishes)

   The same check gates "finished" sounds: with [peon-ping](https://github.com/PeonPing/peon-ping), the done sound plays only when the tab really reads `✳`. See [Sound hooks](#sound-hooks).
2. **Unique bar color per session** — every new interactive `claude` session opens with a different `/color`, so tabs are visually distinct at a glance.
3. **Powerline statusline**: one bar under the prompt with the model, folder, git branch, the PRs and the Linear issue, incident.io incident, Jira issue or Trello card the session is working on, how many other sessions are blocked on you, plan usage, and context and prompt-cache health. See [Statusline](#statusline).
4. **`claude-signals` command**: lists every live session on the machine, the ones waiting for you first, for when the tab is hidden or on another desktop. See [Listing your sessions](#listing-your-sessions).

## Demo

![Six Claude Code terminal tabs, each in a different session color, each prefixed by a state glyph: ⠋ working, ✳ finished, ⧗ background work still running, ◎ only orphaned shells left running, ✦ clarifying question, ✿ permission prompt — with the conversation name as the label](docs/tab-states.svg)

*Two sessions need you (`✦`, `✿`) and four don't (`⠋`, `✳`, `⧗`, `◎`) — and each is a different color. You can tell which is which without opening any of them.*

> Mockup illustrating the states. To drop in a real recording, save a GIF/PNG to `docs/` and point this `![...]()` at it.

### Tab states at a glance

By default, Claude Code already labels the tab with the conversation's AI-generated title and animates a working/idle indicator — so you can tell sessions apart by *what they're about*, not just by folder. This repo adds the two states where Claude is **blocked on you**, plus two where the native indicator would mislead you:

| Prefix | State | Source |
| --- | --- | --- |
| `⠋` — moving braille dot (animated) | Working / generating | Claude Code (built-in) |
| `✳` | Finished — idle, waiting for your next message | Claude Code (built-in) |
| `⧗` | Finished replying, but background work is still running | **this repo** |
| `◎` | Finished; only orphaned shells (from finished subagents or earlier turns) are still running | **this repo** |
| `✦` | Asking a clarifying question (`AskUserQuestion`) | **this repo** |
| `✿` | Waiting for you to approve a permission | **this repo** |

All six show alongside the **conversation name**. `✦` and `✿` are emitted as an **OSC 0** title escape returned from a hook (`{"terminalSequence":"]0;…"}`). They fire mid-turn, while Claude is blocked on you and not retitling, so the glyph sticks.

`⧗` and `◎` can't work that way. They fire on `Stop`, and Claude Code writes its own `✳` title *after* it processes hook output — so a title returned from a `Stop` hook is emitted and then immediately overwritten. Instead `term-busy.sh` writes nothing to stdout and hands off to `term-defer.sh`, a detached helper that waits for Claude to report the turn finished (its `status` in `<config>/sessions/<pid>.json` stops reading `busy`, ~120 ms after the hook runs), lets the native title land, and only then writes the glyph to the tty that owns the tab. That wait doubles as the check for whether the `⧗` is still warranted — the same `status` says whether a background shell is running. If the turn has resumed by then it writes nothing, so a stale `⧗` can never sit on a working session.

The working (moving dot) and finished (`✳`) indicators are Claude Code's built-in tab status, set through its **own** title mechanism (process-level / OSC 2) — a different path than the hook's, which is why they coexist, and why a hook glyph gives way as soon as Claude writes its next native title. Those native glyphs aren't officially documented and may vary by version/terminal; they're listed here only so the full vocabulary lives in one place. The per-session color (feature 2) is independent of all of these.

---

## Why

When you run several Claude Code sessions in split terminals/tabs, they all look the same and you can't tell which one is blocked on your input. Claude's native tab title shows the conversation name + a working spinner — but the moment a session asks a question or requests permission, there was no at-a-glance cue, and some title hooks would even fall back to showing the *folder* name. This fixes both: a clear glyph when a session needs you, with its real conversation name, plus a distinct color per session.

The `✳` "finished" mark has the mirror problem — it appears the moment Claude stops writing, including when Claude ended the turn on purpose to wait on background work: a shell (`gh run watch`, a test suite, a deploy tail) or a subagent. The session isn't done and will wake itself up when that work finishes, so the tab is calling you over for nothing. `⧗` says "still working, don't bother".

---

## Requirements

- **Claude Code** v2.1.141+ (`claude` CLI) — the attention glyphs rely on the `terminalSequence` hook output, which older versions don't emit.
- **python3** — used by the hooks (JSON parsing, process scan), the statusline helpers, the `claude-signals` command, and the installer and uninstaller. The 3.9 that ships with macOS's developer tools is enough.
- **zsh** — required only for the per-session color feature. The attention-glyph hooks are shell-agnostic.
- **jq**, a [Nerd Font](https://www.nerdfonts.com/) and a truecolor terminal, for the statusline only.
- macOS or Linux. (The glyphs use OSC title escapes supported by standalone terminals like iTerm2, Terminal.app, Ghostty, Warp, etc. The VS Code / Cursor integrated terminal needs one extra setting — see [Cursor / VS Code integrated terminal](#cursor--vs-code-integrated-terminal).)

---

## Install

```sh
git clone https://github.com/fguinez/claude-code-terminal-signals.git
cd claude-code-terminal-signals
./install.sh
```

Then:
- Restart Claude Code (or start a new session) so the hooks load.
- `source ~/.zshrc` (or open a new terminal) to enable per-session colors.

Options:

```sh
./install.sh --no-color            # skip the per-session color wrapper
./install.sh --no-hooks            # skip the attention glyphs (hooks)
./install.sh --no-statusline       # skip the statusline
./install.sh --no-command          # skip the claude-signals command
./install.sh --replace-statusline  # take over a statusLine you already have
./install.sh --dir PATH            # custom install dir (default: ~/.claude/terminal-signals)
```

The installer is **idempotent** and **non-destructive**: it backs up `settings.json` before editing and only touches the hook entries it owns (anything referencing `term-title.sh` / `term-perm.sh` / `term-busy.sh` / `term-agents.sh`), so it won't disturb other hooks you have. The one exception is [peon-ping](https://github.com/PeonPing/peon-ping): its `Stop` and `Notification` hooks are wrapped in `term-done.sh` (see [Sound hooks](#sound-hooks)), and `uninstall.sh` unwraps them. It also leaves an existing `statusLine` alone unless you pass `--replace-statusline`. A relative `--dir` is turned into an absolute path, and the install stops if that folder already has a file of yours with one of its names (your own `statusline.sh`, say). The `claude-signals` command is a link in `~/.local/bin`; if something with that name is already there, it is kept and the installer tells you.

### Cursor / VS Code integrated terminal

The integrated terminal in Cursor / VS Code does **not** show OSC titles out of the box. Add this to your Cursor/VS Code `settings.json` so the tab picks up the glyph:

```json
"terminal.integrated.tabs.title": "${sequence}"
```

(Not needed for standalone terminals like Ghostty, iTerm2, Terminal.app or Warp — they honor OSC titles natively.)

### Manual install

If you'd rather wire it up yourself:

1. Copy everything in `hooks/` somewhere (keep the files **together** — `term-perm.sh` and `term-busy.sh` call `term-title.sh` from their own directory). Make them executable.
2. Add these entries to `~/.claude/settings.json` (merge into existing `hooks`):

   ```json
   {
     "hooks": {
       "PreToolUse": [
         { "matcher": "AskUserQuestion",
           "hooks": [{ "type": "command", "command": "sh \"/ABS/PATH/term-title.sh\" \"✦\"" }] }
       ],
       "PermissionRequest": [
         { "hooks": [{ "type": "command", "command": "sh \"/ABS/PATH/term-perm.sh\"" }] }
       ],
       "Stop": [
         { "hooks": [{ "type": "command", "command": "sh \"/ABS/PATH/term-busy.sh\"" }] }
       ],
       "SubagentStart": [
         { "hooks": [{ "type": "command", "command": "sh \"/ABS/PATH/term-agents.sh\"" }] }
       ],
       "SubagentStop": [
         { "hooks": [{ "type": "command", "command": "sh \"/ABS/PATH/term-agents.sh\"" }] }
       ]
     }
   }
   ```
3. Optionally, prefix any "finished" sound hook on `Stop` / `Notification` with `term-done.sh`, keeping it `async` with a `timeout` of at least 15 (see [Sound hooks](#sound-hooks)):

   ```json
   { "type": "command", "command": "sh \"/ABS/PATH/term-done.sh\" /path/to/peon.sh", "timeout": 15, "async": true }
   ```
4. For colors, source the wrapper from `~/.zshrc`:

   ```zsh
   source "/ABS/PATH/shell/claude-session-color.zsh"
   ```
5. For the statusline, copy the four files in `statusline/` and `bin/claude-signals.py` into one folder (`statusline.sh` calls the `.py` files from its own directory) and add:

   ```json
   { "statusLine": { "type": "command", "command": "bash \"/ABS/PATH/statusline.sh\"" } }
   ```
6. For the `claude-signals` command, link `bin/claude-signals.py` from a folder in your `PATH`:

   ```sh
   ln -s "/ABS/PATH/claude-signals.py" ~/.local/bin/claude-signals
   ```

---

## Listing your sessions

A glyph only helps while you can see the tab. `claude-signals` lists the live sessions from any terminal:

```
$ claude-signals
  STATE             FOR  NAME                        FOLDER
✿ needs approval    12m  Fix login redirect          ~/code/acme-web
✦ has a question     3m  Plan the billing migration  ~/code/billing
✳ your turn       2h45m  Update the API docs         ~/code/acme-api
⧗ background         1m  Watch the release pipeline  ~/code/acme-web
⠋ working           40s  Add dark mode               ~/code/design-kit
```

```sh
claude-signals              # print the list once
claude-signals --watch      # keep it on screen, refreshed every 2 seconds (--watch 10 for 10); Ctrl-C quits
claude-signals --json       # the same data for scripts
```

- **Order:** blocked on you, finished, unknown, background work, working. Within each, the longest wait goes first.
- **States** come from `status` in Claude Code's own session files (`<config>/sessions/<pid>.json`), so unlike the tab it can't tell orphaned shells (`◎`) from other background work, and a background subagent isn't noticed. A status it doesn't know, or a file it can't read, shows as `unknown`, and a time it can't tell as `-`.
- **Dead sessions** are left out: the process must exist, and it can't have started after its file was last written, which would mean the pid was reused.
- **One config dir at a time:** `CLAUDE_CONFIG_DIR`, else `~/.claude`. Sessions in containers or on other machines sharing that folder can't be checked: they may be missing, or listed when they are gone if a local process has the same pid.
- **Narrow terminals** get two lines per session. Colors need a terminal and are off with `NO_COLOR`.
- **Control characters** in names and folders are removed or shown as `�`. `--json` keeps the exact values, escaped, so take care when printing them with something like `jq -r`.

`--json` prints an array of objects with `pid`, `state` (`waiting`, `idle`, `unknown`, `shell` or `busy`), `status` (as Claude Code wrote it), `waitingFor`, `forSeconds`, `name` and `cwd`. Everything but `pid` and `state` can be `null`.

> Those session files aren't documented and may change. The supported way to read session state is [`claude agents --json`](https://code.claude.com/docs/en/agent-view#list-sessions-as-json); this command reads the files because that output doesn't say how long a session has been in its state, nor tell background shells apart.

---

## How it works

### Attention glyphs

Claude Code lets a hook return a `terminalSequence` that it writes to the terminal. On the three events worth flagging:

- **`AskUserQuestion` (PreToolUse)** → `term-title.sh` emits `✦ <name>`.
- **`PermissionRequest`** → `term-perm.sh` picks the glyph (`✦` for an `AskUserQuestion`, `✿` for a real permission prompt) and hands off to `term-title.sh`.
- **`Stop`** → `term-busy.sh` (through `term-defer.sh`) writes `⧗ <name>`, or `◎ <name>` when the only work left is orphaned shells, but **only** if background work is still running (see below). Otherwise it stays silent, so Claude's native `✳` stands.

`<name>` is resolved the same way Claude names the tab natively, in priority order:

1. A manual `/rename` (stored in `<config>/sessions/<pid>.json`).
2. The AI-generated conversation title (`{"type":"ai-title",...}` entries in the session transcript), located via `transcript_path` or by `session_id`.
3. The working directory's folder name (last-resort fallback). If the payload carries neither `cwd` nor `workspace_roots`, `$CLAUDE_TITLE` is used, then the folder the hook runs in.

This is the key fix over a naive title hook: questions/permissions show the **conversation name**, not the folder.

### Detecting leftover background work

Two kinds of work can outlive a turn, and each needs its own detection.

#### Background shells

Claude Code answers this one itself. The session state file it keeps at `<config>/sessions/<pid>.json` carries a `status` field whose values are `busy` (a turn is running), `shell`, `idle` and `waiting` — and it reads **`shell`** for exactly as long as a background bash task is alive. That field only flips *after* the `Stop` hook returns, which is fine: `term-defer.sh` is already waiting for the turn to settle before it writes, so it reads the settled value and decides there.

The process table is scanned too, as a fallback for when that file can't be read. Claude Code runs **every** `Bash` tool call as a direct child of the `claude` process, wrapped in a recognizable preamble:

```
/bin/zsh -c source ~/.claude/shell-snapshots/snapshot-….sh && … &&
  eval '<your command>' < /dev/null && pwd -P >| /tmp/claude-<hash>-cwd
```

(The `< /dev/null` is missing when the command has a heredoc, so it isn't relied on.) A background call is just one of those still alive when the turn ends. So the hook walks up its own parent chain to find the owning `claude`, lists that process's direct children, and counts the ones carrying the preamble. Two filters keep it honest:

- **By signature** — `claude` also parents MCP servers, `caffeinate`, and git helpers. None of them carry the shell-snapshot preamble, so none of them count.
- **By ancestry** — the hook itself runs inside one of those very shells. Every pid on the walk up is excluded, so a session never sees itself as busy.

The walk needs to recognize the owning `claude`, and its `argv` is not dependable — a wrapper function can change it, and on a case-insensitive filesystem `CLAUDE` starts Claude Code just as well. So an ancestor is identified by the state file it keeps (matched on `sessionId`), and only failing that by name, case-insensitively.

Both layers fail quiet: if the process layout changes *and* the state file can't be read, nothing is written and you get today's behaviour (native `✳`).

#### Orphaned shells

A subagent can start a background shell and finish without stopping it, and Claude itself can start one (a dev server) and move on to other turns. Nothing is waiting on that shell, but `status` keeps reading `shell` until it exits, which for a dev server is never, so the tab would sit on `⧗` for good. When `status` reads `shell` and no subagent is alive (which needs the [`term-agents.sh`](#background-subagents) hooks; without them a running subagent's shells can read as orphaned), `term-defer.sh` works out who started each live tool shell:

- the command a shell runs is the `eval '<command>'` part of its `argv`, unquoted with `shlex`;
- every transcript records its Bash calls, so each subagent transcript (`<projects>/<session_id>/subagents/agent-<agent_id>.jsonl`) lists the commands that agent left running in the background, and the main transcript lists every command the main agent ran (including ones moved to the background later), timestamped, alongside the prompts you typed (entries whose `origin.kind` is `human`; task notifications, subagent hand-backs and compaction summaries don't count, and neither does a message queued mid-turn, which errs toward `⧗`). In both, a command counts as background whether it asked for `run_in_background` or was moved there later (auto-backgrounded, Ctrl+B).

If every live shell matches either a command from a subagent that has finished or a background command the main agent started before your latest prompt, and none matches a command the main agent ran in the current turn, the tab gets `◎` instead of `⧗`. A shell started this turn keeps `⧗`: Claude most likely ended the turn to wait on it. Anything that can't be attributed counts as real work, so the fallback is still `⧗`. The done sound stays off either way, since `term-done.sh` skips while `status` reads `shell`.

When an orphaned shell does exit, Claude Code wakes the agent that started it to wrap up, so `◎` can turn into a short `⧗` before the final `✳`.

#### Background subagents

A subagent runs *inside* the `claude` process and spawns no child of its own, so the scan above can't see it. `term-agents.sh` records them instead, on the two events Claude fires around every subagent:

- **`SubagentStart`** → create `<claude config dir>/terminal-signals/agents/<session_id>/<agent_id>`
- **`SubagentStop`** → delete it

Both payloads carry the **main** session's `session_id` — not the subagent's — plus a stable `agent_id`. That's what makes the pairing exact and lets the main `Stop` hook of the same session find the markers. Foreground subagents get a marker too and clear it before the turn ends, so by the time `Stop` runs only background ones are left.

A marker is state, and state drifts: an interrupt or a crash could leave one behind, and a `⧗` that never clears is worse than the `✳` it replaced. So a marker only counts while its subagent still looks alive. Every subagent keeps its own transcript at `<projects>/<session_id>/subagents/agent-<agent_id>.jsonl` and appends to it while it works, so:

- transcript quiet for **15 min** → treat the agent as gone (marker kept until it is 4 h old, in case it wakes up);
- no transcript found at all → the marker expires after **4 h**.

A marker that no longer counts is deleted once it is 4 h old.

Both timeouts fail toward the native `✳`, never toward a stuck `⧗`. To wipe the slate by hand: `rm -rf ~/.claude/terminal-signals/agents`.

### Sound hooks

Sound hooks such as [peon-ping](https://github.com/PeonPing/peon-ping) play their "done" sound on every `Stop`, so a session that works through several background shells or subagents chimes once per turn while it isn't actually finished. `term-done.sh` wraps such a hook and runs it only when the tab will read `✳`:

```
sh "/ABS/PATH/term-done.sh" <your hook command>
```

It applies the same two checks as `⧗`: it waits for the session `status` to settle, skips the hook while it reads `shell`, and skips it while a subagent marker is alive. Only `Stop` and the `idle_prompt` notification (which peon-ping also maps to its done sound) are gated; every other event, and any session whose state file can't be found, goes straight through. The hook payload is forwarded on stdin, so the wrapped hook sees exactly what it would have. Keep the entry `async`: the wait for `status` costs the turn nothing that way. That wait is shared with `term-defer.sh`: `TERM_DEFER_WAIT` (default 6 s) bounds how long either waits for the turn to stop reading `busy`, and `TERM_DEFER_CUSHION` (default 0.4 s) is the pause after that for the native title to land.

When the background work finishes, Claude Code picks the session back up, and the turn that really ends it plays the sound.

### Unique bar color per session

`shell/claude-session-color.zsh` defines a `claude()` wrapper. On an **interactive** launch it:

- reaps lock dirs under `~/.claude/session-colors/` whose owning PID is dead,
- picks a random color with no live lock (palette: `red blue green yellow purple orange pink cyan`), takes an atomic `mkdir` lock,
- launches the real binary with `claude "/color <color>"` (Claude auto-runs the slash command on startup), and releases the lock on exit.

It passes straight through (no color) when headless (`-p`/`--print`), when there's no TTY, when the session won't run in this terminal (`--bg`, `--cloud`, `--remote`, `--desktop`, `--teleport`, `--environment`), or when you already gave your own prompt — so it never clobbers your input. The value of an option isn't a prompt, so `claude --model opus` and `claude --resume <id>` do get a color; an option the wrapper doesn't know makes its value look like a prompt, and the session opens without one. If all 8 colors are taken, it repeats one at random.

> Note: `/color` is in-memory only (Claude doesn't persist it to disk), so the color is reassigned on each launch. There's no `--color` flag; the slash-command-on-startup trick is the supported path.

### Statusline

`statusline/statusline.sh` draws one powerline bar in the [catppuccin frappé](https://github.com/catppuccin/catppuccin) palette, as rounded pills grouped by hue. The session's own context sits on the left and its budgets on the right:

| Pill | Shows |
| --- | --- |
| mauve | Model and effort: `Opus 5.5 (high)` |
| peach | The repo the session works in (see below), else the last three folders of the working directory, capped at 31 characters |
| yellow | That repo's branch, `*` when dirty, `⇡ n` / `⇣ n` ahead/behind its upstream |
| blue | PRs this session created or acted on, as clickable [OSC 8](https://gist.github.com/egmontkob/eb114294efbcd5adb1944c9f3cb5feda) links |
| sapphire | The issue, incident or card this session is about (Linear, incident.io, Jira, Trello), also a link (opt-in, see below) |
| red | `✦ 2 waiting`: how many **other** sessions are blocked on you; hidden when there are none (see below) |
| greens | Time left and % used of the 5-hour and weekly windows, plus the Fable weekly bucket while a Fable model is selected |
| maroon | Context used against the auto-compact window (`!` past 200k tokens; see below), then prompt-cache health: hit ratio while warm, the tokens the next turn re-sends once it is cold |

**Context.** The window is `CLAUDE_CODE_AUTO_COMPACT_WINDOW` if set, else `autoCompactWindow` in `settings.json`, else the model's full `context_window_size` from the payload.

**Repo.** A session started in a multi-root workspace folder reaches its repos by path (`git -C`, `cd`, edits, worktrees), so the working directory's repo is usually the wrong one. `statusline-repo.py` scores every repo the session touches, writes more than reads, and lets older scores decay, so a one-off lookup elsewhere doesn't take the pill but moving to another repo does. It follows shell variables (`WT=...; git -C "$WT"`) and names a linked worktree after its main repo. Until the session touches a repo, the working directory's repo is shown. If your workspace folder lives inside a repo whose branch you don't want on the bar, set `CLAUDE_STATUSLINE_REPO_FALLBACK=root` in the `env` block of `settings.json`: the working directory's repo is then shown only when the directory is that repo's root.

**PRs.** `statusline-prs.py` only counts PRs reached through a `gh pr` / `gh api` command or that command's output, so PRs merely quoted in a doc don't show up. Listing a repo's PRs through `gh api` doesn't count either; opening one does. It reads the transcript from where the previous run stopped, so a long session is scanned once. The last 3 are shown (`CLAUDE_STATUSLINE_PR_LIMIT`).

**Issues.** `statusline-issue.py` scores every issue key it finds by where it appears: your first prompt, skill arguments and writes to the tracker (through its MCP tools) weigh most, the model's own prose least. Text the harness injects (memory, skill bodies, subagent reports) doesn't count, and neither do placeholder numbers like `-123` or `-1234`. The current branch name adds weight too. The top score across all trackers wins once it clears a threshold, so a session working an incident and its Linear follow-up shows only whichever it is more about. Every tracker is off until you set its variables, for example in the `env` block of `settings.json`:

```json
{
  "env": {
    "CLAUDE_STATUSLINE_LINEAR_WORKSPACE": "acme",
    "CLAUDE_STATUSLINE_LINEAR_TEAMS": "ENG OPS DES",
    "CLAUDE_STATUSLINE_INCIDENT_IO_ORG": "acme"
  }
}
```

| Tracker | Variables | Matches | Links to |
| --- | --- | --- | --- |
| Linear | `CLAUDE_STATUSLINE_LINEAR_WORKSPACE`, the slug in `linear.app/<slug>/…`, and `CLAUDE_STATUSLINE_LINEAR_TEAMS`, your team keys | `ENG-42` | `linear.app/<slug>/issue/ENG-42` |
| incident.io | `CLAUDE_STATUSLINE_INCIDENT_IO_ORG`, the slug in `app.incident.io/<slug>/…` | `INC-42` and `app.incident.io/<slug>/incidents/42` links | `app.incident.io/<slug>/incidents/42` |
| Jira | `CLAUDE_STATUSLINE_JIRA_SITE` (`acme.atlassian.net`, or your server's host) and `CLAUDE_STATUSLINE_JIRA_PROJECTS`, your project keys | `PROJ-42` | `<site>/browse/PROJ-42` |
| Trello | `CLAUDE_STATUSLINE_TRELLO=1` | `trello.com/c/<id>` card links, shown by their 8-character id | `trello.com/c/<id>` |

The team and project keys are required: only keys with those prefixes match, so `UTF-8` or `SHA-256` aren't taken for issues. Keep the Linear and Jira lists apart; a key both claim goes to Linear.

**Other sessions.** The red pill counts the sessions stopped at a question or an approval (`needs you`, `needs approval` and `has a question` in [`claude-signals`](#listing-your-sessions), which tells you which ones they are). Finished ones (`✳`) don't count, or the pill would hardly ever go away. Dead sessions and the bar's own are left out, and files that can't be read or understood are ignored. Claude Code redraws the bar when something happens in its own session, so while that one is idle the number stays as it was. To keep it current, add [`refreshInterval`](https://code.claude.com/docs/en/statusline#manually-configure-a-status-line) to the `statusLine` entry in `settings.json`; it runs the whole bar again every that many seconds, and re-running `install.sh` removes it. Set `CLAUDE_STATUSLINE_WAITING=0` in the `env` block to turn the pill off.

**Plan usage.** `rate_limits` is missing from the payload before the first API response, so the last values seen are cached and shown until fresh ones arrive. A window is dropped once its reset time passes. The Fable bucket never reaches the payload at all; it is read from Claude Code's own cache in `~/.claude.json` and hidden once that copy is more than 6 hours old.

**Fitting the width.** Claude Code passes the terminal width as `$COLUMNS`. When the bar doesn't fit, it is redrawn at up to 15 levels of compaction, each keeping the previous ones' savings: PR repo names go first, then folders, coarser day counts, abbreviated effort, a capped branch name, fewer PRs, merged pills, and finally whole segments. Among those, a repo name outlasts the PR links, which outlast a plain path; the count of waiting sessions loses its word first but goes last. `CLAUDE_STATUSLINE_MARGIN` (default 4) sets the columns kept free.

Caches live in `~/.claude/statusline-cache/` (or under `$CLAUDE_CONFIG_DIR`); a session's cache is pruned after a month untouched.

**Tests.** `python3 -m unittest discover -s tests` covers the PR and repo detection and the bar's width. It needs only `git`, `jq` and Python 3.9+. CI runs it on Linux and macOS, next to `shellcheck` and `bash -n`.

---

## Uninstall

```sh
./uninstall.sh            # remove hooks, statusline, color wrapper + command (keeps installed files)
./uninstall.sh --purge    # also delete the installed files and their state
./uninstall.sh --dir PATH # if you installed with --dir
```

- Pass the same `--dir` you installed with: the statusline entry and `--purge` are matched against that folder. Installs made with a relative `--dir` by an older version are recognized too; run it from the folder you installed from so `--purge` finds the files.
- `--purge` only deletes files it recognizes as this project's, plus the subagent markers (`<config dir>/terminal-signals/agents`) and color locks (`~/.claude/session-colors`). Anything else in the install dir stays, and the folder is removed only if it ends up empty. If a hook, `statusLine` or `.zshrc` line you wrote by hand still uses the files, it lists them and deletes nothing. It only sees lines that spell out the folder and the file name, not globs or your own variables.
- The `claude-signals` link in `~/.local/bin` is removed only if it points to the install dir. A file or another link with that name stays, and so does the folder.
- If you installed into several config dirs (`CLAUDE_CONFIG_DIR`), run `uninstall.sh` for each one before using `--purge`; it can't find the others by itself.
- peon-ping hooks get their original command back, but keep the `async` and the 15 s minimum `timeout` the installer gave them.
- If `settings.json` isn't valid JSON, it stops with an error before changing anything. Fix the file and run it again.
- `settings.json` and `.zshrc` are backed up next to the original (`.bak.<timestamp>`) before being edited.

---

## Customizing

- **Glyphs:** edit the `✦`/`✿` characters in `term-perm.sh` (and the `"✦"` argument in your `settings.json` `PreToolUse` entry). Any single grapheme works. For `⧗`, either edit the default in `term-busy.sh` or set `TERM_BUSY_GLYPH` in its `settings.json` entry: `env TERM_BUSY_GLYPH=⏳ sh "/ABS/PATH/term-busy.sh"`. `◎` works the same way through `TERM_ORPHAN_GLYPH`.
- **Debugging the `Stop` hook:** it's invisible by design when there's nothing to report. `touch ~/.claude/terminal-signals.debug` and every turn end appends what it saw — owning pid, live shell pids, live agent ids — to `~/.claude/terminal-signals.log`, plus the deferred writer's decision (`defer owner=… status=… agents=… shells=… orphans=… wrote=…`) and a `done run|skip …` line from `term-done.sh`. Delete the marker to stop.
- **Subagent liveness timeouts:** `LIVENESS` (15 min of transcript silence) and `TTL` (4 h), set in both `term-busy.sh` and `term-done.sh`; change them together. Raise `LIVENESS` if you run agents that sit in single long tool calls and you'd rather keep the `⧗`.
- **Color palette / count:** edit the `colors=(...)` array in `claude-session-color.zsh`. Only the colors Claude's `/color` accepts are valid: `red, blue, green, yellow, purple, orange, pink, cyan, default` (`magenta` is **not** valid).
- **Title length:** the hook caps the name at 60 chars; tweak in `term-title.sh`.
- **Statusline colors and segments:** the palette is the `R;G;B` block at the top of `statusline.sh`. Each segment is one `add_seg` call in `compose()`, and the compaction order is the comment above `FIT_MAX_LEVEL`.

---

## Compatibility notes

- The color wrapper is **zsh-only**. Bash users would need to port the `claude()` function (the lock logic is portable; the array/glob syntax is zsh-specific).
- Plays nicely alongside [peon-ping](https://github.com/PeonPing/peon-ping) (sounds + working/ready status). The installer front-loads its hook entries so the attention glyph wins over other title-writing hooks for those events, and gates peon-ping's done sound behind `term-done.sh`. Only a plain `…/peon.sh` command is wrapped; wrap anything else by hand.

## License

MIT — see [LICENSE](LICENSE).
