"""面向长视频的分块笔记整理与来源时间码映射。"""

import json
import os
import re
from dataclasses import dataclass, field

import httpx

from src.asr.transcriber import Segment, Transcript
from src.utils.config import load_config
from src.utils.logger import get_logger
from src.utils.messages import safe_error_message

logger = get_logger("notes.llm")


@dataclass
class LLMNote:
    title: str
    summary: str
    sections: list[dict] = field(default_factory=list)
    key_terms: list[dict] = field(default_factory=list)


SYSTEM_PROMPT = """你是大学课程笔记整理助手。仅依据用户提供的课程信息和转写内容，生成准确、通用、可复习的中文笔记。
不要预设课程学科或套用固定知识大纲；纠正明显的语音识别错误，但不确定处标注[存疑]，不要编造事实。
输出必须是 JSON 对象，字段为 title（字符串）、summary（字符串）、sections（非空数组）、key_terms（数组）。
每个 section 必须含 title（字符串）、content（字符串）、key_points（字符串数组）、source_chunk_ids（数组，仅可使用本次输入提供的来源 ID）。
key_terms 中每项必须含 term、definition 两个字符串。合并整理时不要丢弃输入章节或术语覆盖的内容。"""


@dataclass
class _Chunk:
    source_id: str
    text: str
    start: float | None = None
    end: float | None = None

    @property
    def range_label(self):
        if self.start is None or self.end is None:
            return ""
        return f"[{format_time(self.start)}–{format_time(self.end)}]"


def format_time(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remain = divmod(total, 3600)
    minutes, seconds = divmod(remain, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def format_note_with_llm(
    raw_text: str = "", video_title: str = "", teacher: str = "",
    transcript: Transcript | None = None, course_name: str = "",
    require_llm: bool = False,
) -> LLMNote | None:
    """完整整理转写；超预算时逐块处理，再分层合并。"""
    if transcript is None:
        transcript = Transcript(text=raw_text or "")
    if not transcript.text.strip():
        return None

    cfg = load_config().get("llm", {})
    budget = max(1000, int(cfg.get("max_chunk_chars", 18000)))
    chunks = _make_chunks(transcript, budget)
    if not chunks:
        return None

    provider = cfg.get("provider", "groq")
    env_names = {"groq": "GROQ_API_KEY", "openai": "OPENAI_API_KEY", "deepseek": "DEEPSEEK_API_KEY"}
    api_key = cfg.get("api_key", "") or os.environ.get(env_names.get(provider, ""), "")
    if not api_key:
        if require_llm:
            logger.error("此操作要求 LLM，但尚未配置 %s", env_names.get(provider, "对应服务商的 API Key"))
            return None
        logger.warning("未配置 LLM API Key，使用规则整理")
        return _fallback_note(chunks, video_title)

    model = cfg.get("model", "llama-3.3-70b-versatile")
    base_url = cfg.get("base_url") or _get_base_url(provider)
    logger.info("正在使用 %s/%s 整理 %d 个文本块...", provider, model, len(chunks))
    chunk_notes = []
    for chunk in chunks:
        prompt = _build_user_prompt(
            f"整理以下课程转写块。来源 ID 必须包含在本块每个章节的 source_chunk_ids 中。\n"
            f"来源 ID：{chunk.source_id}\n转写：\n{chunk.text}",
            video_title, teacher, course_name,
        )
        try:
            note = _call_llm(api_key, base_url, model, prompt, {chunk.source_id})
        except Exception as exc:
            logger.warning("文本块 %s 整理失败（%s），保留原文", chunk.source_id,
                           safe_error_message(exc))
            note = None
        if note is None:
            note = _raw_chunk_note(chunk)
        chunk_notes.append(note)

    collected = _collect_chunk_notes(chunk_notes, video_title)

    time_map = {chunk.source_id: (chunk.start, chunk.end) for chunk in chunks}
    for section in collected.sections:
        refs = section.get("source_chunk_ids", [])
        ranges = []
        seen = set()
        for ref in refs:
            value = time_map.get(ref)
            if value and value[0] is not None:
                label = f"{format_time(value[0])}–{format_time(value[1])}"
                if label not in seen:
                    seen.add(label)
                    ranges.append(label)
        section["time_ranges"] = ranges
        section.pop("source_chunk_ids", None)
    return collected


def _make_chunks(transcript: Transcript, budget: int) -> list[_Chunk]:
    units = []
    if transcript.segments:
        for segment in transcript.segments:
            pieces = _split_oversized(segment.text, budget)
            for piece in pieces:
                units.append((piece, segment.start, segment.end))
    else:
        for paragraph in re.split(r"(?<=\n)|(?<=[。！？；])", transcript.text):
            if paragraph:
                units.extend((piece, None, None) for piece in _split_oversized(paragraph, budget))

    chunks = []
    current, start, end = "", None, None
    for text, unit_start, unit_end in units:
        if not text:
            continue
        if current and len(current) + len(text) > budget:
            chunks.append(_Chunk(f"C{len(chunks) + 1:04d}", current.strip(), start, end))
            current, start, end = "", None, None
        if not current:
            start, end = unit_start, unit_end
        elif unit_start is not None:
            start = unit_start if start is None else min(start, unit_start)
            end = unit_end if end is None else max(end, unit_end)
        current += text
    if current.strip():
        chunks.append(_Chunk(f"C{len(chunks) + 1:04d}", current.strip(), start, end))
    return chunks


def _split_oversized(text: str, limit: int) -> list[str]:
    if len(text) <= limit:
        return [text]
    parts = re.split(r"(?<=[。！？；\n])", text)
    output, current = [], ""
    for part in parts:
        while len(part) > limit:
            if current:
                output.append(current)
                current = ""
            output.append(part[:limit])
            part = part[limit:]
        if current and len(current) + len(part) > limit:
            output.append(current)
            current = ""
        current += part
    if current:
        output.append(current)
    return output


def _raw_chunk_note(chunk: _Chunk) -> LLMNote:
    return LLMNote("课堂笔记", "部分内容未能自动整理，已保留原始转写。", [{
        "title": "原始转写", "content": chunk.text, "key_points": [],
        "source_chunk_ids": [chunk.source_id],
    }], [])


def _fallback_note(chunks, title):
    from src.notes.cleaner import clean_transcript
    from src.notes.formatter import format_note

    notes = []
    for chunk in chunks:
        cleaned = clean_transcript(chunk.text) or chunk.text
        note = format_note(cleaned, video_title=title)
        sections = [{
                "title": section.title,
                "content": section.content,
                "key_points": section.key_points,
                "source_chunk_ids": [chunk.source_id],
            } for section in note.sections]
        notes.append(LLMNote(note.title, "", sections, []))
    note = _collect_chunk_notes(notes, title)
    return note


def _collect_chunk_notes(notes, title):
    """按文本块原顺序汇集章节、概览和去重后的术语，不调用 LLM。"""
    sections = [section for note in notes for section in note.sections]
    terms, seen = [], set()
    for note in notes:
        for term in note.key_terms:
            key = term["term"].casefold()
            if key not in seen:
                seen.add(key)
                terms.append(term)
    summaries = [note.summary for note in notes if note.summary]
    return LLMNote(title or next((n.title for n in notes if n.title), "课堂笔记"),
                   "\n".join(summaries), sections, terms)


def _build_user_prompt(content: str, video_title: str, teacher: str, course_name: str) -> str:
    context = []
    if course_name:
        context.append(f"课程名称：{course_name}")
    if video_title:
        context.append(f"视频标题：{video_title}")
    if teacher:
        context.append(f"教师：{teacher}")
    return "\n".join(context + [content])


def _get_base_url(provider: str) -> str:
    return {"groq": "https://api.groq.com/openai/v1",
            "openai": "https://api.openai.com/v1",
            "deepseek": "https://api.deepseek.com/v1"}.get(
                provider, "https://api.groq.com/openai/v1")


def _call_llm(api_key: str, base_url: str, model: str, user_prompt: str,
              allowed_ids: set[str] | None = None) -> LLMNote | None:
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                     {"role": "user", "content": user_prompt}],
        "temperature": 0.3, "max_tokens": 4096,
        "response_format": {"type": "json_object"},
    }
    response = httpx.post(f"{base_url}/chat/completions",
                          headers={"Authorization": f"Bearer {api_key}",
                                   "Content-Type": "application/json"},
                          json=payload, timeout=120)
    response.raise_for_status()
    choice = response.json()["choices"][0]
    if choice.get("finish_reason") == "length":
        raise ValueError("模型输出达到长度上限")
    content = choice["message"]["content"]
    return _parse_response(content, allowed_ids)


def _parse_response(content: str, allowed_ids: set[str] | None = None) -> LLMNote | None:
    try:
        obj = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", content, re.DOTALL)
        if not match:
            return None
        try:
            obj = json.loads(match.group(1))
        except json.JSONDecodeError:
            return None
    if not isinstance(obj, dict) or not all(k in obj for k in ("title", "summary", "sections", "key_terms")):
        return None
    if not isinstance(obj["title"], str) or not obj["title"].strip() \
            or not isinstance(obj["summary"], str) \
            or not isinstance(obj["sections"], list) or not obj["sections"] \
            or not isinstance(obj["key_terms"], list):
        return None

    sections = []
    for section in obj["sections"]:
        if not isinstance(section, dict) or not all(k in section for k in
                                                      ("title", "content", "key_points", "source_chunk_ids")):
            return None
        if not isinstance(section["title"], str) or not section["title"].strip() \
                or not isinstance(section["content"], str) or not section["content"].strip() \
                or not isinstance(section["key_points"], list) \
                or not all(isinstance(p, str) for p in section["key_points"]) \
                or not isinstance(section["source_chunk_ids"], list) \
                or not all(isinstance(ref, str) for ref in section["source_chunk_ids"]):
            return None
        refs = section["source_chunk_ids"]
        if allowed_ids is not None:
            refs = [ref for ref in refs if ref in allowed_ids]
        if not refs:
            return None
        sections.append({"title": section["title"], "content": section["content"],
                         "key_points": section["key_points"], "source_chunk_ids": list(dict.fromkeys(refs))})

    terms = []
    for term in obj["key_terms"]:
        if not isinstance(term, dict) or not isinstance(term.get("term"), str) \
                or not isinstance(term.get("definition"), str):
            return None
        if term["term"].strip():
            terms.append({"term": term["term"], "definition": term["definition"]})
    return LLMNote(obj["title"].strip(), obj["summary"], sections, terms)
