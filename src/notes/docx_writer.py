"""将学习讲义和时间戳笔记分别导出为 Word 文件。"""

import os
import re
import tempfile
from datetime import datetime

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

from src.notes.formatter import Note
from src.notes.study_guide import StudyGuide
from src.utils.config import load_config
from src.utils.logger import get_logger

logger = get_logger("notes.docx")
FONT_NAME = "微软雅黑"


def export_docx(note: Note, course_name: str = "", teacher: str = "",
                output_dir: str | None = None, filename: str | None = None,
                file_stem: str | None = None) -> str:
    """导出带来源时间范围的回看笔记，不包含原始转写。"""
    output_path = _output_path(note, course_name, output_dir, filename,
                               file_stem, "时间戳笔记")
    doc = Document()
    _setup_styles(doc)
    _add_header(doc, note.title, course_name, teacher)
    doc.add_heading("按时间回看", level=1)
    readable_sections = [s for s in note.sections if not _is_raw_section(s.title)]
    if len(readable_sections) > 1:
        for index, section in enumerate(readable_sections, 1):
            p = doc.add_paragraph(f"{index}. {section.title}")
            p.paragraph_format.space_after = Pt(2)
    for section in note.sections:
        raw = _is_raw_section(section.title)
        heading = "未整理片段" if raw else section.title
        if section.time_ranges:
            heading += f" [{'、'.join(section.time_ranges)}]"
        doc.add_heading(heading, level=2)
        if raw:
            doc.add_paragraph("本片段未能自动整理；原始转写保留在本地缓存，可稍后重试。")
            continue
        if section.key_points:
            p = doc.add_paragraph()
            p.add_run("要点").bold = True
            for point in section.key_points:
                bullet = doc.add_paragraph(point, style="List Bullet")
                bullet.paragraph_format.space_after = Pt(2)
        for para_text in section.content.split("\n"):
            para_text = para_text.strip()
            if para_text:
                p = doc.add_paragraph(para_text)
                p.paragraph_format.first_line_indent = Pt(22)
    doc.save(output_path)
    logger.info("时间戳笔记已生成: %s", output_path)
    return output_path


def export_study_docx(note: Note, guide: StudyGuide, course_name: str = "",
                      teacher: str = "", output_dir: str | None = None,
                      filename: str | None = None,
                      file_stem: str | None = None) -> str:
    """导出不含时间戳的独立学习讲义。"""
    output_path = _output_path(note, course_name, output_dir, filename,
                               file_stem, "学习讲义")
    doc = Document()
    _setup_styles(doc)
    _add_header(doc, note.title, course_name, teacher)
    doc.add_heading("本课讲义" if guide.complete else "简版导学", level=1)
    if guide.notice:
        p = doc.add_paragraph(guide.notice)
        p.style = doc.styles["Notice"]
    doc.add_heading("课程概览", level=2)
    _add_body(doc, guide.overview, location="课程概览")
    for module in guide.modules:
        doc.add_heading(module.title, level=2)
        _add_body(doc, module.content, location=module.title)
    _save_atomically(doc, output_path)
    logger.info("学习讲义已生成: %s", output_path)
    return output_path


def _output_path(note: Note, course_name: str, output_dir: str | None,
                 filename: str | None, file_stem: str | None, suffix: str) -> str:
    if output_dir is None:
        output_dir = load_config()["output"]["docx"]
    if course_name:
        output_dir = os.path.join(output_dir, _safe_name(course_name))
    os.makedirs(output_dir, exist_ok=True)
    stem = _safe_name(file_stem or note.title)
    if filename:
        name = _safe_name(os.path.splitext(filename)[0]) + ".docx"
    else:
        name = f"{stem}_{suffix}.docx"
    return os.path.join(output_dir, name)


def _safe_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return cleaned[:120] or "课堂笔记"


def _is_raw_section(title: str) -> bool:
    return title.strip().startswith("原始转写")


def _set_font(style, name: str = FONT_NAME) -> None:
    style.font.name = name
    rfonts = style.element.get_or_add_rPr().get_or_add_rFonts()
    for attr in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
        rfonts.attrib.pop(qn(f"w:{attr}"), None)
    for attr in ("eastAsia", "ascii", "hAnsi", "cs"):
        rfonts.set(qn(f"w:{attr}"), name)


def _setup_styles(doc: Document) -> None:
    styles = doc.styles
    normal = styles["Normal"]
    _set_font(normal)
    normal.font.size = Pt(11)
    normal.paragraph_format.line_spacing = 1.5
    normal.paragraph_format.space_after = Pt(6)
    for name, size in (("Title", 19), ("Heading 1", 16), ("Heading 2", 13),
                       ("Heading 3", 11), ("List Bullet", 11), ("List Number", 11)):
        style = styles[name]
        _set_font(style)
        style.font.size = Pt(size)
        if name.startswith("Heading") or name == "Title":
            style.font.color.rgb = RGBColor(0x1A, 0x1A, 0x2E)
    notice = styles.add_style("Notice", WD_STYLE_TYPE.PARAGRAPH)
    notice.base_style = normal
    _set_font(notice)
    notice.font.size = Pt(9)
    notice.font.color.rgb = RGBColor(0x66, 0x66, 0x66)


def _add_header(doc: Document, title: str, course_name: str, teacher: str) -> None:
    heading = doc.add_paragraph(title, style="Title")
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
    meta_parts = []
    if course_name:
        meta_parts.append(f"课程：{course_name}")
    if teacher:
        meta_parts.append(f"教师：{teacher}")
    meta_parts.append(f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}")
    meta = doc.add_paragraph()
    meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = meta.add_run(" | ".join(meta_parts))
    run.font.size = Pt(9)
    run.font.color.rgb = RGBColor(0x66, 0x66, 0x66)


def _add_body(doc: Document, body: str, location: str) -> None:
    """仅讲义使用：普通文字保留顺序，LaTeX 写成原生 Word 公式。"""
    try:
        from src.notes.word_math import FormulaConversionError, latex_to_omml, split_math
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "缺少 Word 公式转换依赖，请运行 python -m pip install -r requirements.txt"
        ) from exc

    try:
        parts = split_math(body)
        current = None
        for part in parts:
            if part.kind == "text":
                lines = part.content.split("\n")
                for index, line in enumerate(lines):
                    if line.strip():
                        if current is None:
                            current = doc.add_paragraph()
                            current.paragraph_format.first_line_indent = Pt(22)
                        current.add_run(line)
                    if index < len(lines) - 1:
                        current = None
            elif part.kind == "inline":
                if current is None:
                    current = doc.add_paragraph()
                    current.paragraph_format.first_line_indent = Pt(22)
                current._p.append(latex_to_omml(part.content))
            else:
                current = None
                paragraph = doc.add_paragraph()
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                paragraph._p.append(latex_to_omml(part.content, display=True))
    except FormulaConversionError as exc:
        raise FormulaConversionError(f"{location}：{exc}") from exc


def _save_atomically(doc: Document, output_path: str) -> None:
    """转换失败或目标文件被 Word 占用时，保留现有讲义。"""
    fd, temporary = tempfile.mkstemp(prefix=".study-guide-", suffix=".docx",
                                     dir=os.path.dirname(output_path))
    os.close(fd)
    try:
        doc.save(temporary)
        os.replace(temporary, output_path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)
