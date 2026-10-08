"""处理状态文件的安全读写。"""

import json
import os
import tempfile


class StateFileError(ValueError):
    """状态文件存在但无法安全读取。"""


def is_successful_entry(entry) -> bool:
    """只有状态成功且所有导出文件仍存在时才跳过该视频。"""
    if not isinstance(entry, dict) or entry.get("status") != "ok":
        return False
    files = entry.get("files")
    return isinstance(files, list) and bool(files) and all(
        isinstance(path, str) and os.path.isfile(path) for path in files
    )


def load_state(state_path: str) -> dict:
    if not os.path.exists(state_path):
        return {"processed": {}}

    try:
        with open(state_path, "r", encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StateFileError(
            f"状态文件无法读取：{state_path}。原文件已保留，请先备份后再修复。"
        ) from exc

    if not isinstance(state, dict) or not isinstance(state.get("processed", {}), dict):
        raise StateFileError(
            f"状态文件格式不正确：{state_path}。原文件已保留，请先备份后再修复。"
        )

    state.setdefault("processed", {})
    return state


def save_state(state_path: str, state: dict) -> None:
    directory = os.path.dirname(os.path.abspath(state_path))
    os.makedirs(directory, exist_ok=True)
    temp_path = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=directory,
            prefix=".state-",
            suffix=".tmp",
            delete=False,
        ) as f:
            temp_path = f.name
            json.dump(state, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())

        os.replace(temp_path, state_path)
    except OSError:
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
        raise
