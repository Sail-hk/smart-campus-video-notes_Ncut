"""配置加载模块"""

import os
import yaml


_CONFIG = None
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def _merge_config(base: dict, override: dict) -> dict:
    """递归合并本机覆盖配置，不修改调用方传入的字典。"""
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_config(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_config(config_path: str = None) -> dict:
    """加载配置文件，全局单例"""
    global _CONFIG
    if _CONFIG is not None:
        return _CONFIG

    use_local_override = config_path is None
    if config_path is None:
        config_path = os.path.join(_PROJECT_ROOT, "config.yaml")

    try:
        with open(config_path, "r", encoding="utf-8") as f:
            loaded = yaml.safe_load(f)
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"未找到配置文件：{config_path}") from exc
    except yaml.YAMLError as exc:
        raise ValueError(f"配置文件 YAML 格式错误：{config_path}") from exc

    if not isinstance(loaded, dict):
        raise ValueError(f"配置文件内容为空或格式不正确：{config_path}")

    if use_local_override:
        local_path = os.path.join(_PROJECT_ROOT, "config.local.yaml")
        if os.path.exists(local_path):
            try:
                with open(local_path, "r", encoding="utf-8") as f:
                    local_config = yaml.safe_load(f)
            except (OSError, yaml.YAMLError) as exc:
                raise ValueError(f"本机覆盖配置读取失败：{local_path}") from exc
            if not isinstance(local_config, dict):
                raise ValueError(f"本机覆盖配置格式不正确：{local_path}")
            loaded = _merge_config(loaded, local_config)

    required_sections = ("auth", "output", "asr", "llm", "data", "logging")
    missing = [section for section in required_sections if not isinstance(loaded.get(section), dict)]
    if missing:
        raise ValueError("配置文件缺少有效配置段：" + ", ".join(missing))

    _CONFIG = loaded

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
