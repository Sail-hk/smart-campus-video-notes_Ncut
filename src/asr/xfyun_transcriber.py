"""讯飞语音识别模块

使用讯飞开放平台的语音听写 API 进行语音识别。
支持中文长音频（自动分段处理）。

申请步骤：
1. 注册 https://www.xfyun.cn/
2. 控制台 -> 创建应用 -> 语音听写（普通话）
3. 获取 APPID、APIKey、APISecret
"""

import base64
import hashlib
import hmac
import json
import os
import ssl
import struct
import time
import urllib.parse
from pathlib import Path

import httpx
from websocket import create_connection

from src.asr.transcriber import Segment, Transcript
from src.utils.config import load_config
from src.utils.logger import get_logger

logger = get_logger("asr.xfyun")

# 讯飞语音听写 WebSocket API
XFYUN_WS_URL = "wss://ws-api.xfyun.cn/v2/iat"
# 单次请求最大音频时长（秒）
MAX_AUDIO_SECONDS = 60
# 音频分段大小（字节）：16kHz 16bit mono = 32000 bytes/sec
CHUNK_SIZE = 32000 * MAX_AUDIO_SECONDS


class XFYunTranscriber:
    """讯飞语音听写识别器"""

    def __init__(self):
        cfg = load_config()["asr"]
        self.app_id = cfg.get("xfyun_app_id", "") or os.environ.get("XFYUN_APP_ID", "")
        self.api_key = cfg.get("xfyun_api_key", "") or os.environ.get("XFYUN_API_KEY", "")
        self.api_secret = cfg.get("xfyun_api_secret", "") or os.environ.get("XFYUN_API_SECRET", "")
        self.language = cfg.get("language", "zh")

        if not all([self.app_id, self.api_key, self.api_secret]):
            raise ValueError(
                "未配置讯飞 API 凭证，请在 config.yaml 中设置 "
                "asr.xfyun_app_id / xfyun_api_key / xfyun_api_secret，"
                "或设置环境变量 XFYUN_APP_ID / XFYUN_API_KEY / XFYUN_API_SECRET"
            )

    def transcribe(self, audio_path: str, cache: bool = True) -> Transcript:
        """将音频转为文字

        Args:
            audio_path: 音频文件路径（WAV 格式，16kHz 16bit mono）
            cache: 是否缓存结果

        Returns:
            转写结果
        """
        if not os.path.exists(audio_path):
            raise FileNotFoundError(f"音频文件不存在: {audio_path}")

        # 检查缓存
        cache_path = self._get_cache_path(audio_path)
        if cache and os.path.exists(cache_path):
            logger.info("使用缓存转写结果: %s", cache_path)
            return self._load_cache(cache_path)

        logger.info("开始通过讯飞 API 转写音频: %s", audio_path)

        # 读取音频数据
        with open(audio_path, "rb") as f:
            audio_data = f.read()

        # 跳过 WAV header（44 bytes），提取纯 PCM 数据
        if audio_path.lower().endswith(".wav"):
            audio_data = audio_data[44:]

        # 音量归一化（讯飞对低音量音频识别效果差）
        audio_data = self._normalize_audio(audio_data)

        # 分段处理长音频
        all_segments = []
        all_text_parts = []
        offset = 0.0
        chunk_index = 0

        while chunk_index * CHUNK_SIZE < len(audio_data):
            start = chunk_index * CHUNK_SIZE
            end = min(start + CHUNK_SIZE, len(audio_data))
            chunk = audio_data[start:end]

            logger.info("转写第 %d 段 (%.1fs-%.1fs)...",
                       chunk_index + 1, offset, offset + MAX_AUDIO_SECONDS)

            text = self._recognize_chunk_ws(chunk)
            if text.strip():
                all_segments.append(Segment(start=offset, end=offset + len(chunk) / 32000, text=text.strip()))
                all_text_parts.append(text.strip())

            chunk_duration = len(chunk) / 32000
            offset += chunk_duration
            chunk_index += 1

        full_text = "\n".join(all_text_parts)

        transcript = Transcript(
            text=full_text,
            segments=all_segments,
            language=self.language,
            duration=offset,
        )

        logger.info("转写完成: %d 个片段, 时长 %.1f 秒", len(all_segments), offset)

        if cache:
            self._save_cache(cache_path, transcript)

        return transcript

    def _recognize_chunk_ws(self, audio_data: bytes) -> str:
        """通过 WebSocket 识别一段音频"""
        url = self._build_ws_url()

        ws = create_connection(url, sslopt={"cert_reqs": ssl.CERT_NONE})
        try:
            # 分片发送音频
            chunk_size = 1280  # 每次发送 1280 字节（约 40ms）
            total = len(audio_data)
            status = 0  # 0=first, 1=middle, 2=last

            for i in range(0, total, chunk_size):
                chunk = audio_data[i:i + chunk_size]
                is_last = (i + chunk_size >= total)
                status = 2 if is_last else (0 if i == 0 else 1)

                frame = {
                    "common": {"app_id": self.app_id},
                    "business": {
                        "language": "zh_cn",
                        "domain": "iat",
                        "accent": "mandarin",
                        "vad_eos": 3000,
                        "dwa": "wpgs",
                        "ptt": 0,
                    },
                    "data": {
                        "status": status,
                        "format": "audio/L16;rate=16000",
                        "encoding": "raw",
                        "audio": base64.b64encode(chunk).decode("utf-8"),
                    },
                }

                ws.send(json.dumps(frame))

                if is_last:
                    break

            # 接收结果
            result_text = ""
            while True:
                resp = json.loads(ws.recv())
                code = resp.get("code")
                if code != 0 and code != "0":
                    raise RuntimeError(f"讯飞 API 错误: {code} - {resp.get('message', resp.get('desc', ''))}")

                result = resp.get("data", {}).get("result", {})
                ws_list = result.get("ws", [])
                for ws_item in ws_list:
                    for cw in ws_item.get("cw", []):
                        result_text += cw.get("w", "")

                if resp.get("data", {}).get("status") == 2:
                    break

            return result_text

        finally:
            ws.close()

    def _build_ws_url(self) -> str:
        """构建 WebSocket 鉴权 URL"""
        now = time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime())

        signature_origin = f"host: ws-api.xfyun.cn\ndate: {now}\nGET /v2/iat HTTP/1.1"
        signature_sha = hmac.new(
            self.api_secret.encode("utf-8"),
            signature_origin.encode("utf-8"),
            digestmod=hashlib.sha256,
        ).digest()
        signature = base64.b64encode(signature_sha).decode("utf-8")

        authorization_origin = (
            f'api_key="{self.api_key}", '
            f'algorithm="hmac-sha256", '
            f'headers="host date request-line", '
            f'signature="{signature}"'
        )
        authorization = base64.b64encode(authorization_origin.encode("utf-8")).decode("utf-8")

        params = urllib.parse.urlencode({
            "authorization": authorization,
            "date": now,
            "host": "ws-api.xfyun.cn",
        })
        return f"{XFYUN_WS_URL}?{params}"

    @staticmethod
    def _normalize_audio(pcm_data: bytes, target_level: int = 5000) -> bytes:
        """归一化音频音量

        将 16-bit PCM 音频的音量放大到目标电平。
        讯飞对低音量音频识别效果差，需要先归一化。

        Args:
            pcm_data: 原始 PCM 数据（16-bit little-endian）
            target_level: 目标峰值电平（默认 5000，约 15% 满量程）

        Returns:
            归一化后的 PCM 数据
        """
        if len(pcm_data) < 2:
            return pcm_data

        # 解析为 16-bit 整数
        samples = struct.unpack(f"<{len(pcm_data) // 2}h", pcm_data)

        # 计算当前峰值
        peak = max(abs(s) for s in samples)
        if peak == 0:
            return pcm_data

        # 计算放大倍数
        gain = target_level / peak
        # 限制最大放大倍数，避免过度放大噪音
        gain = min(gain, 20.0)

        if gain <= 1.0:
            return pcm_data

        # 放大并裁剪到 16-bit 范围
        amplified = [max(-32768, min(32767, int(s * gain))) for s in samples]
        return struct.pack(f"<{len(amplified)}h", *amplified)

    def _get_cache_path(self, audio_path: str) -> str:
        cache_dir = load_config()["data"]["cache"]
        basename = Path(audio_path).stem
        return os.path.join(cache_dir, f"{basename}_transcript.json")

    def _save_cache(self, path: str, transcript: Transcript):
        data = {
            "text": transcript.text,
            "language": transcript.language,
            "duration": transcript.duration,
            "segments": [{"start": s.start, "end": s.end, "text": s.text} for s in transcript.segments],
        }
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        logger.debug("转写结果已缓存: %s", path)

    def _load_cache(self, path: str) -> Transcript:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        segments = [Segment(start=s["start"], end=s["end"], text=s["text"]) for s in data.get("segments", [])]
        return Transcript(
            text=data.get("text", ""),
            segments=segments,
            language=data.get("language", "zh"),
            duration=data.get("duration", 0.0),
        )
