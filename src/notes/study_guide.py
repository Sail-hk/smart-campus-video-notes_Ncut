"""从结构化课堂笔记生成单独的可读学习讲义。"""

import json
import os
import re
from dataclasses import dataclass, field

import httpx

from src.notes.formatter import Note
from src.notes.llm_formatter import _get_base_url, _split_oversized
from src.utils.config import load_config
from src.utils.logger import get_logger
from src.utils.messages import safe_error_message

logger = get_logger("notes.study_guide")


@dataclass
class StudyModule:
    title: str
    content: str


@dataclass
class StudyGuide:
    overview: str
    modules: list[StudyModule] = field(default_factory=list)
    complete: bool = False
    notice: str = ""


def build_study_guide(note: Note, use_llm: bool = True) -> StudyGuide:
    """额外调用现有 LLM 整理讲义；不可用时明确降级，不输出原始转写。"""
    cfg = load_config().get("llm", {})
    provider = cfg.get("provider", "groq")
    env_name = {"groq": "GROQ_API_KEY", "openai": "OPENAI_API_KEY",
                "deepseek": "DEEPSEEK_API_KEY"}.get(provider, "")
    api_key = cfg.get("api_key", "") or os.environ.get(env_name, "")
    sections = [s for s in note.sections if not _is_raw_section(s.title)]
    raw_count = len(note.sections) - len(sections)
    fallback = _fallback_guide(note, sections, raw_count)
    if not use_llm or not cfg.get("enabled", False) or not api_key or not sections:
        return fallback

    budget = max(1000, int(cfg.get("max_chunk_chars", 18000)))
    batches = _make_batches(sections, budget)
    modules, overviews = [], []
    failed = False
    for batch in batches:
        batch_overviews, batch_modules, batch_failed = _generate_batch(batch, cfg, api_key)
        overviews.extend(batch_overviews)
        modules.extend(batch_modules)
        failed = failed or batch_failed

    if not modules:
        return fallback
    overview, overview_complete = _combine_overviews(
        overviews, cfg, api_key, budget, note.summary)
    failed = failed or not overview_complete
    if not overview:
        overview = fallback.overview
        failed = True
    notices = []
    if failed:
        notices.append("部分内容未能由 AI 整理，已使用简版导学补齐。")
    if raw_count:
        notices.append(f"有 {raw_count} 个未能整理的转写片段未写入讲义，可使用原始转写缓存重试。")
    notice = " ".join(notices)
    return StudyGuide(
        overview=overview, modules=modules, complete=not failed and not raw_count,
        notice=notice,
    )


def _is_raw_section(title: str) -> bool:
    return title.strip().startswith("原始转写")


def _fallback_guide(note: Note, sections, raw_count: int) -> StudyGuide:
    titles = [section.title.strip() for section in sections if section.title.strip()]
    overview = note.summary.strip() or (
        "本节课依次学习：" + "、".join(titles) + "。" if titles else "暂无可供整理的课程内容。"
    )
    modules = []
    for section in sections:
        points = [p.strip() for p in section.key_points if isinstance(p, str) and p.strip()]
        content = "。".join(p.rstrip("。") for p in points[:5])
        if not content:
            content = "本主题暂无可自动提取的要点，请结合时间戳笔记复习。"
        elif not content.endswith("。"):
            content += "。"
        modules.append(StudyModule(section.title, content))
    notice = "未生成完整 AI 讲义；以下是依据现有要点形成的简版导学。"
    if raw_count:
        notice += f"另有 {raw_count} 个未整理片段未纳入导学。"
    return StudyGuide(overview, modules, complete=False, notice=notice)


def _generate_batch(batch: list[str], cfg: dict, api_key: str,
                    depth: int = 0) -> tuple[list[str], list[StudyModule], bool]:
    """生成一个讲义批次；无效响应时拆小重试，最小批次才降级。"""
    expected_ids = {match for unit in batch
                    for match in re.findall(r"来源编号：(G\d+)", unit)}
    prompt = (
        "仅依据以下课堂结构化笔记，生成可以顺序阅读的中文学习讲义。"
        "保持原顺序，覆盖输入中的主要知识，不杜撰内容，不输出原始转写或时间戳。"
        "只返回 JSON 对象：overview 字符串、modules 数组，模块必须包含 title、content、"
        "source_ids。讲解用连贯段落，不生成术语表或复习题。"
        "明确讲出的数学公式用 LaTeX 标记：行内 $...$，独立 $$...$$；"
        "对无法从转写确定的公式不要猜测。JSON 中的反斜杠必须正确转义。"
        "每个 source_ids 引用输入中的来源编号，所有来源编号都必须至少被一个模块覆盖。\n"
        + "\n\n".join(batch)
    )
    try:
        data = _request_json(cfg, api_key, prompt)
        parsed = _parse_guide_response(data, expected_ids)
        if parsed is None:
            raise ValueError("讲义响应结构或来源覆盖无效")
        overview, modules = parsed
        return [overview], modules, False
    except (httpx.HTTPError, ValueError, KeyError, TypeError,
            IndexError, AttributeError) as exc:
        smaller = _split_failed_batch(batch) if depth < 4 else None
        if smaller:
            logger.warning("讲义批次整理失败（%s），拆小重试", safe_error_message(exc))
            results = [_generate_batch(part, cfg, api_key, depth + 1) for part in smaller]
            return ([overview for result in results for overview in result[0]],
                    [module for result in results for module in result[1]],
                    any(result[2] for result in results))
        logger.warning("讲义最小批次仍失败（%s），使用简版导学补齐", safe_error_message(exc))
        return [], _fallback_modules(batch), True


def _split_failed_batch(batch: list[str]) -> list[list[str]] | None:
    if len(batch) > 1:
        middle = len(batch) // 2
        return [batch[:middle], batch[middle:]]
    unit = batch[0]
    if len(unit) < 1000:
        return None
    header, separator, body = unit.partition("\n内容：")
    if not separator or len(body) < 500:
        return None
    middle = len(body) // 2
    boundaries = [i + 1 for i, char in enumerate(body) if char in "。！？；\n"
                  and 200 <= i <= len(body) - 200]
    if not boundaries:
        return None
    cut = min(boundaries, key=lambda i: abs(i - middle))
    return [[header + separator + body[:cut]], [header + separator + body[cut:]]]


def _make_batches(sections, budget: int) -> list[list[str]]:
    # 讲义需要输出连贯正文；缩小请求以避免 4096-token 输出在 JSON 中途截断。
    limit = min(3500, max(800, budget - 1800))
    unit_limit = min(1400, max(600, limit - 100))
    units = []
    for section in sections:
        prefix = f"主题：{section.title}\n"
        points = "；".join(p for p in section.key_points if isinstance(p, str))[:300]
        header = prefix + f"要点：{points}\n内容："
        piece_limit = max(200, unit_limit - len(header) - 20)
        for piece in _split_oversized(section.content.strip(), piece_limit):
            units.append(f"来源编号：G{len(units) + 1:04d}\n" + header + piece)
    batches, current, size = [], [], 0
    for unit in units:
        if current and size + len(unit) > limit:
            batches.append(current)
            current, size = [], 0
        current.append(unit)
        size += len(unit)
    if current:
        batches.append(current)
    return batches


def _request_json(cfg: dict, api_key: str, prompt: str) -> dict:
    base_url = cfg.get("base_url") or _get_base_url(cfg.get("provider", "groq"))
    response = httpx.post(
        f"{base_url.rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={"model": cfg.get("model", "llama-3.3-70b-versatile"),
              "messages": [{"role": "system", "content": "你是严谨的大学课程讲义编辑，只能依据输入材料。"},
                           {"role": "user", "content": prompt}],
              "temperature": 0.3, "max_tokens": 4096,
              "response_format": {"type": "json_object"}}, timeout=120,
    )
    response.raise_for_status()
    choice = response.json()["choices"][0]
    if choice.get("finish_reason") == "length":
        raise ValueError("模型输出达到长度上限")
    content = choice["message"]["content"]
    return json.loads(content)


def _parse_guide_response(data, expected_ids: set[str]):
    if not isinstance(data, dict) or not isinstance(data.get("overview"), str) \
            or not data["overview"].strip() or not isinstance(data.get("modules"), list) \
            or not data["modules"]:
        return None
    modules, covered_ids = [], set()
    for item in data["modules"]:
        if not isinstance(item, dict) or not isinstance(item.get("title"), str) \
                or not item["title"].strip() or not isinstance(item.get("content"), str) \
                or not item["content"].strip() or not isinstance(item.get("source_ids"), list) \
                or not item["source_ids"] or any(not isinstance(ref, str) or ref not in expected_ids
                                                   for ref in item["source_ids"]):
            return None
        covered_ids.update(item["source_ids"])
        modules.append(StudyModule(item["title"].strip(), item["content"].strip()))
    if covered_ids != expected_ids:
        return None
    return data["overview"].strip(), modules


def _fallback_modules(batch: list[str]) -> list[StudyModule]:
    modules = []
    for unit in batch:
        title = unit.split("\n", 2)[1].removeprefix("主题：").strip()
        points = unit.partition("要点：")[2].partition("\n内容：")[0].strip()
        modules.append(StudyModule(title, points or "本部分暂未能自动整理，请结合时间戳笔记复习。"))
    return modules


def _combine_overviews(overviews: list[str], cfg: dict, api_key: str,
                       budget: int, original_summary: str) -> tuple[str, bool]:
    if not overviews:
        return original_summary.strip(), False
    if len(overviews) == 1:
        return overviews[0], True
    current = overviews
    limit = min(3500, max(800, budget - 1800))
    complete = True
    for _ in range(8):
        if len(current) == 1:
            return current[0], complete
        groups, group, size = [], [], 0
        for item in current:
            if group and size + len(item) > limit:
                groups.append(group)
                group, size = [], 0
            group.append(item)
            size += len(item)
        if group:
            groups.append(group)
        reduced = []
        for items in groups:
            if len(items) == 1:
                reduced.append(items[0])
                continue
            try:
                data = _request_json(cfg, api_key,
                    "仅根据以下分段概览，按原顺序合并成完整课程概览；返回 JSON："
                    '{"overview":"..."}。\n' + "\n".join(items))
                overview = data.get("overview")
                if not isinstance(overview, str) or not overview.strip():
                    raise ValueError("概览为空")
                reduced.append(overview.strip())
            except (httpx.HTTPError, ValueError, KeyError, TypeError,
                    IndexError, AttributeError) as exc:
                logger.warning("概览合并失败（%s）", safe_error_message(exc))
                complete = False
                reduced.append("\n".join(items))
        if len(reduced) >= len(current):
            return "\n".join(reduced), False
        current = reduced
    return "\n".join(current), False
