"""How statusline-repo.py reads the commands that point at a repo."""

from __future__ import annotations

import json
import unittest

from statusline_support import StatuslineTestCase


class ActiveRepoTest(StatuslineTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.repo = self.make_repo("app")

    def active(self) -> list[str]:
        rows = self.run_helper("statusline-repo.py", str(self.root))
        return rows[0] if rows else []

    def assert_each_reaches_repo(self, commands: tuple[str, ...]) -> None:
        """Run each command alone, on a fresh transcript and cache."""
        for command in commands:
            with self.subTest(command=command):
                self.transcript.write_text("")
                for cache in self.home.glob(".claude/statusline-cache/*"):
                    cache.unlink()
                self.bash(command.replace("REPO", str(self.repo)))
                self.assertEqual(self.active(), [str(self.repo), self.repo.name])

    def test_command_after_a_comment(self) -> None:
        """A comment ends at its newline, so the next line is its own command."""
        self.assert_each_reaches_repo((
            "ls # look around\ncd REPO && ls",
            "# don't stop here\ncd REPO",
            "ls;# note\ncd REPO",
            "ls \\\n# note\ncd REPO",
            "ls # one\n# two\n\ngit -C REPO status # three",
        ))

    def test_operators_and_quotes(self) -> None:
        """Operators split commands; quotes protect them and the # sign."""
        self.assert_each_reaches_repo((
            "cat x | sort; cd REPO",
            "(cd 'REPO' && ls)",
            'echo "a # b; c | d" && cd REPO',
            "echo 'a # b' && cd \"REPO\"",
            'echo "say \\"hi\\" # there" ; cd REPO',
            "echo \\# && cd REPO",
            "gh issue view acme/app#12 && cd REPO",
        ))

    def test_hash_in_a_path(self) -> None:
        """A # inside a word, quoted or not, belongs to the path."""
        self.repo = self.make_repo("app#2")

        self.assert_each_reaches_repo(("cd REPO", "cd 'REPO'", "git -C REPO status # note"))

    def test_hash_after_an_escaped_space(self) -> None:
        """An escaped space doesn't start a word, so its # is no comment."""
        self.repo = self.make_repo("my #app")

        self.assert_each_reaches_repo((f"cd {self.root}/my\\ #app",))

    def test_commented_or_quoted_cd_does_not_count(self) -> None:
        """Text that only mentions a cd doesn't touch the repo."""
        for command in ("ls # then; cd REPO", "echo 'x; cd REPO'", 'echo "\ncd REPO\n"'):
            self.bash(command.replace("REPO", str(self.repo)))

        self.assertEqual(self.active(), [])

    def test_cache_from_the_previous_version_is_rescanned(self) -> None:
        """A session already scanned by the old parser finds its repo."""
        self.bash(f"ls # look around\ncd {self.repo}")
        cache = self.home / ".claude" / "statusline-cache" / "repo-session.json"
        cache.parent.mkdir(parents=True)
        cache.write_text(json.dumps({"version": 1, "offset": self.transcript.stat().st_size}))

        self.assertEqual(self.active(), [str(self.repo), "app"])


if __name__ == "__main__":
    unittest.main()
