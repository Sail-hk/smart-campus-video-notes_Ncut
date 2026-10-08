"""平台登录认证模块：扫码或学校统一身份认证。"""

import os
import sys
import time
from urllib.parse import parse_qs, urlsplit
from playwright.sync_api import sync_playwright, Browser, BrowserContext, Page

from src.utils.config import load_config
from src.utils.logger import get_logger

logger = get_logger("scraper.auth")

# 浏览器状态存储路径
_STATE_FILE = os.path.join(
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")),
    "data",
    "browser_state.json",
)

# 扫码等待超时（秒）
QR_TIMEOUT = 180
IDENTITY_TIMEOUT = 300


class Authenticator:
    """智慧课堂平台登录器。"""

    def __init__(self):
        cfg = load_config()
        self.base_url = cfg["auth"]["url"].rstrip("/")
        self._pw = None
        self._browser: Browser | None = None

    def _ensure_playwright(self):
        """懒加载 Playwright（非 headless，显示浏览器窗口）"""
        if self._pw is None:
            self._pw = sync_playwright().start()
            self._browser = self._pw.chromium.launch(headless=False)

    def _load_state(self) -> BrowserContext | None:
        """尝试从本地状态恢复登录"""
        if not os.path.exists(_STATE_FILE):
            logger.debug("状态文件不存在: %s", _STATE_FILE)
            return None
        try:
            context = self._browser.new_context(storage_state=_STATE_FILE)
            logger.debug("已加载本地浏览器状态")
            return context
        except Exception as e:
            logger.warning("加载浏览器状态失败（%s）", type(e).__name__)
            return None

    def _save_state(self, context: BrowserContext):
        """保存浏览器登录状态（cookies 等）"""
        os.makedirs(os.path.dirname(_STATE_FILE), exist_ok=True)
        context.storage_state(path=_STATE_FILE)
        # 记录保存的 cookies 数量，用于调试
        cookies = context.cookies()
        logger.info("浏览器状态已保存到 %s (cookies: %d 个)", _STATE_FILE, len(cookies))

    def _clear_state(self):
        """清除本地缓存的浏览器状态"""
        if os.path.exists(_STATE_FILE):
            try:
                os.remove(_STATE_FILE)
                logger.debug("已删除缓存状态文件: %s", _STATE_FILE)
            except Exception as e:
                logger.debug("删除缓存状态文件失败: %s", e)

    def login(self, force: bool = False) -> BrowserContext:
        """登录平台，返回已认证的 BrowserContext

        流程：
        1. 尝试用本地缓存状态恢复登录
        2. 缓存失效则让用户选择扫码或学校统一身份认证
        3. 登录成功后保存状态

        Args:
            force: 强制重新登录，忽略本地缓存状态

        Returns:
            已登录的 BrowserContext
        """
        self._ensure_playwright()

        # 尝试恢复已有登录状态
        if not force:
            ctx = self._load_state()
            if ctx:
                if self._verify_login(ctx):
                    logger.info("使用缓存登录状态成功，无需重新登录")
                    return ctx
                else:
                    logger.info("缓存状态已失效，需要重新登录")
                    ctx.close()
                    self._clear_state()
            else:
                logger.info("无缓存状态，需要登录")

        method = self._choose_login_method()
        logger.info("正在打开浏览器，请完成%s...", "扫码登录" if method == "qr" else "学校统一身份认证")
        ctx = self._browser.new_context()

        try:
            page = ctx.new_page()
            if method == "qr":
                self._do_qr_login(page)
            else:
                self._do_identity_login(page)
            if not self._verify_login(ctx):
                raise RuntimeError("认证后未能确认智慧课堂登录成功，请检查浏览器中的状态后重试。")
            self._save_state(ctx)
            # 同一认证流程可能打开新标签，统一关闭以免留下学校认证页面。
            for login_page in ctx.pages:
                if not login_page.is_closed():
                    login_page.close()
            logger.info("登录成功！浏览器状态已保存")
            return ctx
        except Exception:
            ctx.close()
            raise

    @staticmethod
    def _choose_login_method() -> str:
        """只在需要登录时显示选择菜单。"""
        print("\n请选择登录方式：\n  1. 扫码登录\n  2. 学校统一身份认证登录")
        while True:
            try:
                choice = input("请输入 1 或 2 > ").strip()
            except EOFError as exc:
                raise RuntimeError("无法读取登录方式。请在交互式终端中运行程序。") from exc
            if choice in ("1", "2"):
                return "qr" if choice == "1" else "identity"
            print("输入无效，请输入 1 或 2。")

    def _is_platform_page(self, page: Page) -> bool:
        """仅信任配置的平台域名，避免将学校 SSO 页面误判为平台登录。"""
        return urlsplit(page.url).hostname == urlsplit(self.base_url).hostname

    def _do_identity_login(self, page: Page):
        """通过智慧课堂自身的入口跳转官方 SSO，用户在浏览器中自行认证。"""
        page.goto(f"{self.base_url}/Login.aspx", wait_until="domcontentloaded", timeout=30000)

        entry = None
        links = page.get_by_role("link", name="统一身份认证入口")
        for index in range(links.count()):
            candidate = links.nth(index)
            if candidate.is_visible():
                entry = candidate
                break
        if entry is None:
            raise RuntimeError("智慧课堂登录页未找到统一身份认证入口，页面可能已变更；可重新运行并选择扫码登录。")

        # 只点击平台页面提供的官方地址，并确认它会返回当前智慧课堂站点。
        href = entry.get_attribute("href") or ""
        target = urlsplit(href)
        service = parse_qs(target.query).get("service", [""])[0]
        platform_host = urlsplit(self.base_url).hostname
        callback = urlsplit(service)
        if (platform_host != "ncut.smartclass.cn" or target.scheme != "https"
                or target.hostname != "sso.ncut.edu.cn"
                or callback.scheme != "https" or callback.hostname != platform_host):
            raise RuntimeError("统一身份认证入口地址不符合预期，已停止跳转。请检查平台页面。")

        entry.click(no_wait_after=True, timeout=10000)
        print("\n请在打开的北方工业大学统一身份认证页面自行完成登录。")
        print("程序不会读取或保存学校账号密码；认证完成后会自动继续。")
        print("若学校页面无法访问，请检查校园网或学校 VPN。")

        start = time.monotonic()
        last_verification = start
        while time.monotonic() - start < IDENTITY_TIMEOUT:
            # SSO 可能在当前标签或新标签中完成；两者共享同一浏览器上下文。
            platform_login_seen = False
            for current in page.context.pages:
                if current.is_closed() or not self._is_platform_page(current):
                    continue
                if self._check_logged_in(current):
                    platform_login_seen = True
            # 新标签可能回跳后自动关闭，因此定期新开页面检查共享的平台会话。
            if platform_login_seen or time.monotonic() - last_verification >= 8:
                last_verification = time.monotonic()
                if self._verify_login(page.context):
                    return
            time.sleep(2)

        raise TimeoutError(
            f"统一身份认证等待超过 {IDENTITY_TIMEOUT} 秒。请确认已完成学校认证并返回智慧课堂，"
            "检查校园网或学校 VPN 后重试。"
        )

    def _do_qr_login(self, page: Page):
        """扫码登录流程"""
        page.goto(f"{self.base_url}/Login.aspx", wait_until="domcontentloaded", timeout=30000)
        qr_tab = page.get_by_text("扫码登录", exact=True)
        if qr_tab.count() == 0:
            raise RuntimeError("智慧课堂登录页未找到扫码登录入口，页面可能已变更。")
        qr_tab.first.click(timeout=10000)

        print("\n" + "=" * 50)
        print("  请用手机扫描浏览器中的二维码登录")
        print("  登录成功后程序会自动继续；若没有反应，可按回车刷新检查")
        print("=" * 50)

        check_count = 0
        start = time.time()

        while time.time() - start < QR_TIMEOUT:
            if self._enter_pressed():
                print("\n  正在刷新并检查登录状态...")
                try:
                    page.reload(wait_until="domcontentloaded", timeout=10000)
                    if self._check_logged_in(page):
                        logger.info("[QR] 刷新后检测到登录成功")
                        time.sleep(2)
                        return
                    print("  暂未检测到登录，请在手机上完成授权，程序会继续等待")
                except Exception as e:
                    logger.debug("刷新检查失败（%s）", type(e).__name__)

            try:
                if self._check_logged_in(page):
                    logger.info("[QR] 检测到登录成功！")
                    time.sleep(2)
                    return
            except Exception as e:
                logger.debug("检查登录状态时出错（%s）", type(e).__name__)

            check_count += 1
            if check_count % 10 == 0:
                logger.debug("[QR] 已检查 %d 次，仍在等待登录", check_count)

            time.sleep(2)

        raise TimeoutError(
            f"扫码登录等待超过 {QR_TIMEOUT} 秒。请确认手机已完成授权，然后重新运行并再次扫码。"
        )

    @staticmethod
    def _enter_pressed() -> bool:
        """跨平台地检测终端中的回车键，不阻塞扫码状态轮询。"""
        try:
            if os.name == "nt":
                import msvcrt

                return msvcrt.kbhit() and msvcrt.getwch() in ("\r", "\n")

            import select

            ready, _, _ = select.select([sys.stdin], [], [], 0)
            return bool(ready and sys.stdin.readline())
        except (OSError, ValueError):
            return False

    def _verify_login(self, ctx: BrowserContext) -> bool:
        """验证已有的登录状态是否仍然有效"""
        page = ctx.new_page()
        try:
            logger.debug("正在验证已保存的登录状态")
            # 使用 domcontentloaded 而不是 networkidle，更快更稳定
            page.goto(self.base_url, wait_until="domcontentloaded", timeout=30000)
            # 等待页面稳定
            page.wait_for_timeout(2000)

            # 检查页面标题和 URL
            logger.debug("页面标题: %s", page.title())

            is_logged_in = self._check_logged_in(page)
            logger.debug("登录状态验证结果: %s", "已登录" if is_logged_in else "未登录")
            return is_logged_in
        except Exception as e:
            logger.warning("验证登录状态时出错（%s）", type(e).__name__)
            return False
        finally:
            page.close()

    def _check_logged_in(self, page: Page) -> bool:
        """检查页面是否处于登录状态

        策略：
        1. 检查 URL 是否已跳转到用户空间
        2. 检查用户名元素 #user_name 是否存在且有内容
        3. 检查"退出"按钮是否可见
        4. 检查"个人中心"是否可见
        5. 检查 login_area 元素是否隐藏
        6. 检查页面是否有"登录"按钮可见
        """
        if not self._is_platform_page(page):
            return False

        # 1. 检查 URL 是否变化（登录后可能跳转到用户空间）
        current_url = page.url.lower()
        if '/userspace' in current_url or '/coursecenter' in current_url:
            logger.debug("URL 包含用户空间路径，已登录")
            return True

        # 2. 检查用户名元素（最直接的已登录标识）
        try:
            user_name = page.locator('#user_name, .user-name, [id*="user_name"]')
            if user_name.count() > 0:
                text = user_name.first.text_content()
                if text and text.strip():
                    logger.debug("检测到用户标识，已登录")
                    return True
        except Exception as e:
            logger.debug("检查用户标识失败（%s）", type(e).__name__)

        # 3. 检查"退出"按钮是否可见（可靠的已登录标识）
        try:
            quit_btn = page.locator('.quit_item, a:has-text("退出"), a:has-text("注销")')
            if quit_btn.count() > 0 and quit_btn.first.is_visible():
                logger.debug("检测到退出按钮，已登录")
                return True
        except Exception as e:
            logger.debug("检查退出按钮失败（%s）", type(e).__name__)

        # 4. 检查"个人中心"是否可见
        try:
            user_center = page.locator('#self_space_wrap, a:has-text("个人中心")')
            if user_center.count() > 0 and user_center.first.is_visible():
                logger.debug("检测到个人中心，已登录")
                return True
        except Exception as e:
            logger.debug("检查个人中心失败（%s）", type(e).__name__)

        # 5. 检查 login_area 元素是否隐藏（登录后该区域隐藏）
        try:
            login_area = page.locator('.login_area, [class*="login_area"]')
            if login_area.count() > 0:
                is_visible = login_area.first.is_visible()
                if is_visible:
                    logger.debug("login_area 可见，未登录")
                    return False
                else:
                    # 隐藏登录区域也可能只是尚未打开的登录弹窗，不能单独作为登录成功证据。
                    logger.debug("login_area 已隐藏，继续检查其他登录状态标识")
        except Exception as e:
            logger.debug("检查登录区域失败（%s）", type(e).__name__)

        # 6. 检查页面是否有"登录"按钮可见（未登录标志）
        try:
            login_btn = page.locator('.login_area a, a:has-text("登录")')
            if login_btn.count() > 0 and login_btn.first.is_visible():
                logger.debug("检测到登录按钮可见，未登录")
                return False
        except Exception as e:
            logger.debug("检查登录按钮失败（%s）", type(e).__name__)

        # 7. 默认认为未登录
        logger.debug("未检测到明确的登录状态，默认未登录")
        return False

    def close(self):
        """清理资源"""
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()


def get_authenticated_context(force: bool = False) -> BrowserContext:
    """便捷函数：获取已登录的浏览器上下文"""
    auth = Authenticator()
    return auth.login(force=force)
