"""稳定的视频缓存路径。"""

import hashlib
import re


def video_cache_stem(video) -> str:
    """使用平台视频标识区分同名视频，同时限制文件名长度。"""
    identity = f"{video.course_id}:{video.video_id or video.detail_url or video.title}"
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
    safe_title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", video.title).strip(" ._")
    safe_title = safe_title[:80] or "video"
    return f"{safe_title}_{digest}"
