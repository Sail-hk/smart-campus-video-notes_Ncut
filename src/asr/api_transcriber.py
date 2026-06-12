"""云端 ASR 语音识别模块

通过免费/低成本的云端 API 进行语音识别，无需本地模型。
支持 Groq、OpenAI 兼容接口、百度、讯飞等服务商。
"""

import os
import json
from pathlib import Path

import httpx

from src.asr.transcriber import Segment, Transcript
from src.utils.config import load_config
from src.utils.logger import get_logger

logger = get_logger("asr.api")


class ApiTranscriber:
    """云端 API 语音识别器"""

    def __init__(self):
        cfg = load_config()["asr"]
        self.provider = cfg.get("api_provider", "groq")
        self.api_key = cfg.get("api_key", "") or os.environ.get(self._env_key(), "")
        self.language = cfg.get("language", "zh")
        self.model = cfg.get("api_model", self._default_model())

        if not self.api_key:
            raise ValueError(
                f"未配置 API Key，请在 config.yaml 中设置 asr.api_key，"
                f"或设置环境变量 {self._env_key()}"
            )

    def _env_key(self) -> str:
        """各服务商对应的环境变量名"""
        env_map = {
            "groq": "GROQ_API_KEY",
            "openai": "OPENAI_API_KEY",
            "deepseek": "DEEPSEEK_API_KEY",
        }
        return env_map.get(self.provider, f"{self.provider.upper()}_API_KEY")

    def _default_model(self) -> str:
        """各服务商默认模型"""
        model_map = {
            "groq": "whisper-large-v3",
            "openai": "whisper-1",
            "deepseek": "whisper-1",
        }
        return model_map.get(self.provider, "whisper-1")

    def transcribe(self, audio_path: str, cache: bool = True) -> Transcript:
        """将音频转为文字

        Args:
            audio_path: 音频文件路径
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

        logger.info("开始通过 %s API 转写音频: %s", self.provider, audio_path)

        transcript = self._call_api(audio_path)

        logger.info(
            "转写完成: %d 个片段, 时长 %.1f 秒",
            len(transcript.segments), transcript.duration,
        )

        # 缓存结果
        if cache:
            self._save_cache(cache_path, transcript)

        return transcript

    def _call_api(self, audio_path: str) -> Transcript:
        """调用云端 API（OpenAI 兼容接口）"""
        url, headers = self._get_endpoint()

        with open(audio_path, "rb") as f:
            files = {"file": (Path(audio_path).name, f, "audio/wav")}
            data = {
                "model": self.model,
                "language": self.language,
                "response_format": "verbose_json",
                "timestamp_granularities[]": "segment",
            }
            resp = httpx.post(url, headers=headers, files=files, data=data, timeout=300)

        resp.raise_for_status()
        result = resp.json()

        # 解析 OpenAI 兼容格式的响应
        segments = []
        for seg in result.get("segments", []):
            segments.append(Segment(
                start=round(seg["start"], 2),
                end=round(seg["end"], 2),
                text=seg["text"].strip(),
            ))

        full_text = result.get("text", "").strip()
        duration = result.get("duration", 0.0)

        return Transcript(
            text=full_text,
            segments=segments,
            language=result.get("language", self.language),
            duration=duration,
        )

    def _get_endpoint(self) -> tuple[str, dict[str, str]]:
        """获取 API 端点和请求头"""
        endpoint_map = {
            "groq": "https://api.groq.com/openai/v1/audio/transcriptions",
            "openai": "https://api.openai.com/v1/audio/transcriptions",
            "deepseek": "https://api.deepseek.com/v1/audio/transcriptions",
        }
        url = endpoint_map.get(self.provider)
        if not url:
            raise ValueError(f"不支持的 API 服务商: {self.provider}")

        headers = {"Authorization": f"Bearer {self.api_key}"}
        return url, headers

    def _get_cache_path(self, audio_path: str) -> str:
        """生成缓存文件路径"""
        cache_dir = load_config()["data"]["cache"]
        basename = Path(audio_path).stem
        return os.path.join(cache_dir, f"{basename}_transcript.json")

    def _save_cache(self, path: str, transcript: Transcript):
        """保存转写结果到缓存"""
        data = {
            "text": transcript.text,
            "language": transcript.language,
            "duration": transcript.duration,
            "segments": [
                {"start": s.start, "end": s.end, "text": s.text}
                for s in transcript.segments
            ],
        }
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        logger.debug("转写结果已缓存: %s", path)

    def _load_cache(self, path: str) -> Transcript:
        """从缓存加载转写结果"""
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        segments = [
            Segment(start=s["start"], end=s["end"], text=s["text"])
            for s in data.get("segments", [])
        ]

        return Transcript(
            text=data.get("text", ""),
            segments=segments,
            language=data.get("language", "zh"),
            duration=data.get("duration", 0.0),
        )
