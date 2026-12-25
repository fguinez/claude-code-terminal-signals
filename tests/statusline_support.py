"""Shared helpers: synthetic transcripts and an isolated environment."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

STATUSLINE_DIR = Path(__file__).resolve().parent.parent / "statusline"


class StatuslineTestCase(unittest.TestCase):
    """Gives each test its own HOME, Claude config dir and transcript."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.transcript = self.root / "transcript.jsonl"
        self.transcript.touch()
        self.calls = 0
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.home),
            "CLAUDE_CONFIG_DIR": str(self.home / ".claude"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
        }

    def append(self, entry: dict) -> None:
        with self.transcript.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"cwd": str(self.root), **entry}, ensure_ascii=False) + "\n")

    def bash(self, command: str, output: str = "") -> None:
        """Append a Bash call and its result to the transcript."""
        self.calls += 1
        call_id = f"toolu_{self.calls}"
        call = {"type": "tool_use", "id": call_id, "name": "Bash", "input": {"command": command}}
        result = {"type": "tool_result", "tool_use_id": call_id, "content": output}
        self.append({"type": "assistant", "message": {"content": [call]}})
        self.append({"type": "user", "message": {"content": [result]}})

    def run_helper(self, name: str, *args: str) -> list[list[str]]:
        """Run a statusline helper on the transcript and return its rows."""
        done = subprocess.run(
            [sys.executable, str(STATUSLINE_DIR / name), str(self.transcript), "session", *args],
            env=self.env, capture_output=True, encoding="utf-8", check=True,
        )
        self.assertEqual(done.stderr, "")
        return [line.split("\t") for line in done.stdout.splitlines()]

    def make_repo(self, name: str, branch: str = "main") -> Path:
        path = self.root / name
        subprocess.run(["git", "init", "-q", str(path)], env=self.env, check=True)
        subprocess.run(
            ["git", "-C", str(path), "symbolic-ref", "HEAD", f"refs/heads/{branch}"],
            env=self.env, check=True,
        )
        return path
