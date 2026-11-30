import unittest

from memory_web.admin.catalog import fixable_recall_reason


class FixableRecallReasonTest(unittest.TestCase):
    def test_only_reasons_the_user_can_fix(self):
        self.assertEqual(fixable_recall_reason("selector_model_unconfigured"), "unconfigured")
        self.assertEqual(fixable_recall_reason("selector_http_401"), "auth")
        self.assertEqual(fixable_recall_reason("cleaner_http_403"), "auth")
        self.assertEqual(fixable_recall_reason("selector_http_402"), "balance")
        self.assertEqual(fixable_recall_reason("selector_http_404"), "not_found")
        for passing in ("selector_timeout", "selector_http_429", "selector_http_502", "", None):
            self.assertIsNone(fixable_recall_reason(passing))


if __name__ == "__main__":
    unittest.main()
