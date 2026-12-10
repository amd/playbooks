# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Unit tests for gen_readme_playbooks.py.

Run: python .github/scripts/test_gen_readme_playbooks.py -v
"""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "gen_readme_playbooks", Path(__file__).with_name("gen_readme_playbooks.py")
)
gen = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(gen)


def _write(root: Path, category: str, meta: dict) -> None:
    folder = root / category / meta["id"]
    folder.mkdir(parents=True)
    (folder / "playbook.json").write_text(json.dumps(meta), encoding="utf-8")


def _meta(pid, title, date=None, published=True, authors=None):
    meta = {
        "id": pid,
        "title": title,
        "description": f"{title} description",
        "published": published,
        "authors": authors
        if authors is not None
        else [{"name": "A", "github": "a", "github_url": "https://github.com/a"}],
    }
    if date:
        meta["published_date"] = date
    return meta


class CollectTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_order_skips_drafts_and_backup(self):
        _write(self.root, "core", _meta("old", "Old", "2025-01-01"))
        _write(self.root, "supplemental", _meta("b-same", "B Same", "2026-02-03"))
        _write(self.root, "supplemental", _meta("a-same", "A Same", "2026-02-03"))
        _write(self.root, "supplemental", _meta("undated", "Undated"))
        _write(self.root, "supplemental", _meta("draft", "Draft", "2026-12-01", published=False))
        _write(self.root, "backup", _meta("backup", "Backup", "2026-12-01"))
        ids = [m["id"] for m in gen.collect(self.root)]
        # Undated ranks newest; same-day ties break by title; drafts and backup excluded.
        self.assertEqual(ids, ["undated", "a-same", "b-same", "old"])


class RenderTest(unittest.TestCase):
    def test_row_links_authors_and_date(self):
        meta = _meta(
            "x",
            "Pipes | Title",
            "2026-01-02",
            authors=[
                {"name": "One", "github": "one", "github_url": "https://github.com/one"},
                {"name": "Anonymous", "github": None, "github_url": None},
            ],
        )
        row = gen._row(meta)
        self.assertIn(f"[Pipes \\| Title]({gen.SITE_URL}/x)", row)
        self.assertIn("[One](https://github.com/one), Anonymous", row)
        self.assertTrue(row.endswith("| 2026\u201101\u201102 |"))
        self.assertIn("| Pipes \\| Title description. |", row)

    def test_undated_row_says_new(self):
        self.assertTrue(gen._row(_meta("x", "X")).endswith("| New |"))

    def test_preview_then_collapsible(self):
        metas = [_meta(f"p{i}", f"P{i}", f"2026-01-0{i}") for i in range(1, 6)]
        table = gen.render_table(metas)
        visible, hidden = table.split("<details>")
        self.assertEqual(visible.count("](https://developer.amd.com/playbooks/"), gen.PREVIEW_COUNT)
        self.assertEqual(hidden.count("](https://developer.amd.com/playbooks/"), 5 - gen.PREVIEW_COUNT)
        self.assertIn("<summary><b>Show more playbooks</b></summary>", hidden)

    def test_no_collapsible_when_few(self):
        table = gen.render_table([_meta("only", "Only", "2026-01-01")])
        self.assertNotIn("<details>", table)

    def test_splice_is_idempotent_and_preserves_rest(self):
        readme = f"# Top\n\n{gen.BEGIN}\nstale\n{gen.END}\n\n## Bottom\n"
        table = gen.render_table([_meta("only", "Only", "2026-01-01")])
        once = gen.render(readme, table)
        self.assertEqual(gen.render(once, table), once)
        self.assertNotIn("stale", once)
        self.assertTrue(once.startswith("# Top\n"))
        self.assertTrue(once.endswith(f"{gen.END}\n\n## Bottom\n"))


if __name__ == "__main__":
    unittest.main()
