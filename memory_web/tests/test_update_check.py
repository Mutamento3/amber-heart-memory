"""Update notice: only a newer release marked for notice, cached, never raising."""

import time
import unittest
from unittest.mock import patch

from memory_web.admin import update_check
from memory_web.admin.update_check import MARKER, UpdateChecker

NOTES = "中文说明\n- 新功能\n\n---\nEnglish"


class UpdateCheckTests(unittest.TestCase):
    def checker(self, releases, current="0.4.1"):
        clock = [1000.0]
        with patch.object(update_check, "VERSION", current):
            checker = UpdateChecker(enabled=True, fetch=lambda: releases, clock=lambda: clock[0])
        return checker, clock

    def settle(self, checker):
        checker.status()
        for _ in range(100):
            if not checker.running:
                return
            time.sleep(0.01)

    def test_only_a_newer_marked_release_is_announced(self):
        checker, _ = self.checker([("v0.5.0", NOTES), ("v0.4.1", MARKER + NOTES), ("not-a-version", MARKER)])
        self.settle(checker)
        self.assertIsNone(checker.status())
        checker, _ = self.checker([("v0.6.0", NOTES), ("v0.4.2", MARKER + NOTES), ("v0.4.10", f"{MARKER}\nv0.4.10 {NOTES}")])
        self.settle(checker)
        with patch.object(update_check, "VERSION", "0.4.1"):
            status = checker.status()
        self.assertEqual(status["latest"], "0.4.10")
        self.assertEqual(status["notes"], "v0.4.10 中文说明\n- 新功能")

    def test_marker_only_body_still_announces(self):
        checker, _ = self.checker([("v0.5.0", MARKER)])
        self.settle(checker)
        with patch.object(update_check, "VERSION", "0.4.1"):
            status = checker.status()
        self.assertEqual((status["latest"], status["notes"]), ("0.5.0", None))

    def test_failure_is_silent_and_retried_later(self):
        calls = []
        def broken():
            calls.append(1)
            raise OSError("unreachable")
        clock = [0.0]
        checker = UpdateChecker(enabled=True, fetch=broken, clock=lambda: clock[0])
        self.settle(checker)
        self.assertIsNone(checker.status())
        self.assertEqual(len(calls), 1)
        clock[0] += update_check.RETRY_SECONDS + 1
        self.settle(checker)
        self.assertEqual(len(calls), 2)

    def test_disabled_never_fetches(self):
        checker = UpdateChecker(enabled=False, fetch=lambda: self.fail("fetched"))
        self.assertIsNone(checker.status())


if __name__ == "__main__":
    unittest.main()
