"""平台登录认证模块

扫码登录：打开可见浏览器窗口，等待用户扫码，
登录成功后保存浏览器状态，后续可自动恢复。
"""

import os
import time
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


class Authenticator:
    """智慧校园平台登录器（扫码登录）"""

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
            logger.warning("加载浏览器状态失败: %s", e)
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
        2. 缓存失效则打开浏览器，等待用户扫码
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
                    logger.info("使用缓存登录状态成功，无需扫码")
                    return ctx
                else:
                    logger.info("缓存状态已失效，需要重新扫码登录")
                    ctx.close()
                    self._clear_state()
            else:
                logger.info("无缓存状态，需要扫码登录")

        # 执行扫码登录
        logger.info("正在打开浏览器，请准备扫码登录...")
        ctx = self._browser.new_context()
        page = ctx.new_page()

        try:
            self._do_qr_login(page)
            self._save_state(ctx)
            # 关闭登录用的页面，避免后续操作受干扰
            page.close()
            logger.info("登录成功！浏览器状态已保存")
            return ctx
        except Exception:
            page.close()
            ctx.close()
            raise

    def _do_qr_login(self, page: Page):
        """扫码登录流程"""
        # 打开平台首页
        page.goto(self.base_url, wait_until="networkidle", timeout=30000)
        initial_url = page.url
        logger.debug("初始页面 URL: %s", initial_url)

        # 点击登录按钮（如果需要）
        login_triggers = page.locator(
            'a:has-text("登录"), button:has-text("登录"), '
            '[class*="login"], [class*="Login"]'
        )
        if login_triggers.count() > 0:
            logger.debug("找到登录按钮，点击中...")
            login_triggers.first.click()
            page.wait_for_timeout(2000)
            logger.debug("点击后 URL: %s", page.url)

        print("\n" + "=" * 50)
        print("  请用手机扫描浏览器中的二维码登录")
        print("  扫码完成后按回车确认登录")
        print("=" * 50)

        # 记录初始 cookies 用于对比
        initial_cookies = {c["name"] for c in page.context.cookies()}
        logger.debug("初始 cookies: %d 个", len(initial_cookies))

        # 在主线程中轮询检测登录状态（避免 greenlet 线程切换错误）
        import msvcrt

        check_count = 0
        start = time.time()

        while time.time() - start < QR_TIMEOUT:
            # 检查用户是否按了回车（非阻塞）
            if msvcrt.kbhit() and msvcrt.getch() == b'\r':
                print("\n  [OK] 用户确认登录，刷新页面检查...")
                try:
                    page.reload(wait_until="networkidle", timeout=10000)
                    if self._check_logged_in(page):
                        logger.info("[QR] 刷新后检测到登录成功！")
                        # 等待 cookies 完全设置
                        time.sleep(2)
                        return
                    else:
                        print("  [提示] 页面刷新后仍未检测到登录状态，但将继续执行...")
                        return
                except Exception as e:
                    logger.debug("刷新页面失败: %s", e)
                    return

            # 自动检测登录状态（仅检查，不刷新页面，避免打断扫码）
            try:
                if self._check_logged_in(page):
                    logger.info("[QR] 检测到登录成功！")
                    time.sleep(2)
                    return
            except Exception as e:
                logger.debug("检查登录状态时出错: %s", e)

            check_count += 1
            if check_count % 10 == 0:
                logger.debug("[QR] 第 %d 次检查，当前 URL: %s", check_count, page.url)

            time.sleep(2)

        raise TimeoutError(f"扫码登录超时（{QR_TIMEOUT}秒），请重试")

    def _verify_login(self, ctx: BrowserContext) -> bool:
        """验证已有的登录状态是否仍然有效"""
        page = ctx.new_page()
        try:
            logger.debug("正在验证登录状态: %s", self.base_url)
            # 使用 domcontentloaded 而不是 networkidle，更快更稳定
            page.goto(self.base_url, wait_until="domcontentloaded", timeout=30000)
            # 等待页面稳定
            page.wait_for_timeout(2000)

            # 检查页面标题和 URL
            logger.debug("页面标题: %s", page.title())
            logger.debug("当前 URL: %s", page.url)

            is_logged_in = self._check_logged_in(page)
            logger.debug("登录状态验证结果: %s", "已登录" if is_logged_in else "未登录")
            return is_logged_in
        except Exception as e:
            logger.warning("验证登录状态时出错: %s", e)
            # 出错时不立即判定为无效，可能是网络波动
            # 尝试检查 URL 是否已经跳转到用户空间
            try:
                current_url = page.url.lower()
                if '/userspace' in current_url or '/coursecenter' in current_url:
                    logger.debug("虽然出错，但 URL 包含用户空间路径，认为已登录")
                    return True
            except Exception:
                pass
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
        # 1. 检查 URL 是否变化（登录后可能跳转到用户空间）
        current_url = page.url.lower()
        logger.debug("当前 URL: %s", current_url)
        if '/userspace' in current_url or '/coursecenter' in current_url:
            logger.debug("URL 包含用户空间路径，已登录")
            return True

        # 2. 检查用户名元素（最直接的已登录标识）
        try:
            user_name = page.locator('#user_name, .user-name, [id*="user_name"]')
            if user_name.count() > 0:
                text = user_name.first.text_content()
                if text and text.strip():
                    logger.debug("检测到用户名: %s，已登录", text.strip())
                    return True
        except Exception as e:
            logger.debug("检查用户名元素失败: %s", e)

        # 3. 检查"退出"按钮是否可见（可靠的已登录标识）
        try:
            quit_btn = page.locator('.quit_item, a:has-text("退出"), a:has-text("注销")')
            if quit_btn.count() > 0 and quit_btn.first.is_visible():
                logger.debug("检测到退出按钮，已登录")
                return True
        except Exception as e:
            logger.debug("检查退出按钮失败: %s", e)

        # 4. 检查"个人中心"是否可见
        try:
            user_center = page.locator('#self_space_wrap, a:has-text("个人中心")')
            if user_center.count() > 0 and user_center.first.is_visible():
                logger.debug("检测到个人中心，已登录")
                return True
        except Exception as e:
            logger.debug("检查个人中心失败: %s", e)

        # 5. 检查 login_area 元素是否隐藏（登录后该区域隐藏）
        try:
            login_area = page.locator('.login_area, [class*="login_area"]')
            if login_area.count() > 0:
                is_visible = login_area.first.is_visible()
                if is_visible:
                    logger.debug("login_area 可见，未登录")
                    return False
                else:
                    logger.debug("login_area 已隐藏，可能已登录")
                    return True  # login_area 隐藏通常表示已登录
        except Exception as e:
            logger.debug("检查 login_area 失败: %s", e)

        # 6. 检查页面是否有"登录"按钮可见（未登录标志）
        try:
            login_btn = page.locator('.login_area a, a:has-text("登录")')
            if login_btn.count() > 0 and login_btn.first.is_visible():
                logger.debug("检测到登录按钮可见，未登录")
                return False
        except Exception as e:
            logger.debug("检查登录按钮失败: %s", e)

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
