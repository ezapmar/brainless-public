#!/usr/bin/env python3
"""RevCycle meeting summary ingest (hourly, no LLM, $0).

RevCycle replaced Spiky on 2026-12-22. It mails a summary (participants, AI
summary, action items) after each analysed meeting the owner attended; this
polls Gmail over IMAP and hands each one to meeting_note.write_note, which
files it under Inbox/Meetings/. Only "Toplantı Özeti" / "Meeting Summary"
mails are records; invitations and pre-meeting briefs are ignored.

State: .agents/state/revcycle_uid (last processed All Mail UID). The first run
takes the last 30 days. Backfill: --backfill N.

Credentials (outside the repo, ~/.config/brainless/, 0600):
  gmail_address      : IMAP account
  gmail_app_password : Google app password (requires 2FA)
"""
import argparse
import email
import imaplib
import os
import re
import ssl
from datetime import datetime, timedelta
from email.header import decode_header, make_header
from email.utils import parseaddr, parsedate_to_datetime
from html.parser import HTMLParser

VAULT = os.environ.get("BRAINLESS_VAULT") or os.path.expanduser("~/projects/brainless")
from meeting_note import known_ids, write_note
from transcript_filter import is_empty_transcript

CONF_DIR = os.path.expanduser("~/.config/brainless")
STATE_FILE = os.path.join(VAULT, ".agents", "state", "revcycle_uid")
SENDER = "noreply@updates.userevcycle.com"
SUBJECT_RE = re.compile(r"(?:Toplantı Özeti|Meeting Summary):\s*(.+)", re.I)
LINK_RE = re.compile(r"app\.userevcycle\.com/meetings/([0-9a-f-]{36})")
FOOTER_MARKS = ("Bu e-postayı, katıldığınız", "© 20")


from logline import log


def read_file(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return None


class _TextExtractor(HTMLParser):
    """Reduce an HTML mail to text while keeping the block structure."""
    BLOCK = {"p", "div", "tr", "table", "ul", "ol", "br", "h1", "h2", "h3", "h4"}
    SKIP = {"style", "script", "head", "title"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self._skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "li":
            self.parts.append("\n* ")
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(html):
    p = _TextExtractor()
    p.feed(html)
    return "".join(p.parts)


def _decode(part):
    return part.get_payload(decode=True).decode(
        part.get_content_charset() or "utf-8", "replace")


def plain_body(msg):
    plain, html = None, None
    for part in (msg.walk() if msg.is_multipart() else [msg]):
        ctype = part.get_content_type()
        if ctype == "text/plain" and plain is None:
            plain = _decode(part)
        elif ctype == "text/html" and html is None:
            html = _decode(part)
    if plain:
        return plain
    if html:
        return html_to_text(html)
    return ""


def clean_body(text):
    text = text.replace("\r\n", "\n")
    for mark in FOOTER_MARKS:
        cut = text.find(mark)
        if cut != -1:
            text = text[:cut]
    text = re.sub("[\u200b-\u200f\u2060\ufeff\u00ad\u034f]", "", text)
    text = text.replace("\u202f", " ").replace("\u00a0", " ")
    text = text.replace("\u2014", "-").replace("\u2013", "-")  # house style: dash ban
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def tidy(body):
    """The plain-text part glues the priority label to the task: give it a separator."""
    return re.sub(r"^(YÜKSEK|ORTA|DÜŞÜK|HIGH|MEDIUM|LOW)(?=\S)", r"\1: ", body, flags=re.M)


def process(uid, raw, known):
    msg = email.message_from_bytes(raw)
    # The IMAP FROM search matches substrings; a spoofed sender such as
    # "noreply@updates.userevcycle.com" <x@y> would pass. Verify the real From address
    # exactly, otherwise this becomes the entry point for attacker text into LLM prompts.
    sender = parseaddr(msg.get("From", ""))[1].strip().lower()
    if sender != SENDER:
        log(f"uid {uid}: spoofed sender '{sender}', skipped")
        return
    subject = " ".join(str(make_header(decode_header(msg.get("Subject", "")))).split())
    m = SUBJECT_RE.match(subject)
    if not m:
        return          # invitations and pre-meeting briefs are not records
    body = clean_body(plain_body(msg))
    if is_empty_transcript(body):
        log(f"uid {uid}: empty/meaningless body, skipped")
        return
    link = LINK_RE.search(body)
    try:
        when = parsedate_to_datetime(msg["Date"]).astimezone()
    except Exception:
        when = datetime.now().astimezone()
    note_id = f"revcycle:{link.group(1)}" if link else f"revcycle:uid-{uid}"
    if not write_note(m.group(1), when, "RevCycle", note_id, tidy(body), known=known):
        return
    known.add(note_id)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backfill", type=int, default=0, metavar="DAYS",
                    help="also process the summaries of the last N days")
    args = ap.parse_args()

    addr = read_file(os.path.join(CONF_DIR, "gmail_address"))
    pw = read_file(os.path.join(CONF_DIR, "gmail_app_password"))
    if not (addr and pw):
        return  # no credentials: exit silently (same behaviour as telegram_capture)

    last = int(read_file(STATE_FILE) or 0)
    # imaplib was left out of PEP 476: without an ssl_context the certificate is NOT
    # verified (CERT_NONE). An active MITM on the office network could steal the app
    # password. Verify it.
    M = imaplib.IMAP4_SSL("imap.gmail.com", ssl_context=ssl.create_default_context(), timeout=30)
    M.login(addr, pw)
    # All Mail, not INBOX: a summary archived before the hourly run would never
    # be seen in INBOX. Found by its \\All flag, whatever the account language.
    folder = "INBOX"
    for line in M.list()[1] or []:
        s = line.decode(errors="replace")
        if "\\All" in s:
            m = re.search(r'"([^"]+)"\s*$', s)
            if m:
                folder = m.group(1)
            break
    M.select(f'"{folder}"', readonly=True)

    days = args.backfill or (3 if last else 30)
    since = (datetime.now() - timedelta(days=days)).strftime("%d-%b-%Y")
    typ, data = M.uid("search", None, "FROM", SENDER, "SINCE", since)
    uids = sorted(int(u) for u in (data[0].split() if data and data[0] else []))
    # Seen mails are skipped by uid; the note id guards against a second copy.
    new = uids if args.backfill else [u for u in uids if u > last]
    written = errors = 0
    known = known_ids() if new else set()
    done = last
    for uid in new:
        typ, msgdata = M.uid("fetch", str(uid), "(BODY.PEEK[])")
        try:
            if typ != "OK" or not msgdata or not msgdata[0]:
                raise RuntimeError(f"fetch failed: {typ}")
            written += bool(process(uid, msgdata[0][1], known))
            if not errors:
                done = max(done, uid)   # never step over a mail that failed
        except Exception as e:
            errors += 1
            log(f"uid {uid} error: {e}")
    M.logout()
    print(f"RUNLOG reports={written} errors={errors}")   # zeros for days show a dead mail path
    if done > last:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        with open(STATE_FILE, "w", encoding="utf-8") as fh:
            fh.write(str(done))


if __name__ == "__main__":
    main()
