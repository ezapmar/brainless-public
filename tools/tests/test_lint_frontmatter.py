"""lint_wiki --fix stamps the language the page is written in.

On 2026-12-22 the backfill stamped a Turkish entity page `lang: en`: the folder
habit decided, and entities/ fell through to the English default.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import lint_wiki

TR = ("# Deniz Kaya\n\n## Özet\nDeniz Kaya şirkette proje yöneticisi olarak görev yapıyor ve "
      "ürün geliştirme süreçlerinde çalışıyor. Geçen yıl üç büyük müşteri projesini yürüttü.\n")
EN = ("# Deniz Kaya\n\n## Summary\nDeniz Kaya is the project lead at the company and works on "
      "the product development process. She ran three large customer projects last year.\n")


class Backfill(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.vault = Path(self.tmp.name)
        patcher = patch.object(lint_wiki, "VAULT", self.vault)
        patcher.start()
        self.addCleanup(patcher.stop)

    def page(self, rel, text):
        path = self.vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def lang(self, path):
        return lint_wiki.parse_fm(path.read_text(encoding="utf-8")).get("lang")

    def test_a_turkish_entity_page_is_stamped_tr(self):
        path = self.page(".wiki/entities/Deniz Kaya.md", "---\nsensitivity: personal\n---\n" + TR)
        added = lint_wiki.ensure_frontmatter(path)
        self.assertIn("lang", added)
        self.assertEqual(self.lang(path), "tr")

    def test_an_english_summary_is_stamped_en_whatever_the_owner_language(self):
        path = self.page(".wiki/summaries/work_x.md", EN)
        with patch.object(lint_wiki, "LANG", "tr"):
            lint_wiki.ensure_frontmatter(path)
        self.assertEqual(self.lang(path), "en")

    def test_a_page_too_short_to_tell_keeps_the_folder_habit(self):
        path = self.page(".wiki/summaries/work_y.md", "# Y\n\nkısa\n")
        with patch.object(lint_wiki, "LANG", "tr"):
            lint_wiki.ensure_frontmatter(path)
        self.assertEqual(self.lang(path), "tr")

    def test_dry_run_writes_nothing(self):
        path = self.page(".wiki/entities/Deniz Kaya.md", TR)
        self.assertTrue(lint_wiki.ensure_frontmatter(path, dry_run=True))
        self.assertEqual(path.read_text(encoding="utf-8"), TR)


if __name__ == "__main__":
    unittest.main()
