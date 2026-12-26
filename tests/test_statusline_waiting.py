"""Tests for the statusline's count of other sessions blocked on you.

The sessions are invented and the whole thing runs in a temporary HOME.
"""
import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

from test_claude_signals import BoardTestCase

REPO = Path(__file__).resolve().parent.parent
BASH = '/bin/bash' if os.path.exists('/bin/bash') else 'bash'   # 3.2 on macOS
ESCAPES_RE = re.compile(r'\x1b\[[0-9;]*m|\x1b\]8;;[^\x07]*\x07')
MARGIN = 4


class StatuslineTestCase(BoardTestCase):
    def setUp(self):
        super().setUp()
        self.env = {k: v for k, v in self.env.items()
                    if not k.startswith(('CLAUDE_STATUSLINE_', 'CLAUDE_CODE_'))}
        self.folder = self.root / 'project'
        self.folder.mkdir()
        self.calls = self.root / 'python-calls'
        python = self.root / 'bin' / 'python3'
        python.write_text('#!/bin/sh\necho "$@" >> "%s"\nexec "%s" "$@"\n' % (self.calls, sys.executable))
        python.chmod(0o755)

    def bar(self, columns=200, script=REPO / 'statusline' / 'statusline.sh', session_id='mine', **env):
        """The visible text of the bar, which must come out without errors."""
        payload = {
            'session_id': session_id,
            'model': {'id': 'claude-test', 'display_name': 'Claude'},
            'effort': {'level': 'high'},
            'workspace': {'current_dir': str(self.folder)},
            'context_window': {'total_input_tokens': 50000, 'context_window_size': 200000},
        }
        done = subprocess.run([BASH, str(script)], input=json.dumps(payload).encode(),
                              env=dict(self.env, COLUMNS=str(columns), **env),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        # Without en_US.UTF-8, bash warns about the locale whatever this feature does.
        errors = [ln for ln in done.stderr.splitlines() if b'setlocale' not in ln]
        self.assertEqual((done.returncode, errors), (0, []))
        text = ESCAPES_RE.sub('', done.stdout.decode())
        self.assertIn('Claude', text)
        return text.rstrip('\n')

    def assert_waiting(self, count, **kwargs):
        found = re.findall(r'✦ (\d+) waiting', self.bar(**kwargs))
        self.assertEqual(found, [str(count)] if count else [])

    def board_runs(self):
        return self.calls.read_text().count('--others-waiting') if self.calls.exists() else 0


class CountTest(StatuslineTestCase):
    def test_counts_only_blocked_sessions(self):
        """Finished, working and unknown sessions don't count."""
        for status in ('waiting', 'idle', 'busy', 'shell', 'odd', 'waiting'):
            self.session(status=status, sessionId='s', waitingFor='permission prompt')

        self.assert_waiting(2)

    def test_nothing_waiting(self):
        """The bar is the usual one, and the session files are never parsed."""
        usual = self.bar()
        self.session(status='idle', name='waiting for CI')
        self.session(status='busy', name='no "waiting" here')

        self.assertEqual(self.bar(), usual)
        self.assertEqual(self.board_runs(), 0)

    def test_own_session_by_id(self):
        """The bar's own session doesn't count, even from another process."""
        self.session(status='waiting', sessionId='mine')
        self.assert_waiting(0)

        self.session(status='waiting', sessionId='other')
        self.assert_waiting(1)

    def test_own_session_by_process(self):
        """Nor does it when its file has an older session id, or none."""
        self.session(pid=os.getpid(), status='waiting', sessionId='before /clear')
        self.assert_waiting(0)

        self.session(pid=os.getpid(), status='waiting')
        self.assert_waiting(0, session_id='')

    def test_session_started_from_another(self):
        """Only the closest session up the process tree is the bar's own."""
        self.session(pid=os.getppid(), status='waiting', sessionId='outer')
        self.session(pid=os.getpid(), status='waiting', sessionId='before /clear')

        self.assert_waiting(1)

    def test_drawn_from_inside_another(self):
        """When a file has the bar's own id, the session it runs under is another one."""
        self.session(status='waiting', sessionId='mine')
        self.session(pid=os.getpid(), status='waiting', sessionId='outer')

        self.assert_waiting(1)

    def test_missing_ids_are_not_the_same_session(self):
        """Without an id on either side, another session still counts."""
        self.session(status='waiting')

        self.assert_waiting(1, session_id='')

    def test_dead_and_stale_files(self):
        """A dead process, or a pid reused since the file was written, doesn't count."""
        gone = subprocess.Popen(['true'])
        gone.wait()
        self.session(pid=gone.pid, status='waiting')
        reused = self.session(status='waiting')
        os.utime(str(self.sessions / ('%d.json' % reused)), (1.7e9, 1.7e9))

        self.assert_waiting(0)

    def test_turned_off(self):
        """CLAUDE_STATUSLINE_WAITING=0 hides it and reads nothing."""
        self.session(status='waiting')

        self.assert_waiting(0, CLAUDE_STATUSLINE_WAITING='0')
        self.assertEqual(self.board_runs(), 0)

    def test_a_name_is_not_a_state(self):
        """A session called "waiting" isn't one."""
        self.session(status='busy', name='waiting')

        self.assert_waiting(0)

    def test_installed(self):
        """It works from the install dir, also without the command."""
        subprocess.run([BASH, str(REPO / 'install.sh'), '--no-command', '--no-hooks', '--no-color'],
                       env=self.env, stdout=subprocess.DEVNULL, check=True, timeout=60)
        self.session(status='waiting')

        self.assert_waiting(1, script=self.home / '.claude' / 'terminal-signals' / 'statusline.sh')

    def test_config_dir(self):
        """CLAUDE_CONFIG_DIR is used, spaces included."""
        self.session(status='waiting')
        other = self.root / 'my config'
        (other / 'sessions').mkdir(parents=True)
        self.assert_waiting(0, CLAUDE_CONFIG_DIR=str(other))

        self.sessions = other / 'sessions'
        self.session(status='waiting')
        self.session(status='waiting')

        self.assert_waiting(2, CLAUDE_CONFIG_DIR=str(other))


class FailureTest(StatuslineTestCase):
    def test_damaged_files(self):
        """Whatever the files hold, the bar is drawn and the good ones count."""
        for content in (b'', b'"waiting"', b'{"status": "waiting"', b'["waiting"]', b'\xff"waiting"\x00',
                        b'{"status": ["waiting"]}', b'{"status": {"kind": "waiting"}}',
                        b'{"state": "waiting"}', b'[' * 100000 + b'"waiting"'):
            self.session(content)
        self.assert_waiting(0)

        self.session(status='waiting', sessionId=['odd'])

        self.assert_waiting(1)

    def test_odd_entries(self):
        """Pipes, folders and dangling links neither block nor break it."""
        os.mkfifo(str(self.sessions / '1.json'))
        (self.sessions / '2.json').mkdir()
        (self.sessions / '3.json').symlink_to('nowhere')
        self.assert_waiting(0)

        self.session(status='waiting')

        self.assert_waiting(1)

    def test_no_sessions_folder(self):
        """A missing folder, or a file in its place, shows nothing."""
        self.sessions.rmdir()
        self.assert_waiting(0)

        self.sessions.write_text('"waiting"')

        self.assert_waiting(0)

    @unittest.skipIf(os.getuid() == 0, 'root reads everything')
    def test_no_permission(self):
        """Unreadable files and folders show nothing."""
        pid = self.session(status='waiting')
        (self.sessions / ('%d.json' % pid)).chmod(0)
        self.assert_waiting(0)

        self.addCleanup(self.sessions.chmod, 0o755)
        self.sessions.chmod(0)

        self.assert_waiting(0)

    def test_broken_helper(self):
        """A claude-signals.py that is missing, older or crashes shows nothing."""
        self.session(status='waiting')
        installed = self.root / 'installed'
        installed.mkdir()
        script = installed / 'statusline.sh'
        script.write_bytes((REPO / 'statusline' / 'statusline.sh').read_bytes())
        self.assert_waiting(0, script=script)

        for source in ('import sys; sys.exit("unrecognized arguments")', 'print("oops")', 'print("-1")'):
            with self.subTest(source):
                (installed / 'claude-signals.py').write_text(source)
                self.assert_waiting(0, script=script)

    def test_without_ps(self):
        """Without a usable ps nothing is shown: a stale file can't be told apart."""
        ps = self.root / 'bin' / 'ps'
        ps.write_text('#!/bin/sh\nexit 1\n')
        ps.chmod(0o755)
        self.session(status='waiting')

        self.assert_waiting(0)


class WidthTest(StatuslineTestCase):
    def test_never_wider(self):
        """It takes its room from the gap, then loses its word, and goes before the bar overflows."""
        widths = range(20, 140, 3)
        usual = {columns: self.bar(columns) for columns in widths}
        self.session(status='waiting')
        shown = {columns: self.bar(columns) for columns in widths}

        for columns in widths:
            with self.subTest(columns):
                self.assertLessEqual(len(shown[columns]), max(columns - MARGIN, len(usual[columns])))
        self.assertEqual(len(shown[137]), len(usual[137]))
        self.assertIn('✦ 1 waiting', shown[137])
        self.assertRegex(' '.join(shown.values()), r'✦ 1 (?!waiting)')
        self.assertNotIn('✦', shown[20])


if __name__ == '__main__':
    unittest.main()
