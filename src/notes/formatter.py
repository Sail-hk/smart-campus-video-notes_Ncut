"""笔记结构化模块

将清洗后的文本整理成结构化笔记：
- 自动分段（按知识点/话题）
- 提取关键概念
- 生成标题和小节
"""

import re
from dataclasses import dataclass, field


@dataclass
class NoteSection:
    """笔记章节"""
    title: str                              # 章节标题
    content: str                            # 章节内容
    key_points: list[str] = field(default_factory=list)  # 要点列表
    time_ranges: list[str] = field(default_factory=list)  # 来源时间范围 HH:MM:SS–HH:MM:SS


@dataclass
class Note:
    """完整笔记"""
    title: str                              # 笔记标题
    sections: list[NoteSection] = field(default_factory=list)
    raw_text: str = ""                      # 原始文本（备份）
    summary: str = ""
    key_terms: list[dict[str, str]] = field(default_factory=list)


def format_note(
    text: str,
    title: str = "",
    video_title: str = "",
    teacher: str = "",
) -> Note:
    """将文本整理成结构化笔记

    Args:
        text: 清洗后的文本
        title: 笔记标题（默认使用 video_title）
        video_title: 视频标题
        teacher: 教师姓名

    Returns:
        结构化笔记对象
    """
    if not title:
        title = video_title or "课堂笔记"

    note = Note(title=title, raw_text=text)

    # 1. 按语义分段
    sections = _split_into_sections(text)

    # 2. 为每个段落生成标题和要点
    for i, section_text in enumerate(sections):
        section_title = _extract_section_title(section_text, i + 1)
        key_points = _extract_key_points(section_text)

        note.sections.append(NoteSection(
            title=section_title,
            content=section_text,
            key_points=key_points,
        ))

    # 3. 如果没有成功分段，将整个文本作为一个章节
    if not note.sections:
        note.sections.append(NoteSection(
            title="课程内容",
            content=text,
            key_points=_extract_key_points(text),
        ))

    return note


def format_transcript_note(transcript, video_title: str = "", teacher: str = "",
                          max_chars: int = 18000) -> Note:
    """按原始片段分块走规则整理，时间范围来自真实转写片段。"""
    from src.notes.cleaner import clean_transcript
    from src.notes.llm_formatter import _make_chunks, format_time

    chunks = _make_chunks(transcript, max_chars)
    note = Note(title=video_title or "课堂笔记", raw_text=transcript.text)
    for chunk in chunks:
        cleaned = clean_transcript(chunk.text) or chunk.text
        part = format_note(cleaned, video_title=video_title, teacher=teacher)
        ranges = []
        if chunk.start is not None and chunk.end is not None:
            ranges.append(f"{format_time(chunk.start)}–{format_time(chunk.end)}")
        for section in part.sections:
            section.time_ranges = ranges
            note.sections.append(section)
    if not note.sections:
        note.sections.append(NoteSection("原始转写", transcript.text))
    return note


def _split_into_sections(text: str, target_words: int = 300) -> list[str]:
    """将文本分成多个段落

    分段策略：
    1. 按自然段落分割（如果有换行）
    2. 按语义转折词分割
    3. 按固定长度分割（兜底）

    Args:
        text: 输入文本
        target_words: 每段目标字数

    Returns:
        分段后的文本列表
    """
    # 如果文本较短，不分段
    if len(text) < target_words * 1.5:
        return [text]

    # 策略 1: 按换行分段
    paragraphs = [p.strip() for p in text.split('\n') if p.strip()]
    if len(paragraphs) >= 3:
        return _merge_short_paragraphs(paragraphs, target_words)

    # 策略 2: 按语义转折词分段
    transition_words = [
        "接下来", "下面", "然后", "首先", "其次", "最后",
        "总结一下", "总的来说", "另外", "此外", "除此之外",
        "第一", "第二", "第三", "第", "最后",
    ]
    pattern = '|'.join(re.escape(w) for w in transition_words)
    parts = re.split(rf'(?<=[。！？])\s*(?={pattern})', text)

    if len(parts) >= 2:
        return _merge_short_paragraphs(parts, target_words)

    # 策略 3: 按句号分段（兜底）
    sentences = re.split(r'(?<=[。！？])', text)
    sentences = [s.strip() for s in sentences if s.strip()]
    return _merge_short_paragraphs(sentences, target_words)


def _merge_short_paragraphs(paragraphs: list[str], min_length: int) -> list[str]:
    """合并过短的段落"""
    result = []
    current = ""

    for p in paragraphs:
        if len(current) + len(p) < min_length:
            current += p
        else:
            if current:
                result.append(current)
            current = p

    if current:
        result.append(current)

    return result


def _extract_section_title(text: str, index: int) -> str:
    """从段落中提取标题"""
    # 尝试从第一句提取主题
    first_sentence = text.split('。')[0] if '。' in text else text[:50]

    # 如果第一句足够短，可以作为标题
    if len(first_sentence) <= 20:
        return first_sentence

    # 提取关键词作为标题
    keywords = _extract_keywords(text)
    if keywords:
        return f"{'、'.join(keywords[:3])}"

    return f"第{index}部分"


def _extract_key_points(text: str) -> list[str]:
    """提取关键要点"""
    points = []

    # 包含关键指示词的句子更可能是要点
    indicator_words = [
        "重点", "关键", "核心", "主要", "重要",
        "注意", "需要", "必须", "应该", "可以",
        "特点是", "优势是", "区别在于", "也就是说",
    ]

    sentences = re.split(r'[。！？]', text)
    for sent in sentences:
        sent = sent.strip()
        if len(sent) < 5 or len(sent) > 100:
            continue
        for word in indicator_words:
            if word in sent:
                points.append(sent)
                break

    # 如果没有找到要点，取前几句作为摘要
    if not points:
        for sent in sentences[:3]:
            sent = sent.strip()
            if 10 <= len(sent) <= 80:
                points.append(sent)

    return points[:5]  # 最多 5 个要点


def _extract_keywords(text: str, top_n: int = 5) -> list[str]:
    """简单关键词提取（基于词频）"""
    # 去除常见停用词
    stopwords = {
        "的", "了", "在", "是", "我", "有", "和", "就", "不", "人",
        "都", "一", "一个", "上", "也", "很", "到", "说", "要", "去",
        "你", "会", "着", "没有", "看", "好", "自己", "这", "他", "她",
        "那", "被", "从", "把", "过", "对", "以", "可以", "这个", "那个",
    }

    # 简单分词（按标点和空格）
    words = re.findall(r'[一-鿿]{2,6}', text)

    # 统计词频
    freq = {}
    for w in words:
        if w not in stopwords:
            freq[w] = freq.get(w, 0) + 1

    # 按频率排序
    sorted_words = sorted(freq.items(), key=lambda x: x[1], reverse=True)
    return [w for w, _ in sorted_words[:top_n]]
