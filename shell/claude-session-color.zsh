# === claude-code-terminal-signals: unique bar color per session ===
# Wraps `claude` so every new interactive session takes a distinct /color bar.
# Picks a random color that no live session holds (tracked via lock dirs under
# ~/.claude/session-colors); if all 8 are taken, repeats one at random. The lock
# is released on exit, and orphans (dead PIDs) are reaped on the next launch.
#
# Passes straight through to claude (no color) when:
#   - headless (-p/--print),
#   - there's no TTY (IDE, pipes, automation),
#   - you already gave your own prompt/positional arg (so it isn't clobbered),
#   - the session won't run in this terminal (--bg, --cloud, --desktop...).
#
# The value of an option (`--model opus`, `--resume <id>`) is not a prompt. Options
# that take one are listed below, from `claude --help` (minus the --print-only ones);
# one that isn't listed counts as a flag, so its value reads as a prompt and the
# session just gets no color.
#
# Requires zsh. Calls the real binary via `command claude` to avoid recursion.
claude() {
  # The cleanup after claude must run whatever it returns.
  setopt localoptions noerrexit noerrreturn

  # `expect` is what the previous option still takes, following claude's own parser:
  #   one   its value, whatever it looks like        <value>
  #   maybe a value, unless an option comes next     [value]
  #   some  one value, then as `many`                <values...>
  #   many  every value up to the next option
  #   rest  nothing: after `--` it's all prompt
  local a expect="" headless=0 has_prompt=0 elsewhere=0
  for a in "$@"; do
    case $expect in
      one) expect=""; continue ;;
      some) expect=many; continue ;;
      maybe) expect=""; [[ $a == -?* ]] || continue ;;
      many) [[ $a == -?* ]] || continue; expect="" ;;
      rest) has_prompt=1; break ;;
    esac
    case $a in
      --) expect=rest ;;
      --print|-p*|-[chv]*p*) headless=1 ;;   # also bundled, as in -cp
      --bg|--background|--desktop|--cloud|--cloud=*|--remote|--remote=*|--teleport|--teleport=*|--environment|--environment=*)
        elsewhere=1 ;;
      --agent|--agents|--append-system-prompt|--append-system-prompt-file|--autocompact|\
      --debug-file|--effort|--fallback-model|--model|-n|--name|--permission-mode|\
      --plugin-dir|--plugin-url|--remote-control-session-name-prefix|--session-id|\
      --setting-sources|--settings|--system-prompt|--system-prompt-file|\
      --system-prompt-snapshot)
        expect=one ;;
      -d|--debug|--from-pr|--prompt-suggestions|--remote-control|-r|--resume|-w|--worktree)
        expect=maybe ;;
      --add-dir|--allowedTools|--allowed-tools|--betas|--disallowedTools|--disallowed-tools|\
      --file|--mcp-config|--tools)
        expect=some ;;
      -*) ;;
      *) has_prompt=1 ;;
    esac
  done
  # On exit, reset the tab title to the shell name (e.g. "zsh") so the tab looks
  # like a freshly opened terminal again. Skipped when headless or there's no TTY.
  local interactive=0 _orig=${SHELL:t}
  [[ -n $_orig ]] || _orig=${ZSH_NAME:-zsh}
  (( ! headless )) && [[ -t 1 ]] && interactive=1

  # `always`: zsh abandons the function when Ctrl-C kills claude. It also does on Ctrl-Z,
  # but claude is still alive then, so that cleanup is left to the copy `fg` resumes.
  local ret=0

  if (( headless )) || (( has_prompt )) || (( elsewhere )) || [[ ! -t 1 ]]; then
    {
      command claude "$@"; ret=$?
    } always {
      if (( ! TRY_BLOCK_ERROR || TRY_BLOCK_INTERRUPT )); then
        (( interactive )) && printf '\033]0;%s\007' "$_orig"
      fi
    }
    return ret
  fi

  local dir="$HOME/.claude/session-colors"
  mkdir -p "$dir"
  local colors=(red blue green yellow purple orange pink cyan)

  # Release locks held by dead processes.
  local d
  for d in "$dir"/*.lock(N/); do
    kill -0 "$(<"$d/pid" 2>/dev/null)" 2>/dev/null || rm -rf "$d"
  done

  # Free colors (no active lock).
  local free=() c
  for c in $colors; do [[ -d "$dir/$c.lock" ]] || free+=($c); done

  # Assign: a free one at random (with lock), or if all taken, repeat at random.
  local color="" owns_lock=0
  if (( ${#free} )); then
    color=${free[ RANDOM % ${#free} + 1 ]}
    if mkdir "$dir/$color.lock" 2>/dev/null; then
      print $$ > "$dir/$color.lock/pid"; owns_lock=1
    else
      color=""
    fi
  else
    color=${colors[ RANDOM % ${#colors} + 1 ]}
  fi

  # Launch (real binary via 'command'); release our lock on return.
  {
    if [[ -n $color ]]; then
      command claude "/color $color" "$@"; ret=$?
    else
      command claude "$@"; ret=$?
    fi
  } always {
    if (( ! TRY_BLOCK_ERROR || TRY_BLOCK_INTERRUPT )); then
      (( owns_lock )) && rm -rf "$dir/$color.lock"
      (( interactive )) && printf '\033]0;%s\007' "$_orig"
    fi
  }
  return ret
}
# === end claude-code-terminal-signals color ===
