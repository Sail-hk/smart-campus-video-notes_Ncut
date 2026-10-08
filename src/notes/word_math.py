"""将讲义中的 LaTeX 标记转换成可编辑的 Word 原生公式。"""

import re
from dataclasses import dataclass

import latex2mathml.converter
import mathml2omml
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from lxml import etree


class FormulaConversionError(ValueError):
    """公式标记或转换不可靠时拒绝输出不完整讲义。"""


@dataclass(frozen=True)
class MathPart:
    kind: str  # text / inline / display
    content: str


_MATH = re.compile(
    r"(?<!\\)\$\$(.+?)(?<!\\)\$\$|(?<![\\$])\$(?!\$)(.+?)(?<![\\$])\$(?!\$)",
    re.DOTALL,
)
_UNMARKED_MATH = re.compile(r"\\[A-Za-z]+")
_UNESCAPED_DOLLAR = re.compile(r"(?<!\\)\$")
_MATH_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"


def split_math(text: str) -> list[MathPart]:
    """只识别明确配对的 $...$ / $$...$$ 标记，保持正文顺序。"""
    parts = []
    cursor = 0
    for match in _MATH.finditer(text):
        if match.start() > cursor:
            plain = text[cursor:match.start()]
            if _UNMARKED_MATH.search(plain):
                raise FormulaConversionError("讲义含未标记的 LaTeX 公式")
            if _UNESCAPED_DOLLAR.search(plain):
                raise FormulaConversionError("讲义含未闭合的公式标记")
            parts.append(MathPart("text", plain.replace(r"\$", "$")))
        latex = (match.group(1) if match.group(1) is not None else match.group(2)).strip()
        if not latex:
            raise FormulaConversionError("讲义含空公式")
        parts.append(MathPart("display" if match.group(1) is not None else "inline", latex))
        cursor = match.end()
    if cursor < len(text):
        plain = text[cursor:]
        if _UNMARKED_MATH.search(plain):
            raise FormulaConversionError("讲义含未标记的 LaTeX 公式")
        if _UNESCAPED_DOLLAR.search(plain):
            raise FormulaConversionError("讲义含未闭合的公式标记")
        parts.append(MathPart("text", plain.replace(r"\$", "$")))
    return parts


def latex_to_omml(latex: str, display: bool = False):
    """将 LaTeX 转为经结构检查的 <m:oMath> 或 <m:oMathPara>。"""
    try:
        mathml = latex2mathml.converter.convert(latex)
        mathml_root = etree.fromstring(mathml.encode("utf-8"))
        if any((node.text or "").lstrip().startswith("\\")
               for node in mathml_root.iter()):
            raise FormulaConversionError("存在不支持的 LaTeX 命令")
        omml = mathml2omml.convert(mathml)
        if not isinstance(omml, str) or not omml.startswith("<m:oMath>"):
            raise FormulaConversionError("转换器未生成 Word 原生公式")
        xml = omml.replace("<m:oMath>", f"<m:oMath {nsdecls('m')}>", 1)
        equation = parse_xml(xml)
        if equation.tag != qn("m:oMath") or next(equation.iter(qn("m:t")), None) is None:
            raise FormulaConversionError("Word 公式结构不完整")
        if not display:
            return equation
        paragraph = OxmlElement("m:oMathPara")
        paragraph.append(equation)
        return paragraph
    except FormulaConversionError:
        raise
    except Exception as exc:
        raise FormulaConversionError("LaTeX 无法转换为可编辑 Word 公式") from exc
