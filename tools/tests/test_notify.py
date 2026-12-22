"""Telegram outbox: durable, idempotent, routes replies by the message they answer.

Run: python3 -B -m unittest tools.tests.test_notify -v
"""
from datetime import datetime
import os
import tempfile
import unittest
from pathlib import Path

from notify import Outbox, event_id, parse_quiet_hours, quiet_wake_time
from tests.chat_fixture import Relay


class OutboxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.relay = Relay()
        self.box = Outbox(Path(self.tmp.name), self.relay, quiet_hours='off')

    def tearDown(self):
        self.tmp.cleanup()

    def test_same_key_is_sent_once(self):
        key = self.box.enqueue('tasks', 'tasks', 'hello', key='k1')
        self.assertEqual(self.box.deliver(key), 'tg1')
        self.box.enqueue('tasks', 'tasks', 'hello', key='k1')
        self.assertEqual(self.box.deliver(key), 'tg1')
        self.assertEqual(len(self.relay.posts), 1)

    def test_key_reuse_with_other_content_is_refused(self):
        self.box.enqueue('tasks', 'tasks', 'hello', key='k1')
        with self.assertRaises(ValueError):
            self.box.enqueue('tasks', 'tasks', 'other', key='k1')

    def test_offline_send_is_kept_and_retried(self):
        self.relay.offline = True
        key = self.box.enqueue('ops', 'ops', 'alert', key='k')
        self.assertIsNone(self.box.deliver(key))
        self.assertEqual(self.box.record(key)['error'], 'OSError')
        self.relay.offline = False
        self.assertEqual(self.box.deliver(key), 'tg1')

    def test_parent_must_be_a_telegram_id(self):
        key = self.box.enqueue('tasks', 'tasks', 'x', key='k', parent='not-an-id')
        self.assertIsNone(self.box.deliver(key))
        self.assertEqual(self.relay.posts, [])

    def test_reply_is_routed_by_the_channel_of_its_parent(self):
        root = self.box.deliver(self.box.enqueue('thinking', 'thinking', 'question?', key='r'))
        follow = self.box.deliver(self.box.enqueue('thinking', 'thinking', 'draft', key='d', parent=root))
        msg = {'id': 'tg50', 'pubkey': '4242', 'content': 'apply', 'parent': follow}
        self.assertEqual(self.box.add_reply(msg), 'thinking')
        self.assertEqual(msg['tags'], [['e', root, '', 'root'], ['e', follow, '', 'reply']])
        self.assertEqual(self.box.thread_text(follow), ['question?', 'draft'])

    def test_question_without_parent_goes_to_ask(self):
        self.assertEqual(self.box.add_reply({'id': 'tg9', 'content': 'what?', 'parent': None}), 'ask')

    def test_event_id_accepts_only_telegram_ids(self):
        self.assertEqual(event_id({'id': 'tg12'}), 'tg12')
        self.assertIsNone(event_id({'id': 'a' * 64}))

    def test_secret_in_body_is_refused_without_echoing_secret(self):
        fake_key = 'sk-ant-api03-' + ('A' * 32)
        with self.assertRaises(ValueError) as ctx:
            self.box.enqueue('tasks', 'tasks', f'leaked {fake_key}', key='sec1')
        self.assertNotIn(fake_key, str(ctx.exception))
        self.assertEqual(self.relay.posts, [])
        self.assertIsNone(self.box.record('sec1'))

        fake_aws = 'AKIA' + ('Z' * 16)
        with self.assertRaises(ValueError) as ctx2:
            self.box.enqueue('ops', 'ops', f'key={fake_aws}', key='sec2')
        self.assertNotIn(fake_aws, str(ctx2.exception))

    def test_invalid_channel_name_is_refused(self):
        with self.assertRaises(ValueError):
            self.box.enqueue('tasks', 'tasks\n#injected', 'hello', key='badch')

    def test_quiet_hours_defers_non_urgent_and_keeps_health_pending_zero(self):
        box = Outbox(Path(self.tmp.name), self.relay, quiet_hours='22:30-07:30')
        night_ts = datetime(2026, 12, 6, 23, 15).timestamp()
        wake_ts = datetime(2026, 12, 7, 7, 30).timestamp()

        key = box.enqueue('tasks', 'tasks', 'night digest', key='q1', now=night_ts)
        self.assertEqual(box.record(key)['next_try'], int(wake_ts))
        self.assertIsNone(box.deliver(key, respect_schedule=True, now=night_ts))
        self.assertEqual(self.relay.posts, [])

        # Flush during quiet hours must NOT deliver and must report 0 stuck pending.
        self.assertEqual(box.flush(now=night_ts + 60), 0)
        self.assertEqual(box.scheduled_count(now=night_ts + 60), 1)
        self.assertEqual(self.relay.posts, [])

        # Once quiet hours end, flush delivers the queued message.
        self.assertEqual(box.flush(now=wake_ts + 10), 0)
        self.assertEqual(box.scheduled_count(now=wake_ts + 10), 0)
        self.assertEqual(len(self.relay.posts), 1)

    def test_urgent_channels_and_replies_bypass_quiet_hours(self):
        box = Outbox(Path(self.tmp.name), self.relay, quiet_hours='22:30-07:30')
        night_ts = datetime(2026, 12, 6, 23, 15).timestamp()

        k_ops = box.enqueue('watchdog', 'ops', 'disk full', key='u-ops', now=night_ts)
        self.assertEqual(box.record(k_ops)['next_try'], 0)
        self.assertEqual(box.deliver(k_ops, respect_schedule=True, now=night_ts), 'tg1')

        k_inbox = box.enqueue('inbox', 'inbox', 'saved note', key='u-inbox', now=night_ts)
        self.assertEqual(box.record(k_inbox)['next_try'], 0)
        self.assertEqual(box.deliver(k_inbox, respect_schedule=True, now=night_ts), 'tg2')

        k_reply = box.enqueue('tasks', 'tasks', 'applied', key='u-rep', parent='tg1', now=night_ts)
        self.assertEqual(box.record(k_reply)['next_try'], 0)
        self.assertEqual(box.deliver(k_reply, respect_schedule=True, now=night_ts), 'tg3')

        k_flag = box.enqueue('daily', 'daily', 'urgent meeting', key='u-flag', urgent=True, now=night_ts)
        self.assertEqual(box.record(k_flag)['next_try'], 0)
        self.assertEqual(box.deliver(k_flag, respect_schedule=True, now=night_ts), 'tg4')

    def test_channel_stats_counts_replies_without_exposing_text(self):
        now_ts = datetime(2026, 12, 6, 12, 0).timestamp()
        ev1 = self.box.deliver(self.box.enqueue('tasks', 'tasks', 'sensitive note 1', key='s1', now=now_ts))
        self.box.deliver(self.box.enqueue('tasks', 'tasks', 'sensitive note 2', key='s2', now=now_ts))
        self.box.add_reply({'id': 'tg99', 'pubkey': '4242', 'content': 'apply', 'parent': ev1})
        self.box.enqueue('crm', 'crm', 'deferred crm', key='s3', deliver_after=int(now_ts + 3600), now=now_ts)

        stats = self.box.channel_stats(days=7, now=now_ts + 60)
        self.assertEqual(stats['tasks'], {'sent': 2, 'replied': 1, 'scheduled': 0, 'failed': 0})
        self.assertEqual(stats['crm'], {'sent': 0, 'replied': 0, 'scheduled': 1, 'failed': 0})
        self.assertNotIn('sensitive', str(stats))

    def test_db_and_lock_permissions_are_owner_only(self):
        self.box.deliver(self.box.enqueue('tasks', 'tasks', 'perm check', key='p1'))
        mode_db = os.stat(self.box.path).st_mode & 0o777
        mode_lock = os.stat(self.box.path.with_suffix('.delivery.lock')).st_mode & 0o777
        self.assertEqual(mode_db, 0o600)
        self.assertEqual(mode_lock, 0o600)

    def test_parse_quiet_hours_variants(self):
        self.assertEqual(parse_quiet_hours('22:30-07:30'), (22 * 60 + 30, 7 * 60 + 30))
        self.assertIsNone(parse_quiet_hours('off'))
        # Same-day quiet window
        w = parse_quiet_hours('13:00-14:00')
        mid = datetime(2026, 12, 6, 13, 20).timestamp()
        end = datetime(2026, 12, 6, 14, 0).timestamp()
        self.assertEqual(quiet_wake_time(mid, w), int(end))


if __name__ == '__main__':
    unittest.main()
