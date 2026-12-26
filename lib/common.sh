# shellcheck shell=bash
# Shared by install.sh and uninstall.sh (sourced, bash 3.2 compatible).

# Every file the installer places, with a line of its header that no version has
# changed. The name alone isn't proof: people keep their own statusline.sh around.
# shellcheck disable=SC2034
OWNED_FILES='term-title.sh|Emit a terminalSequence JSON that sets the tab title
term-perm.sh|Reads the PermissionRequest hook payload on stdin and picks the attention glyph
term-busy.sh|Stop hook — keeps the "your turn" glyph honest.
term-agents.sh|SubagentStart / SubagentStop hook — track background subagents
term-defer.sh|Detached title writer for term-busy.sh.
term-done.sh|Gate for "finished" hooks
claude-session-color.zsh|=== claude-code-terminal-signals: unique bar color per session ===
statusline.sh|# Claude Code statusline, styled after starship
statusline-prs.py|Extract the pull requests this session created or acted on, for the statusline.
statusline-issue.py|this session is about, for the statusline.
statusline-repo.py|Pick the git repo this session is working in, for the statusline.
claude-signals.py|List the live Claude Code sessions on this machine, the ones waiting for you first.'

die() { echo "✗ $*" >&2; exit 1; }

require_python() {
  command -v python3 >/dev/null 2>&1 || die "python3 is required ($1)."
}

# check_dir_arg "$@" — the arguments left, starting at --dir.
check_dir_arg() {
  [ $# -ge 2 ] && [ -n "$2" ] || die "--dir needs a path."
  case "$2" in
    -*) die "--dir needs a path, got '$2' (use ./$2 if the folder is really called that)." ;;
  esac
}

# -I keeps a json.py in the current folder, or PYTHON* variables, from interfering.
py() { LIB_DIR="$REPO_DIR/lib" python3 -I -B -X utf8 "$@"; }

absolute_path() {
  py -c 'import os, sys; print(os.path.abspath(sys.argv[1]))' "$1"
}

# The clone's own sources would match every signature.
refuse_source_dir() {
  local sub
  for sub in hooks shell statusline bin; do
    if [ "$INSTALL_DIR" -ef "$REPO_DIR/$sub" ]; then
      die "$INSTALL_DIR holds this repo's sources; pick another --dir. Nothing was changed."
    fi
  done
}

# The command's place in the PATH: a link to claude-signals.py in the install dir.
# shellcheck disable=SC2034
COMMAND_LINK="$HOME/.local/bin/claude-signals"

# Whether COMMAND_LINK is the link we make for this install dir, and nothing else.
is_our_link() {
  local target
  [ -L "$COMMAND_LINK" ] || return 1
  target="$(readlink "$COMMAND_LINK")"
  case "$target" in /*) ;; *) return 1 ;; esac
  [ "$target" = "$INSTALL_DIR/claude-signals.py" ] || {
    # The same folder spelled another way. The link itself must point there, not
    # to another link of yours that ends up there.
    [ "${target##*/}" = claude-signals.py ] && [ "${target%/*}" -ef "$INSTALL_DIR" ]
  }
}

# is_ours FILE SIGNATURE
is_ours() {
  [ -f "$1" ] && LC_ALL=C grep -qF -- "$2" "$1"
}
