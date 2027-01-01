# -*- coding: utf-8 -*-
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from bridge.logbook import LogBook, normalize_retention_days


class LogBookTests(unittest.TestCase):
    def test_disabled_does_not_write_and_can_re_enable(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = LogBook(tmp, enabled=False, retention_days=7)
            self.assertFalse(book.append("hidden"))
            self.assertFalse(book.path.exists())
            book.configure(enabled=True)
            self.assertTrue(book.append("visible"))
            self.assertTrue(book.path.exists())
            self.assertIn("visible", book.path.read_text(encoding="utf-8"))

    def test_cleanup_removes_only_lines_older_than_retention(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = LogBook(tmp, enabled=True, retention_days=7)
            now = datetime(2027, 1, 1, 14, 0, 0)
            old = (now - timedelta(days=8)).strftime("%Y-%m-%d %H:%M:%S")
            recent = (now - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S")
            book.path.write_text(
                f"[{old}] old\n[{recent}] recent\nplain line without timestamp\n",
                encoding="utf-8",
                newline="\n",
            )
            self.assertEqual(book.cleanup(now=now), 1)
            text = book.path.read_text(encoding="utf-8")
            self.assertNotIn("old", text)
            self.assertIn("recent", text)
            self.assertIn("plain line without timestamp", text)

    def test_retention_setting_changes_next_cleanup_and_disabled_still_cleans(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = LogBook(tmp, enabled=True, retention_days=30)
            now = datetime(2027, 1, 1, 14, 0, 0)
            three_days_old = (now - timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S")
            book.path.write_text(f"[{three_days_old}] line\n", encoding="utf-8", newline="\n")
            book.configure(enabled=False, retention_days=1)
            book.cleanup(now=now)
            self.assertNotIn("line", book.path.read_text(encoding="utf-8"))

    def test_tail_and_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = LogBook(tmp, enabled=True, retention_days=7)
            for i in range(5):
                book.append(f"line {i}")
            self.assertEqual(book.tail(2)[-1].split("] ")[-1], "line 4")
            self.assertTrue(book.clear())
            self.assertEqual(book.tail(10), [])

    def test_normalize_retention_days(self):
        self.assertEqual(normalize_retention_days(1), 1)
        self.assertEqual(normalize_retention_days("30"), 30)
        self.assertEqual(normalize_retention_days(99), 7)
        self.assertEqual(normalize_retention_days("bad"), 7)


if __name__ == "__main__":
    unittest.main()
