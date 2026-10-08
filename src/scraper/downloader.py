"""视频下载模块

从视频播放页获取真实视频地址并下载。
支持 m3u8 和 mp4 格式。
"""

import os
import re
import subprocess
from playwright.sync_api import BrowserContext, Page

from src.utils.config import load_config
from src.utils.logger import get_logger
from src.scraper.courses import Video

logger = get_logger("scraper.downloader")


class VideoDownloader:
    """视频下载器"""

    def __init__(self, ctx: BrowserContext):
        self.ctx = ctx
        self.base_url = load_config()["auth"]["url"].rstrip("/")
        self.video_dir = load_config()["data"]["videos"]
        os.makedirs(self.video_dir, exist_ok=True)

    def get_video_url(self, video: Video) -> str:
        """从视频播放页获取真实视频流地址

        Args:
            video: 视频信息（需要 detail_url）

        Returns:
            视频流地址 (m3u8/mp4)
        """
        if not video.detail_url:
            raise ValueError(f"视频 '{video.title}' 没有播放页 URL")

        page = self.ctx.new_page()
        video_urls = []

        try:
            # 拦截媒体请求
            def on_response(response):
                url = response.url
                content_type = response.headers.get("content-type", "")
                if any(ext in url for ext in (".m3u8", ".mp4", ".ts", ".flv")):
                    video_urls.append(url)
                elif "video" in content_type:
                    video_urls.append(url)

            page.on("response", on_response)
            page.goto(video.detail_url, wait_until="domcontentloaded", timeout=60000)

            # 等待播放器加载，尝试点击播放按钮
            play_btn = page.locator(
                '.play-btn, [class*="play"], video, .vjs-big-play-button'
            ).first
            if play_btn.count() > 0:
                try:
                    play_btn.click(timeout=3000)
                    page.wait_for_timeout(5000)  # 等待视频加载
                except Exception:
                    pass

            # 从页面源码提取视频地址
            if not video_urls:
                video_urls = self._extract_from_page_source(page)

        finally:
            page.close()

        if video_urls:
            video_urls = sorted(video_urls, key=self._url_priority)
            logger.info("已获取视频流地址（候选 %d 个）", len(video_urls))
            return video_urls[0]

        raise RuntimeError(f"无法获取视频 '{video.title}' 的播放地址")

    def _extract_from_page_source(self, page: Page) -> list[str]:
        """从页面源码中提取视频地址"""
        urls = []
        try:
            html = page.content()
            patterns = [
                r'(https?://[^\s"\']+\.m3u8[^\s"\']*)',
                r'(https?://[^\s"\']+\.mp4[^\s"\']*)',
                r'(https?://[^\s"\']+\.flv[^\s"\']*)',
                r'source["\s:]+["\']?(https?://[^\s"\']+)',
                r'videoUrl["\s:]+["\']?(https?://[^\s"\']+)',
                r'playUrl["\s:]+["\']?(https?://[^\s"\']+)',
                r'(https?://[^\s"\']+\.ts[^\s"\']*)',
            ]
            for pattern in patterns:
                matches = re.findall(pattern, html)
                urls.extend(matches)
        except Exception as e:
            logger.debug("从页面源码提取视频地址失败（%s）", type(e).__name__)
        return sorted(set(urls), key=self._url_priority)

    @staticmethod
    def _url_priority(url: str) -> int:
        """优先选完整播放清单或文件，避免误用单个 HLS 分片。"""
        path = url.lower().split("?", 1)[0]
        if path.endswith(".m3u8"):
            return 0
        if path.endswith(".mp4"):
            return 1
        if path.endswith(".flv"):
            return 2
        if path.endswith(".ts"):
            return 3
        return 4

    def download(self, video: Video, filename: str = None) -> str:
        """下载视频文件

        Args:
            video: 视频信息
            filename: 保存文件名，默认使用视频标题

        Returns:
            下载后的本地文件路径
        """
        video_url = self.get_video_url(video)

        if filename is None:
            safe_title = re.sub(r'[<>:"/\\|?*]', '_', video.title)
            ext = self._get_extension(video_url)
            filename = f"{safe_title}{ext}"

        filepath = os.path.join(self.video_dir, filename)

        if os.path.exists(filepath):
            logger.info("视频已存在，跳过下载: %s", filepath)
            return filepath

        logger.info("开始下载视频: %s", video.title)

        try:
            self._download_with_ffmpeg(video_url, filepath)
        except (FileNotFoundError, subprocess.CalledProcessError):
            logger.warning("ffmpeg 下载失败，尝试使用 httpx")
            self._download_with_httpx(video_url, filepath)

        logger.info("视频下载完成: %s", filepath)
        return filepath

    def _download_with_ffmpeg(self, url: str, output: str):
        """使用 ffmpeg 下载视频"""
        cmd = [
            "ffmpeg", "-y",
            "-i", url,
            "-c", "copy",
            "-bsf:a", "aac_adtstoasc",
            output,
        ]
        subprocess.run(cmd, check=True, capture_output=True, timeout=600)

    def _download_with_httpx(self, url: str, output: str):
        """使用 httpx 下载普通视频文件"""
        import httpx
        with httpx.stream("GET", url, follow_redirects=True, timeout=60) as r:
            r.raise_for_status()
            with open(output, "wb") as f:
                for chunk in r.iter_bytes(chunk_size=8192):
                    f.write(chunk)

    @staticmethod
    def _get_extension(url: str) -> str:
        if ".m3u8" in url:
            return ".mp4"
        if ".mp4" in url:
            return ".mp4"
        if ".flv" in url:
            return ".flv"
        return ".mp4"
