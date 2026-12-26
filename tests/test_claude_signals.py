"""Tests for the claude-signals command, on invented sessions in a temporary config folder.

    python3 -m unittest discover -s tests -v

The live sessions are `sleep` processes. The command must never start `claude`:
a fake one comes first in PATH, and every test checks that it didn't run.
"""
import errno
import fcntl
import importlib.util
import json
import os
import pty
import re
import select
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / 'bin' / 'claude-signals.py'
CLEARED = ('CLAUDE_CONFIG_DIR', 'NO_COLOR', 'COLUMNS', 'LINES', 'PYTHONIOENCODING')
HOSTILE = '\x1b]0;owned\x07\x1b[2J\x9b31mred\r\nnext\u202eevil\u200b\x7f\ud83d'
ENTER, LEAVE = b'\x1b[?1049h\x1b[?25l', b'\x1b[?25h\x1b[?1049l'

spec = importlib.util.spec_from_file_location('claude_signals', str(SCRIPT))
board = importlib.util.module_from_spec(spec)
spec.loader.exec_module(board)


def ago(seconds):
    """A statusUpdatedAt of that long ago, half a second off the edge."""
    return int((time.time() - seconds - 0.5) * 1000)


class BoardTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / 'home'
        self.sessions = self.home / '.claude' / 'sessions'
        self.sessions.mkdir(parents=True)
        fake = self.root / 'bin' / 'claude'
        fake.parent.mkdir()
        fake.write_text('#!/bin/sh\ntouch "%s/billed"\n' % self.root)
        fake.chmod(0o755)
        self.env = {k: v for k, v in os.environ.items() if k not in CLEARED}
        self.env.update(HOME=str(self.home), TERM='xterm-256color', LC_ALL='C.UTF-8',
                        PYTHONUTF8='1', PATH='%s:%s' % (fake.parent, os.environ['PATH']))
        self.addCleanup(lambda: self.assertFalse((self.root / 'billed').exists(),
                                                 'the command ran claude'))

    def process(self, argv0='sleep'):
        proc = subprocess.Popen([argv0, '300'], executable='/bin/sleep')
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        return proc

    def session(self, content=None, pid=None, **fields):
        """Write a session file, for a new live process unless given a pid."""
        pid = pid or self.process().pid
        path = self.sessions / ('%d.json' % pid)
        if content is None:
            content = json.dumps(fields)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return pid

    def run_board(self, *args, code=0, **env):
        done = subprocess.run([sys.executable, str(SCRIPT), *args], env=dict(self.env, **env),
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=30)
        self.assertEqual((done.returncode, done.stderr if code == 0 else b''), (code, b''),
                         done.stderr)
        return (done.stdout or done.stderr).decode()

    def listed(self, **env):
        return json.loads(self.run_board('--json', **env))


class ListTest(BoardTestCase):
    def test_order_and_fields(self):
        """Blocked sessions go first, then finished ones; the longest wait leads."""
        for name, status, age in (('works', 'busy', 9), ('shell', 'shell', 9), ('new', 'waiting', 60),
                                  ('done', 'idle', 9000), ('old', 'waiting', 7200),
                                  ('odd', 'compacting', 5)):
            self.session(name=name, status=status, statusUpdatedAt=ago(age), cwd='/srv/' + name)

        found = self.listed()

        self.assertEqual([s['name'] for s in found], ['old', 'new', 'done', 'odd', 'shell', 'works'])
        self.assertAlmostEqual(found[0]['forSeconds'], 7200, delta=20)
        self.assertEqual((found[3]['state'], found[3]['status']), ('unknown', 'compacting'))
        self.assertEqual(found[0]['cwd'], '/srv/old')

    def test_table(self):
        """The table reads without color: state, time, name and shortened folder."""
        self.session(name='Fix login', status='waiting', waitingFor='permission prompt',
                     statusUpdatedAt=ago(3900), cwd=str(self.home / 'code' / 'acme'))
        self.session(status='idle', cwd='/srv/api')

        lines = self.run_board().splitlines()

        self.assertRegex(lines[1], r'^✿ needs approval  1h05m  Fix login  ~/code/acme$')
        self.assertRegex(lines[2], r'^✳ your turn +-  api +/srv/api$')

    def test_config_dir(self):
        """CLAUDE_CONFIG_DIR is used instead of ~/.claude."""
        self.session(name='default')
        other = self.root / 'config'
        (other / 'sessions').mkdir(parents=True)

        self.assertEqual(self.listed(CLAUDE_CONFIG_DIR=str(other)), [])
        self.assertIn('No live Claude Code sessions', self.run_board(CLAUDE_CONFIG_DIR=str(other)))
        self.assertEqual(self.listed(CLAUDE_CONFIG_DIR=str(self.root / 'missing')), [])

    def test_modules_next_to_the_script_are_ignored(self):
        """A json.py in the install dir isn't imported."""
        copy = self.root / 'ts' / 'claude-signals.py'
        copy.parent.mkdir()
        copy.write_bytes(SCRIPT.read_bytes())
        (copy.parent / 'json.py').write_text('raise SystemExit("shadowed")')

        done = subprocess.run([sys.executable, str(copy), '--json'], env=self.env,
                              stdout=subprocess.PIPE, timeout=30)

        self.assertEqual(done.stdout, b'[]\n')

    def test_unusable_output(self):
        """A closed or full output is a short message at most."""
        self.session(name='x')
        for redirect, code in (('>&-', 0), ('2>&-', 0), ('>/dev/full', 1)):
            if 'full' in redirect and not os.path.exists('/dev/full'):
                continue
            with self.subTest(redirect):
                done = subprocess.run(['sh', '-c', '"$0" "$1" ' + redirect, sys.executable, str(SCRIPT)],
                                      env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      timeout=30)
                self.assertEqual(done.returncode, code, done.stderr)
                self.assertNotIn(b'Traceback', done.stderr)

    def test_closed_pipe(self):
        """`claude-signals | true` says nothing."""
        self.session(name='x')
        reader, writer = os.pipe()
        os.close(reader)

        done = subprocess.run([sys.executable, str(SCRIPT)], env=self.env, stdout=writer,
                              stderr=subprocess.PIPE, timeout=30)
        os.close(writer)

        self.assertEqual((done.returncode, done.stderr), (0, b''))


class ProcessTest(BoardTestCase):
    def test_dead_processes_are_left_out(self):
        """Neither an exited process nor a zombie is a session."""
        gone = subprocess.Popen(['true'])
        gone.wait()
        zombie = subprocess.Popen(['true'])
        self.addCleanup(zombie.wait)
        deadline = time.time() + 20
        while not subprocess.check_output(['ps', '-o', 'stat=', '-p', str(zombie.pid)]).startswith(b'Z'):
            self.assertLess(time.time(), deadline, 'it never became a zombie')
        self.session(pid=gone.pid, name='gone')
        self.session(pid=zombie.pid, name='zombie')

        self.assertEqual(self.listed(), [])

    def test_reused_pid(self):
        """A file older than the process that has its pid isn't that process's."""
        reused, clock_moved = self.process(), self.process(argv0='/opt/claude')
        for proc in (reused, clock_moved):
            self.session(pid=proc.pid, name=str(proc.args[0]))
            os.utime(str(self.sessions / ('%d.json' % proc.pid)), (time.time() - 3600,) * 2)

        self.assertEqual([s['name'] for s in self.listed()], ['/opt/claude'])

    def test_without_ps(self):
        """Liveness still works where ps doesn't."""
        ps = self.root / 'bin' / 'ps'
        ps.write_text('#!/bin/sh\necho "ps: unknown option" >&2\nexit 1\n')
        ps.chmod(0o755)
        gone = subprocess.Popen(['true'])
        gone.wait()
        self.session(pid=gone.pid, name='gone')
        self.session(name='alive')

        self.assertEqual([s['name'] for s in self.listed()], ['alive'])

    def test_elapsed_time(self):
        """Every form ps prints is understood, and nothing else."""
        cases = {'00:07': 7, '02:03': 123, '01:00:00': 3600, '1-00:00:01': 86401,
                 '01-02:03:04': 93784, '-': None, '': None}
        for text, expected in cases.items():
            with self.subTest(text):
                self.assertEqual(board.elapsed_seconds(text), expected)


class BadFileTest(BoardTestCase):
    def test_broken_contents_are_unknown(self):
        """Whatever a live session's file holds, it is listed as unknown."""
        contents = [b'', b'{', b'{"status": "wai', b'[]', b'null', b'"x"', b'\xff\xfe\x00', b'[' * 200000,
                    b'{"status": ' + b'9' * 5000 + b'}', b'x' * (board.MAX_BYTES + 5),
                    json.dumps({'status': ['idle'], 'name': {}, 'cwd': 7, 'waitingFor': []}).encode()]
        for content in contents:
            self.session(content)

        self.assertEqual([(s['state'], s['name'], s['cwd']) for s in self.listed()],
                         [('unknown', None, None)] * len(contents))
        self.assertEqual(self.run_board().count('pid '), len(contents))

    def test_half_written_file_is_read_again(self):
        """A file caught during a write is complete on the second look."""
        pid = self.session(b'{"name": "Fix')
        self.addCleanup(setattr, board, 'SESSIONS', board.SESSIONS)
        board.SESSIONS = str(self.sessions)

        with mock.patch.object(board.time, 'sleep',
                               lambda _: self.session(pid=pid, name='Fix login')):
            found = board.live_sessions()

        self.assertEqual([s['name'] for s in found], ['Fix login'])

    def test_impossible_times(self):
        """A time that isn't milliseconds of this era is shown as not known."""
        values = ['true', '"1"', 'null', 'NaN', 'Infinity', '-1', '0', '1e400', '9' * 400,
                  str(ago(0) // 1000), str(ago(-3600)), '[]']
        for value in values:
            self.session('{"status": "idle", "statusUpdatedAt": %s}' % value)

        self.assertEqual([s['forSeconds'] for s in self.listed()], [None] * len(values))

    def test_only_state_files_are_opened(self):
        """Keys, links, pipes, folders and odd names aren't sessions."""
        pid = self.process().pid
        secret = self.sessions / ('%d.key' % pid)
        secret.write_text('{"name": "secret"}')
        (self.sessions / ('%d.json' % pid)).symlink_to(secret)
        os.mkfifo(str(self.sessions / ('%d.json' % self.process().pid)))
        (self.sessions / ('%d.json' % self.process().pid)).mkdir()
        for name in ('0.json', '-1.json', '99999999999999999999.json', '9999999999.json', 'x.json',
                     '%d.json.tmp' % pid, '0%d.json' % pid, '%d.json\n' % pid):
            (self.sessions / name).write_text('{"name": "odd"}')

        self.assertEqual(self.listed(), [])

    def test_folder_that_cannot_be_entered(self):
        """A folder that can only be listed is reported once, not file by file."""
        self.session(name='x')
        # Denied by hand, since root can enter any folder.
        denied = PermissionError(errno.EACCES, 'Permission denied')
        with mock.patch.object(board, 'SESSIONS', str(self.sessions)), \
                mock.patch.object(board.os, 'lstat', side_effect=denied):
            with self.assertRaises(PermissionError):
                board.live_sessions()
            self.assertIn("Can't read", board.frame(80, 24, False))

    @unittest.skipIf(os.getuid() == 0, 'root reads everything')
    def test_no_permission(self):
        """An unreadable file is unknown; an unreadable folder is an error."""
        pid = self.session(name='x')
        (self.sessions / ('%d.json' % pid)).chmod(0)
        self.assertEqual([s['state'] for s in self.listed()], ['unknown'])
        self.addCleanup(self.sessions.chmod, 0o755)
        for mode in (0, 0o644):
            with self.subTest(oct(mode)):
                self.sessions.chmod(mode)
                text = self.run_board(code=1)
                self.assertIn("Can't read", text)
                self.assertNotIn('Traceback', text)


class TerminalSafetyTest(BoardTestCase):
    def test_no_control_characters(self):
        """No field of a session can send anything but text to the terminal."""
        self.session(name=HOSTILE, cwd='/srv/' + HOSTILE, status='waiting', waitingFor=HOSTILE)
        self.session(cwd='/srv/' + HOSTILE, status=HOSTILE)
        for args in ([], ['--json']):
            for columns in ('30', '200'):
                with self.subTest(args=args, columns=columns):
                    text = self.run_board(*args, COLUMNS=columns)
                    bad = {c for c in text if unicodedata.category(c)[0] == 'C'} - {'\n'}
                    self.assertEqual(bad, set())
        self.assertEqual(len(self.run_board().splitlines()), 3)

    def test_json_keeps_the_exact_values(self):
        """--json escapes them but doesn't change them."""
        self.session(name=HOSTILE, cwd='/srv/' + HOSTILE)

        self.assertEqual([(s['name'], s['cwd']) for s in self.listed()],
                         [(HOSTILE, '/srv/' + HOSTILE)])

    def test_combining_marks_are_limited(self):
        """A pile of accents can't grow over the other lines."""
        self.assertEqual(board.clean('e' + '\u0301' * 50 + 'x'), 'é' + '\u0301' * 3 + 'x')
        self.assertEqual(board.clean('q' + '\u0301\u200b' * 50), 'q' + '\u0301' * 3)

    def test_arguments_in_errors(self):
        """A usage error doesn't repeat escape codes from the arguments."""
        for argument in ('\x1b[2J', '--\x1b[2J', '--watch=\x1b[2J'):
            with self.subTest(argument):
                self.assertNotIn('\x1b', self.run_board(argument, code=2))

    def test_ascii_terminal(self):
        """An encoding without the glyphs still prints the list."""
        self.session(name='ñandú', status='idle')

        text = self.run_board(PYTHONIOENCODING='ascii', PYTHONUTF8='0')

        self.assertIn('your turn', text)


class WidthTest(BoardTestCase):
    def test_fits(self):
        """No line is wider than the terminal, and state and name stay visible."""
        self.session(name='Migrate the billing worker to the new queue ' * 3, status='waiting',
                     waitingFor='permission prompt', statusUpdatedAt=ago(400000),
                     cwd='/srv/very/long/path/' * 5 + 'acme')
        self.session(name='日本語のとても長い名前のセッション' * 3, status='idle', cwd='/srv/日本語' * 9)
        self.session(name='x', status='odd')
        for columns in (1, 5, 12, 20, 30, 40, 55, 56, 57, 80, 130):
            with self.subTest(columns):
                text = self.run_board(COLUMNS=str(columns))
                self.assertLessEqual(max(map(board.width, text.splitlines())), columns)
                if columns >= 40:
                    for part in ('needs approval', '4d15h', 'Migrate', 'acme', 'your turn'):
                        self.assertIn(part, text)

    def test_character_widths(self):
        """Columns of wide, combining and decomposed text."""
        for text, columns in (('abc', 3), ('日本', 4), ('🚀', 2), ('q\u0301', 1), ('é', 1),
                              ('\u1112\u1161\u11ab', 2), ('❤\ufe0f', 1)):
            with self.subTest(text):
                self.assertEqual(board.width(board.clean(text)), columns)

    def test_last_line_is_not_erased(self):
        """Nothing is erased after a line that can fill the width (xterm eats its end)."""
        session = board.describe(1, {'name': 'n' * 99, 'cwd': '/srv/' + 'f' * 99}, 0)
        with mock.patch.object(board, 'live_sessions', lambda: [session]):
            for rows in (3, 9):
                with self.subTest(rows):
                    self.assertNotRegex(board.frame(80, rows, False), r'f\x1b')

    def test_piped_output_is_not_cut(self):
        """Without a terminal the whole name and folder are printed."""
        self.session(name='n' * 200, cwd='/srv/' + 'f' * 200)

        text = self.run_board()

        self.assertIn('n' * 200, text)
        self.assertIn('/srv/' + 'f' * 200, text)

    def test_more_sessions_than_rows(self):
        """A short screen shows the first ones and counts the rest."""
        sessions = [board.describe(i, {'status': 'idle', 'name': 'n%d' % i}, 0) for i in range(1, 9)]
        self.addCleanup(setattr, board, 'live_sessions', board.live_sessions)
        board.live_sessions = lambda: sessions
        for columns in (30, 100):
            for rows in range(1, 25):
                with self.subTest(columns=columns, rows=rows):
                    lines = board.frame(columns, rows, False).split('\r\n')
                    shown = sum(' n%d' % s['pid'] in ' '.join(lines) for s in sessions)
                    left = re.search(r'and (\d+) more', ' '.join(lines))
                    self.assertLessEqual(len(lines), rows)
                    if rows > 1:
                        self.assertEqual(shown + int(left.group(1) if left else 0), 8)


class PtyTestCase(BoardTestCase):
    def setUp(self):
        super().setUp()
        self.open_pty()

    def open_pty(self):
        """A new terminal: on macOS, one is unusable once the session it controls ends."""
        self.master, self.slave = pty.openpty()
        self.addCleanup(os.close, self.master)
        self.addCleanup(os.close, self.slave)
        self.resize(24, 100)
        self.seen = b''

    def resize(self, rows, columns):
        fcntl.ioctl(self.slave, termios.TIOCSWINSZ, struct.pack('HHHH', rows, columns, 0, 0))

    def start(self, *args, **env):
        """Run it on the pty, which becomes its controlling terminal."""
        # A suite started with `&` from a script inherits an ignored Ctrl-C.
        code = ('import fcntl, os, signal, sys, termios; os.setsid(); '
                'fcntl.ioctl(0, termios.TIOCSCTTY, 0); '
                'signal.signal(signal.SIGINT, signal.SIG_DFL); '
                'os.execv(sys.argv[1], sys.argv[1:])')
        proc = subprocess.Popen([sys.executable, '-c', code, sys.executable, str(SCRIPT), *args],
                                env=dict(self.env, **env), stdin=self.slave, stdout=self.slave,
                                stderr=self.slave)
        self.addCleanup(self.finish, proc, self.master)
        self.addCleanup(proc.kill)
        return proc

    def finish(self, proc, master=None):
        """Wait for its exit status, reading what it prints: macOS doesn't let it exit before."""
        master, deadline = master or self.master, time.time() + 20
        while proc.poll() is None:
            self.assertLess(time.time(), deadline, 'it never ended')
            if select.select([master], [], [], 0.02)[0]:
                self.seen += os.read(master, 65536)
        return proc.returncode

    def wait_for_stop(self, proc):
        deadline = time.time() + 20
        while True:
            pid, status = os.waitpid(proc.pid, os.WNOHANG | os.WUNTRACED)
            if pid:
                return self.assertTrue(os.WIFSTOPPED(status), status)
            self.assertLess(time.time(), deadline, 'it never stopped')
            time.sleep(0.02)

    def read_until(self, needle):
        """Collect output until `needle` shows up after what was already matched."""
        start, deadline = len(self.seen), time.time() + 20
        while needle not in self.seen[start:]:
            if not select.select([self.master], [], [], max(0, deadline - time.time()))[0]:
                self.fail('%r never came: %r' % (needle, self.seen))
            data = os.read(self.master, 65536)
            if not data:
                self.fail('the terminal closed before %r: %r' % (needle, self.seen))
            self.seen += data


class ColorTest(PtyTestCase):
    def test_color_only_on_request(self):
        """Colors need a terminal that isn't dumb and no NO_COLOR."""
        self.session(name='Fix login', status='waiting')
        for env, colored in (({}, True), ({'NO_COLOR': ''}, True), ({'NO_COLOR': '1'}, False),
                             ({'TERM': 'dumb'}, False)):
            with self.subTest(env):
                self.open_pty()
                proc = self.start(**env)
                self.read_until(b'Fix login')
                self.assertEqual(self.finish(proc), 0)
                self.assertEqual(b'\x1b[' in self.seen, colored)
                self.assertIn(b'needs you', self.seen)


class WatchTest(PtyTestCase):
    def test_ctrl_c_restores_the_terminal(self):
        """Ctrl-C ends it with status 0 and leaves the screen, cursor and modes as before."""
        self.session(name='Fix login', status='waiting')
        before = termios.tcgetattr(self.master)
        proc = self.start('--watch')
        self.read_until(b'Fix login')

        os.write(self.master, b'\x03')
        self.read_until(LEAVE)

        self.assertEqual(self.finish(proc), 0)
        self.assertEqual(termios.tcgetattr(self.master), before)
        self.assertEqual((self.seen.count(ENTER), self.seen.count(LEAVE)), (1, 1))
        self.assertTrue(self.seen.endswith(LEAVE))
        self.assertNotIn(b'Traceback', self.seen)

    def test_other_endings_restore_it_too(self):
        """Being told to stop, or closing the tab, goes through the same cleanup."""
        for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
            with self.subTest(signum):
                self.open_pty()
                proc = self.start('--watch')
                self.read_until(b'No live')
                proc.send_signal(signum)
                self.read_until(LEAVE)
                self.assertEqual(self.finish(proc), 128 + signum)

    def test_refreshes(self):
        """Changes, new sizes and files that vanish show up without a restart."""
        pid = self.session(name='Fix login', status='busy')
        self.start('--watch', '0.5')
        self.read_until(b'working')
        self.session(pid=pid, name='Fix login', status='waiting')
        self.read_until(b'needs you')
        (self.sessions / ('%d.json' % pid)).unlink()
        self.read_until(b'No live')

    def test_resize(self):
        """A new size is drawn at once, not at the next refresh."""
        self.session(name='Fix login', status='waiting')
        self.start('--watch', '3600')
        self.read_until(b'Fix login')

        self.resize(24, 30)

        self.read_until(b'needs you  -')

    def test_background(self):
        """`claude-signals --watch &` stops instead of covering the shell."""
        code = ('import fcntl, os, subprocess, sys, termios; os.setsid(); '
                'fcntl.ioctl(0, termios.TIOCSCTTY, 0); '
                'p = subprocess.Popen(sys.argv[1:], preexec_fn=lambda: os.setpgid(0, 0)); '
                'status = os.waitpid(p.pid, os.WUNTRACED)[1]; p.kill(); '
                'print("stopped", os.WIFSTOPPED(status), flush=True)')
        proc = subprocess.Popen([sys.executable, '-c', code, sys.executable, str(SCRIPT), '--watch'],
                                env=self.env, stdin=self.slave, stdout=self.slave, stderr=self.slave)
        self.addCleanup(self.finish, proc)
        self.addCleanup(proc.kill)

        self.read_until(b'stopped True')

        self.assertNotIn(ENTER, self.seen)

    def test_early_ctrl_c(self):
        """Ctrl-C while Python is still loading the script prints no traceback."""
        slow = self.root / 'slow'
        slow.mkdir()
        (slow / 'argparse.py').write_text('print("loading", flush=True)\nimport time\ntime.sleep(60)\n')
        proc = self.start('--watch', PYTHONPATH=str(slow))
        self.read_until(b'loading')

        os.write(self.master, b'\x03')

        self.assertEqual(self.finish(proc), -signal.SIGINT)
        self.assertNotIn(b'Traceback', self.seen)

    def test_suspend(self):
        """Ctrl-Z gives the terminal back, and `fg` draws again."""
        proc = subprocess.Popen([sys.executable, str(SCRIPT), '--watch'], env=self.env,
                                stdin=self.slave, stdout=self.slave, stderr=self.slave,
                                preexec_fn=lambda: os.setpgid(0, 0))
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        self.read_until(b'No live')

        proc.send_signal(signal.SIGTSTP)
        self.read_until(LEAVE)
        self.wait_for_stop(proc)
        proc.send_signal(signal.SIGCONT)
        self.read_until(ENTER)
        self.read_until(b'No live')

        self.assertIsNone(proc.poll())

    def test_bad_arguments(self):
        """No terminal, two modes at once or a silly interval are usage errors."""
        for args in (['--watch'], ['--watch', '--json'], ['--watch', '0'], ['--watch', 'nan'],
                     ['--watch', 'x']):
            with self.subTest(args):
                self.assertIn('usage:', self.run_board(*args, code=2))


if __name__ == '__main__':
    unittest.main()
