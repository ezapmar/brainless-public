"""Meeting notes in, owned action items out: the parts that must not guess."""
from pathlib import Path
import importlib.util
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("BRAINLESS_VAULT", str(ROOT))
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / ".agents" / "scripts")]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / ".agents" / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


note, actions = load("meeting_note"), load("meeting_actions")


def meeting(title="Weekly", state="ended", body="### Topic\n\n- a point"):
    return {"project_uuid": "u1", "title": title, "created_at": "2026-12-22T09:00:00Z",
            "notes_markdown": body, "participants_seen": ["A B"],
            "meeting": {"state": state, "is_live": False, "last_meeting_at": "2026-12-22T09:00:00Z"}}


class OwnedItems(unittest.TestCase):
    def test_every_source_format(self):
        text = ("## Action items\n- [ ] one · @Ada · 4 January\n- [ ] @Ada and @Bob two\n"
                "- [ ] Bob: three\n- Ada Lovelace: four\n- [x] closed · @Ada\n"
                "ORTA: five\n\nSorumlu: Ada Lovelace\n")
        self.assertEqual([(t, d) for _, t, d in actions.owned_items(text)],
                         [("one", "4 January"), ("two", ""), ("three", ""), ("four", ""), ("five", "")])

    def test_only_the_owners_items_become_promises(self):
        items = [("@Ada, Bob", "mine", "4 January"), ("Bob", "his", ""), ("Adam", "not mine", "")]
        with mock.patch.object(actions, "OWNER", "Ada Lovelace"):
            self.assertEqual([p["task"] for p in actions.owner_promises(items)], ["mine (4 January)"])


class SaveClaude(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        (self.dir / "brainless.toml").write_text('[meetings]\nskip_titles = ["therapy"]\n')
        for key, val in (("VAULT", str(self.dir)), ("OUT_DIR", str(self.dir / "in")),
                         ("ARCHIVE_DIR", str(self.dir / "old"))):
            p = mock.patch.object(note, key, val)
            p.start()
            self.addCleanup(p.stop)

    def test_saved_once(self):
        self.assertEqual(note.save_claude(meeting(), note.known_ids()), "written")
        self.assertEqual(note.save_claude(meeting(), note.known_ids()), "known")
        self.assertEqual(len(list((self.dir / "in").iterdir())), 1)

    def test_skips(self):
        self.assertEqual(note.save_claude(meeting(state="failed"), set()), "not ended")
        self.assertEqual(note.save_claude(meeting(body="### Agenda\n\nAdd agenda items here."), set()), "no notes")
        self.assertEqual(note.save_claude(meeting(title="Family Therapy"), set()), "private")
        self.assertFalse((self.dir / "in").exists())

    def test_outside_text_cannot_forge_links(self):
        self.assertNotIn("[[", note.clean("see [[CONTEXT]]"))


if __name__ == "__main__":
    unittest.main()
