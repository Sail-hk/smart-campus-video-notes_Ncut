"""允许通过 python -m src 运行主程序，并先检查 Python 依赖。"""

from importlib.util import find_spec
import sys


def main() -> int:
    required = {
        "yaml": "PyYAML",
        "rich": "rich",
        "playwright": "playwright",
        "httpx": "httpx",
        "bs4": "beautifulsoup4",
        "docx": "python-docx",
        "jinja2": "Jinja2",
        "markdown": "Markdown",
        "websocket": "websocket-client",
    }
    missing = []
    for module_name, package_name in required.items():
        try:
            if find_spec(module_name) is None:
                missing.append(package_name)
        except (ImportError, ModuleNotFoundError, ValueError):
            missing.append(package_name)

    if missing:
        print("缺少 Python 依赖：" + ", ".join(missing))
        print("请在项目目录运行：python -m pip install -r requirements.txt")
        return 1

    from src.main import main as run

    return run()


if __name__ == "__main__":
    sys.exit(main())
