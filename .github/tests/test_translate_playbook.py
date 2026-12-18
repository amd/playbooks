#!/usr/bin/env python3
# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Tests for translate_playbook.py that need no model: the endpoint is faked.

Covers the Markdown structure repairs, the heading and marker-order gates (also
next to fenced code), cut-off and empty replies, which HTTP errors are retried,
the judge's handling of a rejected request or a reply with no score, the quality
retry, the per-model concurrency limiter, the task queue, a file that fails on
its own, the time budget and the run's exit status, and the per-file manifest
save.
Run with: python3 .github/tests/test_translate_playbook.py
"""

import http.client
import io
import itertools
import json
import os
import ssl
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import translate_playbook as tp  # noqa: E402

HEADER = "<!--\nCopyright Advanced Micro Devices, Inc.\n\nSPDX-License-Identifier: MIT\n-->\n\n"

EN = HEADER + """# Train a policy

Intro text.

<details>
<summary>How PPO works</summary>

PPO samples, scores and updates.

</details>

#### What one iteration does

One iteration collects steps.

<!-- @os:linux -->
Run the trainer.
<!-- @os:end -->

Training ends after 500 iterations.

### Render the policy

Done.
"""


def masked(text):
    return tp.mask_protected(text)[0]


def restored(fixed, broken):
    """Unmask a repaired text with the placeholders of the text it was made from."""
    return tp.unmask(fixed, tp.mask_protected(broken)[1])


def cfg(**over):
    c = {"provider": "openai", "base_url": "http://llm.invalid/v1", "model": "translator",
         "judge_model": None, "extra_headers": {}, "max_tokens": 64, "quality_threshold": 85,
         "max_concurrency": 4, "force": False, "dry_run": False}
    c.update(over)
    return c


def quiet():
    return mock.patch("sys.stdout", new_callable=io.StringIO)


class RepairMaskedStructureTest(unittest.TestCase):
    def repair(self, broken):
        return tp.repair_masked_structure(masked(EN), masked(broken))

    def test_blank_line_after_details_is_restored(self):
        broken = EN.replace("</details>\n\n####", "</details>\n####")
        fixed, stats = self.repair(broken)
        self.assertEqual(stats["blank_lines"], 1)
        self.assertEqual(restored(fixed, broken), EN)

    def test_blank_line_before_marker_is_restored(self):
        broken = EN.replace("collects steps.\n\n<!-- @os:linux -->", "collects steps.\n<!-- @os:linux -->")
        fixed, stats = self.repair(broken)
        self.assertEqual(stats["blank_lines"], 1)
        self.assertEqual(restored(fixed, broken), EN)

    def test_blank_lines_around_a_heading_are_restored(self):
        broken = EN.replace("iterations.\n\n### Render the policy\n\nDone.",
                            "iterations.\n### Render the policy\nDone.")
        fixed, stats = self.repair(broken)
        self.assertEqual(stats["blank_lines"], 2)
        self.assertEqual(restored(fixed, broken), EN)

    def test_no_blank_line_added_where_english_has_none(self):
        # English has none between the @os:linux marker and "Run the trainer."
        fixed, stats = self.repair(EN)
        self.assertEqual(stats, {"marker_lines": 0, "heading_levels": 0, "blank_lines": 0})
        self.assertEqual(fixed, masked(EN))

    def test_heading_levels_follow_english(self):
        broken = EN.replace("#### What one", "## What one").replace("### Render", "# Render")
        fixed, stats = self.repair(broken)
        self.assertEqual(stats["heading_levels"], 2)
        self.assertEqual(restored(fixed, broken), EN)

    def test_headings_untouched_when_one_is_missing(self):
        broken = EN.replace("### Render the policy\n\n", "").replace("#### What", "## What")
        fixed, stats = self.repair(broken)
        self.assertEqual(stats["heading_levels"], 0)
        self.assertIn("## What", restored(fixed, broken))
        self.assertEqual(tp.heading_mismatch(masked(EN), fixed),
                         "heading count changed: expected 3, got 2")

    def test_stray_markdown_before_marker_line_is_dropped(self):
        broken = EN.replace("<!-- @os:linux -->", "# <!-- @os:linux -->")
        fixed, stats = self.repair(broken)
        self.assertEqual(stats["marker_lines"], 1)
        self.assertEqual(restored(fixed, broken), EN)

    def test_marker_line_with_prose_is_left_alone(self):
        broken = EN.replace("<!-- @os:linux -->\nRun", "<!-- @os:linux --> Run")
        fixed, stats = self.repair(broken)
        self.assertEqual(stats["marker_lines"], 0)
        self.assertIn("<!-- @os:linux --> Run", restored(fixed, broken))

    def test_repair_is_idempotent(self):
        broken = (EN.replace("</details>\n\n####", "</details>\n####")
                    .replace("### Render", "## Render")
                    .replace("<!-- @os:end -->", "> <!-- @os:end -->"))
        once, _ = self.repair(broken)
        twice, stats = tp.repair_masked_structure(masked(EN), once)
        self.assertEqual(once, twice)
        self.assertEqual(sum(stats.values()), 0)
        self.assertEqual(restored(once, broken), EN)


class RepairExistingTranslationTest(unittest.TestCase):
    def translated(self, body_en):
        """An auto-translation as the pipeline writes it: license header, then the
        disclaimer block, then the (here untranslated) body."""
        return tp.ensure_disclaimer(body_en, "zh-CN")

    def test_repairs_and_keeps_header_and_disclaimer(self):
        good = self.translated(EN)
        broken = good.replace("</details>\n\n####", "</details>\n####")
        repaired, stats, warning = tp.repair_existing_translation(EN, broken, "zh-CN")
        self.assertEqual(repaired, good)
        self.assertEqual(stats["blank_lines"], 1)
        self.assertIsNone(warning)

    def test_file_without_disclaimer_gets_none(self):
        broken = EN.replace("</details>\n\n####", "</details>\n####")
        repaired, _, _ = tp.repair_existing_translation(EN, broken, "zh-CN")
        self.assertEqual(repaired, EN)

    def test_out_of_date_translation_is_not_touched(self):
        stale = self.translated(EN.replace("<!-- @os:linux -->", "<!-- @os:windows -->"))
        broken = stale.replace("</details>\n\n####", "</details>\n####")
        repaired, stats, warning = tp.repair_existing_translation(EN, broken, "zh-CN")
        self.assertEqual(repaired, broken)
        self.assertIsNone(stats)
        self.assertIn("protected spans differ", warning)

    def test_blank_lines_around_fenced_code(self):
        # A fence's placeholder takes in the newlines around it (FENCE_RE), so in
        # masked text the heading after this fence is not at the start of a line.
        en = (HEADER + "## Install Node.js\n\nRun the installer.\n\n"
              "```bash\nnpm install\n```\n\n### Check\n\nLook.\n")
        good = (HEADER + "## 安装 Node.js\n\n运行安装程序。\n\n"
                "```bash\nnpm install\n```\n\n### 检查\n\n查看。\n")
        broken = good.replace("。\n\n```", "。\n```").replace("```\n\n###", "```\n###")
        repaired, stats, warning = tp.repair_existing_translation(en, broken, "zh-CN")
        self.assertEqual(repaired, good)
        self.assertEqual(stats["blank_lines"], 2)
        self.assertIsNone(warning)
        again, stats, _ = tp.repair_existing_translation(en, repaired, "zh-CN")
        self.assertEqual((again, sum(stats.values())), (repaired, 0))

    def tree(self, tmp, recorded_english):
        """playbooks/ and auto-translations/ with one broken zh-CN translation, which
        translation_accuracy.json says was made from `recorded_english`."""
        root = Path(tmp)
        (root / "playbooks/supplemental/demo").mkdir(parents=True)
        (root / "playbooks/supplemental/demo/README.md").write_text(EN, encoding="utf-8")
        loc = root / "auto-translations/zh-CN"
        out = loc / "supplemental/demo/README.md"
        out.parent.mkdir(parents=True)
        out.write_text(self.translated(EN).replace("</details>\n\n####", "</details>\n####"),
                       encoding="utf-8")
        manifest = {"locale": "zh-CN", "files": {"playbooks/supplemental/demo/README.md":
                                                 {"source_sha256": tp.sha256(recorded_english)}}}
        (loc / tp.ACCURACY_FILE).write_text(json.dumps(manifest), encoding="utf-8")
        return root, out

    def repair_tree(self, root):
        with mock.patch.object(tp, "PLAYBOOKS_ROOT", root / "playbooks"), \
                mock.patch.object(tp, "TRANSLATIONS_ROOT", root / "auto-translations"), \
                quiet() as log:
            return tp.repair_structure(["zh-CN"]), log.getvalue()

    def test_repair_structure_over_a_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, out = self.tree(tmp, recorded_english=EN)
            self.assertEqual(self.repair_tree(root)[0], 1)
            self.assertEqual(self.repair_tree(root)[0], 0)
            self.assertEqual(out.read_text(encoding="utf-8"), self.translated(EN))

    def test_repair_structure_skips_files_translated_from_older_english(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, out = self.tree(tmp, recorded_english="older English")
            before = out.read_text(encoding="utf-8")
            changed, log = self.repair_tree(root)
            self.assertEqual(changed, 0)
            self.assertEqual(out.read_text(encoding="utf-8"), before)
            self.assertIn("1 file(s) translated from older English", log)


class FakeModel:
    """Stands in for call_model: answers with the queued replies in order, then
    with `otherwise`, and records each system prompt and text sent. A reply that
    is a function is called with the text sent; one that is an exception is
    raised."""

    def __init__(self, *replies, otherwise=None):
        self.replies = list(replies)
        self.otherwise = otherwise
        self.prompts = []
        self.texts = []

    def __call__(self, system_prompt, user_text, cfg, temperature=0):
        self.prompts.append(system_prompt)
        self.texts.append(user_text)
        reply = self.replies.pop(0) if self.replies else self.otherwise
        if isinstance(reply, BaseException):
            raise reply
        return reply(user_text) if callable(reply) else reply


class TranslateTextTest(unittest.TestCase):
    SRC = masked("## Install\n\nRun it.\n\n### Check\n\nLook.\n")
    GOOD = "## 安装\n\n运行。\n\n### 检查\n\n查看。\n"

    def translate(self, model):
        with mock.patch.object(tp, "call_model", model):
            return tp._translate_text_block(self.SRC, "prompt", cfg(), False)

    def test_reply_gets_the_newlines_at_the_edges_back(self):
        self.assertEqual(tp._with_edge_newlines_of("\nText.\n\n", "Texte."), "\nTexte.\n\n")
        self.assertEqual(tp._with_edge_newlines_of("Text.", "\n\nTexte.\n"), "Texte.")
        out = self.translate(FakeModel(self.GOOD.rstrip("\n")))
        self.assertTrue(out.endswith("查看。\n"))

    def test_wrong_level_is_repaired_without_another_call(self):
        model = FakeModel(self.GOOD.replace("### 检查", "## 检查"))
        out = self.translate(model)
        self.assertEqual(len(model.prompts), 1)
        self.assertEqual(tp.heading_levels(out), [2, 3])

    def test_lost_heading_is_retried_with_a_hint(self):
        model = FakeModel(self.GOOD.replace("### 检查", "检查"), self.GOOD)
        out = self.translate(model)
        self.assertEqual(tp.heading_levels(out), [2, 3])
        self.assertIn("lost or added a Markdown heading", model.prompts[1])

    def test_heading_lost_twice_fails_the_gate(self):
        lost = self.GOOD.replace("### 检查", "检查")
        with self.assertRaisesRegex(ValueError, "heading count changed"):
            self.translate(FakeModel(lost, lost))

    def test_empty_reply_is_retried(self):
        # No heading in this text, so the heading gate cannot catch the empty reply.
        model = FakeModel("", "运行。\n\n查看。\n")
        with mock.patch.object(tp, "call_model", model):
            out = tp._translate_text_block(masked("Run it.\n\nLook.\n"), "prompt", cfg(), False)
        self.assertEqual((out, len(model.prompts)), ("运行。\n\n查看。\n", 2))

    def test_empty_reply_twice_fails_the_section(self):
        model = FakeModel("", "  \n")
        with self.assertRaisesRegex(ValueError, "empty reply"):
            self.translate(model)

    OS_EN = ("Install:\n\n<!-- @os:windows -->\nRun setup.exe.\n<!-- @os:end -->\n\n"
             "<!-- @os:linux -->\nRun apt.\n<!-- @os:end -->\n")

    def swapped_os(self):
        """English, and a reply with the Windows and Linux markers swapped: every
        placeholder is there, but the Linux steps sit under Windows."""
        src = masked(self.OS_EN)
        windows, linux = tp.SENTINEL.format(0), tp.SENTINEL.format(2)
        return src, src.replace(windows, "\0").replace(linux, windows).replace("\0", linux)

    def test_swapped_marker_lines_are_retried_with_a_hint(self):
        src, swapped = self.swapped_os()
        model = FakeModel(swapped, src)
        with mock.patch.object(tp, "call_model", model):
            self.assertEqual(tp._translate_text_block(src, "prompt", cfg(), False), src)
        self.assertIn("moved lines that hold only", model.prompts[1])

    def test_swapped_code_blocks_glued_to_their_steps_fail_the_gate(self):
        # Each fence takes in the newlines around it, so in the masked text it shares
        # a line with the prose. The gate compares the code blocks on the fence view.
        en = "Step 1:\n```bash\npip install a\n```\nStep 2:\n```bash\npython run.py\n```\nDone.\n"
        src, mapping = tp.mask_protected(en)
        first, second = tp.SENTINEL.format(0), tp.SENTINEL.format(1)
        swapped = src.replace(first, "\0").replace(second, first).replace("\0", second)
        with mock.patch.object(tp, "call_model", FakeModel(swapped, swapped)):
            with self.assertRaisesRegex(ValueError, "protected lines out of order"):
                tp._translate_text_block(src, "prompt", cfg(), False, tp.fence_edges(mapping))

    def test_a_marker_kept_on_the_line_of_its_prose_is_not_retried(self):
        # Only placeholders on lines of their own in both texts are compared.
        src = masked(self.OS_EN)
        linux = tp.SENTINEL.format(2)
        merged = src.replace(linux + "\nRun apt.", linux + " 运行 apt。")
        model = FakeModel(merged)
        with mock.patch.object(tp, "call_model", model):
            out = tp._translate_text_block(src, "prompt", cfg(), False)
        self.assertEqual(len(model.prompts), 1)
        self.assertIn(linux + " 运行 apt。", out)

    def test_marker_lines_swapped_twice_fail_the_gate(self):
        src, swapped = self.swapped_os()
        with mock.patch.object(tp, "call_model", FakeModel(swapped, swapped)):
            with self.assertRaisesRegex(ValueError, "protected lines out of order"):
                tp._translate_text_block(src, "prompt", cfg(), False)

    def test_chunk_joins_keep_their_blank_lines(self):
        # A long file goes out in chunks that end just before a heading, and the
        # model trims the blank line at the end of every reply.
        model = FakeModel(otherwise=lambda text: text.strip("\n"))
        with mock.patch.object(tp, "call_model", model), \
                mock.patch.object(tp, "MAX_CHUNK_CHARS", 80), \
                mock.patch.object(tp, "build_system_prompt", return_value="prompt"):
            out = tp.translate_markdown(EN, "zh-CN", cfg(), [])
        self.assertGreater(len(model.prompts), 1)
        self.assertEqual(out, EN)


class FenceViewTest(unittest.TestCase):
    """The checks see each fenced code block on a line of its own. FENCE_RE takes
    the newlines around a fence into its placeholder, so in masked text the
    heading right after this fence shares the placeholder's line."""

    DOC = "## Run\n\n```bash\necho hi\n```\n### Check\n\nLook.\n"
    FENCE = tp.SENTINEL.format(0)

    def setUp(self):
        self.src, self.mapping = tp.mask_protected(self.DOC)
        self.fences = tp.fence_edges(self.mapping)

    def translate(self, model):
        with mock.patch.object(tp, "call_model", model):
            return tp._translate_text_block(self.src, "prompt", cfg(), False, self.fences)

    def test_masked_text_glues_the_heading_to_the_fence(self):
        self.assertIn(self.FENCE + "### Check", self.src)
        self.assertEqual(self.fences, {0: (True, True)})

    def test_heading_moved_off_the_fence_line_passes_first_time(self):
        model = FakeModel("## 运行\n" + self.FENCE + "\n### 检查\n\n查看。\n")
        out = self.translate(model)
        self.assertEqual(len(model.prompts), 1)
        self.assertEqual(tp.unmask(out, self.mapping),
                         "## 运行\n\n```bash\necho hi\n```\n\n### 检查\n\n查看。\n")

    def test_dropped_heading_after_a_fence_is_caught(self):
        lost = "## 运行\n" + self.FENCE + "检查\n\n查看。\n"
        model = FakeModel(lost, lost)
        with self.assertRaisesRegex(ValueError, "heading count changed: expected 2, got 1"):
            self.translate(model)
        self.assertIn("lost or added a Markdown heading", model.prompts[1])

    def test_markdown_in_front_of_a_code_block_is_dropped(self):
        # In the fence view a prefix in front of the placeholder ends up on a line
        # of its own: "- " there turns the line above into a setext heading.
        src, mapping = tp.mask_protected(
            "## Set up\n\nGrant access:\n\n```bash\nsudo usermod -aG render $USER\n```\n\nThen log out.\n")
        self.assertIn("\n" + self.FENCE + "\n", src)
        good = "## 设置\n\n授予访问权限：\n" + self.FENCE + "\n然后注销。\n"
        for prefix in ("- ", "> ", "# ", "* "):
            with self.subTest(prefix=prefix):
                model = FakeModel(good.replace(self.FENCE, prefix + self.FENCE))
                with mock.patch.object(tp, "call_model", model):
                    out = tp._translate_text_block(src, "prompt", cfg(), False, tp.fence_edges(mapping))
                self.assertEqual((out, len(model.prompts)), (good, 1))

    def test_a_break_or_underline_glued_to_a_code_block_stays(self):
        # A model can drop the line break between a code block and a "---" next to
        # it. That "---" is Markdown of its own, not decoration around the block.
        code = "```bash\necho hi\n```"
        cases = [  # (English, the translation as a model glues it)
            ("## Run\n\n" + code + "\n\n---\n\nNext.\n", "## 运行\n{F}---\n\n下一步。\n"),
            ("## Run\n\n" + code + "\n\n* * *\n\nNext.\n", "## 运行\n{F}* * *\n\n下一步。\n"),
            ("Text.\n\n---\n\n" + code + "\n\nMore.\n", "文本。\n\n---{F}\n更多。\n"),
            ("Title\n-----\n\n" + code + "\n", "标题\n-----{F}"),
        ]
        words = {"Run": "运行", "Next.": "下一步。", "Text.": "文本。", "More.": "更多。",
                 "Title": "标题"}
        for en, glued in cases:
            with self.subTest(en=en):
                src, mapping = tp.mask_protected(en)
                fixed, _, mismatch = tp.repair_and_check(
                    src, glued.format(F=self.FENCE), tp.fence_edges(mapping))
                want = en
                for word, translation in words.items():
                    want = want.replace(word, translation)
                self.assertEqual((tp.unmask(fixed, mapping), mismatch), (want, None))

    def test_a_break_english_does_not_have_is_dropped(self):
        # Under the paragraph above a code block, an invented "---" or "===" would
        # make that paragraph a setext heading, which the heading gate does not count.
        src, mapping = tp.mask_protected(
            "## Set up\n\nGrant access:\n\n```bash\nsudo usermod -aG render $USER\n```\n\nThen log out.\n")
        want = "## 设置\n\n授予访问权限：\n\n```bash\nsudo usermod -aG render $USER\n```\n\n然后注销。\n"
        for invented in ("---", "===", "***"):
            with self.subTest(invented=invented):
                fixed, _, mismatch = tp.repair_and_check(
                    src, "## 设置\n\n授予访问权限：\n" + invented + self.FENCE + "\n然后注销。\n",
                    tp.fence_edges(mapping))
                self.assertEqual((tp.unmask(fixed, mapping), mismatch), (want, None))

    def test_a_break_glued_to_a_marker_goes_back_on_its_own_line(self):
        src, mapping = tp.mask_protected(
            "Text.\n\n<!-- @os:linux -->\nRun it.\n<!-- @os:end -->\n---\n\nMore.\n")
        end = tp.SENTINEL.format(1)
        glued = (src.replace(end + "\n---", end + "---").replace("Text.", "文本。")
                    .replace("Run it.", "运行。").replace("More.", "更多。"))
        fixed, stats, _ = tp.repair_and_check(src, glued, tp.fence_edges(mapping))
        self.assertEqual(tp.unmask(fixed, mapping),
                         "文本。\n\n<!-- @os:linux -->\n运行。\n<!-- @os:end -->\n---\n\n更多。\n")
        self.assertEqual(stats["marker_lines"], 1)


class TruncationTest(unittest.TestCase):
    def test_openai_length_finish_raises(self):
        body = {"choices": [{"finish_reason": "length", "message": {"content": "half"}}]}
        with mock.patch.object(tp, "_http_post_json", return_value=body):
            with self.assertRaises(tp.TruncatedOutputError):
                tp._call_openai("s", "u", cfg(), 0)

    def test_anthropic_max_tokens_stop_raises(self):
        body = {"stop_reason": "max_tokens", "content": [{"type": "text", "text": "half"}]}
        with mock.patch.object(tp, "_http_post_json", return_value=body):
            with self.assertRaises(tp.TruncatedOutputError):
                tp._call_anthropic("s", "u", cfg(provider="anthropic"), 0)

    def test_complete_replies_pass(self):
        body = {"choices": [{"finish_reason": "stop", "message": {"content": "whole"}}]}
        with mock.patch.object(tp, "_http_post_json", return_value=body):
            self.assertEqual(tp._call_openai("s", "u", cfg(), 0), "whole")
        body = {"stop_reason": "end_turn", "content": [{"type": "text", "text": "whole"}]}
        with mock.patch.object(tp, "_http_post_json", return_value=body):
            self.assertEqual(tp._call_anthropic("s", "u", cfg(provider="anthropic"), 0), "whole")

    def test_reply_without_text_is_an_error(self):
        body = {"choices": [{"finish_reason": "content_filter", "message": {"content": None}}]}
        with mock.patch.object(tp, "_http_post_json", return_value=body):
            with self.assertRaisesRegex(ValueError, "returned no text") as cm:
                tp._call_openai("s", "u", cfg(), 0)
        self.assertNotIsInstance(cm.exception, tp.TruncatedOutputError)

    def test_halves_split_at_the_blank_line_nearest_the_middle(self):
        self.assertEqual(tp._halves_at_blank_line("One.\n\nTwo two.\n\nThree three three."),
                         ("One.\n\nTwo two.", "\nThree three three."))
        for text in ("A.\n\nB.\n", "\nA.\n\nB.\n\n", "A.\n\n\nB."):
            first, second = tp._halves_at_blank_line(text)
            self.assertEqual(first + "\n" + second, text)
        for text in ("One line.", "A.\nB.\n", "\nA.\n\n"):
            self.assertIsNone(tp._halves_at_blank_line(text))

    def test_cut_off_chunk_falls_back_to_segments(self):
        chunk = masked("First paragraph.\n<!-- @os:linux -->\nSecond paragraph.\n")
        model = FakeModel(tp.TruncatedOutputError("cut off"),
                          otherwise=lambda t: t.replace("paragraph", "段落"))
        with mock.patch.object(tp, "call_model", model):
            out = tp._translate_chunk(chunk, "prompt", cfg(), False)
        self.assertEqual(len(model.prompts), 3)
        self.assertEqual(out, chunk.replace("paragraph", "段落"))

    def test_cut_off_prose_is_translated_in_halves(self):
        # No marker line to split at: the halves go out instead of the same
        # request again, and a half that is cut off too is halved again.
        text = "Aaaa.\n\nBbbb.\n\nCccc.\n\nDddd.\n"

        def model_reply(sent):
            if len(sent) > 10:
                raise tp.TruncatedOutputError("cut off")
            return sent.upper()

        model = FakeModel(otherwise=model_reply)
        with mock.patch.object(tp, "call_model", model):
            out = tp._translate_chunk(text, "prompt", cfg(), False)
        self.assertEqual(out, text.upper())
        self.assertEqual(model.texts.count(text), 1)
        self.assertEqual(len(model.texts), len(set(model.texts)))

    def test_cut_off_text_without_a_blank_line_fails(self):
        model = FakeModel(otherwise=tp.TruncatedOutputError("cut off"))
        with mock.patch.object(tp, "call_model", model):
            with self.assertRaisesRegex(tp.TruncatedOutputError, "no blank line"):
                tp._translate_chunk("One long paragraph.\n", "prompt", cfg(), False)
        self.assertEqual(len(model.prompts), 1)

    def test_cut_off_metadata_fails_the_file_not_the_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            pb = Path(tmp) / "demo"
            pb.mkdir()
            (pb / "playbook.json").write_text(json.dumps({"id": "demo", "title": "Demo"}),
                                              encoding="utf-8")
            with mock.patch.object(tp, "TRANSLATIONS_ROOT", Path(tmp) / "out"), \
                    mock.patch.object(tp, "call_model", side_effect=tp.TruncatedOutputError("cut off")), \
                    quiet():
                changed, failures = tp.process_locale(
                    "demo", "supplemental", pb, "zh-CN", cfg(), [], "1", {"files": {}},
                    threading.Lock())
        self.assertEqual(changed, 0)
        self.assertEqual([rel for rel, _ in failures], ["playbooks/supplemental/demo/playbook.json"])

    def test_empty_title_fails_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            pb = Path(tmp) / "demo"
            pb.mkdir()
            (pb / "playbook.json").write_text(json.dumps({"id": "demo", "title": "Demo"}),
                                              encoding="utf-8")
            out_root = Path(tmp) / "out"
            with mock.patch.object(tp, "TRANSLATIONS_ROOT", out_root), \
                    mock.patch.object(tp, "call_model", return_value="  "), \
                    quiet():
                changed, failures = tp.process_locale(
                    "demo", "supplemental", pb, "zh-CN", cfg(), [], "1", {"files": {}},
                    threading.Lock())
            self.assertFalse((out_root / "zh-CN/supplemental/demo/playbook.json").exists())
        self.assertEqual(changed, 0)
        self.assertEqual(failures, [("playbooks/supplemental/demo/playbook.json",
                                     "empty reply for the title")])

    def test_blank_english_description_is_not_sent(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "playbook.json"
            src.write_text(json.dumps({"id": "demo", "title": "Demo", "description": "  "}),
                           encoding="utf-8")
            model = FakeModel(otherwise="演示")
            with mock.patch.object(tp, "call_model", model):
                out = tp.translate_playbook_json(src, "zh-CN", cfg(), [])
        self.assertEqual((out, model.texts), ({"id": "demo", "title": "演示", "auto_translated": True},
                                              ["Demo"]))


def http_error(code, body=b"", headers=None):
    return urllib.error.HTTPError("http://llm.invalid/v1/chat/completions", code, "reason",
                                  headers or {}, io.BytesIO(body))


class CallModelTest(unittest.TestCase):
    def setUp(self):
        tp._LIMITERS.clear()
        self.addCleanup(tp._LIMITERS.clear)
        self.sleeps = []
        for patcher in (mock.patch.object(tp.time, "sleep", self.sleeps.append), quiet()):
            patcher.start()
            self.addCleanup(patcher.stop)

    def call(self, side_effect, **over):
        fake = mock.Mock(side_effect=side_effect)
        with mock.patch.object(tp, "_call_openai", fake):
            return tp.call_model("s", "u", cfg(**over)), fake

    def test_rejected_request_fails_at_once(self):
        with self.assertRaisesRegex(tp.RejectedRequestError, "HTTP 400.*unsupported parameter"):
            self.call([http_error(400, b'{"error": "unsupported parameter"}')])
        self.assertEqual(self.sleeps, [])

    def test_unknown_model_fails_at_once(self):
        with self.assertRaisesRegex(tp.RejectedRequestError, "HTTP 404 \\(translator\\)"):
            self.call([http_error(404, b'{"error": "model not found"}')])
        self.assertEqual(self.sleeps, [])

    def test_rate_limit_is_retried_and_lowers_the_cap(self):
        result, fake = self.call([http_error(429, headers={"Retry-After": "7"}), "ok"],
                                 max_concurrency=8)
        self.assertEqual(result, "ok")
        self.assertEqual(fake.call_count, 2)
        self.assertEqual(self.sleeps, [7])
        self.assertEqual(tp._limiter_for(cfg()).limit, 4)

    def test_overloaded_is_handled_like_a_rate_limit(self):
        result, fake = self.call([http_error(529), "ok"], max_concurrency=8)
        self.assertEqual((result, fake.call_count), ("ok", 2))
        self.assertEqual(self.sleeps, [5])
        self.assertEqual(tp._limiter_for(cfg()).limit, 4)

    def test_server_error_is_retried(self):
        result, fake = self.call([http_error(502), "ok"], max_concurrency=8)
        self.assertEqual((result, fake.call_count), ("ok", 2))
        self.assertEqual(self.sleeps, [2])
        self.assertEqual(tp._limiter_for(cfg()).limit, 8)

    def test_reply_that_breaks_off_or_is_not_json_is_retried(self):
        for err in (http.client.IncompleteRead(b"par"), http.client.BadStatusLine("garbled"),
                    ssl.SSLError("UNEXPECTED_EOF_WHILE_READING"),
                    json.JSONDecodeError("Expecting value", "<html>", 0)):
            result, fake = self.call([err, "ok"])
            self.assertEqual((result, fake.call_count), ("ok", 2))

    def test_cut_off_reply_is_not_retried(self):
        fake = mock.Mock(side_effect=tp.TruncatedOutputError("cut off"))
        with mock.patch.object(tp, "_call_openai", fake):
            with self.assertRaises(tp.TruncatedOutputError):
                tp.call_model("s", "u", cfg())
        self.assertEqual(fake.call_count, 1)

    def test_slot_is_released_on_every_path(self):
        for outcome in ("ok", http_error(400), tp.TruncatedOutputError("cut off")):
            try:
                self.call([outcome])
            except (RuntimeError, ValueError):
                pass
        self.assertEqual(tp._limiter_for(cfg())._in_flight, 0)

    def test_translator_and_judge_have_separate_limiters(self):
        self.assertIsNot(tp._limiter_for(cfg()), tp._limiter_for(cfg(model="judge")))


class JudgeTest(unittest.TestCase):
    def test_rejected_judge_request_scores_zero_without_a_second_try(self):
        model = mock.Mock(side_effect=tp.RejectedRequestError("HTTP 404 (judge): no such model"))
        with mock.patch.object(tp, "call_model", model):
            score, issues = tp.judge_translation("src", "out", "zh-CN", cfg())
        self.assertEqual((score, model.call_count), (0, 1))
        self.assertEqual(issues, "judge error: HTTP 404 (judge): no such model")

    def test_unreadable_judge_reply_scores_zero(self):
        with mock.patch.object(tp, "call_model", return_value="no score here"):
            score, issues = tp.judge_translation("src", "out", "zh-CN", cfg())
        self.assertEqual(score, 0)
        self.assertIn("judge error", issues)

    def test_judge_reply_without_a_score_scores_zero(self):
        # JSON, but not an object with a score: an error, not a real score of 0.
        for reply in ("null", "92", "[]", '"fine"', '{"issues": "none"}'):
            with self.subTest(reply=reply):
                model = mock.Mock(return_value=reply)
                with mock.patch.object(tp, "call_model", model):
                    score, issues = tp.judge_translation("src", "out", "zh-CN", cfg())
                self.assertEqual((score, model.call_count), (0, 2))
                self.assertIn("judge error: judge reply has no score", issues)

    def produce(self, judge_reply):
        """produce_markdown with a translator that sends the text back and the
        given judge reply (a string, or an exception to raise). Returns the score
        and the number of model calls."""
        def endpoint(system_prompt, text, c, temperature=0):
            if "quality evaluator" not in system_prompt:
                return text
            if isinstance(judge_reply, Exception):
                raise judge_reply
            return judge_reply

        model = mock.Mock(side_effect=endpoint)
        with mock.patch.object(tp, "call_model", model):
            _, score, _ = tp.produce_markdown("# Demo\n\nRun it.\n", "zh-CN", cfg(), [])
        return score, model.call_count

    def test_a_low_score_gets_one_quality_retry(self):
        self.assertEqual(self.produce('{"score": 50, "issues": "stiff"}'), (50, 4))

    def test_a_rejected_judge_gets_no_quality_retry(self):
        # The judge would reject the retry's request too: one translation, one judge
        # call. The endpoint answers 404, so produce_markdown has to recognize the
        # message call_model itself raises.
        tp._LIMITERS.clear()
        self.addCleanup(tp._LIMITERS.clear)
        models = []

        def endpoint(system_prompt, text, c, temperature=0):
            models.append(c["model"])
            if c["model"] == "judge":
                raise http_error(404, b'{"error": "no such model"}')
            return text

        with mock.patch.object(tp, "_call_openai", side_effect=endpoint), \
                mock.patch.object(tp.time, "sleep"), quiet():
            _, score, issues = tp.produce_markdown("# Demo\n\nRun it.\n", "zh-CN",
                                                   cfg(judge_model="judge"), [])
        self.assertEqual((score, models), (0, ["translator", "judge"]))
        self.assertIn("HTTP 404 (judge)", issues)

    def test_rejected_judge_does_not_stop_the_rescoring(self):
        # The judge model changed, so both current files are only re-scored, and the
        # new judge rejects the first one (too long for it, say).
        docs = {"README.md": "# Alpha\n\nText.\n", "platform.md": "# Beta\n\nText.\n"}
        manifest = {"files": {}}

        def judge(system_prompt, text, c, temperature=0):
            if "Alpha" in text:
                raise tp.RejectedRequestError("Model call rejected with HTTP 400 (judge): too long")
            return '{"score": 93, "issues": ""}'

        with tempfile.TemporaryDirectory() as tmp:
            pb, out_dir = Path(tmp) / "demo", Path(tmp) / "out/zh-CN/supplemental/demo"
            pb.mkdir()
            out_dir.mkdir(parents=True)
            for name, text in docs.items():
                (pb / name).write_text(text, encoding="utf-8")
                (out_dir / name).write_text(text, encoding="utf-8")
                manifest["files"][f"playbooks/supplemental/demo/{name}"] = {
                    "source_sha256": tp.sha256(text), "prompt_version": "1", "model": "translator",
                    "judge_model": "old-judge", "quality_score": 90, "quality_issues": ""}
            with mock.patch.object(tp, "TRANSLATIONS_ROOT", Path(tmp) / "out"), \
                    mock.patch.object(tp, "call_model", judge), \
                    quiet():
                changed, failures = tp.process_locale(
                    "demo", "supplemental", pb, "zh-CN", cfg(judge_model="judge"), [], "1",
                    manifest, threading.Lock())
        self.assertEqual((changed, failures), (2, []))
        readme, platform = (manifest["files"][f"playbooks/supplemental/demo/{n}"] for n in docs)
        self.assertEqual((readme["quality_score"], readme["judge_model"]), (0, "judge"))
        self.assertIn("HTTP 400", readme["quality_issues"])
        self.assertEqual((platform["quality_score"], platform["judge_model"]), (93, "judge"))


class AdaptiveLimiterTest(unittest.TestCase):
    def test_a_call_over_the_cap_waits_for_a_slot(self):
        limiter = tp.AdaptiveLimiter(3)
        for _ in range(3):
            limiter.acquire()
        got_in = threading.Event()
        threading.Thread(target=lambda: (limiter.acquire(), got_in.set()), daemon=True).start()
        self.assertFalse(got_in.wait(0.1))
        limiter.release()
        self.assertTrue(got_in.wait(5))
        self.assertEqual(limiter._in_flight, 3)

    def test_never_more_than_the_cap_in_flight(self):
        limiter = tp.AdaptiveLimiter(3)
        lock, state = threading.Lock(), {"now": 0, "peak": 0}

        def worker():
            limiter.acquire()
            with lock:
                state["now"] += 1
                state["peak"] = max(state["peak"], state["now"])
            time.sleep(0.01)
            with lock:
                state["now"] -= 1
            limiter.release()

        threads = [threading.Thread(target=worker) for _ in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertLessEqual(state["peak"], 3)
        self.assertEqual(limiter._in_flight, 0)

    def test_halves_once_per_cooldown(self):
        clock = [100.0]
        with mock.patch.object(tp.time, "monotonic", lambda: clock[0]):
            limiter = tp.AdaptiveLimiter(16, cooldown=30)
            self.assertEqual(limiter.record_rate_limit(), 8)
            self.assertIsNone(limiter.record_rate_limit())  # same burst
            clock[0] += 31
            self.assertEqual(limiter.record_rate_limit(), 4)

    def test_never_below_one(self):
        clock = [0.0]
        with mock.patch.object(tp.time, "monotonic", lambda: clock[0]):
            limiter = tp.AdaptiveLimiter(2, cooldown=1)
            for _ in range(5):
                clock[0] += 2
                limiter.record_rate_limit()
        self.assertEqual(limiter.limit, 1)

    def test_recovers_after_a_streak_of_successes(self):
        limiter = tp.AdaptiveLimiter(8)
        limiter.record_rate_limit()
        self.assertEqual(limiter.limit, 4)
        for _ in range(4):
            limiter.record_success()
        self.assertEqual(limiter.limit, 5)
        for _ in range(100):
            limiter.record_success()
        self.assertEqual(limiter.limit, 8)

    def test_a_raised_cap_lets_a_waiting_call_in(self):
        limiter = tp.AdaptiveLimiter(2)
        limiter.limit = 1
        limiter.acquire()
        got_in = threading.Event()
        threading.Thread(target=lambda: (limiter.acquire(), got_in.set()), daemon=True).start()
        self.assertFalse(got_in.wait(0.1))
        limiter.record_success()  # a streak of 1 reaches the cap of 1: the cap goes to 2
        self.assertTrue(got_in.wait(5))


class TaskQueueTest(unittest.TestCase):
    def task(self, name, log):
        def run():
            log.append(name)
            return name
        run.locale = "zh-CN"
        return run

    def test_runs_everything_without_a_deadline(self):
        results, not_run = tp.run_task_queue([self.task(i, []) for i in range(5)], workers=2)
        self.assertEqual(results, list(range(5)))
        self.assertEqual(not_run, [])

    def test_nothing_starts_after_the_deadline(self):
        log = []
        tasks = [self.task(i, log) for i in range(4)]
        results, not_run = tp.run_task_queue(tasks, workers=2, deadline=time.monotonic() - 1)
        self.assertEqual((results, log), ([], []))
        self.assertEqual(not_run, tasks)

    def test_tasks_started_before_the_deadline_finish(self):
        clock = itertools.chain([0, 0], itertools.repeat(5))  # the deadline (1) passes after two
        tasks = [self.task(i, []) for i in range(5)]
        with mock.patch.object(tp.time, "monotonic", lambda: next(clock)):
            results, not_run = tp.run_task_queue(tasks, workers=1, deadline=1)
        self.assertEqual(results, [0, 1])
        self.assertEqual(not_run, tasks[2:])

    def test_at_most_workers_tasks_at_once(self):
        lock, state = threading.Lock(), {"now": 0, "peak": 0}

        def run():
            with lock:
                state["now"] += 1
                state["peak"] = max(state["peak"], state["now"])
            time.sleep(0.01)
            with lock:
                state["now"] -= 1

        tp.run_task_queue([run] * 20, workers=3)
        self.assertLessEqual(state["peak"], 3)

    def test_a_task_that_raises_fails_alone(self):
        def breaks_off():  # a reply in a shape no endpoint should send
            raise AttributeError("'list' object has no attribute 'strip'")

        tasks = [tp.guarded_task(lambda: (1, []), "zh-CN", "playbooks/core/a"),
                 tp.guarded_task(breaks_off, "ja-JP", "playbooks/core/b"),
                 tp.guarded_task(lambda: (1, [("playbooks/core/c/README.md", "gate")]),
                                 "de-DE", "playbooks/core/c")]
        with quiet():
            results, not_run = tp.run_task_queue(tasks, workers=2)
        self.assertEqual(not_run, [])
        self.assertEqual(results[0], (1, []))
        (changed, [(locale, where, err)]) = results[1]
        self.assertEqual((changed, locale, where), (0, "ja-JP", "playbooks/core/b"))
        self.assertIn("AttributeError", err)
        self.assertEqual(results[2], (1, [("de-DE", "playbooks/core/c/README.md", "gate")]))
        self.assertEqual([t.locale for t in tasks], ["zh-CN", "ja-JP", "de-DE"])


_real_write_text = Path.write_text


def killed_halfway(path, text, *args, **kwargs):
    """Path.write_text stopped by the runner mid-write: half the text, then out."""
    _real_write_text(path, text[:len(text) // 2], *args, **kwargs)
    raise KeyboardInterrupt


class WriteTest(unittest.TestCase):
    def test_save_replaces_the_manifest_and_leaves_no_temp_file(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(tp, "TRANSLATIONS_ROOT", Path(tmp)):
            tp.save_manifest("zh-CN", {"locale": "zh-CN", "files": {"a": {"quality_score": 90}}})
            tp.save_manifest("zh-CN", {"locale": "zh-CN", "files": {"b": {}}})
            self.assertEqual(tp.load_manifest("zh-CN")["files"], {"b": {}})
            self.assertEqual([p.name for p in (Path(tmp) / "zh-CN").iterdir()], [tp.ACCURACY_FILE])

    def test_a_write_cut_short_leaves_the_old_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "README.md"
            path.write_text("old translation\n", encoding="utf-8")
            with mock.patch.object(Path, "write_text", killed_halfway):
                with self.assertRaises(KeyboardInterrupt):
                    tp.write_text_atomic(path, "new translation, longer than the old one\n")
            self.assertEqual(path.read_text(encoding="utf-8"), "old translation\n")

    def test_a_manifest_save_cut_short_leaves_the_old_manifest(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(tp, "TRANSLATIONS_ROOT", Path(tmp)):
            tp.save_manifest("zh-CN", {"locale": "zh-CN", "files": {"a": {}}})
            with mock.patch.object(Path, "write_text", killed_halfway):
                with self.assertRaises(KeyboardInterrupt):
                    tp.save_manifest("zh-CN", {"locale": "zh-CN", "files": {"a": {}, "b": {}}})
            self.assertEqual(tp.load_manifest("zh-CN")["files"], {"a": {}})


class ProcessLocaleTest(unittest.TestCase):
    """process_locale over a playbook with a README and a playbook.json, on an
    endpoint that sends every text back as it is and scores it 95."""

    README = "playbooks/supplemental/demo/README.md"
    META = "playbooks/supplemental/demo/playbook.json"

    def run_locale(self, tmp, write=None, stop_when=None):
        pb, out = Path(tmp) / "demo", Path(tmp) / "out"
        pb.mkdir()
        (pb / "README.md").write_text("# Demo\n\nRun it.\n", encoding="utf-8")
        (pb / "playbook.json").write_text(json.dumps({"id": "demo", "title": "Demo"}),
                                          encoding="utf-8")

        def endpoint(system_prompt, text, c, temperature=0):
            if stop_when and stop_when(system_prompt, text):
                raise KeyboardInterrupt  # the runner stopping the step
            if "quality evaluator" in system_prompt:
                return '{"score": 95, "issues": ""}'
            return text

        with mock.patch.object(tp, "TRANSLATIONS_ROOT", out), \
                mock.patch.object(tp, "call_model", endpoint), \
                mock.patch.object(tp, "write_text_atomic", write or tp.write_text_atomic), \
                quiet():
            try:
                return tp.process_locale("demo", "supplemental", pb, "zh-CN", cfg(), [], "1",
                                         {"files": {}}, threading.Lock())
            finally:
                manifest = out / "zh-CN" / tp.ACCURACY_FILE
                self.saved = (json.loads(manifest.read_text(encoding="utf-8"))["files"]
                              if manifest.exists() else {})

    def test_a_file_that_cannot_be_written_fails_alone(self):
        real_write = tp.write_text_atomic

        def write(path, text):
            if path.name == "README.md":
                raise OSError(28, "No space left on device")
            real_write(path, text)

        with tempfile.TemporaryDirectory() as tmp:
            changed, failures = self.run_locale(tmp, write=write)
        self.assertEqual(changed, 1)
        self.assertEqual(failures, [(self.README, "[Errno 28] No space left on device")])
        self.assertEqual(list(self.saved), [self.META])

    def test_each_file_is_recorded_as_it_is_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(KeyboardInterrupt):
                self.run_locale(tmp, stop_when=lambda prompt, text: text == "Demo")
        self.assertEqual(list(self.saved), [self.README])
        self.assertEqual(self.saved[self.README]["quality_score"], 95)

    def test_a_stop_while_the_metadata_is_judged_writes_no_playbook_json(self):
        def judging_the_metadata(prompt, text):
            return "quality evaluator" in prompt and text.startswith("SOURCE (English):\nDemo\n")

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(KeyboardInterrupt):
                self.run_locale(tmp, stop_when=judging_the_metadata)
            written = (Path(tmp) / "out/zh-CN/supplemental/demo/playbook.json").exists()
        self.assertEqual((written, list(self.saved)), (False, [self.README]))


def clean_env(**env):
    """os.environ without LLM_* and GITHUB_* settings, plus `env`."""
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("LLM_", "GITHUB_"))}
    clean.update(LLM_BASE_URL="http://llm.invalid/v1", LLM_MODEL="m", **env)
    return clean


class SettingsTest(unittest.TestCase):
    def run_main(self, **env):
        argv = ["translate_playbook.py", "--playbook", "microduck-rl", "--locales", "zh-CN"]
        not_reached = AssertionError("the settings were not checked first")
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, clean_env(**env), clear=True), \
                mock.patch.object(sys, "argv", argv), \
                mock.patch.object(tp, "TRANSLATIONS_ROOT", Path(tmp)), \
                mock.patch.object(tp, "load_glossary", side_effect=not_reached), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            with self.assertRaises(SystemExit) as cm:
                tp.main()
        return cm.exception.code, err.getvalue()

    def test_unknown_provider_is_an_error(self):
        code, err = self.run_main(LLM_PROVIDER="opanai")
        self.assertEqual(code, 2)
        self.assertIn("LLM_PROVIDER", err)

    def test_bad_concurrency_is_an_error(self):
        for value in ("0", "-3", "many"):
            code, err = self.run_main(LLM_MAX_CONCURRENCY=value)
            self.assertEqual(code, 2)
            self.assertIn("LLM_MAX_CONCURRENCY", err)


class MainRunTest(unittest.TestCase):
    """main() over fake (playbook x locale) tasks, one per locale, on a fake clock:
    each task takes `task_seconds`, and writes one file or fails it."""

    def run_main(self, *extra, locales="zh-CN", failing=None, task_seconds=0):
        clock, starts = [0.0], []
        failing = set(locales.split(",") if failing is None else failing)

        def process_locale(pid, cat, pdir, locale, *rest):
            starts.append(clock[0])
            clock[0] += task_seconds
            if locale in failing:
                return 0, [(f"playbooks/{cat}/{pid}/README.md", "heading count changed")]
            return 1, []

        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary.md"
            env = clean_env(LLM_JUDGE_MODEL="j", GITHUB_ACTIONS="true",
                            GITHUB_STEP_SUMMARY=str(summary))
            argv = ["translate_playbook.py", "--playbook", "demo", "--locales", locales, *extra]
            with mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(tp, "find_playbook_dir", return_value=("core", Path(tmp))), \
                    mock.patch.object(tp, "process_locale", side_effect=process_locale), \
                    mock.patch.object(tp, "load_glossary", return_value=([], "1")), \
                    mock.patch.object(tp, "load_manifest", lambda loc: {"locale": loc, "files": {}}), \
                    mock.patch.object(tp, "save_manifest"), \
                    mock.patch.object(tp, "write_quality_report"), \
                    mock.patch.object(tp.time, "monotonic", lambda: clock[0]), \
                    quiet() as out:
                try:
                    tp.main()
                    code = 0
                except SystemExit as e:
                    code = e.code
            written = summary.read_text(encoding="utf-8") if summary.exists() else ""
        return code, starts, out.getvalue(), written

    def test_failures_fail_the_run_once_the_retries_are_used_up(self):
        code, starts, out, summary = self.run_main()
        self.assertEqual((code, len(starts)), (1, 3))  # the main pass and two retries
        self.assertIn("FAILED after 2 retr", out)
        self.assertEqual(summary, "")

    def test_failures_the_budget_kept_from_their_retries_do_not_fail_the_run(self):
        code, starts, out, summary = self.run_main(
            "--time-budget-minutes", "1", locales="zh-CN,ja-JP", failing=["ja-JP"], task_seconds=40)
        self.assertEqual((code, starts), (0, [0, 40]))
        self.assertIn("::warning::Time budget of 1 min reached: "
                      "1 failed file(s) did not get all their retries", out)
        self.assertIn("left for the next run", out)
        self.assertIn("run the workflow again with the same locales", summary)

    def test_no_retry_task_starts_after_the_deadline(self):
        # Three tasks fail; retry round 1 starts at 40 s, before the 60 s deadline,
        # but only two of its three tasks start before the deadline passes.
        code, starts, out, summary = self.run_main(
            "--time-budget-minutes", "1", locales="zh-CN,ja-JP,de-DE,fr-FR",
            failing=["ja-JP", "de-DE", "fr-FR"], task_seconds=10)
        self.assertEqual(starts, [0, 10, 20, 30, 40, 50])
        self.assertEqual(code, 0)
        self.assertIn("3 failed file(s) did not get all their retries", summary)
        self.assertIn("[ja-JP] playbooks/core/demo/README.md", out)  # skipped, still listed

    def test_a_file_that_failed_every_retry_fails_the_run_even_out_of_time(self):
        # de-DE starts its last retry at 50 s, before the 60 s deadline; ja-JP's
        # last retry would start at 60 s, so it does not.
        code, starts, out, summary = self.run_main(
            "--time-budget-minutes", "1", locales="zh-CN,ja-JP,de-DE",
            failing=["ja-JP", "de-DE"], task_seconds=10)
        self.assertEqual((code, starts), (1, [0, 10, 20, 30, 40, 50]))
        self.assertIn("1 file(s) FAILED after 2 retr(y/ies):\n  - [de-DE]", out)
        self.assertIn("1 file(s) failed and are left for the next run:\n  - [ja-JP]", out)
        self.assertIn("1 failed file(s) did not get all their retries", summary)

    def test_a_run_that_wrote_nothing_fails_even_out_of_time(self):
        code, starts, out, summary = self.run_main("--time-budget-minutes", "1", task_seconds=120)
        self.assertEqual((code, starts), (1, [0]))
        self.assertIn("the run wrote nothing", out)

    def test_tasks_not_started_are_reported(self):
        code, starts, out, summary = self.run_main(
            "--time-budget-minutes", "1", locales="zh-CN,ja-JP", failing=[], task_seconds=120)
        self.assertEqual((code, starts), (0, [0]))
        self.assertIn("1 of 2 task(s) were not started (ja-JP)", summary)


if __name__ == "__main__":
    unittest.main(verbosity=2)
