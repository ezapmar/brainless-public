"""Unit tests for tools/attention_audit.py."""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import attention_audit as aa


SAMPLE_PROJECTS = """# Active Projects Summary

## Aktif (2)

### 1. Garden Shed [Personal]
- **Status**: active. Son log: 2026-10-29
- **Next action**: Order timber
- **Link**: [[Garden Shed]] (`Personal/Garden Shed/notes.md`)

### 2. Pricing Review [Work]
- **Status**: active. Son log: 2026-10-05
- **Next action**: Confirm tier changes with finance
- **Link**: [[Pricing Review]] (`Work/Pricing Review/notes.md`)

## Beklemede (1)

### 1. Parked Idea [Personal]
- **Status**: on-hold. Son log: 2026-08-01
"""


class AttentionAuditTest(unittest.TestCase):
    def test_parses_active_projects_only_and_detects_gaps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "_Agent-Context").mkdir()
            (root / "_Agent-Context" / "PROJECTS-ACTIVE.md").write_text(SAMPLE_PROJECTS, encoding="utf-8")

            # Activity on Garden Shed + an unstated Work/Side Quest folder, none on Pricing Review.
            (root / "Thinking" / "Daily").mkdir(parents=True)
            (root / "Thinking" / "Daily" / "2026-11-23.md").write_text(
                "Measured the Garden Shed base today.\n", encoding="utf-8"
            )
            (root / "Work" / "Side Quest").mkdir(parents=True)
            (root / "Work" / "Side Quest" / "draft.md").write_text("Working on side quest.\n", encoding="utf-8")
            # Protected home must never surface in ATTENTION.md, even via symlink.
            (root / "Personal" / "Official Docs").mkdir(parents=True)
            secret_doc = root / "Personal" / "Official Docs" / "passport.md"
            secret_doc.write_text("Private.\n", encoding="utf-8")
            (root / "Work" / "Side Quest" / "linked-secret.md").symlink_to(secret_doc)

            now = datetime.now()
            report, summary = aa.run_audit(root, days=7, dry_run=False, now=now)

            self.assertEqual(summary["stated"], 2)
            self.assertEqual(summary["active"], 1)
            self.assertEqual(summary["quiet"], 1)
            self.assertEqual(summary["unstated"], 1)

            out = root / "_Agent-Context" / "ATTENTION.md"
            self.assertTrue(out.exists())
            saved = out.read_text(encoding="utf-8")
            self.assertIn("[[Garden Shed]]", saved)
            self.assertIn("[[Pricing Review]] [Work]: 0 touches", saved)
            self.assertIn("`Work/Side Quest`: 1 edited files", saved)
            self.assertNotIn("Official Docs", saved)
            self.assertNotIn("Parked Idea", saved)
            self.assertNotIn("\u2014", saved)
            self.assertNotIn("\u2013", saved)

    def test_outbox_signal_section_is_aggregate_only_and_flags_noisy_channels(self):
        from notify import Outbox
        from tests.chat_fixture import Relay

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "_Agent-Context").mkdir()
            (root / "_Agent-Context" / "PROJECTS-ACTIVE.md").write_text(SAMPLE_PROJECTS, encoding="utf-8")

            now = datetime(2026, 12, 6, 12, 0)
            now_ts = now.timestamp()
            relay = Relay()
            box = Outbox(root, relay, quiet_hours="off")

            # Active channel: 2 sent, 1 replied.
            ev1 = box.deliver(box.enqueue("tasks", "tasks", "CONFIDENTIAL_TASK_TEXT_1", key="t1", now=now_ts))
            box.deliver(box.enqueue("tasks", "tasks", "CONFIDENTIAL_TASK_TEXT_2", key="t2", now=now_ts))
            box.add_reply({"id": "tg999", "pubkey": "4242", "content": "apply", "parent": ev1})

            # Noisy channel: 5 sent, 0 replied.
            for i in range(5):
                box.deliver(box.enqueue("crm", "crm", f"PRIVATE_CRM_BODY_{i}", key=f"c{i}", now=now_ts))

            # Quiet-deferred message on thinking.
            box.enqueue("thinking", "thinking", "PRIVATE_THINK_BODY", key="th1",
                        deliver_after=int(now_ts + 3600), now=now_ts)

            report, summary = aa.run_audit(root, days=7, dry_run=True, now=now)
            self.assertEqual(summary["noisy_channels"], 1)
            self.assertIn("## Notification Signal (Outbox Evals, 3 channels)", report)
            self.assertIn("`#crm`: 5 sent, 0 replied (0%) [noisy candidate]", report)
            self.assertIn("`#tasks`: 2 sent, 1 replied (50%)", report)
            self.assertIn("`#thinking`: 0 sent, 0 replied (0%) [1 quiet-deferred]", report)

            # Privacy: no message bodies or Telegram event IDs may ever leak into ATTENTION.md.
            self.assertNotIn("CONFIDENTIAL_TASK_TEXT", report)
            self.assertNotIn("PRIVATE_CRM_BODY", report)
            self.assertNotIn("PRIVATE_THINK_BODY", report)
            self.assertNotIn("tg999", report)
            self.assertNotIn("\u2014", report)
            self.assertNotIn("\u2013", report)


if __name__ == "__main__":
    unittest.main()
