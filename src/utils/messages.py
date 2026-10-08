"""对用户可见的安全错误摘要。"""

import re


_URL_RE = re.compile(r"https?://[^\s\]\[<>\"']+", re.IGNORECASE)
_SECRET_RE = re.compile(
    r"(?i)\b(api[_-]?key|api[_-]?secret|access[_-]?token|refresh[_-]?token|"
    r"password|token|cookie|authorization)"
    r"([\s:=]+)(?:bearer\s+)?([^\s,;\"']+)"
)


def safe_error_message(error: Exception) -> str:
    message = str(error).strip() or type(error).__name__
    message = _URL_RE.sub("[远程链接]", message)
    message = _SECRET_RE.sub(r"\1\2[已隐藏]", message)
    return message[:300]
