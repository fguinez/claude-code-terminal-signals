"""The rendered bar fills $COLUMNS - 4 whatever locales the system has."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import unittest

from statusline_support import STATUSLINE_DIR, StatuslineTestCase

ESCAPES_RE = re.compile(r"\x1b\[[0-9;]*m|\x1b\]8;;[^\x07]*\x07")
# /bin/bash is 3.2 on macOS, the oldest bash the script supports
BASH = "/bin/bash"
MARGIN = 4


class BarWidthTest(StatuslineTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.repo = self.make_repo("diseño-página", "función/camión-añejo")
        self.locales = self.root / "locales"
        self.locales.mkdir()

    def render(self, columns: int, **env: str) -> tuple[str, str]:
        """The bar's visible text and what the script wrote to stderr."""
        payload = {
            "session_id": "session",
            "model": {"id": "claude-test", "display_name": "Claude"},
            "effort": {"level": "high"},
            "workspace": {"current_dir": str(self.repo), "project_dir": str(self.repo)},
            "rate_limits": {"five_hour": {"used_percentage": 42.6, "resets_at": 4102444800}},
            "context_window": {"total_input_tokens": 50000, "context_window_size": 200000},
        }
        done = subprocess.run(
            [BASH, str(STATUSLINE_DIR / "statusline.sh")], input=json.dumps(payload),
            env={**self.env, "COLUMNS": str(columns), **env},
            capture_output=True, encoding="utf-8", check=True,
        )
        return ESCAPES_RE.sub("", done.stdout).rstrip("\n"), done.stderr

    def has_locale(self, name: str, **env: str) -> bool:
        """Whether bash counts characters under a locale (3.2 fails to load one silently)."""
        done = subprocess.run(
            [BASH, "-c", "LC_ALL=$1; x=$'\\303\\251'; echo ${#x}", "bash", name],
            env={**self.env, "LC_ALL": "C", **env}, capture_output=True, encoding="utf-8",
        )
        return done.stdout.strip() == "1"

    def unavailable(self, reason: str) -> None:
        """Skip, except on Linux CI, which installs everything these tests need."""
        if os.environ.get("CI") and sys.platform == "linux":
            self.fail(reason)
        self.skipTest(reason)

    def hide_locales(self) -> dict[str, str]:
        """An environment without en_US.UTF-8, as in a minimal container."""
        env = {"LOCPATH": str(self.locales)}
        if self.has_locale("en_US.UTF-8", **env):
            self.unavailable("this libc ignores LOCPATH")
        if not self.has_locale("C.UTF-8", **env):
            self.unavailable("this libc has no built-in C.UTF-8")
        return env

    def assert_fills(self, **env: str) -> None:
        for columns in (130, 110, 90):
            with self.subTest(columns=columns):
                bar, stderr = self.render(columns, **env)
                self.assertEqual((len(bar), stderr), (columns - MARGIN, ""))
                self.assertIn("función/camión", bar)
                self.assertIn(" 43% ", bar)

    def test_with_en_us(self) -> None:
        """The usual case: en_US.UTF-8 is installed."""
        if not self.has_locale("en_US.UTF-8"):
            self.unavailable("en_US.UTF-8 is not installed")

        self.assert_fills()

    def test_without_en_us(self) -> None:
        """Falls back to C.UTF-8, without a setlocale warning."""
        self.assert_fills(**self.hide_locales())

    def test_decimal_comma_locale_is_not_inherited(self) -> None:
        """A user locale with decimal commas doesn't reach printf '%.0f'."""
        env = self.hide_locales()
        localedef = shutil.which("localedef")
        if not localedef:
            self.unavailable("localedef is not installed")
        subprocess.run(
            [localedef, "-i", "de_DE", "-f", "UTF-8", str(self.locales / "de_DE.UTF-8")],
            capture_output=True,
        )
        if not self.has_locale("de_DE.UTF-8", **env):
            self.unavailable("de_DE.UTF-8 can't be compiled here")

        for variable in ("LC_ALL", "LANG"):
            with self.subTest(variable=variable):
                self.assert_fills(**env, **{variable: "de_DE.UTF-8"})


if __name__ == "__main__":
    unittest.main()
