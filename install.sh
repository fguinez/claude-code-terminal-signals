#!/usr/bin/env bash
# Installer for claude-code-terminal-signals.
#
#   ./install.sh                       # install all four features
#   ./install.sh --no-color            # skip the per-session color wrapper (zsh)
#   ./install.sh --no-hooks            # skip the tab attention glyphs (hooks)
#   ./install.sh --no-statusline       # skip the powerline statusline
#   ./install.sh --no-command          # skip the claude-signals command
#   ./install.sh --replace-statusline  # take over a statusLine you already have
#   ./install.sh --dir PATH            # custom install dir (default: ~/.claude/terminal-signals)
#
# Idempotent: safe to re-run. It backs up settings.json before editing and only
# touches the entries it owns (hooks referencing term-*.sh, and a statusLine
# pointing at its own statusline.sh). peon-ping's Stop/Notification hooks are
# wrapped in term-done.sh so its done sound only plays on a real ✳. The command is
# a link in ~/.local/bin; anything already there with its name is kept.
set -euo pipefail

REPO_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
. "$REPO_DIR/lib/common.sh"

INSTALL_DIR="${HOME}/.claude/terminal-signals"
CLAUDE_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
SETTINGS="${CLAUDE_DIR}/settings.json"
ZSHRC="${ZDOTDIR:-$HOME}/.zshrc"
DO_HOOKS=1
DO_COLOR=1
DO_STATUSLINE=1
DO_COMMAND=1
REPLACE_STATUSLINE=0

while [ $# -gt 0 ]; do
  case "$1" in
    --no-hooks) DO_HOOKS=0 ;;
    --no-color) DO_COLOR=0 ;;
    --no-statusline) DO_STATUSLINE=0 ;;
    --no-command) DO_COMMAND=0 ;;
    --replace-statusline) REPLACE_STATUSLINE=1 ;;
    --dir) check_dir_arg "$@"; INSTALL_DIR="$2"; shift ;;
    -h|--help) sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
  shift
done

require_python "used to set the tab title and merge settings.json"

# Hooks run from whatever folder Claude is in, so only an absolute path works.
DIR_AS_GIVEN="$INSTALL_DIR"
INSTALL_DIR="$(absolute_path "$INSTALL_DIR")"
case "$INSTALL_DIR" in
  *[\"\$\`\\]*|*$'\n'*) die "The install dir can't contain quotes, \$, backticks, backslashes or newlines: $INSTALL_DIR" ;;
esac

refuse_source_dir
while IFS='|' read -r name signature; do
  target="$INSTALL_DIR/$name"
  if { [ -e "$target" ] || [ -L "$target" ]; } && ! is_ours "$target" "$signature"; then
    die "$target already exists and isn't from this project. Move it or pick another --dir; nothing was changed."
  fi
done <<< "$OWNED_FILES"
if [ "$DO_HOOKS" -eq 1 ] || [ "$DO_STATUSLINE" -eq 1 ]; then
  py "$REPO_DIR/lib/files.py" check "$SETTINGS"
fi

echo "→ Installing to: $INSTALL_DIR"
mkdir -p "$INSTALL_DIR"
cp "$REPO_DIR/hooks/term-title.sh" "$REPO_DIR/hooks/term-perm.sh" \
   "$REPO_DIR/hooks/term-busy.sh" "$REPO_DIR/hooks/term-agents.sh" \
   "$REPO_DIR/hooks/term-defer.sh" "$REPO_DIR/hooks/term-done.sh" "$INSTALL_DIR/"
cp "$REPO_DIR/shell/claude-session-color.zsh" "$INSTALL_DIR/"
cp "$REPO_DIR/statusline/statusline.sh" "$REPO_DIR/statusline/statusline-prs.py" \
   "$REPO_DIR/statusline/statusline-issue.py" "$REPO_DIR/statusline/statusline-repo.py" \
   "$INSTALL_DIR/"
cp "$REPO_DIR/bin/claude-signals.py" "$INSTALL_DIR/"
chmod +x "$INSTALL_DIR/term-title.sh" "$INSTALL_DIR/term-perm.sh" \
         "$INSTALL_DIR/term-busy.sh" "$INSTALL_DIR/term-agents.sh" \
         "$INSTALL_DIR/term-defer.sh" "$INSTALL_DIR/term-done.sh" \
         "$INSTALL_DIR/statusline.sh" "$INSTALL_DIR/claude-signals.py"

# One backup per run, taken before any feature edits settings.json.
if { [ "$DO_HOOKS" -eq 1 ] || [ "$DO_STATUSLINE" -eq 1 ]; } && [ -f "$SETTINGS" ]; then
  py "$REPO_DIR/lib/files.py" backup "$SETTINGS"
fi

# ---------------------------------------------------------------------------
# Feature 1 — tab attention glyphs (Claude Code hooks)
# ---------------------------------------------------------------------------
if [ "$DO_HOOKS" -eq 1 ]; then
  mkdir -p "$CLAUDE_DIR"
  INSTALL_DIR="$INSTALL_DIR" SETTINGS="$SETTINGS" py <<'PY'
import os, sys
sys.path.insert(0, os.environ['LIB_DIR'])
from files import load_settings, names, write_settings

d = os.environ['INSTALL_DIR']
settings = os.environ['SETTINGS']
title_cmd = 'sh "%s/term-title.sh" "✦"' % d   # ✦ for clarifying questions
perm_cmd  = 'sh "%s/term-perm.sh"' % d             # ✦ question / ✿ permission
busy_cmd  = 'sh "%s/term-busy.sh"' % d             # ⧗ turn ended, background work still running
agent_cmd = 'sh "%s/term-agents.sh"' % d           # tracks background subagents for term-busy.sh
done_cmd  = 'sh "%s/term-done.sh" ' % d            # prefix: runs a "finished" sound only on a real ✳

cfg = load_settings(settings)

hooks = cfg.setdefault('hooks', {})

def strip(event, needle):
    """Drop hook entries we own (by script name); keep everyone else's."""
    kept = []
    for g in hooks.get(event, []):
        g = dict(g)
        g['hooks'] = [h for h in g.get('hooks', []) if not names(h.get('command') or '', needle)]
        if g['hooks']:
            kept.append(g)
    if kept:
        hooks[event] = kept
    elif event in hooks:
        del hooks[event]

# Insert at the front so our glyph wins over other title-writing hooks (e.g. peon-ping).
strip('PreToolUse', 'term-title.sh')
hooks.setdefault('PreToolUse', []).insert(0, {
    'matcher': 'AskUserQuestion',
    'hooks': [{'type': 'command', 'command': title_cmd}],
})

strip('PermissionRequest', 'term-perm.sh')
hooks.setdefault('PermissionRequest', []).insert(0, {
    'hooks': [{'type': 'command', 'command': perm_cmd}],
})

strip('Stop', 'term-busy.sh')
hooks.setdefault('Stop', []).insert(0, {
    'hooks': [{'type': 'command', 'command': busy_cmd}],
})

# A subagent leaves no process behind, so its start/stop are recorded as markers.
for event in ('SubagentStart', 'SubagentStop'):
    strip(event, 'term-agents.sh')
    hooks.setdefault(event, []).insert(0, {
        'hooks': [{'type': 'command', 'command': agent_cmd}],
    })

# peon-ping plays its "done" sound on every Stop, even when the turn ended waiting
# on background work. Route it through term-done.sh so it only plays on a real ✳.
gated = 0
for event in ('Stop', 'Notification'):
    for g in hooks.get(event, []):
        for h in g.get('hooks', []):
            cmd = (h.get('command') or '').strip()
            if '/term-done.sh" ' in cmd:         # already gated, maybe from another --dir
                cmd = cmd.split('/term-done.sh" ', 1)[1]
            if cmd.endswith('peon.sh') and ' ' not in cmd:
                h['command'] = done_cmd + cmd
                h['timeout'] = max(int(h.get('timeout') or 0), 15)
                h['async'] = True   # a blocking Stop hook keeps status "busy" for the whole wait
                gated += 1

write_settings(settings, cfg)
print("✓ Registered hooks in %s" % settings)
if gated:
    print("✓ Gated %d peon-ping hook(s) behind term-done.sh" % gated)
PY
fi

# ---------------------------------------------------------------------------
# Feature 3 — powerline statusline
# ---------------------------------------------------------------------------
if [ "$DO_STATUSLINE" -eq 1 ]; then
  command -v jq >/dev/null 2>&1 || echo "! jq not found: the statusline needs it to read Claude's payload."
  mkdir -p "$CLAUDE_DIR"
  INSTALL_DIR="$INSTALL_DIR" DIR_AS_GIVEN="$DIR_AS_GIVEN" SETTINGS="$SETTINGS" REPLACE="$REPLACE_STATUSLINE" py <<'PY'
import os, sys
sys.path.insert(0, os.environ['LIB_DIR'])
from files import load_settings, names, write_settings

d = os.environ['INSTALL_DIR']
settings = os.environ['SETTINGS']
script = '%s/statusline.sh' % d

cfg = load_settings(settings)

current = (cfg.get('statusLine') or {}).get('command') or ''
# Installs from before --dir was made absolute registered the path as typed.
as_given = 'bash "%s/statusline.sh"' % os.environ['DIR_AS_GIVEN']
ours = script in current or current == as_given
if current and not ours and os.environ['REPLACE'] != '1':
    print("! Kept your existing statusLine (%s). Re-run with --replace-statusline to switch." % current)
    sys.exit(0)

cfg['statusLine'] = {'type': 'command', 'command': 'bash "%s"' % script}
write_settings(settings, cfg)
print("✓ Set statusLine in %s" % settings)
PY
fi

# ---------------------------------------------------------------------------
# Feature 2 — unique bar color per session (zsh wrapper)
# ---------------------------------------------------------------------------
if [ "$DO_COLOR" -eq 1 ]; then
  SRC_LINE="source \"$INSTALL_DIR/claude-session-color.zsh\""
  MARKER="# claude-code-terminal-signals (color)"
  if [ -f "$ZSHRC" ] && grep -qF "$MARKER" "$ZSHRC"; then
    # Repoint an older line: another --dir, or a relative path.
    py - "$ZSHRC" "$MARKER" "$SRC_LINE" <<'PY'
import os, sys
sys.path.insert(0, os.environ['LIB_DIR'])
from files import backup, write

path = sys.argv[1]
marker, src = (os.fsencode(a) for a in sys.argv[2:])
with open(path, 'rb') as f:
    lines = f.read().split(b'\n')
changed = False
for i, line in enumerate(lines[:-1]):
    nxt = lines[i + 1]
    if (line.strip() == marker and nxt != src
            and nxt.startswith(b'source ') and b'claude-session-color.zsh' in nxt):
        lines[i + 1] = src
        changed = True
if changed:
    backup(path)
    write(path, b'\n'.join(lines))
    print("✓ Updated the color wrapper path in %s" % path)
elif not any(b'claude-session-color.zsh' in ln and not ln.lstrip().startswith(b'#') for ln in lines):
    print("! %s has our marker but doesn't source the color wrapper. "
          "Delete the '%s' line and re-run to add it." % (path, sys.argv[2]))
else:
    print("✓ Color wrapper already sourced in %s" % path)
PY
  else
    {
      printf '\n%s\n' "$MARKER"
      printf '%s\n' "$SRC_LINE"
    } >> "$ZSHRC" || die "Couldn't write $ZSHRC."   # bash 3.2 ignores set -e here
    echo "✓ Added color wrapper to $ZSHRC"
  fi
fi

# ---------------------------------------------------------------------------
# Feature 4 — claude-signals command
# ---------------------------------------------------------------------------
if [ "$DO_COMMAND" -eq 1 ]; then
  board="$INSTALL_DIR/claude-signals.py"
  if is_our_link; then
    echo "✓ Command already linked at $COMMAND_LINK"
  elif [ -e "$COMMAND_LINK" ] || [ -L "$COMMAND_LINK" ]; then
    echo "! Kept $COMMAND_LINK: it isn't the link this installer makes for $INSTALL_DIR."
    echo "  Move it and re-run to add the command, or run it as: \"$board\""
    DO_COMMAND=0
  elif mkdir -p "${COMMAND_LINK%/*}" && ln -s "$board" "$COMMAND_LINK"; then
    echo "✓ Linked the command at $COMMAND_LINK"
  else
    echo "! Couldn't create $COMMAND_LINK. The command still runs as: \"$board\""
    DO_COMMAND=0
  fi
fi

echo
echo "Done. Next steps:"
if [ "$DO_HOOKS" -eq 1 ] || [ "$DO_STATUSLINE" -eq 1 ]; then
  echo "  • Restart Claude Code (or start a new session) so the new hooks and statusline load."
fi
if [ "$DO_COLOR" -eq 1 ]; then
  echo "  • Run 'source ~/.zshrc' (or open a new terminal) to enable per-session colors."
fi
if [ "$DO_COMMAND" -eq 1 ]; then
  echo "  • Run 'claude-signals' to list your sessions, or 'claude-signals --watch' to keep them in view."
  case ":$PATH:" in
    *":${COMMAND_LINK%/*}:"*) ;;
    *) echo "    ${COMMAND_LINK%/*} isn't in your PATH: add it, or the command won't be found." ;;
  esac
fi
if [ "$DO_HOOKS" -eq 1 ]; then
  echo "  • Cursor / VS Code integrated terminal? Its tabs don't show OSC titles by"
  echo "    default — add this to your editor settings.json so the glyphs appear:"
  echo '        "terminal.integrated.tabs.title": "${sequence}"'
fi
