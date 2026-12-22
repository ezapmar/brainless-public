#!/usr/bin/env python3
"""One writer for every meeting note: Inbox/Meetings/<date> <title>.md.

Two sources feed it:
  RevCycle         summary mails, through revcycle_capture.py (hourly)
  Claude Meetings  claude.ai meeting notes. launchd has no access to that
                   connector, so a scheduled task in the desktop app calls
                   get_meeting for each new meeting and then runs
                   `meeting_note.py --from-sessions`, which copies the tool
                   results out of the session transcript word for word. The
                   model never retypes a note.

Each note carries an `ID:` line; a meeting already saved (in Inbox or in
Archive/Meetings) is not written again. meeting_actions.py turns the notes
into ledger rows and gtasks_sync.py carries those to Google Tasks.

  python3 .agents/scripts/meeting_note.py --known           # saved ids
  python3 .agents/scripts/meeting_note.py --from-sessions 3 # last 3 hours
"""
import argparse
import glob
import json
import os
import re
import time
import tomllib
from datetime import datetime

VAULT = os.environ.get("BRAINLESS_VAULT") or os.path.expanduser("~/projects/brainless")
from i18n import t
from logline import log

OUT_DIR = os.path.join(VAULT, "Inbox", "Meetings")
ARCHIVE_DIR = os.path.join(VAULT, "Archive", "Meetings")
SESSIONS = os.path.expanduser("~/.claude/projects/*/*.jsonl")
ID_RE = re.compile(r"^ID: (\S+)$", re.M)


def clean(text):
    text = re.sub("[\u200b-\u200f\u2060\ufeff\u00ad\u034f]", "", text)
    text = text.replace("\u202f", " ").replace("\u00a0", " ")
    text = text.replace("\u2014", "-").replace("\u2013", "-")  # house style: dash ban
    text = text.replace("[[", "(").replace("]]", ")")  # outside text must not forge vault links
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def safe_name(title):
    title = title.replace("\u2014", "-").replace("\u2013", "-")
    title = re.sub(r"[^\w\s&.-]", "", title)
    return re.sub(r"\s+", " ", title).strip(" .")[:80] or t("meeting_note.default_name")


def known_ids():
    ids = set()
    for root in (OUT_DIR, ARCHIVE_DIR):
        for path in glob.glob(os.path.join(root, "**", "*.md"), recursive=True):
            with open(path, encoding="utf-8") as fh:
                ids.update(ID_RE.findall(fh.read(1500)))
    return ids


def skipped_title(title):
    """Family and health calls stay out of the vault: Inbox/ goes to the
    remote and to the cloud compiler. Words live in brainless.toml."""
    try:
        with open(os.path.join(VAULT, "brainless.toml"), "rb") as fh:
            words = tomllib.load(fh).get("meetings", {}).get("skip_titles", [])
    except OSError:
        words = []
    low = title.casefold()
    return any(w.casefold() in low for w in words)


def write_note(title, when, source, note_id, body, participants=(), known=None):
    """Write one note. Returns its path, or None when it was there already."""
    if note_id in (known if known is not None else known_ids()):
        return None
    if skipped_title(title):
        log(f"{note_id}: private title, skipped")
        return None
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, f"{when:%Y-%m-%d} {safe_name(title)}.md")
    if os.path.exists(path):  # same day, same title: add the time, do not overwrite
        path = os.path.join(OUT_DIR, f"{when:%Y-%m-%d %H%M} {safe_name(title)}.md")
    head = t("meeting_note.note_header", title=clean(title), when=f"{when:%Y-%m-%d %H:%M}",
             source=source, id=note_id)
    if participants:
        head += t("meeting_note.participants") + "\n" + ", ".join(map(clean, participants)) + "\n\n"
    with open(path, "x", encoding="utf-8") as fh:
        fh.write(head + "---\n\n" + clean(body)[:200_000] + "\n")
    log(f"Note written: {path}")
    return path


# --- Claude Meetings ---------------------------------------------------------

def claude_body(m):
    body = (m.get("notes_markdown") or m.get("summary_markdown") or "").strip()
    body = re.sub(r"\A# .*\n+", "", body)      # its own H1; the note has one
    return body.replace("\\~", "~").replace("\\_", "_")


def has_content(body):
    """An unattended call leaves the template: headings and one placeholder."""
    lines = [x for x in body.splitlines() if x.strip() and not x.startswith("#")]
    return any(x.strip() != "Add agenda items here." for x in lines)


def save_claude(m, known):
    """One get_meeting result -> note. Returns "written", "known" or a reason."""
    meeting = m.get("meeting") or {}
    if meeting.get("is_live") or meeting.get("state") != "ended":
        return "not ended"
    body = claude_body(m)
    if not has_content(body):
        return "no notes"
    when = datetime.fromisoformat(m["created_at"].replace("Z", "+00:00")).astimezone()
    last = datetime.fromisoformat(meeting["last_meeting_at"].replace("Z", "+00:00")).astimezone()
    if last.date() != when.date():             # a recurring meeting that reuses its project
        when = last
    note_id = f"claude:{m['project_uuid']}@{when:%Y-%m-%d}"
    if note_id in known:
        return "known"
    if not write_note(m["title"], when, "Claude Meetings", note_id, body,
                      m.get("participants_seen") or (), known):
        return "private"
    known.add(note_id)
    return "written"


def session_meetings(hours):
    """get_meeting results in recent session transcripts, newest copy last."""
    found = {}
    cutoff = time.time() - hours * 3600
    for path in glob.glob(SESSIONS):
        if os.path.getmtime(path) < cutoff:
            continue
        calls = set()
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if "get_meeting" not in line and "claude_meetings" not in line:
                    continue
                try:
                    content = (json.loads(line).get("message") or {}).get("content")
                except (ValueError, AttributeError):
                    continue
                for block in content if isinstance(content, list) else []:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") == "tool_use" and block.get("name", "").endswith("__get_meeting"):
                        calls.add(block["id"])
                    elif block.get("type") == "tool_result" and block.get("tool_use_id") in calls:
                        out = block.get("content")
                        text = out if isinstance(out, str) else "".join(
                            b.get("text", "") for b in out or [] if isinstance(b, dict))
                        try:
                            m = json.loads(text)
                        except ValueError:
                            log(f"unreadable get_meeting result: {text[:120]!r}")
                            continue
                        if m.get("project_uuid"):
                            found[m["project_uuid"]] = m
    return list(found.values())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--known", action="store_true", help="print the ids already saved")
    ap.add_argument("--from-sessions", type=float, metavar="HOURS",
                    help="save the get_meeting results of sessions touched in the last HOURS")
    args = ap.parse_args()
    known = known_ids()
    if args.known:
        print("\n".join(sorted(known)))
    if args.from_sessions:
        written = 0
        for m in session_meetings(args.from_sessions):
            result = save_claude(m, known)
            written += result == "written"
            print(f"{result}: {m.get('title')} ({m['project_uuid']})")
        print(f"RUNLOG notes={written}")


if __name__ == "__main__":
    main()
