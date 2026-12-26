"""Tests for the hooks: run the real scripts against a temporary HOME."""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent / 'hooks'
SESSION = 'session-1'


def in_terminal(command):
    """argv that runs a shell command on a pty of its own, output on stdout."""
    if sys.platform == 'darwin':
        return ['script', '-q', '/dev/null', 'sh', '-c', command]
    return ['script', '-qc', command, '/dev/null']


class HookTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.env = {'HOME': str(self.home), 'PATH': os.environ['PATH'], 'LC_ALL': 'C.UTF-8'}

    def title(self, script, *args, **payload):
        """The tab title a hook asks for, given the payload it gets on stdin."""
        payload = dict({'session_id': SESSION, 'cwd': '/work/folder'}, **payload)
        out = subprocess.run(['sh', str(HOOKS / script), *args], input=json.dumps(payload),
                             env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        sequence = json.loads(out.stdout)['terminalSequence']
        return sequence[len('\x1b]0;'):-len('\x07')]


class PermissionGlyphTest(HookTest):
    def test_question(self):
        """An AskUserQuestion request shows the question glyph."""
        self.assertEqual(self.title('term-perm.sh', tool_name='AskUserQuestion'), '✦ folder')

    def test_permission_that_mentions_the_question_tool(self):
        """A permission whose input or cwd only mentions AskUserQuestion is still a permission."""
        for payload in (
            {'tool_name': 'Bash', 'tool_input': {'command': 'grep -r AskUserQuestion hooks/'}},
            {'tool_name': 'Bash', 'tool_input': {'command': 'echo \'"tool_name":"AskUserQuestion"\''}},
            {'tool_name': 'Write', 'tool_input': {'tool_name': 'AskUserQuestion'}},
            {'tool_name': 'Bash', 'transcript_path': '/x/AskUserQuestion.jsonl'},
        ):
            with self.subTest(payload):
                self.assertEqual(self.title('term-perm.sh', **payload), '✿ folder')

    def test_unreadable_payload(self):
        """A payload that can't be parsed falls back to the permission glyph."""
        out = subprocess.run(['sh', str(HOOKS / 'term-perm.sh')], input='AskUserQuestion {',
                             env=dict(self.env, CLAUDE_TITLE='fallback'),
                             capture_output=True, text=True, timeout=30)
        self.assertIn('✿ fallback', json.loads(out.stdout)['terminalSequence'])


class ConversationNameTest(HookTest):
    def write_rename(self, config, name, **extra):
        (config / 'sessions').mkdir(parents=True)
        (config / 'sessions' / '123.json').write_text(
            json.dumps(dict({'sessionId': SESSION, 'name': name}, **extra)))

    def write_ai_title(self, config, title):
        (config / 'projects' / 'p').mkdir(parents=True)
        (config / 'projects' / 'p' / (SESSION + '.jsonl')).write_text(
            json.dumps({'type': 'ai-title', 'aiTitle': title}, separators=(',', ':')) + '\n')

    def test_default_config_dir(self):
        """Without CLAUDE_CONFIG_DIR the name comes from ~/.claude."""
        self.write_rename(self.home / '.claude', 'renamed')
        self.assertEqual(self.title('term-title.sh', '✦'), '✦ renamed')

    def test_rename_in_custom_config_dir(self):
        """A /rename name is read from CLAUDE_CONFIG_DIR, not from ~/.claude."""
        self.write_rename(self.home / '.claude', 'stale')
        self.write_rename(self.home / 'custom', 'renamed')
        self.env['CLAUDE_CONFIG_DIR'] = str(self.home / 'custom')
        self.assertEqual(self.title('term-title.sh', '✦'), '✦ renamed')

    def test_config_dir_with_glob_characters(self):
        """Brackets in CLAUDE_CONFIG_DIR are taken literally."""
        self.write_rename(self.home / 'cfg[1]', 'renamed')
        self.env['CLAUDE_CONFIG_DIR'] = str(self.home / 'cfg[1]')
        self.assertEqual(self.title('term-title.sh', '✦'), '✦ renamed')

    def test_ai_title_in_custom_config_dir(self):
        """The transcript is looked up by session id under CLAUDE_CONFIG_DIR."""
        self.write_ai_title(self.home / 'custom', 'AI title')
        self.env['CLAUDE_CONFIG_DIR'] = str(self.home / 'custom')
        self.assertEqual(self.title('term-title.sh', '✦'), '✦ AI title')

    def test_derived_name_does_not_outrank_the_ai_title(self):
        """A name Claude derived from the folder gives way to the AI title."""
        self.write_rename(self.home / 'custom', 'folder-d6', nameSource='derived')
        self.write_ai_title(self.home / 'custom', 'AI title')
        self.env['CLAUDE_CONFIG_DIR'] = str(self.home / 'custom')
        self.assertEqual(self.title('term-title.sh', '✦'), '✦ AI title')


@unittest.skipUnless(shutil.which('script') and shutil.which('bash'), 'needs script and bash')
class BackgroundShellFallbackTest(HookTest):
    """term-busy.sh's process scan, which decides when there is no session state file.

    A bash posing as `claude` owns a pty and the background shell, and runs the
    Stop hook as Claude Code would.
    """

    def tab_output(self, child):
        """What reaches the tab after a turn ends with `child` running."""
        config = self.home / '.claude'
        config.mkdir()
        (config / 'terminal-signals.debug').touch()
        os.mkfifo(self.home / 'fifo')
        (self.home / 'payload').write_text(
            json.dumps({'session_id': SESSION, 'cwd': '/work/folder'}))
        owner = self.home / 'owner.sh'
        owner.write_text('''
            bash -c {child} &
            child=$!
            sh {hook} < "$HOME/payload"
            for _ in $(seq 100); do
              grep -q '^defer ' "$HOME/.claude/terminal-signals.log" && break
              sleep 0.1
            done
            while ps -eww -o command= | grep -F "$HOME" | grep -q '[t]erm-defer.sh'; do
              sleep 0.1
            done
            kill $child
        '''.format(child=shlex.quote(child), hook=shlex.quote(str(HOOKS / 'term-busy.sh'))))
        out = subprocess.run(
            in_terminal('exec bash -c ' + shlex.quote('exec -a claude bash %s' % shlex.quote(str(owner)))),
            env=dict(self.env, TERM_DEFER_WAIT='0.1', TERM_DEFER_CUSHION='0', SHELL='/bin/sh'),
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        self.assertIn('defer owner=', (config / 'terminal-signals.log').read_text(), out.stdout)
        return out.stdout

    def tool_shell(self, command, redirect=''):
        """A shell wrapped the way Claude Code wraps a Bash tool call."""
        return ('source {home}/shell-snapshots/snapshot-1.sh 2>/dev/null || true && '
                'eval {command}{redirect} && pwd -P >| {home}/cwd').format(
                    home=self.home, command=shlex.quote(command), redirect=redirect)

    def test_plain_command(self):
        """A running tool shell with the /dev/null redirect counts as work."""
        child = self.tool_shell('read -r _ < %s/fifo' % self.home, ' < /dev/null')
        self.assertIn('⧗ folder', self.tab_output(child))

    def test_heredoc_command(self):
        """A heredoc command, which has no /dev/null redirect, counts as work too."""
        child = self.tool_shell('cat <<EOF >/dev/null; read -r _ < %s/fifo\nx\nEOF' % self.home)
        self.assertIn('⧗ folder', self.tab_output(child))

    def test_unrelated_child(self):
        """Other children of claude, such as MCP servers, don't count."""
        self.assertNotIn('⧗', self.tab_output('read -r _ < %s/fifo && true < /dev/null' % self.home))


if __name__ == '__main__':
    unittest.main()
