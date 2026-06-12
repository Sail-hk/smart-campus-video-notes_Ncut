"""字幕提取模块

尝试从智慧校园平台提取已有的字幕文件（SRT/VTT/TXT）。
"""

import os
import re
from pathlib import Path
from playwright.sync_api import BrowserContext, Page

from src.utils.config import load_config
from src.utils.logger import get_logger
from src.scraper.courses import Video

logger = get_logger("scraper.subtitles")


class SubtitleExtractor:
    """字幕提取器"""

    def __init__(self, ctx: BrowserContext):
        self.ctx = ctx
        self.base_url = load_config()["auth"]["url"].rstrip("/")
        self.cache_dir = load_config()["data"]["cache"]
        os.makedirs(self.cache_dir, exist_ok=True)

    def extract(self, video: Video) -> str | None:
        """尝试从平台提取视频字幕

        优先级：
        1. 页面中的内嵌字幕（SRT/VTT 格式）
        2. 字幕文件下载链接
        3. 弹幕/评论中的文字内容

        Args:
            video: 视频信息

        Returns:
            字幕文本内容，如果没有字幕则返回 None
        """
        # 检查缓存
        cache_path = self._cache_path(video)
        if os.path.exists(cache_path):
            logger.info("使用缓存字幕: %s", cache_path)
            with open(cache_path, "r", encoding="utf-8") as f:
                return f.read()

        if not video.detail_url:
            logger.debug("视频 '%s' 没有详情页 URL，跳过字幕提取", video.title)
            return None

        page = self.ctx.new_page()
        subtitle_text = None

        try:
            page.goto(video.detail_url, wait_until="domcontentloaded", timeout=60000)

            # 方法 1: 查找页面中的字幕数据
            subtitle_text = self._extract_from_page(page)

            # 方法 2: 拦截字幕请求
            if not subtitle_text:
                subtitle_text = self._intercept_subtitle_requests(page)

            # 方法 3: 从 API 获取字幕
            if not subtitle_text:
                subtitle_text = self._fetch_subtitle_api(page, video)

        except Exception as e:
            logger.warning("提取字幕失败: %s", e)
        finally:
            page.close()

        # 缓存结果
        if subtitle_text:
            with open(cache_path, "w", encoding="utf-8") as f:
                f.write(subtitle_text)
            logger.info("字幕已缓存: %s", cache_path)

        return subtitle_text

    def _extract_from_page(self, page: Page) -> str | None:
        """从页面源码中提取字幕内容"""
        try:
            html = page.content()

            # 查找 SRT 格式字幕
            srt_pattern = r'\d+\s*\n\d{2}:\d{2}:\d{2},\d{3}\s*-->\s*\d{2}:\d{2}:\d{2},\d{3}\s*\n(.+?)(?=\n\n|\n\d+\s*\n|\Z)'
            matches = re.findall(srt_pattern, html, re.DOTALL)
            if matches:
                logger.debug("从页面提取到 SRT 格式字幕")
                return "\n".join(m.strip() for m in matches)

            # 查找 VTT 格式字幕
            vtt_pattern = r'\d{2}:\d{2}:\d{2}\.\d{3}\s*-->\s*\d{2}:\d{2}:\d{2}\.\d{3}\s*\n(.+?)(?=\n\n|\n\d{2}:\d{2}|\Z)'
            matches = re.findall(vtt_pattern, html, re.DOTALL)
            if matches:
                logger.debug("从页面提取到 VTT 格式字幕")
                return "\n".join(m.strip() for m in matches)

            # 查找 JSON 格式的字幕数据
            json_patterns = [
                r'"subtitle[s]?"\s*:\s*(\[.*?\])',
                r'"caption[s]?"\s*:\s*(\[.*?\])',
                r'"transcript"\s*:\s*"([^"]+)"',
            ]
            for pattern in json_patterns:
                match = re.search(pattern, html, re.DOTALL)
                if match:
                    logger.debug("从页面提取到 JSON 格式字幕")
                    try:
                        import json
                        data = json.loads(match.group(1))
                        if isinstance(data, list):
                            return "\n".join(
                                item.get("text", item.get("content", str(item)))
                                for item in data
                            )
                    except (json.JSONDecodeError, TypeError):
                        return match.group(1)

        except Exception as e:
            logger.debug("从页面提取字幕失败: %s", e)

        return None

    def _intercept_subtitle_requests(self, page: Page) -> str | None:
        """通过拦截网络请求获取字幕"""
        subtitle_urls = []

        def on_response(response):
            url = response.url
            content_type = response.headers.get("content-type", "")
            if any(kw in url for kw in ("subtitle", "caption", "srt", "vtt", "transcript")):
                subtitle_urls.append(url)
            elif "text" in content_type and any(kw in url for kw in ("subtitle", "caption")):
                subtitle_urls.append(url)

        page.on("response", on_response)

        # 尝试触发播放以加载字幕
        play_btn = page.locator('.play-btn, [class*="play"]').first
        if play_btn.count() > 0:
            try:
                play_btn.click(timeout=3000)
                page.wait_for_timeout(3000)
            except Exception:
                pass

        if subtitle_urls:
            try:
                import httpx
                resp = httpx.get(subtitle_urls[0], follow_redirects=True, timeout=10)
                resp.raise_for_status()
                logger.debug("通过网络请求获取到字幕")
                return resp.text
            except Exception as e:
                logger.debug("获取字幕文件失败: %s", e)

        return None

    def _fetch_subtitle_api(self, page: Page, video: Video) -> str | None:
        """尝试通过 API 获取字幕"""
        try:
            # 从页面脚本中提取 API 调用信息
            scripts = page.locator("script").all()
            for script in scripts:
                content = script.inner_text()
                # 查找字幕相关的 API 调用
                api_match = re.search(
                    r'(?:subtitle|caption|transcript).*?["\'](/api/[^"\']+)["\']',
                    content,
                )
                if api_match:
                    api_url = f"{self.base_url}{api_match.group(1)}"
                    import httpx
                    resp = httpx.get(api_url, follow_redirects=True, timeout=10)
                    if resp.status_code == 200:
                        logger.debug("通过 API 获取到字幕")
                        return resp.text
        except Exception as e:
            logger.debug("API 字幕获取失败: %s", e)

        return None

    def _cache_path(self, video: Video) -> str:
        """生成字幕缓存文件路径"""
        safe_title = re.sub(r'[<>:"/\\|?*]', '_', video.title)
        return os.path.join(self.cache_dir, f"{safe_title}.txt")
