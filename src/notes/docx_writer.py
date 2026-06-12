"""Word 文档输出模块

将结构化笔记导出为 Word (.docx) 格式文件。
"""

import os
from datetime import datetime

from docx import Document
from docx.shared import Pt, Inches, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.style import WD_STYLE_TYPE

from src.utils.config import load_config
from src.utils.logger import get_logger
from src.notes.formatter import Note

logger = get_logger("notes.docx")


def export_docx(
    note: Note,
    course_name: str = "",
    teacher: str = "",
    output_dir: str = None,
    filename: str = None,
) -> str:
    """将笔记导出为 Word 文件

    Args:
        note: 结构化笔记对象
        course_name: 课程名称
        teacher: 教师姓名
        output_dir: 输出目录，默认使用配置中的 docx 输出目录
        filename: 文件名，默认使用笔记标题

    Returns:
        输出文件路径
    """
    if output_dir is None:
        output_dir = load_config()["output"]["docx"]

    if filename is None:
        import re
        safe_title = re.sub(r'[<>:"/\\|?*]', '_', note.title)
        filename = f"{safe_title}.docx"

    # 按课程名创建子目录
    if course_name:
        output_dir = os.path.join(output_dir, course_name)
    os.makedirs(output_dir, exist_ok=True)

    filepath = os.path.join(output_dir, filename)

    # 创建文档
    doc = Document()
    _setup_styles(doc)
    _render_docx(doc, note, course_name, teacher)

    doc.save(filepath)
    logger.info("Word 笔记已生成: %s", filepath)
    return filepath


def _setup_styles(doc: Document):
    """设置文档样式"""
    style = doc.styles

    # 正文样式
    normal = style['Normal']
    normal.font.name = '微软雅黑'
    normal.font.size = Pt(11)
    normal.paragraph_format.line_spacing = 1.5
    normal.paragraph_format.space_after = Pt(6)

    # 标题样式
    for i in range(1, 4):
        heading = style[f'Heading {i}']
        heading.font.name = '微软雅黑'
        heading.font.color.rgb = RGBColor(0x1A, 0x1A, 0x2E)


def _render_docx(doc: Document, note: Note, course_name: str, teacher: str):
    """渲染 Word 文档内容"""
    # 标题
    title = doc.add_heading(note.title, level=1)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER

    # 元信息
    meta_parts = []
    if course_name:
        meta_parts.append(f"课程：{course_name}")
    if teacher:
        meta_parts.append(f"教师：{teacher}")
    meta_parts.append(f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}")

    if meta_parts:
        meta = doc.add_paragraph()
        meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = meta.add_run(" | ".join(meta_parts))
        run.font.size = Pt(9)
        run.font.color.rgb = RGBColor(0x66, 0x66, 0x66)

    doc.add_paragraph()  # 空行

    # 目录（如果有多个章节）
    if len(note.sections) > 1:
        doc.add_heading("目录", level=2)
        for i, section in enumerate(note.sections, 1):
            p = doc.add_paragraph(f"{i}. {section.title}")
            p.paragraph_format.space_after = Pt(2)
        doc.add_paragraph()

    # 各章节内容
    for section in note.sections:
        doc.add_heading(section.title, level=2)

        # 关键要点
        if section.key_points:
            p = doc.add_paragraph()
            run = p.add_run("💡 要点：")
            run.bold = True
            run.font.size = Pt(10)

            for point in section.key_points:
                bullet = doc.add_paragraph(point, style='List Bullet')
                bullet.paragraph_format.space_after = Pt(2)

            doc.add_paragraph()  # 空行

        # 正文内容
        # 按段落分割，保持格式
        paragraphs = section.content.split('\n')
        for para_text in paragraphs:
            para_text = para_text.strip()
            if para_text:
                p = doc.add_paragraph(para_text)
                p.paragraph_format.first_line_indent = Pt(22)  # 首行缩进

    # 原始文本附录
    if note.raw_text:
        doc.add_paragraph()
        doc.add_heading("原始转写文本", level=2)
        p = doc.add_paragraph(note.raw_text)
        p.style = doc.styles['Normal']
        run = p.runs[0] if p.runs else p.add_run(note.raw_text)
        run.font.size = Pt(9)
        run.font.color.rgb = RGBColor(0x99, 0x99, 0x99)
