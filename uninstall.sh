#!/usr/bin/env bash
# Uninstaller for claude-code-terminal-signals.
#   ./uninstall.sh            # remove hooks, statusline, color wrapper + command, keep installed files
#   ./uninstall.sh --purge    # also delete the files the installer placed and their state
#   ./uninstall.sh --dir PATH # if you installed with --dir
#
# --purge never deletes a file it doesn't recognize: anything else in the install
# dir stays, and so does the dir itself if it isn't empty afterwards.
set -euo pipefail

REPO_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
. "$REPO_DIR/lib/common.sh"

INSTALL_DIR="${HOME}/.claude/terminal-signals"
CLAUDE_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
SETTINGS="${CLAUDE_DIR}/settings.json"
ZSHRC="${ZDOTDIR:-$HOME}/.zshrc"
PURGE=0

while [ $# -gt 0 ]; do
  case "$1" in
    --dir) check_dir_arg "$@"; INSTALL_DIR="$2"; shift ;;
    --purge) PURGE=1 ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
  shift
done

require_python "used to edit settings.json"

DIR_AS_GIVEN="$INSTALL_DIR"
INSTALL_DIR="$(absolute_path "$INSTALL_DIR")"

if [ "$PURGE" -eq 1 ]; then refuse_source_dir; fi

# A statusline.sh in the install dir that isn't ours means the statusLine isn't either.
foreign_statusline=0
if [ -e "$INSTALL_DIR/statusline.sh" ] &&
   ! is_ours "$INSTALL_DIR/statusline.sh" "$(sed -n 's/^statusline\.sh|//p' <<< "$OWNED_FILES")"; then
  foreign_statusline=1
fi

# Remove our entries from settings.json (leave the rest intact). This goes first and
# aborts on failure: purging files that hooks still point to would break Claude.
if [ -f "$SETTINGS" ]; then
  INSTALL_DIR="$INSTALL_DIR" DIR_AS_GIVEN="$DIR_AS_GIVEN" SETTINGS="$SETTINGS" \
    FOREIGN_STATUSLINE="$foreign_statusline" py <<'PY'
import copy, os, re, shlex, sys
sys.path.insert(0, os.environ['LIB_DIR'])
from files import backup, load_settings, names, write_settings

settings = os.environ['SETTINGS']
install_dir = os.environ['INSTALL_DIR']
as_given = os.path.normpath(os.environ['DIR_AS_GIVEN'])

cfg = load_settings(settings)
original = copy.deepcopy(cfg)
hooks = cfg.get('hooks') or {}
for event, needle in (('PreToolUse', 'term-title.sh'),
                      ('PermissionRequest', 'term-perm.sh'),
                      ('Stop', 'term-busy.sh'),
                      ('SubagentStart', 'term-agents.sh'),
                      ('SubagentStop', 'term-agents.sh')):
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
# unwrap hooks we gated behind term-done.sh, restoring the original command
for event in ('Stop', 'Notification'):
    for g in hooks.get(event, []):
        for h in g.get('hooks', []):
            cmd = h.get('command') or ''
            if cmd.startswith('sh "') and '/term-done.sh" ' in cmd:
                h['command'] = cmd.split('/term-done.sh" ', 1)[1]


def same_folder(a, b):
    try:
        return os.path.samefile(a, b)   # also when only the case differs, on macOS
    except OSError:
        return os.path.realpath(a) == os.path.realpath(b)


def is_our_statusline(command):
    """Whether it runs statusline.sh from the install dir; someone else's stays."""
    if os.environ['FOREIGN_STATUSLINE'] == '1':
        return False
    if re.search(r'(?<![\w./~-])' + re.escape(install_dir + '/statusline.sh') + r'(?![\w.-])', command):
        return True
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    for word in words:
        folder, name = os.path.split(os.path.expandvars(os.path.expanduser(word)))
        if name != 'statusline.sh' or not folder:
            continue
        folder = os.path.normpath(folder)
        if os.path.isabs(folder):
            if same_folder(folder, install_dir):
                return True
        # Older installers registered a relative --dir as typed.
        elif folder == as_given or install_dir.endswith('/' + folder):
            return True
    return False


had_hooks = hooks != (original.get('hooks') or {})
current = (cfg.get('statusLine') or {}).get('command') or ''
had_statusline = is_our_statusline(current)
if had_statusline:
    del cfg['statusLine']

if had_hooks or had_statusline:
    backup(settings)
    write_settings(settings, cfg)
    removed = ' and '.join(n for n, had in (('hooks', had_hooks), ('statusline', had_statusline)) if had)
    print("✓ Removed %s from %s" % (removed, settings))
else:
    print("✓ No hooks or statusline of ours in %s" % settings)
if current and not had_statusline:
    print("! Kept your statusLine (%s): it isn't the one the installer sets for %s." % (current, install_dir))
PY
fi

# Remove the sourced color wrapper from .zshrc.
if [ -f "$ZSHRC" ] && grep -qF "claude-code-terminal-signals (color)" "$ZSHRC"; then
  py - "$ZSHRC" <<'PY'
import os, sys
sys.path.insert(0, os.environ['LIB_DIR'])
from files import backup, write

path = sys.argv[1]
with open(path, 'rb') as f:
    lines = f.read().split(b'\n')
out, skip = [], False
for ln in lines:
    if ln.strip() == b'# claude-code-terminal-signals (color)':
        skip = True            # drop the marker and the following source line
        if out and not out[-1]:
            out.pop()          # and the blank line the installer put before it
        continue
    if skip:
        skip = False
        if ln.startswith(b'source ') and b'claude-session-color.zsh' in ln:
            continue
    out.append(ln)
backup(path)
write(path, b'\n'.join(out))
if any(b'claude-session-color.zsh' in ln and not ln.lstrip().startswith(b'#') for ln in out):
    print("! %s still loads claude-session-color.zsh in a line the installer didn't write. "
          "Remove it by hand." % path)
else:
    print("✓ Removed color wrapper from %s" % path)
PY
fi

# Remove the command's link, never a file or a link someone else put there.
if is_our_link; then
  rm -f -- "$COMMAND_LINK"
  echo "✓ Removed the command from $COMMAND_LINK"
elif [ -e "$COMMAND_LINK" ] || [ -L "$COMMAND_LINK" ]; then
  echo "! Kept $COMMAND_LINK: it isn't the link the installer makes for $INSTALL_DIR."
fi

if [ "$PURGE" -eq 1 ]; then
  owned=''
  while IFS='|' read -r name signature; do
    target="$INSTALL_DIR/$name"
    if is_ours "$target" "$signature"; then
      owned="$owned$name"$'\n'
    elif [ -e "$target" ]; then
      echo "! Kept $target: it isn't from this project."
    fi
  done <<< "$OWNED_FILES"

  # A hook, statusLine or .zshrc line wired by hand may still need the files.
  in_use="$(py "$REPO_DIR/lib/files.py" references "$INSTALL_DIR" "$DIR_AS_GIVEN" "$owned" \
    "$SETTINGS" "$HOME/.claude/settings.json" "$ZSHRC")"
  if [ -n "$in_use" ]; then
    die "Didn't purge: these still use the files in $INSTALL_DIR. Remove them and re-run.
$in_use"
  fi

  while read -r name; do
    if [ -n "$name" ]; then rm -f -- "$INSTALL_DIR/$name"; fi
  done <<< "$owned"

  # term-agents.sh keeps its markers (empty files, one folder per session) in the
  # config dir whatever --dir was; an agents/ folder inside a custom --dir isn't ours.
  for state in "$CLAUDE_DIR/terminal-signals" "$HOME/.claude/terminal-signals"; do
    if [ -d "$state/agents" ]; then
      find "$state/agents" -mindepth 2 -maxdepth 2 -type f -empty -exec rm -f {} +
      find "$state/agents" -depth -type d -empty -exec rmdir {} \;
    fi
    rmdir "$state" 2>/dev/null || true
  done

  colors="$HOME/.claude/session-colors"
  for lock in "$colors"/*.lock; do
    if [ -d "$lock" ]; then
      rm -f -- "$lock/pid"
      rmdir "$lock" 2>/dev/null || true
    fi
  done
  rmdir "$colors" 2>/dev/null || true

  rmdir "$INSTALL_DIR" 2>/dev/null || true
  if [ -n "$owned" ]; then
    echo "✓ Purged the installed files and their state"
  else
    echo "! Found none of our files in $INSTALL_DIR. If you installed with --dir, pass the same one."
  fi
  for left in "$INSTALL_DIR" "$colors"; do
    if [ -d "$left" ] && [ -n "$(ls -A "$left")" ]; then
      echo "! Kept $left: it has files this project didn't create."
    fi
  done
fi

echo "Done. Restart Claude Code and run 'source ~/.zshrc' (or open a new terminal)."
