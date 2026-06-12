"""音频提取模块

使用 ffmpeg 从视频中提取音频。
支持从本地文件或网络流直接提取，无需下载完整视频。
"""

import os
import subprocess

from src.utils.config import load_config
from src.utils.logger import get_logger

logger = get_logger("asr.extractor")


def extract_audio(video_path: str, output_path: str = None, sample_rate: int = 16000) -> str:
    """从视频中提取音频

    支持本地文件和 HTTP/HTTPS 网络流地址。

    Args:
        video_path: 视频文件路径或网络流地址 (http/https/m3u8/mp4)
        output_path: 输出音频文件路径
        sample_rate: 采样率，默认 16000Hz（Whisper 推荐值）

    Returns:
        提取后的音频文件路径
    """
    is_url = video_path.startswith("http")

    if not is_url and not os.path.exists(video_path):
        raise FileNotFoundError(f"视频文件不存在: {video_path}")

    # 生成输出路径
    if output_path is None:
        cache_dir = load_config()["data"]["cache"]
        os.makedirs(cache_dir, exist_ok=True)
        if is_url:
            # 从 URL 生成文件名
            import re
            name = re.sub(r'[^a-zA-Z0-9]', '_', video_path[-50:])
            output_path = os.path.join(cache_dir, f"{name}.wav")
        else:
            output_path = os.path.splitext(video_path)[0] + ".wav"

    # 如果音频已存在，跳过
    if os.path.exists(output_path):
        logger.info("音频已存在，跳过提取: %s", output_path)
        return output_path

    logger.info("开始提取音频: %s", video_path[:80])

    cmd = [
        "ffmpeg", "-y",
        "-i", video_path,
        "-vn",                    # 不要视频
        "-acodec", "pcm_s16le",   # 16bit PCM
        "-ar", str(sample_rate),  # 采样率
        "-ac", "1",               # 单声道
    ]

    # 网络流需要额外参数
    if is_url:
        cmd.extend([
            "-reconnect", "1",              # 断线重连
            "-reconnect_streamed", "1",
            "-reconnect_delay_max", "5",
        ])

    cmd.append(output_path)

    try:
        result = subprocess.run(
            cmd,
            check=True,
            capture_output=True,
            text=True,
            timeout=1800,  # 30分钟超时（长视频）
        )
        logger.info("音频提取完成: %s", output_path)
        return output_path

    except FileNotFoundError:
        raise RuntimeError(
            "未找到 ffmpeg，请先安装 ffmpeg：\n"
            "  Windows: winget install ffmpeg\n"
            "  或从 https://ffmpeg.org/download.html 下载"
        )
    except subprocess.CalledProcessError as e:
        raise RuntimeError(f"ffmpeg 提取音频失败:\n{e.stderr}")


def get_audio_duration(audio_path: str) -> float:
    """获取音频时长（秒）"""
    cmd = [
        "ffprobe",
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        audio_path,
    ]

    try:
        result = subprocess.run(
            cmd, check=True, capture_output=True, text=True, timeout=30,
        )
        return float(result.stdout.strip())
    except (FileNotFoundError, subprocess.CalledProcessError, ValueError):
        logger.warning("无法获取音频时长: %s", audio_path)
        return 0.0
