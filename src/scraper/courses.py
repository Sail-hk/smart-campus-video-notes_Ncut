"""课程列表获取模块

通过拦截页面自身的 API 请求获取课程和视频数据。
不硬编码 API 路径，适配不同学校的平台。
"""

import re
import json
from dataclasses import dataclass, field
from playwright.sync_api import BrowserContext, Page

from src.utils.config import load_config
from src.utils.logger import get_logger

logger = get_logger("scraper.courses")


@dataclass
class Course:
    """课程信息"""
    course_id: str          # 课程唯一标识
    title: str              # 课程名称
    teacher: str = ""       # 教师姓名
    video_count: int = 0    # 视频数量
    extra: dict = field(default_factory=dict)  # 其他字段


@dataclass
class Video:
    """单个视频信息"""
    video_id: str           # 视频唯一标识
    title: str              # 视频标题
    course_id: str          # 所属课程
    teacher: str = ""       # 教师
    classroom: str = ""     # 教室
    start_time: str = ""    # 录制时间
    duration: int = 0       # 时长（秒）
    has_captions: bool = False  # 是否有字幕
    detail_url: str = ""    # 视频播放页 URL
    extra: dict = field(default_factory=dict)


class CourseExplorer:
    """课程浏览器（通用，不依赖固定 API 路径）"""

    def __init__(self, ctx: BrowserContext):
        self.ctx = ctx
        self.base_url = load_config()["auth"]["url"].rstrip("/")

    def list_courses(self, keyword: str = "") -> list[Course]:
        """获取当前学期的课程列表

        通过打开 CourseCenter 页面，拦截其 API 响应来获取课程数据。
        """
        page = self.ctx.new_page()
        courses = []

        try:
            # 收集 API 响应
            api_data = []

            def on_response(response):
                url = response.url
                ct = response.headers.get("content-type", "")
                if "json" in ct or "application/json" in ct:
                    try:
                        body = response.json()
                        api_data.append((url, body))
                    except Exception:
                        pass

            page.on("response", on_response)

            # 打开课程中心页面
            logger.info("正在打开课程中心...")
            page.goto(f"{self.base_url}/UserSpace/CourseCenter.aspx",
                      wait_until="networkidle", timeout=30000)
            page.remove_listener("response", on_response)

            # 从收集到的 API 响应中识别课程列表
            courses = self._find_courses_in_apis(api_data, keyword)

            if not courses:
                # 回退：从页面 DOM 解析
                logger.info("API 未找到课程，尝试从页面解析...")
                courses = self._parse_from_dom(page, keyword)

        finally:
            page.close()

        logger.info("获取到 %d 个课程", len(courses))
        return courses

    def _find_courses_in_apis(self, api_data: list, keyword: str) -> list[Course]:
        """从 API 响应中自动识别课程列表数据

        优先选择 URL 包含 'Course' 且数据量最多的响应。
        """
        candidates = []  # (score, url, items)

        for url, body in api_data:
            if not isinstance(body, dict):
                continue

            success = body.get("Success", body.get("success"))
            if success is False:
                continue

            value = body.get("Value", body.get("value", body.get("data")))
            items = self._extract_course_items(value)
            if not items:
                continue

            # 评分：URL 包含 course + 数据量
            score = len(items)
            if "course" in url.lower():
                score += 1000

            candidates.append((score, url, items))
            logger.debug("候选 API: %s (%d条, score=%d)", url[:80], len(items), score)

        if not candidates:
            return []

        # 选最高分
        candidates.sort(key=lambda x: x[0], reverse=True)
        _, best_url, best_items = candidates[0]
        logger.debug("选用 API: %s", best_url[:80])

        courses = []
        for item in best_items:
            course = self._parse_course_item(item)
            if course:
                courses.append(course)

        # 关键词过滤
        if keyword and courses:
            kw = keyword.lower()
            courses = [c for c in courses
                       if kw in c.title.lower() or kw in c.teacher.lower()]

        return courses

    def _extract_course_items(self, value) -> list[dict] | None:
        """从 API 返回值中提取课程数据列表"""
        if isinstance(value, list) and len(value) > 0:
            first = value[0]
            if isinstance(first, dict) and self._looks_like_course(first):
                return value

        if isinstance(value, dict):
            # 常见的分页结构
            for key in ("Data", "data", "Rows", "rows", "List", "list", "Items", "items"):
                items = value.get(key)
                if isinstance(items, list) and len(items) > 0:
                    first = items[0]
                    if isinstance(first, dict) and self._looks_like_course(first):
                        return items

            # total + data 结构
            total = value.get("TotalCount", value.get("total", value.get("Total")))
            if total and total > 0:
                for key in value:
                    if isinstance(value[key], list) and len(value[key]) > 0:
                        if isinstance(value[key][0], dict):
                            return value[key]

        return None

    def _looks_like_course(self, item: dict) -> bool:
        """判断一个数据对象是否像课程数据"""
        keys = set(k.lower() for k in item.keys())
        # 必须包含课程名字段
        has_name = bool(keys & {"coursename", "classname"})
        # 还需要有其他课程相关字段
        has_other = bool(keys & {"courseno", "videototal", "teachername",
                                 "courseid", "teacherguid", "cover", "orgs"})
        return has_name and has_other

    def _parse_course_item(self, item: dict) -> Course | None:
        """解析一个课程数据对象"""
        name = (item.get("CourseName") or item.get("courseName")
                or item.get("Name") or item.get("name")
                or item.get("Title") or item.get("title") or "")

        if not name:
            return None

        course_id = str(
            item.get("CourseID") or item.get("courseId")
            or item.get("ID") or item.get("id")
            or item.get("Guid") or item.get("guid") or name
        )

        teacher = (item.get("TeacherName") or item.get("teacherName")
                   or item.get("Teacher") or item.get("teacher") or "")

        video_count = int(
            item.get("VideoTotal") or item.get("videoTotal")
            or item.get("VideoCount") or item.get("videoCount") or 0
        )

        extra = {k: v for k, v in item.items() if v is not None}

        # 构造课程详情页 URL（Course.aspx）
        speaker_id = item.get("TeacherID") or item.get("UserID") or item.get("UserGuid") or ""
        class_id = item.get("ClassID") or item.get("ClassGuid") or ""
        if course_id and speaker_id:
            extra["course_url"] = (
                f"{self.base_url}/UserSpace/Course.aspx"
                f"?CourseID={course_id}&SpeakerID={speaker_id}&ClassID={class_id}"
            )

        return Course(
            course_id=course_id,
            title=name,
            teacher=teacher,
            video_count=video_count,
            extra=extra,
        )

    def _parse_from_dom(self, page: Page, keyword: str) -> list[Course]:
        """从页面 DOM 解析课程列表（回退方案）"""
        courses = []
        items = page.locator(
            '.course-item, .course-card, [class*="course"] li, .item, .card'
        )

        for i in range(items.count()):
            try:
                el = items.nth(i)
                text = el.inner_text().strip()
                if not text or len(text) > 200:
                    continue

                # 提取链接
                link = el.locator('a[href]').first
                href = ""
                if link.count() > 0:
                    href = link.get_attribute("href") or ""

                if not href or href == "#" or "javascript:" in href:
                    continue

                if not href.startswith("http"):
                    href = f"{self.base_url}{href}"

                # 提取课程名（第一行文本）
                lines = text.split("\n")
                title = lines[0].strip() if lines else text[:30]

                courses.append(Course(
                    course_id=title[:20],
                    title=title,
                    extra={"href": href},
                ))
            except Exception:
                continue

        if keyword:
            kw = keyword.lower()
            courses = [c for c in courses if kw in c.title.lower()]

        return courses

    def get_course_videos(self, course: Course) -> list[Video]:
        """获取课程下的视频列表

        点击课程进入 Course.aspx 页面，拦截 API 响应获取该课程的视频。
        """
        # 优先使用 course_url（从 API 数据构造）
        href = course.extra.get("course_url", "")
        if not href:
            href = course.extra.get("href", "")
        if not href:
            logger.warning("课程 '%s' 没有详情页 URL", course.title)
            return []

        page = self.ctx.new_page()
        videos = []

        try:
            api_data = []

            def on_response(response):
                ct = response.headers.get("content-type", "")
                if "json" in ct:
                    try:
                        api_data.append((response.url, response.json()))
                    except Exception:
                        pass

            page.on("response", on_response)
            logger.info("正在打开课程页面: %s", course.title)
            page.goto(href, wait_until="networkidle", timeout=30000)
            page.remove_listener("response", on_response)

            # 从 API 响应中查找视频列表（传入 page 用于分页）
            videos = self._find_videos_in_apis(api_data, course.course_id, page=page)

            # 回退：从页面 DOM 解析
            if not videos:
                videos = self._parse_videos_from_dom(page, course.course_id)

        finally:
            page.close()

        logger.info("课程 '%s' 获取到 %d 个视频", course.title, len(videos))
        return videos

    def _find_videos_in_apis(self, api_data: list, course_id: str,
                             page: Page = None) -> list[Video]:
        """从 API 响应中自动识别视频列表，支持分页"""
        candidates = []

        for url, body in api_data:
            if not isinstance(body, dict):
                continue

            success = body.get("Success", body.get("success"))
            if success is False:
                continue

            value = body.get("Value", body.get("value", body.get("data")))
            items = self._extract_video_items(value)
            if not items:
                continue

            total = 0
            if isinstance(value, dict):
                total = int(value.get("TotalCount", value.get("total", 0)) or 0)

            score = len(items)
            if "video" in url.lower():
                score += 1000

            candidates.append((score, url, items, total))
            logger.debug("候选视频 API: %s (%d条, total=%d)", url[:80], len(items), total)

        if not candidates:
            return []

        candidates.sort(key=lambda x: x[0], reverse=True)
        _, best_url, best_items, total = candidates[0]

        # 解析第一页
        videos = []
        for item in best_items:
            video = self._parse_video_item(item, course_id)
            if video:
                videos.append(video)

        # 如果有更多页，继续获取
        if total > len(videos) and page:
            page_size = len(best_items)
            total_pages = (total + page_size - 1) // page_size
            logger.debug("需要获取 %d 页 (total=%d, pageSize=%d)", total_pages, total, page_size)

            # 提取 token 和基础 URL
            import re
            token_match = re.search(r'csrkToken=([^&]+)', best_url)
            token = token_match.group(1) if token_match else ""

            # 提取 API 路径和参数
            api_path = best_url.split("?")[0].replace(self.base_url, "")
            # 从原始 URL 中提取除分页外的所有参数
            params = best_url.split("?")[1] if "?" in best_url else ""

            for pn in range(2, total_pages + 1):
                try:
                    # 替换分页参数
                    new_params = re.sub(
                        r'PageNumber=\d+', f'PageNumber={pn}', params
                    )
                    new_params = re.sub(
                        r'PageSize=\d+', f'PageSize={page_size}', new_params
                    )
                    fetch_url = f"{api_path}?{new_params}"

                    result = page.evaluate(f"""
                        async () => {{
                            const resp = await fetch("{fetch_url}");
                            return await resp.json();
                        }}
                    """)

                    if not result.get("Success"):
                        break

                    value = result.get("Value", {})
                    items = value.get("Data", []) if isinstance(value, dict) else []
                    for item in items:
                        video = self._parse_video_item(item, course_id)
                        if video:
                            videos.append(video)

                    if len(videos) >= total:
                        break
                except Exception as e:
                    logger.debug("获取第 %d 页失败: %s", pn, e)
                    break

        return videos

    def _extract_video_items(self, value) -> list[dict] | None:
        """从 API 返回值中提取视频数据列表"""
        if isinstance(value, list) and len(value) > 0:
            first = value[0]
            if isinstance(first, dict) and self._looks_like_video(first):
                return value

        if isinstance(value, dict):
            for key in ("Data", "data", "Rows", "rows", "List", "list"):
                items = value.get(key)
                if isinstance(items, list) and len(items) > 0:
                    if isinstance(items[0], dict) and self._looks_like_video(items[0]):
                        return items

        return None

    def _looks_like_video(self, item: dict) -> bool:
        """判断是否像视频数据"""
        keys = set(k.lower() for k in item.keys())
        # 必须有视频 ID 字段
        has_id = bool(keys & {"videoid", "newid", "scheduleid"})
        # 还需要有视频相关字段
        has_other = bool(keys & {"starttime", "duration", "hascaptions",
                                 "cover", "title", "teachers", "coursename"})
        return has_id and has_other

    def _parse_video_item(self, item: dict, course_id: str) -> Video | None:
        """解析视频数据对象"""
        video_id = str(
            item.get("NewID") or item.get("newId")
            or item.get("VideoID") or item.get("videoId")
            or item.get("ID") or item.get("id")
            or item.get("Guid") or item.get("guid") or ""
        )
        if not video_id:
            return None

        title = (
            item.get("Title") or item.get("title")
            or item.get("Name") or item.get("name")
            or item.get("VideoName") or item.get("videoName") or ""
        )

        teacher = (
            item.get("Teachers") or item.get("teachers")
            or item.get("TeacherName") or item.get("teacherName") or ""
        )

        classroom = (
            item.get("ClassRoomName") or item.get("classRoomName")
            or item.get("Classroom") or item.get("classroom") or ""
        )

        start_time = item.get("StartTime") or item.get("startTime") or ""
        duration = int(item.get("Duration") or item.get("duration") or 0)
        has_captions = bool(item.get("HasCaptions") or item.get("hasCaptions"))

        detail_url = ""
        # 如果有 NewID，构造播放页 URL
        if item.get("NewID") or item.get("newId"):
            detail_url = f"{self.base_url}/PlayPages/Video.aspx?NewID={video_id}"
        # 如果有 Link 字段
        elif item.get("Link") or item.get("link"):
            link = item.get("Link") or item.get("link")
            if not link.startswith("http"):
                link = f"{self.base_url}{link}"
            detail_url = link

        return Video(
            video_id=video_id,
            title=title,
            course_id=course_id,
            teacher=teacher,
            classroom=classroom,
            start_time=start_time,
            duration=duration,
            has_captions=has_captions,
            detail_url=detail_url,
        )

    def _parse_videos_from_dom(self, page: Page, course_id: str) -> list[Video]:
        """从页面 DOM 解析视频列表（回退方案）"""
        videos = []
        links = page.locator('a[href*="Video.aspx"], a[href*="PlayPages"]')

        for i in range(links.count()):
            try:
                el = links.nth(i)
                text = el.inner_text().strip()
                href = el.get_attribute("href") or ""

                if not href or not text:
                    continue
                if not href.startswith("http"):
                    href = f"{self.base_url}{href}"

                match = re.search(r'NewID=([^&]+)', href)
                video_id = match.group(1) if match else text[:20]

                videos.append(Video(
                    video_id=video_id,
                    title=text,
                    course_id=course_id,
                    detail_url=href,
                ))
            except Exception:
                continue

        return videos

    def list_recent_videos(self, limit: int = 20) -> list[Video]:
        """从首页获取最近视频"""
        page = self.ctx.new_page()
        videos = []

        try:
            api_data = []

            def on_response(response):
                ct = response.headers.get("content-type", "")
                if "json" in ct:
                    try:
                        api_data.append((response.url, response.json()))
                    except Exception:
                        pass

            page.on("response", on_response)
            page.goto(self.base_url, wait_until="networkidle", timeout=30000)
            page.remove_listener("response", on_response)

            # 从 API 中找视频列表
            for url, body in api_data:
                if not isinstance(body, dict):
                    continue
                value = body.get("Value", body.get("value"))
                items = self._extract_video_items(value)
                if items:
                    for item in items[:limit]:
                        v = self._parse_video_item(item, "recent")
                        if v:
                            videos.append(v)
                    break

            # 回退：从页面链接
            if not videos:
                links = page.locator('a[href*="PlayPages/Video.aspx"]')
                for i in range(min(links.count(), limit)):
                    try:
                        el = links.nth(i)
                        text = el.inner_text().strip()
                        href = el.get_attribute("href") or ""
                        if not href.startswith("http"):
                            href = f"{self.base_url}{href}"
                        match = re.search(r'NewID=([^&]+)', href)
                        vid = match.group(1) if match else text[:20]
                        videos.append(Video(
                            video_id=vid, title=text,
                            course_id="recent", detail_url=href,
                        ))
                    except Exception:
                        continue

        finally:
            page.close()

        logger.info("获取到 %d 个最近视频", len(videos))
        return videos
