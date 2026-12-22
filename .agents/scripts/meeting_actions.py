#!/usr/bin/env python3
"""Action extraction from meeting notes -> _Agent-Context/TASKS.md.

Reads new Inbox/Meetings notes (RevCycle and Claude Meetings). Both sources
name an owner on each action item, so the owner's own promises (the "promises"
section) are parsed, not guessed. The local model is asked only for work the
owner waits on from others (the "waiting" section), and for everything when a
note has no owned items. Section headings come from tools/locale/<lang>/meeting_actions.json.
Row format (gtasks_sync.py parses this):
  - [ ] Task text | [[Meeting note name]] | YYYY-MM-DD
  - [ ] Person: Task text | [[...]] | YYYY-MM-DD   (waiting section)

State: .agents/state/meeting_actions_done (processed file names).
--backfill N: processes the reports of the last N days (for first setup).
"""
import argparse
import os
import re
from datetime import datetime, timedelta

VAULT = os.environ.get("BRAINLESS_VAULT") or os.path.expanduser("~/projects/brainless")
from llm import run_prompt
from owner_profile import OWNER, OWNER_FULL, WORKER, output_lang_directive
from i18n import t

MEETINGS_DIR = os.path.join(VAULT, "Inbox", "Meetings")
TASKS_FILE = os.path.join(VAULT, "_Agent-Context", "TASKS.md")
STATE_FILE = os.path.join(VAULT, ".agents", "state", "meeting_actions_done")
CONTEXT_FILE = os.path.join(VAULT, "_Agent-Context", "CONTEXT.md")
MAX_PER_RUN = 10

SECTION_PROMISES = t("meeting_actions.section_promises")
SECTION_WAITING = t("meeting_actions.section_waiting")
HEADER = (t("meeting_actions.tasks_header", worker=WORKER) + "\n\n"
          + SECTION_PROMISES + "\n\n" + SECTION_WAITING + "\n")


from logline import log
import tasks_ledger


def read_file(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return None


def note_date(fname):
    m = re.match(r"(\d{4}-\d{2}-\d{2})", fname)
    return m.group(1) if m else None


def open_task_titles(tasks_md):
    return [m.group(1).split(" | ")[0].strip()
            for m in re.finditer(r"- \[ \] (.+)", tasks_md or "")]


# The near-duplicate guard lives in tools/task_dedup.py since 2026-09-19, so
# the nightly digest applies the same one; the names stay importable here.
from task_dedup import DUPLICATE_OVERLAP, STEM_LEN, _words, is_duplicate  # noqa: F401


_DUE_NOISE = re.compile(r"toplantı|meeting", re.I)
_NAME = r"[A-ZÇĞİÖŞÜ][\w.'-]*(?: [A-ZÇĞİÖŞÜ][\w.'-]*){0,2}"


def owned_items(text):
    """Open action items with a named owner -> [(owners, task, due)].

      - [ ] task · @Selin, Deniz · 4 Ocak     Claude Meetings, live notes
      - [ ] @Selin and @Nehir task            older live notes
      - Selin Acar: task                      Claude Meetings, saved summary
      ORTA: task / Sorumlu: Selin Acar        RevCycle
    """
    out, prev, in_actions = [], "", False
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            in_actions = bool(re.search(r"action items|aksiyon", line, re.I))
            prev = ""
            continue
        box = re.match(r"- \[ \] (.+)", line)
        plain = re.match(rf"- ({_NAME}): (.+)", line) if in_actions else None
        owner = re.match(r"(?:Sorumlu|Owner|Assignee): (.+)", line)
        if owner and prev:
            out.append((owner.group(1), re.sub(r"^[A-ZÇĞİÖŞÜ]+: ", "", prev), ""))
        elif box:
            item = box.group(1)
            parts = [p.strip() for p in item.split(" · ")]
            lead = re.match(r"((?:@\w+(?:,| and| ve)? ?)+)(.+)", item)
            named = re.match(rf"({_NAME}): (.+)", item)
            if len(parts) > 1:
                due = parts[2] if len(parts) > 2 and not _DUE_NOISE.search(parts[2]) else ""
                out.append((parts[1], parts[0], due))
            elif lead:
                out.append((lead.group(1), lead.group(2), ""))
            elif named:
                out.append((named.group(1), named.group(2), ""))
        elif plain:
            out.append((plain.group(1), plain.group(2), ""))
        prev = line
    return out


def owner_promises(items):
    me = re.compile(rf"(?<!\w){re.escape(OWNER.split()[0])}(?!\w)", re.I)
    return [{"owner": "me", "person": "", "task": f"{task} ({due})" if due else task}
            for owners, task, due in items if me.search(owners)]


def extract(note_name, note_text, existing):
    context = (read_file(CONTEXT_FILE) or "")[:3000]
    existing_block = "\n".join(f"- {x}" for x in existing[:60]) or "(empty)"
    prompt = f"""You are an extraction assistant feeding the task ledger of {OWNER}.
From the meeting report below extract ONLY the following:
1. "me": work the owner {OWNER} took on personally (appears in reports as "{OWNER_FULL}: ...").
2. "delegated": work the owner {OWNER} handed to / is waiting on from someone else; with the person's name.

RULES:
- Skip items that do not concern the owner {OWNER} (including work between two other people).
- Skip vague/general items (ownerless phrases like "the situation will be reviewed").
- Fix transcription errors in names from context.
- Do NOT REPEAT items that are the same as / very similar to those ALREADY IN THE LEDGER.
- Keep the task text short and action-oriented (at most ~12 words).
- Return ONLY valid JSON, write nothing else. Schema:
[{{"owner": "me" or "delegated", "person": "person name if delegated, else empty", "task": "..."}}]
- Return [] when there is nothing to extract.
- Task text and person names: {output_lang_directive()}

# CURRENT LEDGER (do not repeat):
{existing_block}

# CONTEXT FOR {OWNER} (for name corrections):
{context}

# REPORT ({note_name}):
{note_text[:9000]}"""
    out = run_prompt(prompt, timeout=180, lane="meeting-actions")
    if not out:
        return []
    from llm import extract_json
    items = extract_json(out, list)
    if items is None:
        log(f"{note_name}: JSON could not be parsed")
        return []
    return [i for i in items if isinstance(i, dict) and i.get("task")]


def _clean_field(s, limit=140):
    """Flatten an LLM field to one line: cut newline/pipe/[[ ]] injection.
    Otherwise the TASKS.md parser, Google Tasks and Telegram can be poisoned."""
    s = re.sub(r"[\r\n\t]+", " ", str(s))
    s = s.replace("|", "/").replace("[[", "(").replace("]]", ")")
    return re.sub(r"\s{2,}", " ", s).strip()[:limit]


def append_tasks(ledger, items, note_name, date_str):
    """Add the extracted items to an open tasks_ledger.Ledger. Returns how many went in."""
    link = os.path.splitext(note_name)[0]
    n = 0
    for item in items:
        task = _clean_field(item["task"])
        if item.get("owner") == "delegated" and item.get("person"):
            text, key = f"{_clean_field(item['person'], 40)}: {task}", "waiting"
        else:
            text, key = task, "promises"
        n += ledger.add(key, text, link, date_str, include_done=False)
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backfill", type=int, default=0, metavar="DAYS")
    args = ap.parse_args()

    done = set((read_file(STATE_FILE) or "").splitlines())
    cutoff = None
    if args.backfill:
        cutoff = (datetime.now() - timedelta(days=args.backfill)).strftime("%Y-%m-%d")

    candidates = []
    for f in sorted(os.listdir(MEETINGS_DIR) if os.path.isdir(MEETINGS_DIR) else []):
        if not f.endswith(".md") or f in done:
            continue
        d = note_date(f)
        if cutoff and (not d or d < cutoff):
            done.add(f)  # outside the backfill window: count as processed
            continue
        if not args.backfill and (not d or d < (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")):
            done.add(f)  # in normal mode skip new-looking files older than 7 days
            continue
        candidates.append(f)

    for f in candidates[:MAX_PER_RUN]:
        note = read_file(os.path.join(MEETINGS_DIR, f)) or ""
        # The model sees the open titles so it does not propose them again; the
        # ledger's own guard decides at write time, under the lock, so two
        # writers cannot both add the same promise.
        owned = owned_items(note)
        items = extract(f, note, tasks_ledger.read(TASKS_FILE).titles(include_done=False))
        if owned:
            items = owner_promises(owned) + [i for i in items if i.get("owner") == "delegated"]
        if items:
            with tasks_ledger.edit(TASKS_FILE) as ledger:
                n = append_tasks(ledger, items, f, note_date(f) or "")
            log(f"{f}: {n} item(s)" + (f", {len(items) - n} duplicate(s) dropped" if n < len(items) else ""))
        else:
            log(f"{f}: no items")
        done.add(f)

    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as fh:
        fh.write("\n".join(sorted(done)))
    if len(candidates) > MAX_PER_RUN:
        log(f"{len(candidates) - MAX_PER_RUN} file(s) left for the next run")


if __name__ == "__main__":
    main()
