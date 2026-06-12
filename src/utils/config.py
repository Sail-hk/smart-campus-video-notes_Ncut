"""配置加载模块"""

import os
import yaml


_CONFIG = None
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def load_config(config_path: str = None) -> dict:
    """加载配置文件，全局单例"""
    global _CONFIG
    if _CONFIG is not None:
        return _CONFIG

    if config_path is None:
        config_path = os.path.join(_PROJECT_ROOT, "config.yaml")

    with open(config_path, "r", encoding="utf-8") as f:
        _CONFIG = yaml.safe_load(f)

    # 将相对路径转为绝对路径
    for key in ("markdown", "docx"):
        path = _CONFIG["output"][key]
        if not os.path.isabs(path):
            _CONFIG["output"][key] = os.path.join(_PROJECT_ROOT, path)

    for key in ("cache", "videos", "state"):
        path = _CONFIG["data"][key]
        if not os.path.isabs(path):
            _CONFIG["data"][key] = os.path.join(_PROJECT_ROOT, path)

    log_file = _CONFIG["logging"]["file"]
    if not os.path.isabs(log_file):
        _CONFIG["logging"]["file"] = os.path.join(_PROJECT_ROOT, log_file)

    # 确保输出目录存在
    for d in (
        _CONFIG["output"]["markdown"],
        _CONFIG["output"]["docx"],
        _CONFIG["data"]["cache"],
        _CONFIG["data"]["videos"],
    ):
        os.makedirs(d, exist_ok=True)

    return _CONFIG


def get(key: str, default=None):
    """便捷取值，支持点号分隔的嵌套 key，如 'asr.model'"""
    cfg = load_config()
    for part in key.split("."):
        if isinstance(cfg, dict):
            cfg = cfg.get(part, default)
        else:
            return default
    return cfg
