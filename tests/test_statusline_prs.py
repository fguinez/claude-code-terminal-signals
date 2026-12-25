"""Which pull requests statusline-prs.py counts."""

from __future__ import annotations

import json
import unittest

from statusline_support import StatuslineTestCase


def pr_json(number: int, repo: str = "acme/app") -> str:
    """The parts of GitHub's pull request payload that name the PR."""
    return json.dumps({
        "url": f"https://api.github.com/repos/{repo}/pulls/{number}",
        "html_url": f"https://github.com/{repo}/pull/{number}",
        "number": number,
    })


class PullRequestsTest(StatuslineTestCase):
    def prs(self, *args: str) -> list[str]:
        return ["#".join(row) for row in self.run_helper("statusline-prs.py", *args)]

    def test_pr_opened_through_gh_api(self) -> None:
        """Every way of POSTing to the pulls endpoint counts the PR it returns."""
        commands = (
            "gh api repos/acme/app/pulls -f title=x",
            "gh api /repos/acme/app/pulls -ftitle=x --jq .html_url",
            "gh api 'repos/{owner}/{repo}/pulls' --raw-field title=x",
            "gh api repos/acme/app/pulls --input body.json",
            "gh api -X POST repos/acme/app/pulls --input - < body.json",
            "gh api --method=post repos/acme/app/pulls",
            "gh api repos/acme/app/pulls \\\n  -f title='a; b' \\\n  -f head=x",
            "cd /tmp && URL=$(gh api repos/acme/app/pulls -f title=x)",
            "URL=$(gh api repos/acme/app/pulls --method POST)",
            'URL="$(gh api -f title=x repos/acme/app/pulls)"',
            'gh api "repos/$REPO/pulls" -f title=x',
            "gh api repos/${REPO}/pulls -f title=x",
            "gh api repos/acme/app/pulls -f body='#1' -f title=x  # open it",
            "gh api repos/acme/app/pulls -f body=\"use -X GET; it's # fine\" -f title=x",
            "gh api 'repos/acme/app/pulls?state=open'; gh api repos/acme/app/pulls -f title=x",
        )
        for number, command in enumerate(commands, start=1):
            with self.subTest(command=command):
                self.bash(command, pr_json(number))
                self.assertEqual(self.prs()[-1:], [f"acme/app#{number}"])

    def test_gh_api_reads_do_not_count(self) -> None:
        """Listing PRs, or an unrelated endpoint, doesn't claim the PRs it prints."""
        commands = (
            "gh api 'repos/acme/app/pulls?state=all'",
            "gh api repos/acme/app/pulls\nrm -f notes",
            "gh api repos/acme/app/pulls  # use -f to filter",
            "gh api -X GET repos/acme/app/pulls -f state=all",
            "gh api repos/acme/app/releases/latest",
            "gh api repos/acme/app/labels -f name=x",
        )
        for number, command in enumerate(commands, start=1):
            with self.subTest(command=command):
                self.bash(command, pr_json(number))
                self.assertEqual(self.prs(), [])

    def test_known_sources_still_count(self) -> None:
        """`gh pr`, a numbered endpoint and bare numbers keep working."""
        self.bash("gh pr create --fill", "https://github.com/acme/app/pull/1")
        self.bash("gh api repos/acme/web/pulls/2", "{}")
        self.bash("gh pr view 3", "")

        self.assertEqual(self.prs(), ["acme/app#1", "acme/web#2", "acme/web#3"])

    def test_quoted_prs_do_not_count(self) -> None:
        """A PR printed by another command, or a quoted gh call, is ignored."""
        self.bash("cat notes.md", pr_json(1))
        self.bash("echo 'run gh api repos/acme/app/pulls -f title=x'", pr_json(2))

        self.assertEqual(self.prs(), [])

    def test_result_read_in_a_later_run(self) -> None:
        """The call and its result can land in different incremental reads."""
        self.bash("gh api repos/acme/app/pulls -f title=x", pr_json(7))
        lines = self.transcript.read_text(encoding="utf-8").splitlines(keepends=True)
        self.transcript.write_text(lines[0], encoding="utf-8")

        before = self.prs()
        self.transcript.write_text("".join(lines), encoding="utf-8")

        self.assertEqual((before, self.prs()), ([], ["acme/app#7"]))

    def test_cache_from_the_previous_version_is_rescanned(self) -> None:
        """A session already scanned by the old filter gets its PR back."""
        self.bash("gh api repos/acme/app/pulls -f title=x", pr_json(7))
        cache = self.home / ".claude" / "statusline-cache" / "prs-session.json"
        cache.parent.mkdir(parents=True)
        cache.write_text(json.dumps({"version": 2, "offset": self.transcript.stat().st_size}))

        self.assertEqual(self.prs(), ["acme/app#7"])


if __name__ == "__main__":
    unittest.main()
