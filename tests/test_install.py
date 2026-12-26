"""End-to-end tests for install.sh and uninstall.sh, each run in a throwaway HOME.

    python3 -m unittest discover -s tests -v
"""
import json
import os
import pwd
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BASH = '/bin/bash' if os.path.exists('/bin/bash') else 'bash'   # 3.2 on macOS
REDIRECTS = ('CLAUDE_CONFIG_DIR', 'ZDOTDIR')
PEON = '/opt/peon-ping/peon.sh'
ZSHRC = '# mine\nexport FOO=1\nalias gs="git status"\n'


def sandbox_env(home, **extra):
    env = {k: v for k, v in os.environ.items() if k not in REDIRECTS}
    env.update(HOME=str(home), **extra)
    return env


def assert_sandboxed(env):
    """Refuse to run a script that could reach the real configuration."""
    temp = Path(tempfile.gettempdir()).resolve()
    home = Path(env.get('HOME') or '/').resolve()
    real = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    if temp not in home.parents or home == real or home in real.parents:
        raise RuntimeError('refusing to run: HOME=%s is not a temp folder' % home)
    for name in REDIRECTS:
        value = env.get(name)
        if value is not None and home not in Path(value).resolve().parents:
            raise RuntimeError('refusing to run: %s points outside the temp HOME' % name)


class ScriptTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve() / 'home'
        self.claude = self.home / '.claude'
        self.claude.mkdir(parents=True)
        self.settings = self.claude / 'settings.json'
        self.zshrc = self.home / '.zshrc'

    def run_script(self, script, *args, cwd=None, code=0, repo=REPO, **env):
        env = sandbox_env(self.home, **env)
        assert_sandboxed(env)
        done = subprocess.run([BASH, str(repo / script), *map(str, args)], env=env,
                              cwd=str(cwd or self.home), stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, encoding='utf-8', timeout=60)
        self.assertEqual(done.returncode, code, done.stdout)
        return done.stdout

    def install(self, *args, **kwargs):
        return self.run_script('install.sh', *args, **kwargs)

    def uninstall(self, *args, **kwargs):
        return self.run_script('uninstall.sh', *args, **kwargs)

    def write_settings(self, cfg):
        self.settings.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')

    def read_settings(self):
        return json.loads(self.settings.read_text(encoding='utf-8'))

    def commands(self, event=None):
        hooks = self.read_settings().get('hooks', {})
        return [h['command'] for name, groups in hooks.items() if event in (None, name)
                for g in groups for h in g['hooks']]


class SandboxTest(unittest.TestCase):
    def test_refuses_the_real_home(self):
        """A HOME outside the temp folder is rejected."""
        with self.assertRaises(RuntimeError):
            assert_sandboxed({'HOME': pwd.getpwuid(os.getuid()).pw_dir})

    def test_refuses_redirected_config(self):
        """A config variable that escapes the temp HOME is rejected."""
        with tempfile.TemporaryDirectory() as home:
            for name in REDIRECTS:
                with self.subTest(name), self.assertRaises(RuntimeError):
                    assert_sandboxed({'HOME': home, name: '/etc'})

    def test_drops_inherited_redirects(self):
        """The environment handed to the scripts never carries them over."""
        self.assertFalse(set(REDIRECTS) & set(sandbox_env('/tmp/x')))


class RoundTripTest(ScriptTestCase):
    def test_leaves_user_configuration_intact(self):
        """Installing twice and uninstalling gives back the same settings and .zshrc."""
        before = {
            'model': 'opus',
            'statusLine': {'type': 'command', 'command': 'bash ~/bin/statusline.sh'},
            'hooks': {
                'PreToolUse': [{'matcher': 'Bash', 'hooks': [
                    {'type': 'command', 'command': 'echo ñandú ✦'}]}],
                'Stop': [{'hooks': [{'type': 'command', 'command': 'say done'}]}],
            },
        }
        self.write_settings(before)
        self.zshrc.write_text(ZSHRC)

        self.install()
        self.install()
        installed = self.commands()
        self.uninstall('--purge')

        self.assertEqual(sum('term-title.sh' in c for c in installed), 1)
        self.assertEqual(self.read_settings(), before)
        self.assertEqual(self.zshrc.read_text(), ZSHRC)
        self.assertFalse((self.claude / 'terminal-signals').exists())

    def test_zshrc_bytes_survive(self):
        """Non-UTF-8 bytes and odd line breaks in .zshrc aren't rewritten."""
        content = b"PS1='\xff\xfe'\nA='x\x0cy'\r\n# \xe2\x80\xa8 end\n"
        self.zshrc.write_bytes(content)

        self.install()
        self.uninstall()

        self.assertEqual(self.zshrc.read_bytes(), content)

    def test_similar_script_names_are_not_ours(self):
        """iterm-title.sh contains term-title.sh but belongs to the user."""
        before = {'hooks': {'PreToolUse': [{'hooks': [
            {'type': 'command', 'command': '~/bin/iterm-title.sh'}]}]}}
        self.write_settings(before)

        self.install()
        self.uninstall()

        self.assertEqual(self.read_settings(), before)

    def test_every_backup_is_kept(self):
        """The original survives in a backup even with several runs per second."""
        self.write_settings({'model': 'opus'})
        original = self.settings.read_text()
        self.zshrc.write_text(ZSHRC)

        self.install()
        self.uninstall()
        self.install()

        backups = [p.read_text() for p in self.claude.glob('settings.json.bak.*')]
        self.assertEqual(len(backups), 3)
        self.assertIn(original, backups)
        self.assertEqual(len(list(self.home.glob('.zshrc.bak.*'))), 1)

    def test_symlinked_dotfiles_stay_symlinks(self):
        """Replacing the file in one step writes through the link."""
        real = self.home / 'dotfiles.json'
        real.write_text('{"model": "opus"}')
        self.settings.symlink_to(real)

        self.install()

        self.assertTrue(self.settings.is_symlink())
        self.assertIn('term-title.sh', real.read_text())

    @unittest.skipIf(os.getuid() == 0, 'root can write to read-only files')
    def test_read_only_settings_are_respected(self):
        """Replacing the file doesn't get around its permissions."""
        self.install()
        before = self.settings.read_text()
        self.settings.chmod(0o444)

        self.uninstall(code=1)

        self.assertEqual(self.settings.read_text(), before)

    def test_mode_and_owner_are_kept(self):
        """The replaced file is still private and still belongs to the same user."""
        self.write_settings({})
        self.settings.chmod(0o600)
        if os.getuid() == 0:
            os.chown(str(self.settings), 65534, 65534)
        before = self.settings.stat()

        self.install()

        after = self.settings.stat()
        self.assertEqual((after.st_mode, after.st_uid, after.st_gid),
                         (before.st_mode, before.st_uid, before.st_gid))

    def test_file_of_a_group_the_user_is_not_in(self):
        """The group can't be copied to a new file, so the original is edited in place."""
        fd, name = tempfile.mkstemp(dir='/tmp')   # gets the group `wheel` on macOS
        os.write(fd, b'{"model": "opus"}')
        os.close(fd)
        shutil.move(name, str(self.settings))
        before = self.settings.stat()
        if os.getuid() == 0 or before.st_gid in os.getgroups() + [os.getgid()]:
            self.skipTest("can't create such a file here")

        self.install()
        installed = self.commands()
        self.uninstall('--purge')

        self.assertTrue(installed)
        self.assertEqual(self.read_settings()['model'], 'opus')
        self.assertEqual(self.settings.stat().st_gid, before.st_gid)
        self.assertEqual(list(self.claude.glob('.terminal-signals.*')), [])

    def test_modules_in_the_current_folder_are_ignored(self):
        """A json.py next to the user doesn't run inside the scripts."""
        for name in ('json', 'copy', 'os'):
            (self.home / (name + '.py')).write_text('raise SystemExit("shadowed")')

        self.install()
        self.uninstall()

        self.assertEqual(self.commands(), [])

    def test_unwritable_zshrc_is_an_error(self):
        """bash 3.2 doesn't stop by itself when the append fails."""
        output = self.install(code=1, ZDOTDIR=str(self.home / 'missing'))

        self.assertNotIn('Added color wrapper', output)

    def test_own_statusline_is_removed(self):
        """The statusLine the installer set goes away and is reported."""
        self.install()

        output = self.uninstall()

        self.assertNotIn('statusLine', self.read_settings())
        self.assertIn('Removed hooks and statusline', output)

    def test_peon_ping_is_wrapped_and_unwrapped(self):
        """peon-ping's command is gated once, then gets its command back."""
        peon = [{'hooks': [{'type': 'command', 'command': PEON}]}]
        self.write_settings({'hooks': {'Stop': peon, 'Notification': peon}})

        self.install()
        self.install()
        wrapped = self.commands('Notification')
        self.uninstall()

        gate = self.claude / 'terminal-signals' / 'term-done.sh'
        self.assertEqual(wrapped, ['sh "%s" %s' % (gate, PEON)])
        self.assertEqual(self.commands(), [PEON, PEON])


class PurgeTest(ScriptTestCase):
    def test_foreign_files_survive(self):
        """Only the installer's files leave a folder shared with the user."""
        mybin = self.home / 'mybin'
        (mybin / 'agents' / 'team').mkdir(parents=True)
        (mybin / 'agents' / 'team' / 'empty').touch()
        (mybin / 'backup.sh').write_text('mine')
        self.install('--dir', mybin)

        output = self.uninstall('--purge', '--dir', mybin)

        left = sorted(p.name for p in mybin.rglob('*') if p.is_file())
        self.assertEqual(left, ['backup.sh', 'empty'])
        self.assertIn('Kept %s' % mybin, output)

    def test_same_named_file_survives(self):
        """A statusline.sh that isn't from this project is kept."""
        mybin = self.home / 'mybin'
        mybin.mkdir()
        (mybin / 'statusline.sh').write_text('echo mine')

        self.uninstall('--purge', '--dir', mybin)

        self.assertEqual((mybin / 'statusline.sh').read_text(), 'echo mine')

    def test_statusline_of_a_same_named_file_is_kept(self):
        """The statusLine that runs the user's own statusline.sh stays."""
        mybin = self.home / 'mybin'
        mybin.mkdir()
        (mybin / 'statusline.sh').write_text('echo mine')
        before = {'statusLine': {'type': 'command', 'command': 'bash "%s/statusline.sh"' % mybin}}
        self.write_settings(before)

        self.uninstall('--purge', '--dir', mybin)

        self.assertEqual(self.read_settings(), before)

    def test_files_still_in_use_are_kept(self):
        """Hand-written references stop the purge instead of being left dangling."""
        base = '~/.claude/terminal-signals'
        gates = (base, '"$HOME"/.claude/terminal-signals', '%s//terminal-signals' % self.claude,
                 '"$CLAUDE_CONFIG_DIR"/terminal-signals',
                 '${CLAUDE_CONFIG_DIR:-$HOME/.claude}/terminal-signals')
        cases = {
            'statusLine': ({'statusLine': {'command': 'cd %s && bash ./statusline.sh' % base}}, ''),
            '.zshrc': ({}, '[ -n "$X" ] && source "$HOME/.claude/terminal-signals/claude-session-color.zsh"\n'),
        }
        for gate in gates:
            cases[gate] = ({'hooks': {'Stop': [{'hooks': [
                {'type': 'command', 'command': 'bash %s/term-done.sh afplay x' % gate}]}]}}, '')
        self.install('--no-hooks', '--no-statusline', '--no-color')
        for name, (cfg, zshrc) in cases.items():
            with self.subTest(name):
                self.write_settings(cfg)
                self.zshrc.write_text(zshrc)

                output = self.uninstall('--purge', code=1)

                self.assertIn("Didn't purge", output)
                self.assertEqual(len(list((self.claude / 'terminal-signals').iterdir())), 12)

    def test_escaped_or_differently_cased_references_are_kept(self):
        """A path spelled with \\-escaped spaces or another case still counts as in use."""
        folder = self.home / 'My Dir'
        self.install('--no-hooks', '--no-statusline', '--no-color', '--dir', folder)
        for path in ('~/My\\ Dir', '"$HOME/my dir"'):
            with self.subTest(path):
                self.write_settings({'hooks': {'Stop': [{'hooks': [
                    {'type': 'command', 'command': 'sh %s/term-done.sh afplay x' % path}]}]}})

                output = self.uninstall('--purge', '--dir', folder, code=1)

                self.assertIn("Didn't purge", output)
                self.assertEqual(len(list(folder.iterdir())), 11)

    def test_reference_to_a_folder_with_an_apostrophe_is_kept(self):
        """Quotes that belong to the folder's name don't hide the reference."""
        folder = self.home / "it's"
        self.install('--no-hooks', '--no-statusline', '--no-color', '--dir', folder)
        self.write_settings({'hooks': {'Stop': [{'hooks': [
            {'type': 'command', 'command': 'bash "%s/term-done.sh" afplay x' % folder}]}]}})

        self.assertIn("Didn't purge", self.uninstall('--purge', '--dir', folder, code=1))

    def test_references_under_a_home_with_an_apostrophe_are_kept(self):
        """`~` and $HOME expand to the same spelling as the install dir."""
        self.home = self.home / "o'brien"
        self.home.mkdir()
        self.install('--no-hooks', '--no-statusline', '--no-color')
        for base in ('~', '"$HOME"', '"%s"' % self.home):
            with self.subTest(base):
                (self.home / '.zshrc').write_text(
                    'source %s/.claude/terminal-signals/claude-session-color.zsh\n' % base)

                self.assertIn("Didn't purge", self.uninstall('--purge', code=1))

    def test_dir_in_another_case(self):
        """Where paths ignore case, the statusLine goes away with its files."""
        self.install('--dir', self.home / 'MyBin')
        if not (self.home / 'mybin').exists():
            self.skipTest('case-sensitive file system')

        self.uninstall('--purge', '--dir', self.home / 'mybin')

        self.assertNotIn('statusLine', self.read_settings())
        self.assertFalse((self.home / 'MyBin').exists())

    def test_unrelated_use_of_a_shared_folder_does_not_block(self):
        """Only references to the project's files count."""
        mybin = self.home / 'mybin'
        self.install('--dir', mybin)
        cfg = self.read_settings()
        cfg['hooks']['Stop'].append({'hooks': [{'type': 'command', 'command': '%s/mine.sh' % mybin}]})
        cfg['permissions'] = {'allow': ['Bash(%s/term-done.sh)' % mybin]}
        self.write_settings(cfg)

        self.uninstall('--purge', '--dir', mybin)

        self.assertFalse(mybin.exists())

    def test_wrong_dir_is_not_reported_as_purged(self):
        """Purging a folder without our files says so."""
        self.install('--dir', self.home / 'ts')

        output = self.uninstall('--purge')

        self.assertNotIn('Purged', output)
        self.assertIn('Found none of our files', output)

    def test_repo_sources_are_refused(self):
        """The clone's own folders are never an install dir to purge or fill."""
        clone = self.home / 'clone'
        shutil.copytree(str(REPO), str(clone), ignore=shutil.ignore_patterns('.git'))
        for script, args in (('install.sh', []), ('uninstall.sh', ['--purge'])):
            with self.subTest(script):
                for folder in ('shell', 'bin'):
                    self.run_script(script, *args, '--dir', clone / folder, code=1, repo=clone)
        self.assertTrue((clone / 'bin' / 'claude-signals.py').exists())
        self.assertTrue((clone / 'shell' / 'claude-session-color.zsh').exists())

    def test_removes_own_state(self):
        """Subagent markers and color locks go, whatever --dir was."""
        config = self.home / 'config'
        marker = config / 'terminal-signals' / 'agents' / 'session' / 'agent'
        marker.parent.mkdir(parents=True)
        marker.touch()
        lock = self.claude / 'session-colors' / 'red.lock'
        lock.mkdir(parents=True)
        (lock / 'pid').write_text('1')
        self.install('--dir', self.home / 'ts', CLAUDE_CONFIG_DIR=str(config))

        self.uninstall('--purge', '--dir', self.home / 'ts', CLAUDE_CONFIG_DIR=str(config))

        for gone in (config / 'terminal-signals', lock.parent, self.home / 'ts'):
            self.assertFalse(gone.exists(), gone)

    def test_foreign_state_files_survive(self):
        """Files with content among the state aren't the project's to delete."""
        keep = [self.claude / 'session-colors' / 'notes.txt',
                self.claude / 'session-colors' / 'red.lock' / 'notes.txt',
                self.claude / 'terminal-signals' / 'agents' / 'session' / 'notes.md']
        for path in keep:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('mine')

        self.uninstall('--purge')

        self.assertTrue(all(p.read_text() == 'mine' for p in keep))


class CommandTest(ScriptTestCase):
    """The claude-signals link in ~/.local/bin."""

    def setUp(self):
        super().setUp()
        self.link = self.home / '.local' / 'bin' / 'claude-signals'
        self.script = self.claude / 'terminal-signals' / 'claude-signals.py'

    def test_round_trip(self):
        """Installing twice leaves a command that runs; uninstalling removes it."""
        self.install()
        self.install()
        ran = subprocess.run([str(self.link), '--json'], env=sandbox_env(self.home),
                             stdout=subprocess.PIPE, encoding='utf-8', timeout=30)
        target = os.readlink(str(self.link))
        output = self.uninstall()

        self.assertEqual((ran.returncode, ran.stdout), (0, '[]\n'))
        self.assertEqual(target, str(self.script))
        self.assertFalse(os.path.lexists(str(self.link)))
        self.assertIn('Removed the command', output)
        self.assertTrue(self.script.exists())

    def test_what_is_already_there_is_kept(self):
        """A file, a folder or a link of the user's with that name isn't touched."""
        other = self.home / 'mine.sh'
        other.write_text('echo mine')
        makers = {
            'file': lambda: self.link.write_text('echo mine'),
            'folder': self.link.mkdir,
            'link': lambda: self.link.symlink_to(other),
            'broken link': lambda: self.link.symlink_to(self.home / 'gone'),
            'relative link': lambda: self.link.symlink_to('claude-signals.py'),
        }
        self.link.parent.mkdir(parents=True)
        for kind, make in makers.items():
            with self.subTest(kind):
                make()
                before = self.link.lstat()

                installed = self.install()
                removed = self.uninstall('--purge')

                self.assertIn('Kept %s' % self.link, installed)
                self.assertIn('Kept %s' % self.link, removed)
                self.assertEqual(self.link.lstat().st_ino, before.st_ino)
                self.assertEqual(other.read_text(), 'echo mine')
                self.link.rmdir() if kind == 'folder' else self.link.unlink()

    def test_link_of_another_install_is_kept(self):
        """Uninstalling one folder doesn't break the command of another."""
        self.install()

        self.uninstall('--purge', '--dir', self.home / 'other')

        self.assertTrue(self.link.exists())

    def test_link_through_another_link(self):
        """A link of the user's is kept even if it ends up at our script."""
        self.install()
        self.link.unlink()
        middle = self.home / 'mycmd'
        middle.symlink_to(self.script)
        self.link.symlink_to(middle)

        self.uninstall()

        self.assertTrue(self.link.is_symlink())

    def test_dir_spelled_another_way(self):
        """The link is recognized when --dir reaches the folder through a link."""
        self.install()
        alias = self.home / 'alias'
        alias.symlink_to(self.script.parent)

        self.uninstall('--dir', alias)

        self.assertFalse(os.path.lexists(str(self.link)))

    def test_link_is_removed_after_the_files(self):
        """A link left dangling by hand-deleted files still goes away."""
        self.install()
        shutil.rmtree(str(self.script.parent))

        self.uninstall()

        self.assertFalse(os.path.lexists(str(self.link)))

    def test_install_dir_is_the_bin_folder(self):
        """With --dir ~/.local/bin nothing but the purge deletes the script."""
        self.install('--dir', self.link.parent)
        self.uninstall('--dir', self.link.parent)
        kept = (self.link.parent / 'claude-signals.py').exists()
        self.uninstall('--purge', '--dir', self.link.parent)

        self.assertTrue(kept)
        self.assertFalse(self.link.parent.exists())

    def test_no_command(self):
        """--no-command creates nothing outside the install dir."""
        self.install('--no-command')

        self.assertFalse((self.home / '.local').exists())

    def test_bin_folder_that_cant_be_made(self):
        """The rest of the install finishes without the link."""
        (self.home / '.local').write_text('mine')

        output = self.install()

        self.assertIn("Couldn't create", output)
        self.assertIn('Done.', output)
        self.assertEqual((self.home / '.local').read_text(), 'mine')


class DirArgumentTest(ScriptTestCase):
    def test_relative_dir_becomes_absolute(self):
        """Every registered path works from any folder."""
        self.write_settings({'hooks': {'Stop': [{'hooks': [
            {'type': 'command', 'command': PEON}]}]}})

        self.install('--dir', 'rel/ts')

        target = '"%s/' % (self.home / 'rel' / 'ts')
        paths = self.commands() + [self.read_settings()['statusLine']['command'],
                                   self.zshrc.read_text()]
        self.assertEqual([p for p in paths if target not in p], [])

    def test_missing_value(self):
        """--dir without a usable path explains itself and changes nothing."""
        for script in ('install.sh', 'uninstall.sh'):
            for args in (['--dir'], ['--dir', ''], ['--dir', '--purge']):
                with self.subTest(script=script, args=args):
                    self.assertIn('--dir needs a path', self.run_script(script, *args, code=1))
        self.assertEqual(list(self.claude.iterdir()), [])

    def test_unquotable_dir_is_rejected(self):
        """A path that would break the generated commands is refused."""
        for name in ('a"b', 'a$b', 'a`b', 'a\\b', 'a\nb'):
            with self.subTest(name):
                self.assertIn("can't contain", self.install('--dir', name, code=1))

    def test_install_does_not_overwrite_a_foreign_file(self):
        """The user's own statusline.sh stops the install before it writes."""
        mine = self.claude / 'statusline.sh'
        mine.write_text('echo mine')

        self.install('--dir', self.claude, code=1)

        self.assertEqual(mine.read_text(), 'echo mine')
        self.assertEqual(list(self.claude.iterdir()), [mine])


class OldRelativeInstallTest(ScriptTestCase):
    """Installs made when --dir was registered exactly as typed."""

    def setUp(self):
        super().setUp()
        self.zshrc.write_text(ZSHRC)
        self.install('--dir', 'rel/ts')
        for path in (self.settings, self.zshrc):
            path.write_text(path.read_text().replace('%s/rel' % self.home, 'rel'))
        self.assertIn('bash "rel/ts/statusline.sh"', self.commands_and_statusline())

    def commands_and_statusline(self):
        cfg = self.read_settings()
        return self.commands() + [cfg.get('statusLine', {}).get('command')]

    def test_uninstall(self):
        """They can be removed by the relative or the absolute path."""
        settings, zshrc = self.settings.read_text(), self.zshrc.read_text()
        for given in ('rel/ts', './rel/ts/', self.home / 'rel' / 'ts'):
            with self.subTest(given):
                self.settings.write_text(settings)
                self.zshrc.write_text(zshrc)

                self.uninstall('--purge', '--dir', given)

                self.assertEqual(self.commands_and_statusline(), [None])
                self.assertEqual(self.zshrc.read_text(), ZSHRC)
                self.assertFalse((self.home / 'rel' / 'ts').exists())

    def test_uninstall_from_another_folder(self):
        """The settings entries are found even if the files can't be."""
        self.uninstall('--dir', 'rel/ts', cwd=self.claude)

        self.assertEqual(self.commands_and_statusline(), [None])

    def test_reinstall_repairs_it(self):
        """Running the installer again makes every path absolute."""
        self.install('--dir', 'rel/ts')

        text = self.settings.read_text() + self.zshrc.read_text()
        self.assertNotIn('"rel/ts', text)
        self.assertEqual(self.zshrc.read_text().count('source '), 1)


class InvalidSettingsTest(ScriptTestCase):
    def test_uninstall_reports_it_and_changes_nothing(self):
        """Invalid JSON fails loudly and keeps the files its hooks may point to."""
        self.install()
        self.zshrc.write_text(self.zshrc.read_text() + ZSHRC)
        zshrc = self.zshrc.read_text()
        for broken in ('{"hooks": ', '[]', ''):
            with self.subTest(broken):
                self.settings.write_text(broken)

                output = self.uninstall('--purge', code=1)

                self.assertIn('Nothing was changed', output)
                self.assertNotIn('✓', output)
                self.assertEqual(self.settings.read_text(), broken)
                self.assertEqual(self.zshrc.read_text(), zshrc)
                self.assertTrue((self.claude / 'terminal-signals' / 'term-title.sh').exists())

    def test_unexpected_structure(self):
        """Valid JSON of the wrong shape stops both scripts before they change anything."""
        for text in ('[]', '{"hooks": {"Stop": null}}', '{"statusLine": "x"}'):
            for script in ('install.sh', 'uninstall.sh'):
                with self.subTest(text=text, script=script):
                    self.settings.write_text(text)

                    output = self.run_script(script, code=1)

                    self.assertNotIn('Traceback', output)
                    self.assertEqual(list(self.claude.iterdir()), [self.settings])

    def test_unencodable_settings_are_not_truncated(self):
        """A write that can't be encoded leaves the original file in place."""
        content = '{"hooks": {"Stop": [{"hooks": [{"command": "x/term-busy.sh"}]}]}, "a": "\\ud83d"}'
        self.settings.write_text(content)

        self.install(code=1)
        self.uninstall(code=1)

        self.assertEqual(self.settings.read_text(), content)


if __name__ == '__main__':
    unittest.main()
