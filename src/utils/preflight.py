"""启动前检查运行环境和当前配置。"""

import importlib.util
import os
import shutil
import sys


REQUIRED_MODULES = (
    ("yaml", "PyYAML"),
    ("rich", "rich"),
    ("playwright", "playwright"),
    ("httpx", "httpx"),
    ("bs4", "beautifulsoup4"),
    ("docx", "python-docx"),
    ("jinja2", "Jinja2"),
    ("markdown", "Markdown"),
    ("websocket", "websocket-client"),
)

LLM_ENV_VARS = {
    "groq": "GROQ_API_KEY",
    "openai": "OPENAI_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
}


def check_python_dependencies() -> list[str]:
    missing = []
    for module_name, package_name in REQUIRED_MODULES:
        try:
            available = importlib.util.find_spec(module_name) is not None
        except (ImportError, ModuleNotFoundError, ValueError):
            available = False
        if not available:
            missing.append(package_name)
    return missing


def _playwright_browser_installed() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            return os.path.exists(playwright.chromium.executable_path)
    except Exception:
        return False


def _config_credential_present(configured_value: str, env_names: tuple[str, ...]) -> bool:
    return bool(configured_value or any(os.environ.get(name) for name in env_names))


def check_environment(cfg: dict, mode: str = "normal") -> tuple[list[tuple[str, bool, str]], list[str]]:
    checks = []
    warnings = []

    checks.append(("Python 3.10+", sys.version_info >= (3, 10), sys.version.split()[0]))
    if mode == "normal":
        ffmpeg_ok = shutil.which("ffmpeg") is not None
        checks.append(("ffmpeg", ffmpeg_ok, "已加入 PATH" if ffmpeg_ok else "未找到"))
        ffprobe_ok = shutil.which("ffprobe") is not None
        checks.append(("ffprobe", ffprobe_ok, "已加入 PATH" if ffprobe_ok else "未找到（时长检测不可用）"))

        browser_ok = _playwright_browser_installed()
        checks.append((
            "Playwright Chromium",
            browser_ok,
            "已安装" if browser_ok else "未安装或无法启动",
        ))

        auth_url = cfg.get("auth", {}).get("url", "")
        checks.append(("智慧校园平台地址", bool(auth_url), "已配置" if auth_url else "配置缺失"))

    asr_cfg = cfg.get("asr", {})
    backend = str(asr_cfg.get("backend", "xfyun") or "").lower()
    if mode == "reformat":
        asr_ok = True
        asr_label = "ASR 后端"
    elif backend == "xfyun":
        asr_ok = all((
            _config_credential_present(asr_cfg.get("xfyun_app_id", ""), ("XFYUN_APP_ID",)),
            _config_credential_present(asr_cfg.get("xfyun_api_key", ""), ("XFYUN_API_KEY",)),
            _config_credential_present(asr_cfg.get("xfyun_api_secret", ""), ("XFYUN_API_SECRET",)),
        ))
        asr_label = "讯飞 ASR 凭证"
    elif backend == "api":
        provider = str(asr_cfg.get("api_provider", "groq") or "").lower()
        env_name = {"groq": "GROQ_API_KEY", "openai": "OPENAI_API_KEY", "deepseek": "DEEPSEEK_API_KEY"}.get(provider)
        if not env_name:
            checks.append(("ASR API 服务商", False, f"不支持：{provider}"))
        asr_ok = _config_credential_present(asr_cfg.get("api_key", ""), (env_name,) if env_name else ())
        asr_label = f"{provider} ASR API Key"
    elif backend == "local":
        try:
            local_asr_ok = importlib.util.find_spec("faster_whisper") is not None
        except (ImportError, ModuleNotFoundError, ValueError):
            local_asr_ok = False
        checks.append(("本地 faster-whisper", local_asr_ok, "已安装" if local_asr_ok else "未安装"))
        model = asr_cfg.get("model", "")
        model_ok = bool(model)
        if model_ok and os.path.isabs(model):
            model_ok = os.path.exists(model)
        checks.append(("本地 ASR 模型", model_ok, "已配置" if model_ok else "未配置或路径不存在"))
        asr_ok = local_asr_ok and model_ok
        asr_label = "本地 ASR 模型"
    else:
        asr_ok = False
        asr_label = f"未知 ASR 后端：{backend}"
        checks.append(("ASR 后端配置", False, asr_label))

    if mode == "normal" and not asr_ok:
        warnings.append(f"{asr_label}未就绪；如果视频没有平台字幕，ASR 转写将无法完成。")

    llm_cfg = cfg.get("llm", {})
    if mode == "reformat" or (mode == "normal" and llm_cfg.get("enabled", False)):
        provider = str(llm_cfg.get("provider", "deepseek") or "").lower()
        env_name = LLM_ENV_VARS.get(provider)
        llm_ok = _config_credential_present(
            llm_cfg.get("api_key", ""),
            (env_name,) if env_name else (),
        )
        if mode == "reformat":
            checks.append(("LLM API Key", llm_ok, "已配置" if llm_ok else "未配置"))
        elif not llm_ok:
            warnings.append(f"LLM 后端 {provider} 未配置 API Key；笔记将回退到规则整理。")

    return checks, warnings


def print_preflight(cfg: dict, mode: str = "normal") -> bool:
    print("\n启动环境检查")
    print("-" * 50)
    missing_modules = check_python_dependencies()
    if missing_modules:
        print("[缺少] Python 依赖：" + ", ".join(missing_modules))
        print("       请在项目目录运行：python -m pip install -r requirements.txt")

    checks, messages = check_environment(cfg, mode=mode)
    for name, ok, detail in checks:
        marker = "通过" if ok else ("可选" if name == "ffprobe" else "缺少")
        print(f"[{marker}] {name}：{detail}")
    for message in messages:
        print(f"[提示] {message}")

    fatal_checks = [
        name for name, ok, _detail in checks
        if not ok and name != "ffprobe"
    ]
    fatal = bool(missing_modules or fatal_checks)
    if fatal_checks:
        print("[错误] 必需项未就绪：" + ", ".join(fatal_checks))

    if fatal:
        print("\n环境检查未通过，请按上方提示修复后重新运行。")
        return False

    print("环境检查通过。")
    return True
