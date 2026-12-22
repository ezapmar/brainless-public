#!/usr/bin/env python3
"""timers.py: dynamic, self-set follow-up timers backed by outbox.sqlite3.

Gives brainless one-shot future wakeups ("remind me in 2d", "follow up after a
meeting") without adding a new daemon or calling an LLM. Due timers are checked
by tools/interactions.py on every 2-minute tick and delivered through the
durable Telegram Outbox (respecting quiet hours unless urgent).

Security and privacy invariants:
- Non-executable: a timer can only emit a plain notification into an allowlisted
  channel (notify.ROUTES). It never runs commands, writes human vault files, or
  invokes a cloud model.
- Secret guard: fail-closed check via redact.find_secrets on schedule and fire.
- Privacy boundary: optional vault `ref` paths are rejected if they traverse
  outside the vault, point to protected homes / private segments, or carry
  `privacy: secret` (re-checked at fire time in case frontmatter changed).
- Bounded surface: strict caps on pending timers, horizon, text length, and
  fires per tick to prevent loops or notification storms.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sys
import time
import unicodedata

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import cloud_gate
from notify import Outbox, ROUTES, URGENT_CHANNELS, VAULT, assert_no_secrets, event_id
import owner_profile

TIMER_KINDS = frozenset({'reminder', 'followup'})
KEY_RE = re.compile(r'^[A-Za-z0-9:._-]{1,128}$')
MAX_PENDING_TIMERS = 200
MAX_FIRES_PER_TICK = 20
MAX_TIMER_TEXT = 1000
MAX_HORIZON_SECONDS = 365 * 86400
DASHES = {chr(0x2014): ', ', chr(0x2013): '-'}

_DURATION_RE = re.compile(
    r'^(\d{1,4})\s*(m|min|mins|dk|dakika|h|hr|hrs|sa|saat|d|day|days|g|gun|gün|w|wk|wks|hf|hafta)$',
    re.IGNORECASE,
)
_UNIT_SECONDS = {
    'm': 60, 'min': 60, 'mins': 60, 'dk': 60, 'dakika': 60,
    'h': 3600, 'hr': 3600, 'hrs': 3600, 'sa': 3600, 'saat': 3600,
    'd': 86400, 'day': 86400, 'days': 86400, 'g': 86400, 'gun': 86400, 'gün': 86400,
    'w': 7 * 86400, 'wk': 7 * 86400, 'wks': 7 * 86400, 'hf': 7 * 86400, 'hafta': 7 * 86400,
}
_REMIND_CMD_RE = re.compile(r'^(?:/?remind|/?hat[ıi]rlat)(?:\s+(.*))?$', re.IGNORECASE | re.DOTALL)


def _fold(text: str) -> str:
    s = unicodedata.normalize('NFC', text)
    s = s.replace('ı', 'i').replace('İ', 'i').replace('I', 'i')
    s = ''.join(c for c in unicodedata.normalize('NFKD', s) if not unicodedata.combining(c))
    return re.sub(r'\s+', ' ', s.lower()).strip()


def _clean_text(text: str) -> str:
    for dash, repl in DASHES.items():
        text = text.replace(dash, repl)
    return text.strip()


def is_private_ref(vault: Path, rel_posix: str, resolved: Path | None = None) -> bool:
    """True if a vault-relative path belongs to a protected home, private segment,
    or a note marked `privacy: secret`."""
    folded_rel = _fold(rel_posix)
    parts = [_fold(part) for part in Path(rel_posix).parts]
    for home in owner_profile.PROTECTED_HOMES:
        fh = _fold(home)
        if fh and (folded_rel == fh or folded_rel.startswith(fh + '/')):
            return True
    for seg in (*owner_profile.PRIVATE_SEGMENTS, *owner_profile.GENERIC_PRIVATE_SEGMENTS):
        fs = _fold(seg)
        if fs and any(p == fs for p in parts):
            return True
    for suf in owner_profile.PRIVATE_SUFFIXES:
        fs = _fold(suf)
        if fs and any(p.endswith(fs) for p in parts):
            return True
    for frag in owner_profile.PRIVATE_NAME_PARTS:
        ff = _fold(frag)
        if ff and ff in folded_rel:
            return True
    for path_frag in getattr(owner_profile, 'PRIVATE_PATH_PARTS', ()):
        fp = _fold(path_frag)
        if fp and fp in folded_rel:
            return True
    target = resolved if resolved is not None else (vault / rel_posix)
    if target.is_file() and cloud_gate.is_secret(target):
        return True
    return False


def validate_ref(vault: Path, ref: str | None) -> str | None:
    """Normalize and validate an optional vault-relative reference path.

    Rejects absolute paths, parent traversal, symlink escapes outside the vault,
    protected homes, private segments, and `privacy: secret` notes.
    """
    if ref is None:
        return None
    raw = str(ref).strip()
    if not raw:
        return None
    if '\x00' in raw or '\n' in raw or '\r' in raw:
        raise ValueError('Invalid reference path')
    if any(d in raw for d in DASHES):
        raise ValueError('Reference path contains banned dash')
    candidate = Path(raw)
    if candidate.is_absolute() or '..' in candidate.parts:
        raise ValueError('Reference path must stay inside the vault')
    vault_root = Path(vault).resolve()
    full = vault_root / candidate
    try:
        resolved = full.resolve()
        resolved_rel = resolved.relative_to(vault_root).as_posix()
    except (OSError, ValueError):
        raise ValueError('Reference path escapes the vault') from None
    lexical_rel = unicodedata.normalize('NFC', candidate.as_posix()).removeprefix('./')
    if is_private_ref(vault_root, lexical_rel, resolved) or is_private_ref(vault_root, resolved_rel, resolved):
        raise ValueError('Refusing to attach private or secret vault path to timer')
    assert_no_secrets(lexical_rel)
    return lexical_rel


def parse_duration(spec: str) -> int:
    """Parse a relative duration string like '30m', '2h', '3g', '1w' into seconds."""
    raw = (spec or '').strip().lower()
    m = _DURATION_RE.fullmatch(raw)
    if not m:
        raise ValueError(f'Invalid duration: {spec!r}')
    amount = int(m.group(1))
    unit = m.group(2).lower()
    secs = amount * _UNIT_SECONDS[unit]
    if secs <= 0 or secs > MAX_HORIZON_SECONDS:
        raise ValueError('Duration out of allowed range')
    return secs


def parse_fire_at(spec: str, *, now: float | None = None) -> int:
    """Parse 'YYYY-MM-DD HH:MM', 'YYYY-MM-DDTHH:MM', or 'YYYY-MM-DD' (09:00 local)."""
    raw = (spec or '').strip()
    dt = None
    for fmt in ('%Y-%m-%d %H:%M', '%Y-%m-%dT%H:%M', '%Y-%m-%d'):
        try:
            dt = datetime.strptime(raw, fmt)
            if fmt == '%Y-%m-%d':
                dt = dt.replace(hour=9, minute=0)
            break
        except ValueError:
            continue
    if dt is None:
        raise ValueError(f'Invalid timestamp: {spec!r}')
    ts = int(dt.timestamp())
    now_ts = int(time.time() if now is None else now)
    if ts > now_ts + MAX_HORIZON_SECONDS:
        raise ValueError('Timer horizon exceeds maximum (365 days)')
    return ts


class TimerStore:
    """Durable one-shot timer queue stored inside Outbox's SQLite database."""

    def __init__(self, box: Outbox | None = None, vault: Path = VAULT):
        self.box = box if box is not None else Outbox(vault)
        self.vault = self.box.vault
        with self.box.db() as db:
            db.execute(
                '''CREATE TABLE IF NOT EXISTS timers (
                    key TEXT PRIMARY KEY,
                    fire_at INTEGER NOT NULL,
                    channel TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'reminder',
                    payload TEXT NOT NULL,
                    created INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    fired_at INTEGER,
                    source TEXT NOT NULL DEFAULT 'owner'
                )'''
            )
            db.execute('CREATE INDEX IF NOT EXISTS timers_due ON timers(status, fire_at)')

    def schedule(
        self,
        fire_at: int | float,
        channel: str,
        message: str,
        *,
        kind: str = 'reminder',
        key: str | None = None,
        ref: str | None = None,
        source: str = 'owner',
        now: float | None = None,
    ) -> str:
        now_ts = int(time.time() if now is None else now)
        if kind not in TIMER_KINDS:
            raise ValueError(f'Unsupported timer kind: {kind!r}')
        if channel not in ROUTES:
            raise ValueError(f'Unknown channel: {channel!r}')
        try:
            fire_ts = int(fire_at)
        except (TypeError, ValueError):
            raise ValueError('Invalid fire_at timestamp') from None
        if fire_ts <= 0 or fire_ts > now_ts + MAX_HORIZON_SECONDS:
            raise ValueError('Timer fire_at out of allowed range')
        if not isinstance(message, str) or not message.strip():
            raise ValueError('Empty timer message')
        clean_msg = _clean_text(message)
        if len(clean_msg) > MAX_TIMER_TEXT:
            raise ValueError(f'Timer message exceeds {MAX_TIMER_TEXT} characters')
        assert_no_secrets(clean_msg)
        safe_ref = validate_ref(self.vault, ref)
        payload_obj = {'text': clean_msg}
        if safe_ref:
            payload_obj['ref'] = safe_ref
        payload_json = json.dumps(payload_obj, ensure_ascii=False, sort_keys=True)
        if key is None:
            digest = hashlib.sha256(f'{fire_ts}\0{channel}\0{kind}\0{payload_json}'.encode('utf-8')).hexdigest()[:16]
            key = f'tm:{digest}'
        elif not KEY_RE.fullmatch(key):
            raise ValueError('Invalid timer key')

        with self.box.lock('timers'):
            with self.box.db() as db:
                existing = db.execute('SELECT * FROM timers WHERE key=?', (key,)).fetchone()
                if existing:
                    same = (
                        existing['fire_at'] == fire_ts
                        and existing['channel'] == channel
                        and existing['kind'] == kind
                        and existing['payload'] == payload_json
                    )
                    if not same:
                        raise ValueError('Timer key reused with different content')
                    return key
                pending = db.execute('SELECT count(*) FROM timers WHERE status="pending"').fetchone()[0]
                if pending >= MAX_PENDING_TIMERS:
                    raise ValueError(f'Pending timer limit reached ({MAX_PENDING_TIMERS})')
                db.execute(
                    'INSERT INTO timers(key,fire_at,channel,kind,payload,created,status,source) '
                    'VALUES(?,?,?,?,?,?,"pending",?)',
                    (key, fire_ts, channel, kind, payload_json, now_ts, str(source)[:32]),
                )
        return key

    def record(self, key: str) -> dict | None:
        with self.box.db() as db:
            row = db.execute('SELECT * FROM timers WHERE key=?', (key,)).fetchone()
            return dict(row) if row else None

    def cancel(self, key: str) -> bool:
        with self.box.lock('timers'):
            with self.box.db() as db:
                cur = db.execute('UPDATE timers SET status="cancelled" WHERE key=? AND status="pending"', (key,))
                return cur.rowcount > 0

    def pending_count(self) -> int:
        with self.box.db() as db:
            return db.execute('SELECT count(*) FROM timers WHERE status="pending"').fetchone()[0]

    def list_timers(self, *, include_all: bool = False, limit: int = 50) -> list[dict]:
        sql = 'SELECT * FROM timers ' + ('' if include_all else 'WHERE status="pending" ') + 'ORDER BY fire_at ASC LIMIT ?'
        with self.box.db() as db:
            return [dict(r) for r in db.execute(sql, (max(1, int(limit)),))]

    def _format_body(self, kind: str, text: str, ref: str | None) -> str:
        prefix = '[Takip]' if kind == 'followup' else '[Hatirlatma]'
        body = f'{prefix} {text}'
        if ref:
            body += f'\nRef: {ref}'
        return _clean_text(body)

    def fire_due(self, *, now: float | None = None, limit: int = MAX_FIRES_PER_TICK) -> list[str]:
        """Enqueue due pending timers into Outbox and mark them fired.

        Re-validates secret and privacy invariants before enqueueing so a note
        marked `privacy: secret` after scheduling is blocked rather than leaked.
        """
        now_ts = int(time.time() if now is None else now)
        fired: list[str] = []
        with self.box.lock('timers'):
            with self.box.db() as db:
                due = list(db.execute(
                    'SELECT * FROM timers WHERE status="pending" AND fire_at<=? ORDER BY fire_at ASC LIMIT ?',
                    (now_ts, max(1, int(limit))),
                ))
            for row in due:
                key = row['key']
                channel = row['channel']
                kind = row['kind']
                try:
                    if channel not in ROUTES or kind not in TIMER_KINDS:
                        raise ValueError('Timer policy violation')
                    payload = json.loads(row['payload'])
                    text = _clean_text(payload.get('text', ''))
                    if not text:
                        raise ValueError('Empty timer payload')
                    assert_no_secrets(text)
                    safe_ref = validate_ref(self.vault, payload.get('ref'))
                    body = self._format_body(kind, text, safe_ref)
                    self.box.enqueue(
                        ROUTES.get(channel, channel),
                        channel,
                        body,
                        key='timer:' + key,
                        urgent=(channel in URGENT_CHANNELS),
                        now=now_ts,
                    )
                except ValueError:
                    with self.box.db() as db:
                        db.execute('UPDATE timers SET status="blocked",fired_at=? WHERE key=?', (now_ts, key))
                    continue
                with self.box.db() as db:
                    db.execute('UPDATE timers SET status="fired",fired_at=? WHERE key=?', (now_ts, key))
                fired.append(key)
        return fired


def parse_remind_command(text: str, *, now: float | None = None) -> tuple[int, str] | None:
    """Parse an owner Telegram command like 'hatirlat 2g avukata don' or 'remind 30m check build'.

    Returns (fire_at_ts, message) if valid, (0, '') if command prefix matched but
    syntax was incomplete/invalid, or None if the text is not a remind command.
    """
    m = _REMIND_CMD_RE.match((text or '').strip())
    if not m:
        return None
    rest = (m.group(1) or '').strip()
    if not rest:
        return (0, '')
    parts = rest.split(None, 1)
    dur_tok = parts[0]
    msg_part = parts[1].strip() if len(parts) > 1 else ''
    try:
        delta = parse_duration(dur_tok)
    except ValueError:
        return (0, '')
    now_ts = int(time.time() if now is None else now)
    return (now_ts + delta, msg_part)


def _parent_excerpt(box: Outbox, parent_event: str | None) -> str:
    if not parent_event:
        return ''
    row = box.by_event(parent_event)
    if not row:
        return ''
    lines = [ln.strip() for ln in row['body'].splitlines() if ln.strip() and not ln.strip().startswith('#')]
    excerpt = ' '.join(lines)[:160].strip()
    return _clean_text(excerpt)


def handle_reply(msg: dict, channel: str, owner: str, *, text: str | None = None,
                 box: Outbox | None = None, now: float | None = None) -> bool:
    """Owner-only Telegram handler for scheduling follow-up timers without an LLM."""
    if msg.get('pubkey') != owner:
        return False
    raw = (msg.get('content', '') if text is None else text).strip()
    parsed = parse_remind_command(raw, now=now)
    if parsed is None:
        return False
    box = box or Outbox()
    mid = event_id(msg)
    reply_channel = channel if channel in ROUTES else 'tasks'
    fire_ts, message = parsed
    if fire_ts == 0:
        if mid:
            hint = 'Kullanim: hatirlat <sure> [mesaj] (ornek: hatirlat 2g avukata don, hatirlat 30dk kontrol et)'
            key = 'timer-help:' + mid
            box.enqueue(ROUTES.get(reply_channel, reply_channel), reply_channel, hint, key=key, parent=mid, now=now)
            box.deliver(key, now=now)
        return True

    if not message:
        message = _parent_excerpt(box, msg.get('parent'))
    if not message:
        if mid:
            hint = 'Mesaj bos: hatirlat 2g <mesaj> yazin veya bir bot mesajina yanit olarak gonderin.'
            key = 'timer-empty:' + mid
            box.enqueue(ROUTES.get(reply_channel, reply_channel), reply_channel, hint, key=key, parent=mid, now=now)
            box.deliver(key, now=now)
        return True

    target_channel = channel if (channel in ROUTES and channel != 'ask') else 'tasks'
    store = TimerStore(box)
    timer_key = ('tg-timer:' + mid) if mid else None
    try:
        tkey = store.schedule(
            fire_ts,
            target_channel,
            message,
            kind='followup' if msg.get('parent') else 'reminder',
            key=timer_key,
            source='telegram',
            now=now,
        )
    except ValueError as exc:
        if mid:
            err_body = f'Zamanlayici reddedildi: {exc}'
            key = 'timer-reject:' + mid
            box.enqueue(ROUTES.get(reply_channel, reply_channel), reply_channel, err_body, key=key, parent=mid, now=now)
            box.deliver(key, now=now)
        return True

    if mid:
        when = datetime.fromtimestamp(fire_ts).strftime('%Y-%m-%d %H:%M')
        confirm = f'Zamanlayici kuruldu ({when}, #{target_channel}, key: {tkey}).'
        ckey = 'timer-ack:' + mid
        box.enqueue(ROUTES.get(reply_channel, reply_channel), reply_channel, confirm, key=ckey, parent=mid, now=now)
        box.deliver(ckey, now=now)
    return True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='Manage dynamic follow-up timers in outbox.sqlite3.')
    sub = ap.add_subparsers(dest='cmd', required=True)

    p_add = sub.add_parser('add', help='Schedule a one-shot reminder or follow-up.')
    when_grp = p_add.add_mutually_exclusive_group(required=True)
    when_grp.add_argument('--in', dest='in_dur', help='Relative delay, e.g. 30m, 2h, 3g, 1w')
    when_grp.add_argument('--at', dest='at_ts', help='Local time: YYYY-MM-DD HH:MM or YYYY-MM-DD')
    p_add.add_argument('--channel', default='tasks', choices=sorted(ROUTES))
    p_add.add_argument('--kind', default='reminder', choices=sorted(TIMER_KINDS))
    p_add.add_argument('--message', required=True)
    p_add.add_argument('--ref', default=None, help='Optional vault-relative note path')
    p_add.add_argument('--key', default=None, help='Optional idempotent timer key')

    p_list = sub.add_parser('list', help='List scheduled timers.')
    p_list.add_argument('--all', action='store_true', help='Include fired, cancelled, and blocked timers')

    p_cancel = sub.add_parser('cancel', help='Cancel a pending timer by key.')
    p_cancel.add_argument('key')

    sub.add_parser('fire', help='Enqueue any due timers into the outbox now.')

    args = ap.parse_args(argv)
    store = TimerStore()

    if args.cmd == 'add':
        now_ts = time.time()
        fire_ts = int(now_ts) + parse_duration(args.in_dur) if args.in_dur else parse_fire_at(args.at_ts, now=now_ts)
        key = store.schedule(fire_ts, args.channel, args.message, kind=args.kind, key=args.key, ref=args.ref, now=now_ts)
        when = datetime.fromtimestamp(fire_ts).strftime('%Y-%m-%d %H:%M')
        print(f'scheduled {key} -> #{args.channel} at {when}')
        return 0

    if args.cmd == 'list':
        rows = store.list_timers(include_all=args.all)
        if not rows:
            print('no timers')
            return 0
        for row in rows:
            when = datetime.fromtimestamp(row['fire_at']).strftime('%Y-%m-%d %H:%M')
            text = json.loads(row['payload']).get('text', '')[:80]
            print(f"{row['key']}  {row['status']:9s}  {when}  #{row['channel']}  {text}")
        return 0

    if args.cmd == 'cancel':
        ok = store.cancel(args.key)
        print('cancelled' if ok else 'not found or not pending')
        return 0 if ok else 1

    if args.cmd == 'fire':
        fired = store.fire_due()
        print(f'fired {len(fired)} timer(s)')
        return 0

    return 1


if __name__ == '__main__':
    raise SystemExit(main())
