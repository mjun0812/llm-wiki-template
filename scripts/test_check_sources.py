"""Tests for source note linting and optional duplicate detection."""

from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from check_sources import main


class DuplicateCandidateTest(unittest.TestCase):
    """Check duplicate detection and the optional command-line switch."""

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def write_note(
        self,
        name: str,
        title: str,
        url_key: str,
        url: str,
        created: str,
    ) -> Path:
        path = self.root / name
        path.write_text(
            f"---\ntitle: {title}\ncreated: {created}\nupdated: {created}\n"
            f"{url_key}: {url}\n---\n本文。\n",
            encoding="utf-8",
        )
        return path

    def test_duplicate_check_is_opt_in_and_read_only(self) -> None:
        first = self.write_note(
            "2026-05-01_first.md",
            '"Architecture Notes"',
            "canonical_url",
            "https://example.com/architecture",
            "2026-05-01",
        )
        second = self.write_note(
            "2026-05-02_second.md",
            '"architecture  notes"',
            "source_url",
            "https://example.com/architecture",
            "2026-05-02",
        )
        original_contents = {path: path.read_bytes() for path in (first, second)}
        template = Path("_template/source.md").resolve()

        normal_stdout = io.StringIO()
        normal_stderr = io.StringIO()
        with redirect_stdout(normal_stdout), redirect_stderr(normal_stderr):
            normal_exit = main(["--template", str(template), str(self.root)])

        duplicate_stdout = io.StringIO()
        duplicate_stderr = io.StringIO()
        with redirect_stdout(duplicate_stdout), redirect_stderr(duplicate_stderr):
            duplicate_exit = main(
                ["--template", str(template), "--check-duplicates", str(self.root)]
            )

        self.assertEqual(normal_exit, 0)
        self.assertIn("All checks passed (2 file(s)).", normal_stdout.getvalue())
        self.assertEqual(duplicate_exit, 1)
        self.assertIn("[SRC008]", duplicate_stderr.getvalue())
        self.assertIn("URLとタイトル", duplicate_stderr.getvalue())
        self.assertIn(first.name, duplicate_stderr.getvalue())
        self.assertEqual(
            original_contents,
            {path: path.read_bytes() for path in (first, second)},
        )


if __name__ == "__main__":
    unittest.main()
