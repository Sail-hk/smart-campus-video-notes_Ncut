"""LLM 笔记整理模块

使用大语言模型对 ASR 转写文本进行深度整理：
- 修正语音识别错误（尤其是专业术语）
- 按课程知识结构重新组织内容
- 提取定义、公式、定理等关键知识点
- 生成清晰的标题和分段
"""

import json
import os
from dataclasses import dataclass, field

import httpx

from src.utils.config import load_config
from src.utils.logger import get_logger

logger = get_logger("notes.llm")


@dataclass
class LLMNote:
    """LLM 整理后的笔记"""
    title: str
    summary: str                              # 课程概要
    sections: list[dict] = field(default_factory=list)  # [{title, content, key_points}]
    key_terms: list[dict] = field(default_factory=list)  # [{term, definition}]


# 系统提示词
SYSTEM_PROMPT = """你是一位大学课程笔记整理专家。你的任务是将语音识别（ASR）转写的课堂录音整理成结构清晰、内容准确的学习笔记。

## 你需要做的：

1. **修正 ASR 错误**：语音识别会产生大量错误，尤其是专业术语。你需要根据上下文推断正确的术语。常见错误示例：
   - "森统多相式" → "生成多项式"
   - "生存主证" → "生成矩阵"
   - "监控多样式" → "监督多项式"
   - "深成矩阵" → "生成矩阵"
   - "圣灵旨证" → "生成子式"
   - "威特比" → "维特比"
   - "杨洁" → (可能是人名或ASR噪音，忽略)
   - 注意：你需要根据信息论与编码的课程上下文来推断正确术语

2. **按知识结构组织**：不要按说话顺序，而是按知识点的逻辑关系组织内容。典型的信息论与编码课程结构包括：
   - 基本概念和定义
   - 定理和性质
   - 编码方法和算法
   - 电路实现（如有）
   - 例题和应用

3. **提取关键信息**：
   - 定义：明确的概念定义
   - 定理：重要的定理和结论
   - 公式：数学表达式（用 LaTeX 格式，如 $x^n + 1$）
   - 例题：具体的计算示例
   - 要点：考试重点、老师强调的内容

4. **生成清晰的标题**：每个小节的标题应该准确概括该部分内容

## 输出格式要求：

请严格按照以下 JSON 格式输出，不要添加任何其他文字：

```json
{
  "title": "课程主题（简洁概括本次课内容）",
  "summary": "本次课的概要总结（2-3句话）",
  "sections": [
    {
      "title": "小节标题",
      "content": "整理后的正文内容（Markdown格式）",
      "key_points": ["要点1", "要点2"]
    }
  ],
  "key_terms": [
    {
      "term": "术语名称",
      "definition": "术语定义"
    }
  ]
}
```

## 注意事项：
- content 字段使用 Markdown 格式，可以用 **加粗**、`代码`、$公式$ 等
- 公式用 LaTeX 格式：行内 $...$，独立公式 $$...$$
- 如果老师提到了考试重点，在 key_points 中标注"⭐ 考试重点"
- 保留老师举的具体例子和计算过程
- 如果某段内容听不清或无法判断，用 [存疑] 标注，不要编造"""


def format_note_with_llm(raw_text: str, video_title: str = "", teacher: str = "") -> LLMNote | None:
    """使用 LLM 整理笔记

    Args:
        raw_text: 原始转写文本（未经清洗的完整文本）
        video_title: 视频标题
        teacher: 教师姓名

    Returns:
        整理后的笔记对象，失败返回 None
    """
    cfg = load_config().get("llm", {})
    api_key = cfg.get("api_key", "") or os.environ.get("GROQ_API_KEY", "")
    if not api_key:
        logger.warning("未配置 LLM API Key，跳过 LLM 整理")
        return None

    provider = cfg.get("provider", "groq")
    model = cfg.get("model", "llama-3.3-70b-versatile")
    base_url = cfg.get("base_url") or _get_base_url(provider)

    # 构建用户提示词
    user_prompt = _build_user_prompt(raw_text, video_title, teacher)

    logger.info("正在使用 %s/%s 整理笔记...", provider, model)

    try:
        result = _call_llm(api_key, base_url, model, user_prompt)
        if result:
            logger.info("LLM 笔记整理完成: %s", result.title)
        return result
    except Exception as e:
        logger.error("LLM 整理失败: %s", e)
        return None


def _get_base_url(provider: str) -> str:
    """获取 API 基础 URL"""
    urls = {
        "groq": "https://api.groq.com/openai/v1",
        "openai": "https://api.openai.com/v1",
        "deepseek": "https://api.deepseek.com/v1",
    }
    return urls.get(provider, "https://api.groq.com/openai/v1")


def _build_user_prompt(raw_text: str, video_title: str, teacher: str) -> str:
    """构建用户提示词"""
    parts = []
    if video_title:
        parts.append(f"**课程/视频标题：** {video_title}")
    if teacher:
        parts.append(f"**教师：** {teacher}")
    parts.append("")
    parts.append("以下是 ASR 转写的课堂录音文本，请整理成结构化的学习笔记：")
    parts.append("")
    parts.append("---")
    parts.append(raw_text)
    parts.append("---")

    return "\n".join(parts)


def _call_llm(api_key: str, base_url: str, model: str, user_prompt: str) -> LLMNote | None:
    """调用 LLM API"""
    url = f"{base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    # 文本过长时截断（Groq 有 token 限制）
    max_chars = 28000  # 约 7000 token，留余量给系统提示
    if len(user_prompt) > max_chars:
        logger.warning("文本过长（%d 字），截断至 %d 字", len(user_prompt), max_chars)
        user_prompt = user_prompt[:max_chars] + "\n\n[文本过长，已截断]"

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.3,
        "max_tokens": 4096,
        "response_format": {"type": "json_object"},
    }

    resp = httpx.post(url, headers=headers, json=payload, timeout=120)
    resp.raise_for_status()

    data = resp.json()
    content = data["choices"][0]["message"]["content"]

    return _parse_response(content)


def _parse_response(content: str) -> LLMNote | None:
    """解析 LLM 返回的 JSON"""
    try:
        # 尝试直接解析
        obj = json.loads(content)
    except json.JSONDecodeError:
        # 尝试从 markdown 代码块中提取
        import re
        match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', content, re.DOTALL)
        if match:
            obj = json.loads(match.group(1))
        else:
            logger.error("无法解析 LLM 返回的 JSON")
            return None

    sections = []
    for s in obj.get("sections", []):
        sections.append({
            "title": s.get("title", ""),
            "content": s.get("content", ""),
            "key_points": s.get("key_points", []),
        })

    key_terms = []
    for t in obj.get("key_terms", []):
        key_terms.append({
            "term": t.get("term", ""),
            "definition": t.get("definition", ""),
        })

    return LLMNote(
        title=obj.get("title", "课堂笔记"),
        summary=obj.get("summary", ""),
        sections=sections,
        key_terms=key_terms,
    )
