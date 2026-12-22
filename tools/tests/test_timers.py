"""Unit, security, and privacy tests for tools/timers.py.

Run: python3 tools/run_tests.py test_timers
"""
from datetime import datetime
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import interactions
from notify import Outbox
from tests.chat_fixture import OWNER, Relay
import timers


class TimerStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp.name)
        self.relay = Relay()
        self.box = Outbox(self.vault, self.relay, quiet_hours='off')
        self.store = timers.TimerStore(self.box)

    def tearDown(self):
        self.tmp.cleanup()

    def test_schedule_fire_and_idempotency(self):
        now = datetime(2026, 12, 6, 10, 0).timestamp()
        key = self.store.schedule(now + 600, 'tasks', 'Check sponsor licence reply', key='t1', now=now)
        self.assertEqual(key, 't1')
        # Identical re-schedule is idempotent.
        self.assertEqual(self.store.schedule(now + 600, 'tasks', 'Check sponsor licence reply', key='t1', now=now), 't1')
        # Reusing key with different content is refused.
        with self.assertRaises(ValueError):
            self.store.schedule(now + 600, 'tasks', 'Different message', key='t1', now=now)

        # Not due yet.
        self.assertEqual(self.store.fire_due(now=now + 300), [])
        # Due now.
        self.assertEqual(self.store.fire_due(now=now + 600), ['t1'])
        # Firing again does not duplicate.
        self.assertEqual(self.store.fire_due(now=now + 700), [])

        self.box.flush(now=now + 700)
        self.assertEqual(len(self.relay.posts), 1)
        self.assertIn('[Hatirlatma] Check sponsor licence reply', self.relay.posts[0]['content'])
        self.assertEqual(self.store.record('t1')['status'], 'fired')

    def test_cancel_prevents_firing(self):
        now = datetime(2026, 12, 6, 10, 0).timestamp()
        key = self.store.schedule(now + 60, 'tasks', 'Follow up', key='c1', now=now)
        self.assertTrue(self.store.cancel(key))
        self.assertFalse(self.store.cancel(key))
        self.assertEqual(self.store.fire_due(now=now + 120), [])
        self.assertEqual(self.relay.posts, [])

    def test_dashes_are_stripped_from_timer_output(self):
        now = datetime(2026, 12, 6, 10, 0).timestamp()
        self.store.schedule(now + 10, 'tasks', 'A \u2014 B \u2013 C', key='dash1', now=now)
        self.store.fire_due(now=now + 20)
        self.box.flush(now=now + 20)
        body = self.relay.posts[0]['content']
        self.assertNotIn('\u2014', body)
        self.assertNotIn('\u2013', body)

    def test_quiet_hours_defers_non_urgent_timer_and_fires_ops_immediately(self):
        box = Outbox(self.vault, self.relay, quiet_hours='22:30-07:30')
        store = timers.TimerStore(box)
        night = datetime(2026, 12, 6, 23, 0).timestamp()
        wake = datetime(2026, 12, 7, 7, 30).timestamp()

        store.schedule(night + 10, 'tasks', 'Night reminder', key='qn1', now=night)
        store.schedule(night + 10, 'ops', 'Critical check', key='qo1', now=night)
        self.assertEqual(store.fire_due(now=night + 20), ['qn1', 'qo1'])

        box.flush(now=night + 20)
        self.assertEqual(len(self.relay.posts), 1)
        self.assertEqual(self.relay.posts[0]['channel'], 'ops')
        self.assertEqual(box.scheduled_count(now=night + 20), 1)

        box.flush(now=wake + 5)
        self.assertEqual(len(self.relay.posts), 2)
        self.assertEqual(self.relay.posts[1]['channel'], 'tasks')


class TimerSecurityAndPrivacyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp.name)
        self.relay = Relay()
        self.box = Outbox(self.vault, self.relay, quiet_hours='off')
        self.store = timers.TimerStore(self.box)
        self.now = datetime(2026, 12, 6, 10, 0).timestamp()

    def tearDown(self):
        self.tmp.cleanup()

    def test_rejects_secrets_in_message(self):
        secret = 'sk-ant-api03-' + ('X' * 32)
        with self.assertRaises(ValueError) as ctx:
            self.store.schedule(self.now + 60, 'tasks', f'use {secret}', now=self.now)
        self.assertNotIn(secret, str(ctx.exception))
        self.assertEqual(self.store.pending_count(), 0)

    def test_rejects_unknown_channel_and_non_allowlisted_kind(self):
        with self.assertRaises(ValueError):
            self.store.schedule(self.now + 60, 'evil_channel', 'hi', now=self.now)
        with self.assertRaises(ValueError):
            self.store.schedule(self.now + 60, 'tasks', 'hi', kind='shell', now=self.now)

    def test_rejects_path_traversal_symlink_escape_protected_and_secret_refs(self):
        # Safe note works.
        safe = self.vault / 'Work' / 'Project' / 'notes.md'
        safe.parent.mkdir(parents=True)
        safe.write_text('---\nprivacy: internal\n---\nHello\n', encoding='utf-8')
        k = self.store.schedule(self.now + 60, 'projects', 'Check project', ref='Work/Project/notes.md', now=self.now)
        self.assertIsNotNone(self.store.record(k))

        # Traversal and absolute paths rejected.
        with self.assertRaises(ValueError):
            self.store.schedule(self.now + 60, 'projects', 'Check', ref='../etc/passwd', now=self.now)
        with self.assertRaises(ValueError):
            self.store.schedule(self.now + 60, 'projects', 'Check', ref='/etc/passwd', now=self.now)

        # Protected home rejected directly and via symlink.
        protected = self.vault / 'Personal' / 'Official Docs' / 'passport.md'
        protected.parent.mkdir(parents=True)
        protected.write_text('Secret doc\n', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.store.schedule(self.now + 60, 'projects', 'Check', ref='Personal/Official Docs/passport.md', now=self.now)

        link_in_work = self.vault / 'Work' / 'Project' / 'link.md'
        link_in_work.symlink_to(protected)
        with self.assertRaises(ValueError):
            self.store.schedule(self.now + 60, 'projects', 'Check', ref='Work/Project/link.md', now=self.now)

        # Note marked privacy: secret is rejected at schedule time.
        secret_note = self.vault / 'Work' / 'Project' / 'secret.md'
        secret_note.write_text('---\nprivacy: secret\n---\nTop secret\n', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.store.schedule(self.now + 60, 'projects', 'Check', ref='Work/Project/secret.md', now=self.now)

    def test_note_turned_secret_after_scheduling_is_blocked_at_fire_time(self):
        note = self.vault / 'Work' / 'Project' / 'evolving.md'
        note.parent.mkdir(parents=True)
        note.write_text('---\nprivacy: internal\n---\nNormal note\n', encoding='utf-8')
        key = self.store.schedule(self.now + 60, 'projects', 'Review note', ref='Work/Project/evolving.md', now=self.now)

        # Later, owner marks the note privacy: secret.
        note.write_text('---\nprivacy: secret\n---\nNow secret\n', encoding='utf-8')
        self.assertEqual(self.store.fire_due(now=self.now + 120), [])
        self.assertEqual(self.store.record(key)['status'], 'blocked')
        self.box.flush(now=self.now + 120)
        self.assertEqual(self.relay.posts, [])

    def test_pending_cap_and_burst_limit_and_horizon_enforced(self):
        # Horizon beyond 365 days rejected.
        with self.assertRaises(ValueError):
            self.store.schedule(self.now + timers.MAX_HORIZON_SECONDS + 100, 'tasks', 'Too far', now=self.now)
        # Text over max length rejected.
        with self.assertRaises(ValueError):
            self.store.schedule(self.now + 60, 'tasks', 'x' * (timers.MAX_TIMER_TEXT + 1), now=self.now)

        # Cap enforcement using patched low limit.
        with patch.object(timers, 'MAX_PENDING_TIMERS', 2):
            self.store.schedule(self.now + 10, 'tasks', 'one', key='lim1', now=self.now)
            self.store.schedule(self.now + 20, 'tasks', 'two', key='lim2', now=self.now)
            with self.assertRaises(ValueError):
                self.store.schedule(self.now + 30, 'tasks', 'three', key='lim3', now=self.now)

        # Burst limit: only 1 fires when limit=1.
        fired = self.store.fire_due(now=self.now + 100, limit=1)
        self.assertEqual(fired, ['lim1'])
        self.assertEqual(self.store.pending_count(), 1)

    def test_telegram_remind_command_owner_only_and_no_llm(self):
        root = self.box.deliver(self.box.enqueue('projects', 'projects', 'Sponsor licence check', key='r1'))

        # Unauthorized sender is ignored by timer handler.
        self.assertFalse(timers.handle_reply(
            {'id': 'tg200', 'pubkey': 'intruder', 'content': 'hatirlat 2g test', 'parent': root},
            'projects', OWNER, box=self.box, now=self.now,
        ))
        self.assertEqual(self.store.pending_count(), 0)

        # Owner replying `hatirlat 2g` inherits parent summary and channel, no LLM call.
        self.box.add_reply({'id': 'tg201', 'pubkey': OWNER, 'content': 'hatırlat 2g', 'parent': root})
        with patch.object(interactions, 'read_only_answer') as answer:
            self.assertEqual(interactions.process(self.box, OWNER), 0)
        answer.assert_not_called()
        self.assertEqual(self.store.pending_count(), 1)
        rec = self.store.record('tg-timer:tg201')
        self.assertEqual(rec['channel'], 'projects')
        self.assertEqual(rec['kind'], 'followup')
        self.assertIn('Sponsor licence check', rec['payload'])

        # Owner trying to embed a secret via Telegram is rejected safely without echoing secret.
        secret = 'ghp_' + ('a' * 36)
        self.box.add_reply({'id': 'tg202', 'pubkey': OWNER, 'content': f'remind 1h {secret}', 'parent': None})
        with patch.object(interactions, 'read_only_answer') as answer:
            self.assertEqual(interactions.process(self.box, OWNER), 0)
        answer.assert_not_called()
        self.assertIsNone(self.store.record('tg-timer:tg202'))
        self.assertFalse(any(secret in p['content'] for p in self.relay.posts))


if __name__ == '__main__':
    unittest.main()
