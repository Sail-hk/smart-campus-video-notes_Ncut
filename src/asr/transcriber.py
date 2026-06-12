"""语音识别模块

使用 faster-whisper 将音频转为文字。
支持中文识别，自动分段，输出带时间戳的文字。
"""

import os
import json
from dataclasses import dataclass, field
from pathlib import Path

from src.utils.config import load_config
from src.utils.logger import get_logger

logger = get_logger("asr.transcriber")


@dataclass
class Segment:
    """识别片段"""
    start: float       # 开始时间（秒）
    end: float         # 结束时间（秒）
    text: str          # 识别文字


@dataclass
class Transcript:
    """完整转写结果"""
    text: str                              # 完整文本
    segments: list[Segment] = field(default_factory=list)  # 分段结果
    language: str = "zh"                   # 识别语言
    duration: float = 0.0                  # 音频时长（秒）


class WhisperTranscriber:
    """Whisper 语音识别器"""

    def __init__(self):
        cfg = load_config()["asr"]
        self.model_name = cfg["model"]
        self.language = cfg["language"]
        self.device = cfg["device"]
        self.compute_type = cfg["compute_type"]
        self._model = None

    def _load_model(self):
        """懒加载 Whisper 模型"""
        if self._model is not None:
            return

        logger.info("正在加载 Whisper 模型: %s（首次加载需要下载，请耐心等待）", self.model_name)

        from faster_whisper import WhisperModel

        # 自动选择设备
        device = self.device
        if device == "auto":
            try:
                import torch
                device = "cuda" if torch.cuda.is_available() else "cpu"
            except ImportError:
                device = "cpu"

        compute_type = self.compute_type
        if device == "cpu" and compute_type == "float16":
            compute_type = "int8"  # CPU 不支持 float16

        self._model = WhisperModel(
            self.model_name,
            device=device,
            compute_type=compute_type,
        )
        logger.info("Whisper 模型加载完成 (device=%s, compute_type=%s)", device, compute_type)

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

        self._load_model()

        logger.info("开始转写音频: %s", audio_path)
        segments_gen, info = self._model.transcribe(
            audio_path,
            language=self.language,
            beam_size=5,
            vad_filter=True,  # 启用 VAD 过滤静音段
            vad_parameters=dict(
                min_silence_duration_ms=500,
            ),
        )

        segments = []
        full_text_parts = []

        for seg in segments_gen:
            segment = Segment(
                start=round(seg.start, 2),
                end=round(seg.end, 2),
                text=seg.text.strip(),
            )
            segments.append(segment)
            full_text_parts.append(seg.text.strip())

            # 实时日志（每 30 秒输出一次进度）
            if len(segments) % 20 == 0:
                logger.info("已转写 %.1f 秒...", seg.end)

        full_text = "\n".join(full_text_parts)

        transcript = Transcript(
            text=full_text,
            segments=segments,
            language=info.language,
            duration=info.duration,
        )

        logger.info(
            "转写完成: %d 个片段, 时长 %.1f 秒, 语言 %s",
            len(segments), info.duration, info.language,
        )

        # 缓存结果
        if cache:
            self._save_cache(cache_path, transcript)

        return transcript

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
                {
                    "start": seg.start,
                    "end": seg.end,
                    "text": seg.text,
                }
                for seg in transcript.segments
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
