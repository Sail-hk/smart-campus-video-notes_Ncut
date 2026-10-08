"""Word 双文件、降级讲义与中文样式的回归测试。"""

import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from docx import Document
from docx.oxml.ns import qn

from src.notes.docx_writer import export_docx, export_study_docx
from src.notes.formatter import Note, NoteSection
from src.notes.study_guide import StudyGuide, StudyModule, _make_batches, build_study_guide
from src.notes.word_math import FormulaConversionError, latex_to_omml, split_math


class WordOutputTests(unittest.TestCase):
    @patch("src.notes.study_guide.build_study_guide")
    @patch("src.notes.docx_writer.export_study_docx", return_value="handout.docx")
    @patch("src.notes.docx_writer.export_docx", return_value="timeline.docx")
    def test_main_export_records_both_paths(self, export_timeline, export_handout,
                                            build_guide):
        from src.main import _export_word_pair

        note = Note(title="课程")
        self.assertEqual(_export_word_pair(note, "第三讲", "课程名", "教师"),
                         ["handout.docx", "timeline.docx"])
        build_guide.assert_called_once_with(note, use_llm=True)
        self.assertEqual(export_handout.call_args.kwargs["file_stem"], "第三讲")
        self.assertEqual(export_timeline.call_args.kwargs["file_stem"], "第三讲")

    def test_two_files_have_distinct_content_and_cjk_font(self):
        note = Note(
            title="通信原理 第三讲", raw_text="绝不写入原始转写的独特内容",
            sections=[
                NoteSection("采样定理", "采样频率要大于两倍最高频率。", ["关键采样条件"],
                            ["00:01:00–00:05:00"]),
                NoteSection("原始转写", "绝不写入原始转写的独特内容", [],
                            ["00:05:00–00:06:00"]),
            ],
        )
        guide = StudyGuide(
            overview="这节课学习采样定理。",
            modules=[StudyModule("采样定理的意义", "连续信号可以通过足够密集的采样重建。")],
            complete=True,
        )
        with tempfile.TemporaryDirectory() as output_dir:
            handout_path = export_study_docx(note, guide, output_dir=output_dir,
                                             file_stem="第三讲")
            timestamps_path = export_docx(note, output_dir=output_dir,
                                          file_stem="第三讲")
            self.assertNotEqual(handout_path, timestamps_path)
            self.assertTrue(os.path.exists(handout_path))
            self.assertTrue(os.path.exists(timestamps_path))
            self.assertTrue(handout_path.endswith("第三讲_学习讲义.docx"))
            self.assertTrue(timestamps_path.endswith("第三讲_时间戳笔记.docx"))
            handout = Document(handout_path)
            timestamps = Document(timestamps_path)
            handout_text = "\n".join(p.text for p in handout.paragraphs)
            timestamps_text = "\n".join(p.text for p in timestamps.paragraphs)
            self.assertIn("课程概览", handout_text)
            self.assertNotIn("关键术语", handout_text)
            self.assertNotIn("复习问题", handout_text)
            self.assertNotIn("00:01:00", handout_text)
            self.assertIn("00:01:00–00:05:00", timestamps_text)
            self.assertNotIn("复习问题", timestamps_text)
            for body in (handout_text, timestamps_text):
                self.assertNotIn("绝不写入原始转写的独特内容", body)
                self.assertNotIn("原始转写文本", body)
            for document in (handout, timestamps):
                for style_name in ("Normal", "Title", "Heading 1", "Heading 2",
                                   "List Bullet", "List Number", "Notice"):
                    rfonts = document.styles[style_name].element.rPr.rFonts
                    self.assertEqual(rfonts.get(qn("w:eastAsia")), "微软雅黑")
                    self.assertEqual(rfonts.get(qn("w:ascii")), "微软雅黑")
                    self.assertIsNone(rfonts.get(qn("w:eastAsiaTheme")))

    @patch("src.notes.study_guide.load_config", return_value={"llm": {"enabled": False}})
    def test_no_llm_produces_labeled_short_guide(self, _):
        note = Note(title="课程", summary="课程摘要", sections=[
            NoteSection("主题一", "详细解释", ["这是关键要点"], ["00:00:00–00:01:00"]),
            NoteSection("原始转写", "不应进入讲义", [], ["00:01:00–00:02:00"]),
        ])
        guide = build_study_guide(note)
        self.assertFalse(guide.complete)
        self.assertIn("简版导学", guide.notice)
        self.assertEqual(guide.overview, "课程摘要")
        self.assertEqual([module.title for module in guide.modules], ["主题一"])
        self.assertNotIn("不应进入讲义", "\n".join(module.content for module in guide.modules))

    @patch("src.notes.study_guide._request_json")
    @patch("src.notes.study_guide.load_config")
    def test_long_lesson_sends_tail_and_merges_batched_guide(self, load_cfg, request):
        load_cfg.return_value = {"llm": {"enabled": True, "provider": "deepseek",
                                        "api_key": "test-key", "max_chunk_chars": 1000}}
        note = Note(title="长课", sections=[
            NoteSection("前半", "甲。" * 500, ["前半要点"]),
            NoteSection("后半", "乙。" * 500 + "尾部标记XYZ", ["后半要点"]),
        ])
        self.assertGreater(len(_make_batches(note.sections, 1000)), 1)
        prompts = []

        def fake_request(_cfg, _key, prompt):
            prompts.append(prompt)
            if "合并成完整课程概览" in prompt:
                return {"overview": "覆盖整节课的概览"}
            return {"overview": "局部概览", "modules": [
                {"title": "课程主题", "content": "这是连续的课程讲解。",
                 "source_ids": re.findall(r"来源编号：(G\d+)", prompt)}]}

        request.side_effect = fake_request
        guide = build_study_guide(note)
        self.assertTrue(guide.complete)
        self.assertTrue(guide.modules)
        self.assertTrue(any("尾部标记XYZ" in prompt for prompt in prompts))

    @patch("src.notes.study_guide._request_json")
    @patch("src.notes.study_guide.load_config")
    def test_missing_source_coverage_is_marked_partial(self, load_cfg, request):
        load_cfg.return_value = {"llm": {"enabled": True, "provider": "deepseek",
                                        "api_key": "test-key", "max_chunk_chars": 2000}}
        note = Note(title="课程", sections=[
            NoteSection("前半", "甲。" * 50, ["前半要点"]),
            NoteSection("后半", "乙。" * 50, ["后半要点"]),
        ])

        def fake_request(_cfg, _key, prompt):
            if "合并成完整课程概览" in prompt:
                return {"overview": "课程概览"}
            return {"overview": "分段概览", "modules": [
                {"title": "已整理部分", "content": "讲解文字", "source_ids": []}]}

        request.side_effect = fake_request
        guide = build_study_guide(note)
        self.assertFalse(guide.complete)
        self.assertIn("简版导学", guide.notice)
        self.assertTrue(guide.modules)

    @patch("src.notes.study_guide._request_json")
    @patch("src.notes.study_guide.load_config")
    def test_invalid_large_batch_retries_as_smaller_batches(self, load_cfg, request):
        load_cfg.return_value = {"llm": {"enabled": True, "provider": "deepseek",
                                        "api_key": "test-key", "max_chunk_chars": 2000}}
        note = Note(title="课程", sections=[
            NoteSection("第一部分", "甲。" * 50), NoteSection("第二部分", "乙。" * 50),
        ])

        def fake_request(_cfg, _key, prompt):
            if "合并成完整课程概览" in prompt:
                return {"overview": "整节课概览"}
            ids = re.findall(r"来源编号：(G\d+)", prompt)
            if len(ids) > 1:
                raise ValueError("模型输出达到长度上限")
            return {"overview": "分段概览", "modules": [
                {"title": "主题", "content": "连续讲解", "source_ids": ids}]}

        request.side_effect = fake_request
        guide = build_study_guide(note)
        self.assertTrue(guide.complete)
        self.assertEqual(len(guide.modules), 2)

    def test_study_equations_are_editable_and_failed_conversion_preserves_file(self):
        note = Note(title="公式课")
        guide = StudyGuide(
            overview=r"频率满足 $f_s > 2f_{\max}$。",
            modules=[StudyModule("公式推导", r"滤波器增益为 $$H(\omega)=\frac{1}{\sqrt{1+\omega^2}}$$")],
            complete=True,
        )
        with tempfile.TemporaryDirectory() as output_dir:
            output = export_study_docx(note, guide, output_dir=output_dir)
            document = Document(output)
            self.assertTrue(document.element.body.xpath(".//m:oMath"))
            self.assertTrue(document.element.body.xpath(".//m:oMathPara"))
            self.assertTrue(document.element.body.xpath(".//m:f"))
            self.assertTrue(document.element.body.xpath(".//m:rad"))
            self.assertNotIn("$$", document.element.body.xml)
            original_bytes = Path(output).read_bytes()
            bad_guide = StudyGuide(overview=r"错误公式 $\unknown{x}$", complete=True)
            with self.assertRaises(FormulaConversionError):
                export_study_docx(note, bad_guide, output_dir=output_dir)
            self.assertEqual(Path(output).read_bytes(), original_bytes)

    def test_explicit_math_markers_leave_ordinary_dollars_as_text(self):
        parts = split_math(r"费用是 \$5，公式是 $x^2$。")
        self.assertEqual([part.kind for part in parts], ["text", "inline", "text"])
        self.assertIn("$5", parts[0].content)
        with self.assertRaises(FormulaConversionError):
            split_math(r"未标记公式 \frac{a}{b}")
        with self.assertRaises(FormulaConversionError):
            split_math(r"未标记符号 \omega")
        with self.assertRaises(FormulaConversionError):
            split_math("未闭合公式 $x^2")

    def test_summation_and_integral_use_native_word_structures(self):
        for expression in (r"\sum_{n=1}^{N} n", r"\int_0^1 x^2\,dx"):
            with self.subTest(expression=expression):
                equation = latex_to_omml(expression)
                self.assertTrue(list(equation.iter(qn("m:nary"))))


if __name__ == "__main__":
    unittest.main()
