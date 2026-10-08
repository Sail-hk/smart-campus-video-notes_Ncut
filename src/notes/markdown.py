"""Markdown 笔记输出模块

将结构化笔记导出为 Markdown 格式文件。
"""

import os
from datetime import datetime

from src.utils.config import load_config
from src.utils.logger import get_logger
from src.notes.formatter import Note
from src.notes.llm_formatter import LLMNote

logger = get_logger("notes.markdown")


def export_markdown(
    note: Note,
    course_name: str = "",
    teacher: str = "",
    output_dir: str = None,
    filename: str = None,
) -> str:
    """将笔记导出为 Markdown 文件

    Args:
        note: 结构化笔记对象
        course_name: 课程名称
        teacher: 教师姓名
        output_dir: 输出目录，默认使用配置中的 markdown 输出目录
        filename: 文件名，默认使用笔记标题

    Returns:
        输出文件路径
    """
    if output_dir is None:
        output_dir = load_config()["output"]["markdown"]

    if filename is None:
        # 清理文件名中的非法字符
        import re
        safe_title = re.sub(r'[<>:"/\\|?*]', '_', note.title)
        filename = f"{safe_title}.md"

    # 按课程名创建子目录
    if course_name:
        output_dir = os.path.join(output_dir, course_name)
    os.makedirs(output_dir, exist_ok=True)

    filepath = os.path.join(output_dir, filename)

    # 生成 Markdown 内容
    content = _render_markdown(note, course_name, teacher)

    with open(filepath, "w", encoding="utf-8") as f:
        f.write(content)

    logger.info("Markdown 笔记已生成: %s", filepath)
    return filepath


def _render_markdown(note: Note, course_name: str = "", teacher: str = "") -> str:
    """渲染 Markdown 内容"""
    lines = []

    # 标题
    lines.append(f"# {note.title}")
    lines.append("")

    # 元信息
    meta = []
    if course_name:
        meta.append(f"**课程：** {course_name}")
    if teacher:
        meta.append(f"**教师：** {teacher}")
    meta.append(f"**生成时间：** {datetime.now().strftime('%Y-%m-%d %H:%M')}")

    if meta:
        lines.append(" | ".join(meta))
        lines.append("")
        lines.append("---")
        lines.append("")

    # 目录（如果有多个章节）
    if len(note.sections) > 1:
        lines.append("## 📋 目录")
        lines.append("")
        for i, section in enumerate(note.sections, 1):
            lines.append(f"{i}. [{section.title}](#{_to_anchor(section.title)})")
        lines.append("")
        lines.append("---")
        lines.append("")

    # 各章节内容
    for i, section in enumerate(note.sections, 1):
        time_text = f" [{'、'.join(section.time_ranges)}]" if section.time_ranges else ""
        lines.append(f"## {section.title}{time_text}")
        lines.append("")

        # 关键要点
        if section.key_points:
            lines.append("**💡 要点：**")
            lines.append("")
            for point in section.key_points:
                lines.append(f"- {point}")
            lines.append("")

        # 正文内容
        lines.append(section.content)
        lines.append("")

        # 分隔线（非最后一个章节）
        if i < len(note.sections):
            lines.append("---")
            lines.append("")

    # 原始文本附录
    if note.raw_text and len(note.raw_text) > 0:
        lines.append("---")
        lines.append("")
        lines.append("<details>")
        lines.append("<summary>📄 原始转写文本（点击展开）</summary>")
        lines.append("")
        lines.append(note.raw_text)
        lines.append("")
        lines.append("</details>")
        lines.append("")

    return "\n".join(lines)


def export_llm_note(
    note: LLMNote,
    course_name: str = "",
    teacher: str = "",
    output_dir: str = None,
    filename: str = None,
    raw_text: str = "",
) -> str:
    """将 LLM 整理的笔记导出为 Markdown 文件

    Args:
        note: LLM 整理后的笔记对象
        course_name: 课程名称
        teacher: 教师姓名
        output_dir: 输出目录
        filename: 文件名
        raw_text: 原始转写文本（附录用）

    Returns:
        输出文件路径
    """
    if output_dir is None:
        output_dir = load_config()["output"]["markdown"]

    if filename is None:
        import re
        safe_title = re.sub(r'[<>:"/\\|?*]', '_', note.title)
        filename = f"{safe_title}.md"

    if course_name:
        output_dir = os.path.join(output_dir, course_name)
    os.makedirs(output_dir, exist_ok=True)

    filepath = os.path.join(output_dir, filename)

    content = _render_llm_markdown(note, course_name, teacher, raw_text)

    with open(filepath, "w", encoding="utf-8") as f:
        f.write(content)

    logger.info("LLM 笔记已生成: %s", filepath)
    return filepath


def _render_llm_markdown(note: LLMNote, course_name: str, teacher: str, raw_text: str) -> str:
    """渲染 LLM 笔记为 Markdown"""
    lines = []

    # 标题
    lines.append(f"# {note.title}")
    lines.append("")

    # 元信息
    meta = []
    if course_name:
        meta.append(f"**课程：** {course_name}")
    if teacher:
        meta.append(f"**教师：** {teacher}")
    meta.append(f"**生成时间：** {datetime.now().strftime('%Y-%m-%d %H:%M')}")

    if meta:
        lines.append(" | ".join(meta))
        lines.append("")
        lines.append("---")
        lines.append("")

    # 课程概要
    if note.summary:
        lines.append("## 📝 课程概要")
        lines.append("")
        lines.append(note.summary)
        lines.append("")
        lines.append("---")
        lines.append("")

    # 术语表
    if note.key_terms:
        lines.append("## 📖 关键术语")
        lines.append("")
        lines.append("| 术语 | 定义 |")
        lines.append("|------|------|")
        for t in note.key_terms:
            term = t["term"].replace("|", "\\|")
            defn = t["definition"].replace("|", "\\|")
            lines.append(f"| **{term}** | {defn} |")
        lines.append("")
        lines.append("---")
        lines.append("")

    # 目录
    if len(note.sections) > 1:
        lines.append("## 📋 目录")
        lines.append("")
        for i, section in enumerate(note.sections, 1):
            lines.append(f"{i}. [{section['title']}](#{_to_anchor(section['title'])})")
        lines.append("")
        lines.append("---")
        lines.append("")

    # 各章节
    for i, section in enumerate(note.sections, 1):
        time_ranges = section.get("time_ranges", [])
        time_text = f" [{'、'.join(time_ranges)}]" if time_ranges else ""
        lines.append(f"## {section['title']}{time_text}")
        lines.append("")

        # 要点
        key_points = section.get("key_points", [])
        if key_points:
            lines.append("**💡 要点：**")
            lines.append("")
            for point in key_points:
                lines.append(f"- {point}")
            lines.append("")

        # 正文
        lines.append(section.get("content", ""))
        lines.append("")

        if i < len(note.sections):
            lines.append("---")
            lines.append("")

    # 原始文本附录
    if raw_text:
        lines.append("---")
        lines.append("")
        lines.append("<details>")
        lines.append("<summary>📄 原始转写文本（点击展开）</summary>")
        lines.append("")
        lines.append(raw_text)
        lines.append("")
        lines.append("</details>")
        lines.append("")

    return "\n".join(lines)


def _to_anchor(title: str) -> str:
    """将标题转为 Markdown 锚点格式"""
    import re
    anchor = title.lower()
    anchor = re.sub(r'[^\w一-鿿\s-]', '', anchor)
    anchor = re.sub(r'\s+', '-', anchor)
    return anchor
