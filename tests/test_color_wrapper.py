"""Tests for the zsh `claude` wrapper, against a fake `claude` that echoes its argv."""
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

WRAPPER = Path(__file__).resolve().parent.parent / 'shell' / 'claude-session-color.zsh'
TITLE_RESET = '\x1b]0;zsh\x07'


@unittest.skipUnless(shutil.which('zsh') and shutil.which('script'), 'needs zsh and script')
class ColorWrapperTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        fake = self.home / 'bin' / 'claude'
        fake.parent.mkdir()
        fake.write_text('#!/bin/sh\nfor a in "$@"; do printf "ARG<%s>\\n" "$a"; done\n')
        fake.chmod(0o755)

    def launch(self, *args, terminal=True):
        """Run `claude <args>` through the wrapper; return (argv it launched, raw output)."""
        script = self.home / 'run.zsh'
        script.write_text('source %s\nclaude %s\n' % (shlex.quote(str(WRAPPER)), shlex.join(args)))
        command = ['zsh', str(script)]
        if terminal and sys.platform == 'darwin':
            command = ['script', '-q', '/dev/null'] + command
        elif terminal:
            command = ['script', '-qc', shlex.join(command), '/dev/null']
        out = subprocess.run(
            command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
            env={'HOME': str(self.home), 'SHELL': shutil.which('zsh'),
                 'PATH': '%s:%s' % (self.home / 'bin', os.environ['PATH'])}).stdout
        return re.findall(r'ARG<(.*?)>\r?\n', out), out

    def assert_colored(self, *args):
        argv, _ = self.launch(*args)
        self.assertRegex(argv[0] if argv else '', r'^/color \w+$')
        self.assertEqual(argv[1:], list(args))

    def assert_untouched(self, *args):
        self.assertEqual(self.launch(*args)[0], list(args))

    def test_option_values_are_not_a_prompt(self):
        """A session with options but no prompt gets a color, and its argv is kept."""
        for args in (
            [],
            ['--model', 'opus'],
            ['--model=opus'],
            ['--resume', 'abc'],
            ['-r', 'abc', '--fork-session'],
            ['--resume'],
            ['--continue', '--effort', 'high'],
            ['--name', '-odd name'],
            ['--append-system-prompt', '--print'],
            ['--add-dir', '../a', '../b', '--verbose'],
            ['--allowedTools', 'Bash(git *)', 'Edit', '--model', 'opus'],
            ['--tools', ''],
            ['--debug', 'hooks', '-w', 'feature'],
            ['--debug', '--worktree', '--chrome'],
            ['-napp', '-wpath'],
        ):
            with self.subTest(args):
                self.assert_colored(*args)

    def test_prompts_pass_through(self):
        """A prompt of the user's own is never clobbered."""
        for args in (
            ['fix the bug'],
            ['--model', 'opus', 'fix the bug'],
            ['--model=opus', 'fix the bug'],
            ['fix the bug', '--model', 'opus'],
            ['--resume', 'abc', 'fix the bug'],
            ['--add-dir=../a', 'fix the bug'],
            ['--add-dir', '../a', '--verbose', 'fix the bug'],
            ['--verbose', 'fix the bug'],
            ['--resume', '--', 'fix the bug'],
            ['--', '--model'],
            [''],
        ):
            with self.subTest(args):
                self.assert_untouched(*args)

    def test_subcommands_pass_through(self):
        """Subcommands keep their argv, with or without options before them."""
        for args in (['mcp', 'list'], ['update'], ['--model', 'opus', 'mcp', 'list'],
                     ['mcp', 'add', '--model', 'x']):
            with self.subTest(args):
                self.assert_untouched(*args)

    def test_unknown_options_pass_through(self):
        """The value of an option the wrapper doesn't know might be a prompt."""
        self.assert_untouched('--brand-new-option', 'value')

    def test_sessions_outside_this_terminal_pass_through(self):
        """Background, cloud and desktop sessions don't get a /color prompt."""
        for args in (['--bg', '--model', 'opus'], ['--cloud', 'fix the bug', '--model', 'opus'],
                     ['--cloud=fix the bug'], ['--desktop', '--resume', 'abc'],
                     ['--model', 'opus', '--remote'], ['--environment', 'ccpool_1'], ['--teleport', 'abc']):
            with self.subTest(args):
                self.assert_untouched(*args)

    def test_print_mode_passes_through(self):
        """Headless runs keep their argv and leave the tab title alone."""
        for args in (['-p', 'hi'], ['--print'], ['--model', 'opus', '-p'],
                     ['--allowedTools', 'Bash', '-p', 'hi'], ['hi', '-p'], ['-cp'],
                     ['-pc'], ['--permission-mode', 'plan', '-vp'], ['--model', 'opus', '-cp'],
                     ['--resume', '-p', 'hi']):
            with self.subTest(args):
                argv, out = self.launch(*args)
                self.assertEqual(argv, args)
                self.assertNotIn(TITLE_RESET, out)

    def test_no_terminal_passes_through(self):
        """Without a TTY there is no color, whatever the options."""
        argv, out = self.launch('--model', 'opus', terminal=False)
        self.assertEqual(argv, ['--model', 'opus'])
        self.assertNotIn(TITLE_RESET, out)

    def test_exit_cleans_up(self):
        """An interactive launch resets the tab title and releases its color."""
        _, out = self.launch('--model', 'opus')
        self.assertIn(TITLE_RESET, out)
        self.assertEqual(list((self.home / '.claude' / 'session-colors').iterdir()), [])


if __name__ == '__main__':
    unittest.main()
