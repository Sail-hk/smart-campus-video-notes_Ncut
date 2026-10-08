"""长课只逐块整理、不再做全课合并的回归测试。"""

import unittest
from unittest.mock import Mock, patch

from src.asr.transcriber import Transcript
from src.notes.llm_formatter import LLMNote, _Chunk, _call_llm, format_note_with_llm


def _chunks(count: int):
    return [_Chunk(f"C{index:04d}", f"第 {index} 块内容", (index - 1) * 60,
                   index * 60) for index in range(1, count + 1)]


def _block_note(source_id: str):
    return LLMNote("通信原理", f"{source_id} 概览", [{
        "title": f"章节 {source_id}", "content": f"{source_id} 详细内容",
        "key_points": ["重要知识"], "source_chunk_ids": [source_id],
    }], [{"term": "信号", "definition": "课程术语"}])


class NoWholeCourseMergeTests(unittest.TestCase):
    @patch("src.notes.llm_formatter._call_llm")
    @patch("src.notes.llm_formatter._make_chunks", return_value=_chunks(16))
    @patch("src.notes.llm_formatter.load_config")
    def test_sixteen_blocks_use_exactly_sixteen_llm_calls(self, config, make_chunks, call_llm):
        config.return_value = {"llm": {"provider": "deepseek", "model": "deepseek-chat",
                                       "api_key": "test-key", "max_chunk_chars": 18000}}
        call_llm.side_effect = lambda *args: _block_note(next(iter(args[-1])))

        note = format_note_with_llm(transcript=Transcript(text="课堂内容"),
                                    video_title="通信原理")

        self.assertEqual(make_chunks.call_count, 1)
        self.assertEqual(call_llm.call_count, 16)
        self.assertEqual([section["title"] for section in note.sections],
                         [f"章节 C{index:04d}" for index in range(1, 17)])
        self.assertEqual(note.sections[0]["time_ranges"], ["00:00:00–00:01:00"])
        self.assertEqual(note.sections[-1]["time_ranges"], ["00:15:00–00:16:00"])
        self.assertEqual(note.key_terms, [{"term": "信号", "definition": "课程术语"}])
        self.assertIn("C0016 概览", note.summary)
        self.assertTrue(all(len(call.args[-1]) == 1 for call in call_llm.call_args_list))
        self.assertTrue(all("合并" not in call.args[3] for call in call_llm.call_args_list))

    @patch("src.notes.llm_formatter._call_llm")
    @patch("src.notes.llm_formatter._make_chunks", return_value=_chunks(3))
    @patch("src.notes.llm_formatter.load_config")
    def test_failed_block_keeps_its_raw_section_and_later_blocks(self, config, _, call_llm):
        config.return_value = {"llm": {"provider": "deepseek", "model": "deepseek-chat",
                                       "api_key": "test-key", "max_chunk_chars": 18000}}

        def transcribe(*args):
            source_id = next(iter(args[-1]))
            return None if source_id == "C0002" else _block_note(source_id)

        call_llm.side_effect = transcribe
        note = format_note_with_llm(transcript=Transcript(text="课堂内容"),
                                    video_title="通信原理")

        self.assertEqual(call_llm.call_count, 3)
        self.assertEqual([section["title"] for section in note.sections],
                         ["章节 C0001", "原始转写", "章节 C0003"])
        self.assertEqual(note.sections[1]["time_ranges"], ["00:01:00–00:02:00"])
        self.assertEqual(note.sections[2]["time_ranges"], ["00:02:00–00:03:00"])

    @patch("src.notes.llm_formatter.httpx.post")
    def test_output_limit_is_reported_for_individual_blocks(self, post):
        response = Mock()
        response.json.return_value = {"choices": [{
            "finish_reason": "length", "message": {"content": "{\"sections\":"},
        }]}
        post.return_value = response
        with self.assertRaisesRegex(ValueError, "长度上限"):
            _call_llm("key", "https://example.invalid", "model", "prompt", {"C0001"})


if __name__ == "__main__":
    unittest.main()
