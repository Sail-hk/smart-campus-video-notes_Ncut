"""语音识别模块

根据 config.yaml 中 asr.backend 配置选择识别后端：
- local: 使用本地 faster-whisper 模型（需要 GPU，占显存）
- api:   使用云端 API（免费额度，无需 GPU）
"""

from src.utils.config import load_config
from src.utils.logger import get_logger

logger = get_logger("asr")


def create_transcriber():
    """工厂函数：根据配置创建对应的识别器实例

    Returns:
        WhisperTranscriber / ApiTranscriber / XFYunTranscriber 实例
    """
    cfg = load_config()["asr"]
    backend = cfg.get("backend", "local")

    if backend == "xfyun":
        from src.asr.xfyun_transcriber import XFYunTranscriber
        logger.info("使用讯飞语音识别后端")
        return XFYunTranscriber()
    elif backend == "api":
        from src.asr.api_transcriber import ApiTranscriber
        logger.info("使用云端 API 识别后端: %s", cfg.get("api_provider", "groq"))
        return ApiTranscriber()
    else:
        from src.asr.transcriber import WhisperTranscriber
        logger.info("使用本地 Whisper 模型识别后端")
        return WhisperTranscriber()
