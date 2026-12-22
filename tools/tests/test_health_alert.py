"""The red alert names every red row.

From 10 to 22 December 2026 the Claude login was expired and every cloud lane
failed each night. The health check saw it, but the daily alert was the red rows
joined and cut at 180 characters, and the pile count (red for weeks, and long)
came first. The one row that needed an action never reached the phone.
"""
import unittest

import health_check

PILE = ("Pile (older than 14 days in Inbox)",
        "1901 files; the belief's own criterion is near zero. Analysis per decision 21.6, "
        "orphan pages 146, counted 2026-12-20, and a tail long enough to fill any banner")
GRAPH = ("Vault graph", "orphans 186, components 190")
LLM = ("LLM access", "auth error (1.4 h ago): claude-cli: Failed to authenticate: OAuth session expired")


class RedAlert(unittest.TestCase):
    def test_every_red_row_is_named_in_both_forms(self):
        banner, body, _ = health_check.red_alert([PILE, GRAPH, LLM], today="2026-12-22")
        self.assertLessEqual(len(banner), 180)
        for label, _detail in (PILE, GRAPH, LLM):
            self.assertIn(label, banner)
            self.assertIn(f"- {label}: ", body)
        self.assertIn("OAuth session expired", body)

    def test_a_new_red_row_changes_the_key_and_the_same_set_does_not(self):
        _, _, before = health_check.red_alert([PILE, GRAPH], today="2026-12-22")
        _, _, again = health_check.red_alert([PILE, GRAPH], today="2026-12-22")
        _, _, after = health_check.red_alert([PILE, GRAPH, LLM], today="2026-12-22")
        _, _, next_day = health_check.red_alert([PILE, GRAPH], today="2026-12-23")
        self.assertEqual(before, again)
        self.assertNotEqual(before, after)
        self.assertNotEqual(before, next_day)

    def test_a_changed_detail_alone_does_not_resend(self):
        # Counts move every hour; only the set of red rows decides a new message.
        _, _, a = health_check.red_alert([("Pile", "1901 files")], today="2026-12-22")
        _, _, b = health_check.red_alert([("Pile", "1902 files")], today="2026-12-22")
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()
