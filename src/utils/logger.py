"""日志工具模块"""

import logging
import os
from rich.logging import RichHandler

from src.utils.config import load_config


_logger = None


def get_logger(name: str = "smartclass") -> logging.Logger:
    """获取全局日志实例"""
    global _logger
    if _logger is not None:
        return _logger.getChild(name)

    cfg = load_config()
    level = getattr(logging, cfg["logging"]["level"].upper(), logging.INFO)
    log_file = cfg["logging"]["file"]

    # 确保日志目录存在
    os.makedirs(os.path.dirname(log_file), exist_ok=True)

    _logger = logging.getLogger("smartclass")
    _logger.setLevel(level)

    # 控制台输出（rich 美化）
    console_handler = RichHandler(
        level=level,
        show_time=True,
        show_path=False,
        markup=True,
    )
    console_handler.setLevel(level)
    _logger.addHandler(console_handler)

    # 文件输出
    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setLevel(level)
    file_fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler.setFormatter(file_fmt)
    _logger.addHandler(file_handler)

    return _logger.getChild(name)
