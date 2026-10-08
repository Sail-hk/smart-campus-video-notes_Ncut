"""智慧校园字幕提取与 SRT/VTT 时间片段解析。"""

import html
import json
import os
import re

import httpx
from playwright.sync_api import BrowserContext, Page

from src.asr.transcriber import Segment, Transcript
from src.scraper.courses import Video
from src.utils.cache import video_cache_stem
from src.utils.config import load_config
from src.utils.logger import get_logger

logger = get_logger("scraper.subtitles")
TIMESTAMP = re.compile(
    r"(?P<start>(?:\d{1,2}:)?\d{2}:\d{2}[,.]\d{1,3})\s*-->\s*"
    r"(?P<end>(?:\d{1,2}:)?\d{2}:\d{2}[,.]\d{1,3})(?:\s+[^\r\n]*)?"
)


def _seconds(value: str) -> float:
    value = value.replace(",", ".")
    parts = [float(p) for p in value.split(":")]
    if len(parts) == 2:
        minutes, seconds = parts
        return minutes * 60 + seconds
    hours, minutes, seconds = parts
    return hours * 3600 + minutes * 60 + seconds


def _srt_timestamp(seconds: float) -> str:
    millis = max(0, round(seconds * 1000))
    hours, millis = divmod(millis, 3_600_000)
    minutes, millis = divmod(millis, 60_000)
    whole, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{whole:02d},{millis:03d}"


def parse_subtitle_text(content: str) -> Transcript:
    """解析 SRT/VTT；普通文本作为无时间戳旧字幕继续兼容。"""
    content = html.unescape(content.lstrip("\ufeff"))
    stripped = content.strip()
    if stripped.startswith(("{", "[")):
        try:
            payload = json.loads(stripped)
            items = payload if isinstance(payload, list) else next(
                (payload[key] for key in ("segments", "subtitles", "captions", "data")
                 if isinstance(payload.get(key), list)), [])
            segments = []
            plain = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                text = str(item.get("text", item.get("content", ""))).strip()
                start, end = item.get("start"), item.get("end")
                if text:
                    plain.append(text)
                if text and isinstance(start, (int, float)) and isinstance(end, (int, float)):
                    segments.append(Segment(float(start), float(end), text))
            if segments:
                return Transcript("\n".join(s.text for s in segments), segments,
                                  duration=max(s.end for s in segments))
            if plain:
                return Transcript("\n".join(plain))
        except (json.JSONDecodeError, AttributeError, TypeError):
            pass
    # 字幕有时以内嵌 JSON 字符串形式保存换行符。
    content = content.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\r", "\n")
    lines = content.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    segments = []
    i = 0
    while i < len(lines):
        match = TIMESTAMP.search(lines[i])
        if not match:
            i += 1
            continue
        start, end = _seconds(match.group("start")), _seconds(match.group("end"))
        i += 1
        text_lines = []
        while i < len(lines) and lines[i].strip():
            line = lines[i].strip()
            if not line.startswith(("NOTE", "STYLE", "REGION")):
                line = re.sub(r"<[^>]+>", "", line)
                if line and not line.isdigit():
                    text_lines.append(line)
            i += 1
        text = " ".join(text_lines).strip()
        if text and end >= start:
            segments.append(Segment(start=start, end=end, text=text))
        i += 1

    if segments:
        return Transcript(
            text="\n".join(segment.text for segment in segments),
            segments=segments,
            duration=max(segment.end for segment in segments),
        )
    return Transcript(text=re.sub(r"\s+", " ", content).strip())


class SubtitleExtractor:
    """优先使用平台字幕；统一返回带可选时间片段的 Transcript。"""

    def __init__(self, ctx: BrowserContext):
        self.ctx = ctx
        self.base_url = load_config()["auth"]["url"].rstrip("/")
        self.cache_dir = load_config()["data"]["cache"]
        os.makedirs(self.cache_dir, exist_ok=True)

    def extract(self, video: Video) -> Transcript | None:
        cache_path = self._cache_path(video)
        if os.path.exists(cache_path):
            try:
                with open(cache_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                segments = [Segment(**item) for item in data.get("segments", [])]
                return Transcript(data.get("text", ""), segments, data.get("language", "zh"),
                                  data.get("duration", 0.0))
            except (OSError, ValueError, TypeError, KeyError):
                logger.warning("字幕缓存无法读取，将重新提取")

        # phase-1 曾使用同名稳定 ID 的纯文本缓存，允许迁移读取。
        legacy_path = os.path.join(self.cache_dir, f"{video_cache_stem(video)}_subtitle.txt")
        if os.path.exists(legacy_path):
            with open(legacy_path, "r", encoding="utf-8") as f:
                transcript = parse_subtitle_text(f.read())
            self._save_cache(cache_path, transcript)
            return transcript

        if not video.detail_url:
            return None

        page = self.ctx.new_page()
        raw = None
        try:
            page.goto(video.detail_url, wait_until="domcontentloaded", timeout=60000)
            raw = self._extract_from_page(page)
            if not raw:
                raw = self._intercept_subtitle_requests(page)
            if not raw:
                raw = self._fetch_subtitle_api(page, video)
        except Exception as exc:
            logger.warning("提取字幕失败（%s）", type(exc).__name__)
        finally:
            page.close()

        if not raw:
            return None
        transcript = parse_subtitle_text(raw)
        if not transcript.text:
            return None
        self._save_cache(cache_path, transcript)
        logger.info("字幕已缓存（%d 个时间片段）", len(transcript.segments))
        return transcript

    def _save_cache(self, path: str, transcript: Transcript):
        data = {
            "text": transcript.text,
            "language": transcript.language,
            "duration": transcript.duration,
            "segments": [vars(segment) for segment in transcript.segments],
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def _extract_from_page(self, page: Page) -> str | None:
        try:
            contents = []
            try:
                contents.append(page.locator("body").inner_text())
            except Exception:
                pass
            for script in page.locator("script").all():
                try:
                    contents.append(script.inner_text())
                except Exception:
                    continue
            # 只解析页面文字或脚本内容，避免把整份 HTML 标记误当字幕正文。
            for content in contents:
                normalized = html.unescape(content)
                normalized = normalized.replace("\\r\\n", "\n").replace("\\n", "\n")
                if TIMESTAMP.search(normalized):
                    return normalized
            for pattern in (
                r'"subtitle[s]?"\s*:\s*(\[.*?\])',
                r'"caption[s]?"\s*:\s*(\[.*?\])',
            ):
                for content in contents:
                    match = re.search(pattern, content, re.DOTALL)
                    if not match:
                        continue
                    try:
                        data = json.loads(match.group(1))
                        segments = []
                        for item in data:
                            text = item.get("text", item.get("content", ""))
                            start = item.get("start", item.get("from"))
                            end = item.get("end", item.get("to"))
                            if start is not None and end is not None:
                                segments.append(Segment(float(start), float(end), str(text)))
                        if segments:
                            return "\n\n".join(
                                f"{index}\n{_srt_timestamp(s.start)} --> {_srt_timestamp(s.end)}\n{s.text}"
                                for index, s in enumerate(segments, 1)
                            )
                        return "\n".join(str(item.get("text", item.get("content", "")))
                                         for item in data)
                    except (json.JSONDecodeError, TypeError, ValueError):
                        continue
        except Exception as exc:
            logger.debug("页面字幕解析失败（%s）", type(exc).__name__)
        return None

    def _intercept_subtitle_requests(self, page: Page) -> str | None:
        subtitle_urls = []

        def on_response(response):
            url = response.url.lower()
            content_type = response.headers.get("content-type", "").lower()
            if any(word in url for word in ("subtitle", "caption", ".srt", ".vtt", "transcript")) \
                    or ("text" in content_type and any(word in url for word in ("subtitle", "caption"))):
                subtitle_urls.append(response.url)

        page.on("response", on_response)
        play_btn = page.locator('.play-btn, [class*="play"]').first
        if play_btn.count() > 0:
            try:
                play_btn.click(timeout=3000)
                page.wait_for_timeout(3000)
            except Exception:
                pass
        if subtitle_urls:
            try:
                response = httpx.get(subtitle_urls[0], follow_redirects=True, timeout=10)
                response.raise_for_status()
                return response.text
            except Exception as exc:
                logger.debug("字幕文件获取失败（%s）", type(exc).__name__)
        return None

    def _fetch_subtitle_api(self, page: Page, video: Video) -> str | None:
        try:
            for script in page.locator("script").all():
                match = re.search(r'(?:subtitle|caption|transcript).*?["\'](/api/[^"\']+)["\']',
                                  script.inner_text())
                if match:
                    response = httpx.get(f"{self.base_url}{match.group(1)}",
                                         follow_redirects=True, timeout=10)
                    if response.status_code == 200:
                        return response.text
        except Exception as exc:
            logger.debug("字幕 API 获取失败（%s）", type(exc).__name__)
        return None

    def _cache_path(self, video: Video) -> str:
        return os.path.join(self.cache_dir, f"{video_cache_stem(video)}_subtitle.json")
