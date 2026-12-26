#!/usr/bin/env python3
"""List the live Claude Code sessions on this machine, the ones waiting for you first.

Reads the state file each session keeps at <config>/sessions/<pid>.json. Its
format isn't documented, so every field is optional here: a file that is broken
or has values we don't know still lists its session, as "unknown".

Usage: claude-signals [--json | --watch [SECONDS] | --others-waiting SESSION_ID]
"""

from __future__ import annotations

import sys

# Python puts the script's folder first on the path. With --dir that can be a
# folder of yours, and a json.py in it would be imported instead of the real one.
if __name__ == "__main__" and not sys.flags.isolated:
    del sys.path[0]

import signal

# Ctrl-C just ends it, even while it is still loading. --watch has its own handling.
if __name__ == "__main__" and signal.getsignal(signal.SIGINT) is signal.default_int_handler:
    signal.signal(signal.SIGINT, signal.SIG_DFL)

import argparse
import json
import os
import re
import select
import shutil
import stat
import subprocess
import time
import unicodedata
from typing import NamedTuple, NoReturn

CONFIG = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
SESSIONS = os.path.join(CONFIG, "sessions")
# Only these are opened. The folder holds other files too, some of them private.
STATE_FILE_RE = re.compile(r"([1-9][0-9]{0,9})\.json")
MAX_BYTES = 1 << 20
MAX_TEXT = 300

# Seconds of difference between clocks that don't mean anything.
CLOCK_SLACK = 10
MIN_WATCH = 0.5

# In the order they are listed.
STATES = ("waiting", "idle", "unknown", "shell", "busy")
# Same glyphs as the tabs. state -> (glyph, label, SGR color)
LOOK = {
    "waiting": ("✦", "needs you", "1;33"),
    "idle": ("✳", "your turn", "32"),
    "unknown": ("?", "unknown", "35"),
    "shell": ("⧗", "background", "36"),
    "busy": ("⠋", "working", "2"),
}
WAITING_FOR = {
    "permission prompt": ("✿", "needs approval", "1;33"),
    "input needed": ("✦", "has a question", "1;33"),
}

ENTER_SCREEN = "\x1b[?1049h\x1b[?25l"
LEAVE_SCREEN = "\x1b[?25h\x1b[?1049l"


# --- reading ---------------------------------------------------------------

class Process(NamedTuple):
    started: float | None
    command: str
    parent: int


def elapsed_seconds(text: str) -> int | None:
    """Parse the etime column of ps: [[days-]hours:]minutes:seconds."""
    match = re.fullmatch(r"(?:(?:(\d+)-)?(\d+):)?(\d+):(\d+)", text)
    if not match:
        return None
    days, hours, minutes, seconds = (int(g or 0) for g in match.groups())
    return ((days * 24 + hours) * 60 + minutes) * 60 + seconds


def running_processes() -> dict[int, Process] | None:
    """Every process by pid, or None if ps can't tell."""
    try:
        # Its own session, so Ctrl-C and Ctrl-Z in --watch reach only us.
        out = subprocess.run(
            ["ps", "-A", "-ww", "-o", "pid=,ppid=,stat=,etime=,args="],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=5, start_new_session=True,
        ).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return None
    now, table = time.time(), {}
    for line in out.split("\n"):
        parts = line.split(None, 4)
        if (len(parts) < 4 or not (parts[0].isdigit() and parts[1].isdigit())
                or parts[2].startswith("Z")):
            continue
        elapsed = elapsed_seconds(parts[3])
        table[int(parts[0])] = Process(None if elapsed is None else now - elapsed,
                                       parts[4] if len(parts) > 4 else "", int(parts[1]))
    return table if os.getpid() in table else None


def exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False
    return True


def wrote(process: Process, written: float) -> bool:
    """Whether this process can be the one that wrote its state file, or reused the pid.

    A process can't have written a file before it started. A `claude` gets the
    benefit of the doubt, since it would have replaced the file with its own: on
    Linux, start times move when the clock is adjusted (WSL after a suspend).
    """
    if process.started is None or process.started <= written + CLOCK_SLACK:
        return True
    return os.path.basename((process.command.split(None, 1) or [""])[0]).lower() == "claude"


def read_state(path: str) -> tuple[dict | None, float] | None:
    """(contents, modification time) of a state file; None if there isn't one.

    The contents are None when they can't be read or parsed. Raises PermissionError
    if the folder can be listed but not entered, since no file in it can be seen.
    """
    data = b""
    try:
        info = os.lstat(path)
    except PermissionError:
        raise
    except OSError:
        return None
    try:
        if not stat.S_ISREG(info.st_mode):
            return None
        # In case it was swapped meanwhile: not through links, nor waiting on a pipe.
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                return None
            while len(data) <= MAX_BYTES:
                chunk = os.read(fd, MAX_BYTES)
                if not chunk:
                    break
                data += chunk
        finally:
            os.close(fd)
    except FileNotFoundError:
        return None
    except OSError:
        return None, info.st_mtime
    if len(data) <= MAX_BYTES:
        try:
            state = json.loads(data)
            return (state if isinstance(state, dict) else {}), info.st_mtime
        except (ValueError, RecursionError):
            pass
    return None, info.st_mtime


def text_field(state: dict, key: str) -> str | None:
    value = state.get(key)
    return value if isinstance(value, str) and value.strip() else None


def describe(pid: int, state: dict, now: float) -> dict:
    status = text_field(state, "status")
    since = state.get("statusUpdatedAt")
    # Unix milliseconds. Anything outside 2001..now is something else.
    if (isinstance(since, bool) or not isinstance(since, (int, float))
            or not 1e12 <= since <= (now + CLOCK_SLACK) * 1000):
        since = None
    return {
        "pid": pid,
        "state": status if status in STATES else "unknown",
        "status": status,
        "waitingFor": text_field(state, "waitingFor") if status == "waiting" else None,
        "forSeconds": None if since is None else max(0, int(now - since / 1000)),
        "name": text_field(state, "name"),
        "cwd": text_field(state, "cwd"),
    }


def live_states() -> tuple[dict[int, dict], dict[int, Process] | None]:
    """The state file of each live session by pid, {} if it is broken; and the processes.

    Raises OSError if the folder can't be read.
    """
    try:
        names = os.listdir(SESSIONS)
    except (FileNotFoundError, NotADirectoryError):
        return {}, {}
    pids = [int(m.group(1)) for m in map(STATE_FILE_RE.fullmatch, names) if m]
    table = running_processes() if pids else {}
    files = {pid: os.path.join(SESSIONS, "%d.json" % pid) for pid in pids
             if (pid in table if table is not None else exists(pid))}
    states = {pid: read_state(path) for pid, path in files.items()}
    broken = [pid for pid, found in states.items() if found and found[0] is None]
    if broken:
        time.sleep(0.05)   # maybe caught halfway through a write
        states.update((pid, read_state(files[pid])) for pid in broken)
    return {pid: found[0] or {} for pid, found in states.items()
            if found and (table is None or wrote(table[pid], found[1]))}, table


def live_sessions() -> list[dict]:
    """The sessions to show, in order. Raises OSError if the folder can't be read."""
    states, _ = live_states()
    sessions = [describe(pid, state, time.time()) for pid, state in states.items()]
    # Longest in that state first; unknown times go after the known ones.
    sessions.sort(key=lambda s: (STATES.index(s["state"]), s["forSeconds"] is None,
                                 -(s["forSeconds"] or 0), s["pid"]))
    return sessions


def others_waiting(session_id: str) -> int:
    """How many sessions are blocked on you, besides the one this runs in.

    That one has this id or, if none does, is the closest session among this
    process's ancestors: a background session may draw its statusline from
    another process, and a file can still have the id from before a /clear.
    """
    states, table = live_states()
    if table is None:
        return 0   # without ps, neither stale files nor our own can be told apart
    own = {pid for pid, state in states.items()
           if session_id and state.get("sessionId") == session_id}
    if not own:
        pid, seen = os.getpid(), set()
        while pid in table and pid not in states and pid not in seen:
            seen.add(pid)
            pid = table[pid].parent
        own = {pid}
    return sum(state.get("status") == "waiting" and pid not in own
               for pid, state in states.items())


# --- drawing ---------------------------------------------------------------

def clean(text: str) -> str:
    """Text that can't drive the terminal: no control, invisible or bidi characters."""
    out, marks = [], 0
    for ch in unicodedata.normalize("NFC", text[:MAX_TEXT]):
        kind = unicodedata.category(ch)
        if kind == "Cf" or "\ufe00" <= ch <= "\ufe0f":
            continue
        marks = marks + 1 if kind in ("Mn", "Me") else 0
        if ch.isspace():
            out.append(" ")
        elif marks <= 3:
            out.append("\ufffd" if kind[0] == "C" else ch)
    return re.sub(" +", " ", "".join(out)).strip()


def char_width(ch: str) -> int:
    if unicodedata.category(ch) in ("Mn", "Me"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in "WF" else 1


def width(text: str) -> int:
    return sum(map(char_width, text))


def clip(text: str, room: int, keep_end: bool = False) -> str:
    """Cut to `room` columns, marking the cut with an ellipsis."""
    if width(text) <= room:
        return text
    if room < 1:
        return ""
    used, kept = 1, []
    for ch in reversed(text) if keep_end else text:
        used += char_width(ch)
        if used > room:
            break
        kept.append(ch)
    return "…" + "".join(reversed(kept)) if keep_end else "".join(kept) + "…"


def pad(text: str, room: int) -> str:
    return text + " " * (room - width(text))


def duration(seconds: int | None) -> str:
    if seconds is None:
        return "-"
    if seconds < 60:
        return "%ds" % seconds
    if seconds < 3600:
        return "%dm" % (seconds // 60)
    if seconds < 86400:
        return "%dh%02dm" % (seconds // 3600, seconds % 3600 // 60)
    return "%dd%02dh" % (seconds // 86400, seconds % 86400 // 3600)


def folder(cwd: str | None) -> str:
    if not cwd:
        return "-"
    home = os.path.expanduser("~").rstrip("/")
    if home and (cwd == home or cwd.startswith(home + "/")):
        cwd = "~" + cwd[len(home):]
    # Its end tells folders apart, so that is what survives the length limit.
    return clean(cwd[-MAX_TEXT:]) or "-"


def title(session: dict) -> str:
    name = clean(session["name"] or "")
    return name or clean(os.path.basename((session["cwd"] or "").rstrip("/"))) \
        or "pid %d" % session["pid"]


def split_room(names: list[str], folders: list[str], room: int) -> tuple[int, int]:
    """Columns for the name and the folder, two apart, out of `room`."""
    name = max(len("NAME"), *map(width, names))
    path = max(map(width, folders))
    if name + 2 + path > room:
        path = min(path, max(room * 2 // 5, room - 2 - name))
        name = min(name, max(0, room - 2 - path))
    return name, path


def render(sessions: list[dict], columns: int | None, color: bool) -> list[list[str]]:
    """One block of lines per session, after a block with the headings if they fit."""
    if not sessions:
        return []

    def paint(code: str, text: str) -> str:
        return "\x1b[%sm%s\x1b[0m" % (code, text) if color and text else text

    looks = [WAITING_FOR.get(s["waitingFor"] or "") or LOOK[s["state"]] for s in sessions]
    times = [duration(s["forSeconds"]) for s in sessions]
    names, folders = [title(s) for s in sessions], [folder(s["cwd"]) for s in sessions]
    labels = max(width(look[1]) for look in looks)
    clock = max(map(len, times + ["FOR"]))
    limit = sys.maxsize if columns is None else columns
    room = limit - (2 + labels + 2 + clock + 2)
    # Too narrow for one line each: the name and the folder go below.
    stacked = room < 32
    name_room, path_room = split_room(names, folders, limit - 2 if stacked else room)

    blocks = []
    if not stacked:
        head = "  %s  %s  %s  %s" % (pad("STATE", labels), "FOR".rjust(clock),
                                     pad("NAME", name_room), "FOLDER")
        blocks.append([paint("2", clip(head, limit))])
    for (glyph, label, code), spent, name, path in zip(looks, times, names, folders):
        path = clip(path, path_room, keep_end=True)
        if stacked:
            blocks.append([paint(code, clip("%s %s  %s" % (glyph, label, spent), limit)),
                           clip("  %s  %s" % (clip(name, name_room), path), limit)])
        else:
            blocks.append(["%s  %s  %s  %s" % (
                paint(code, "%s %s" % (glyph, pad(label, labels))), spent.rjust(clock),
                pad(clip(name, name_room), name_room), paint("2", path))])
    return blocks


def on_terminal() -> bool:
    return sys.stdout is not None and sys.stdout.isatty()


def wants_color() -> bool:
    return (on_terminal() and not os.environ.get("NO_COLOR")
            and os.environ.get("TERM", "dumb") != "dumb")


def nothing_found() -> str:
    return "No live Claude Code sessions in %s" % folder(SESSIONS)


# --- modes -----------------------------------------------------------------

def print_json(sessions: list[dict]) -> None:
    print(json.dumps(sessions, indent=2))   # escapes everything but printable ASCII


def print_table(sessions: list[dict]) -> None:
    columns = shutil.get_terminal_size((0, 0)).columns or None
    if columns is None and on_terminal():
        columns = 80
    for block in render(sessions, columns, wants_color()):
        print("\n".join(block))
    if not sessions:
        print(nothing_found())


def frame(columns: int, rows: int, color: bool) -> str:
    try:
        sessions = live_sessions()
        blocks = render(sessions, columns, color)
        yours = sum(s["state"] in ("waiting", "idle") for s in sessions)
        head = "%d live, %d waiting for you" % (len(sessions), yours) if sessions else nothing_found()
    except OSError as error:
        sessions, blocks, head = [], [], unreadable(error)
    lines = [clip(head + " (Ctrl-C to quit)", columns)]
    left = len(sessions)
    for index, block in enumerate(blocks):
        is_row = index >= len(blocks) - len(sessions)
        # Leave a line to say how many didn't fit, unless this is the last one.
        spare = rows - len(lines) - (1 if index < len(blocks) - 1 else 0)
        if len(block) > spare:
            break
        lines += block
        left -= is_row
    if left and len(lines) < rows:
        lines.append(clip("… and %d more" % left, columns))
    # Never erase right after a line: one that fills the width would lose its end.
    below = "\r\n\x1b[J" if len(lines) < rows else ""
    return "\x1b[H" + "\r\n".join("\x1b[2K" + ln for ln in lines[:rows]) + below


def emit(text: str) -> None:
    data = text.encode(sys.stdout.encoding or "utf-8", "replace")
    while data:
        data = data[os.write(1, data):]


def in_background() -> bool:
    try:
        return os.tcgetpgrp(1) != os.getpgrp()
    except OSError:
        return False   # not our controlling terminal, so no job control


def stop(signum: int) -> None:
    """Stop as the signal does by default; returns once continued."""
    ours = signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)
    signal.signal(signum, ours)


def watch(interval: float) -> int:
    """Redraw until a signal ends it. Always gives the terminal back as it was."""
    ending = (signal.SIGINT, signal.SIGQUIT, signal.SIGTERM, signal.SIGHUP)
    reader, writer = os.pipe()
    os.set_blocking(reader, False)
    os.set_blocking(writer, False)
    # Signals only leave their number in the pipe, so none can cut a frame or the
    # cleanup in half.
    signal.set_wakeup_fd(writer, warn_on_full_buffer=False)
    for signum in ending + (signal.SIGTSTP, signal.SIGWINCH):
        signal.signal(signum, lambda *_: None)
    color, shown = wants_color(), False
    try:
        while True:
            if in_background():
                stop(signal.SIGTTOU)   # like any program that needs the screen, until `fg`
            if not in_background():
                if not shown:
                    shown = True
                    emit(ENTER_SCREEN)
                size = os.get_terminal_size(1)
                emit(frame(size.columns or 80, size.lines or 24, color))
            if not select.select([reader], [], [], interval)[0]:
                continue
            caught = os.read(reader, 512)
            for signum in ending:
                if signum in caught:
                    return 0 if signum == signal.SIGINT else 128 + signum
            if signal.SIGTSTP in caught:
                if shown:
                    emit(LEAVE_SCREEN)
                    shown = False
                stop(signal.SIGTSTP)
    except OSError:
        return 1   # the terminal is gone
    finally:
        if shown:
            try:
                emit(LEAVE_SCREEN)
            except OSError:
                pass


def unreadable(error: OSError) -> str:
    return "Can't read %s: %s" % (folder(SESSIONS), error.strerror)


def seconds(text: str) -> float:
    value = float(text)
    if not MIN_WATCH <= value <= 86400:
        raise argparse.ArgumentTypeError("must be between %s and 86400" % MIN_WATCH)
    return value


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error(clean(message))   # it can quote the arguments as they came


def main() -> int:
    parser = Parser(
        prog="claude-signals",
        description="List the live Claude Code sessions, the ones waiting for you first.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--json", action="store_true", help="print them as a JSON array")
    mode.add_argument("--watch", nargs="?", type=seconds, const=2.0, metavar="SECONDS",
                      help="keep the list on screen, refreshed every SECONDS (default: 2)")
    mode.add_argument("--others-waiting", metavar="SESSION_ID",
                      help="print how many sessions are blocked on you besides this one "
                           "(used by the statusline)")
    args = parser.parse_args()
    if args.watch is not None:
        if not on_terminal() or os.environ.get("TERM", "dumb") == "dumb":
            parser.error("--watch needs a terminal")
        return watch(args.watch)
    try:
        if args.others_waiting is not None:
            print(others_waiting(args.others_waiting))
            return 0
        sessions = live_sessions()
    except OSError as error:
        print("claude-signals: %s" % unreadable(error), file=sys.stderr)
        return 1
    (print_json if args.json else print_table)(sessions)
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:   # closed with >&-
            stream.reconfigure(errors="replace")
    try:
        code = main()
        if sys.stdout is not None:
            sys.stdout.flush()
    except OSError as error:
        # What is still buffered would fail again on exit.
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
        code = 0 if isinstance(error, BrokenPipeError) else 1   # `claude-signals | head`
        if code:
            print("claude-signals: can't write the list: %s" % error.strerror, file=sys.stderr)
    sys.exit(code)
