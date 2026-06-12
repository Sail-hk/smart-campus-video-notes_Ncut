"""智慧校园视频笔记工具 - 主入口

流程：扫码登录 -> 选择课程 -> 选择视频 -> 生成笔记

使用方式：
    # 默认交互模式
    python -m src.main

    # 只生成 Markdown
    python -m src.main -f md

    # 强制重新登录
    python -m src.main --force-login
"""

import argparse
import json
import os
import sys
import time

from src.utils.config import load_config
from src.utils.logger import get_logger

logger = get_logger("main")


def parse_args():
    parser = argparse.ArgumentParser(description="智慧校园视频笔记工具")
    parser.add_argument("--force-login", action="store_true", help="强制重新登录")
    parser.add_argument("--skip-asr", action="store_true", help="跳过 ASR，使用已有转写")
    parser.add_argument("--reformat", action="store_true",
                        help="用 LLM 重新整理已有转写缓存（无需登录）")
    parser.add_argument("-f", "--format", choices=["md", "docx", "both"], default="both",
                        help="输出格式")
    return parser.parse_args()


def load_state(state_path: str) -> dict:
    if os.path.exists(state_path):
        with open(state_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"processed": {}}


def save_state(state_path: str, state: dict):
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def parse_selection(input_str: str, max_val: int) -> list[int]:
    """解析用户输入的选择范围

    支持: "3" / "1,3,5" / "2-5" / "1,3-5,7" / "all"
    """
    if input_str == "all":
        return list(range(1, max_val + 1))

    result = set()
    for part in input_str.replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            try:
                start, end = part.split("-", 1)
                for n in range(int(start), int(end) + 1):
                    if 1 <= n <= max_val:
                        result.add(n)
            except ValueError:
                continue
        else:
            try:
                n = int(part)
                if 1 <= n <= max_val:
                    result.add(n)
            except ValueError:
                continue
    return sorted(result)


def step_select_course(courses):
    """步骤：让用户选择课程"""
    print("\n" + "=" * 50)
    print("  本学期课程列表")
    print("=" * 50)
    for i, c in enumerate(courses, 1):
        teacher = f"  [{c.teacher}]" if c.teacher else ""
        count = f"  ({c.video_count}个视频)" if c.video_count else ""
        print(f"  {i}. {c.title}{teacher}{count}")
    print("=" * 50)
    print("  输入课程编号选择，多个用逗号分隔")
    print("  例如: 1  或  1,3  或  2-4  或  all")

    while True:
        choice = input("\n请选择课程 > ").strip().lower()
        if not choice:
            continue
        indices = parse_selection(choice, len(courses))
        if indices:
            return [courses[i - 1] for i in indices]
        print("输入无效，请重新输入")


def step_select_videos(videos, course_title):
    """步骤：让用户选择视频"""
    print(f"\n{'=' * 50}")
    print(f"  {course_title}  共 {len(videos)} 个视频")
    print("=" * 50)
    for i, v in enumerate(videos, 1):
        dur = f"  [{v.duration // 60}分钟]" if v.duration else ""
        time_str = ""
        if v.start_time:
            time_str = f"  {v.start_time[:16]}"
        print(f"  {i}. {v.title}{dur}{time_str}")
    print("=" * 50)
    print("  输入视频编号，多个用逗号分隔，all 选全部")

    while True:
        choice = input(f"\n请选择 {course_title} 的视频 > ").strip().lower()
        if not choice:
            continue
        if choice == "all":
            return videos
        indices = parse_selection(choice, len(videos))
        if indices:
            return [videos[i - 1] for i in indices]
        print("输入无效，请重新输入")


def process_video(video, course_name, teacher, ctx, args, cache_dir):
    """处理单个视频：提取字幕/ASR -> 清洗 -> 生成笔记"""
    from src.scraper.downloader import VideoDownloader
    from src.scraper.subtitles import SubtitleExtractor
    from src.asr.extractor import extract_audio
    from src.asr import create_transcriber
    from src.notes.cleaner import clean_transcript
    from src.notes.formatter import format_note
    from src.notes.markdown import export_markdown, export_llm_note
    from src.notes.docx_writer import export_docx

    cfg = load_config()
    result = {"status": "ok", "files": []}

    try:
        # 1. 尝试提取平台字幕
        subtitle_text = SubtitleExtractor(ctx).extract(video)
        if subtitle_text:
            logger.info("[OK] 获取到平台字幕: %s", video.title)

        transcript_text = subtitle_text

        # 2. 没有字幕则获取视频流地址，直接提取音频 + ASR
        if not transcript_text:
            # 获取视频流 URL（不下载视频）
            downloader = VideoDownloader(ctx)
            video_url = downloader.get_video_url(video)

            # 从网络流直接提取音频（不下载视频文件）
            audio_path = extract_audio(video_url)

            if not args.skip_asr:
                transcript = create_transcriber().transcribe(audio_path)
                transcript_text = transcript.text
                logger.info("[OK] ASR 完成: %s (%.0f秒)", video.title, transcript.duration)
            else:
                cache_file = os.path.join(cache_dir, f"{os.path.splitext(os.path.basename(audio_path))[0]}_transcript.json")
                if os.path.exists(cache_file):
                    with open(cache_file, "r", encoding="utf-8") as f:
                        transcript_text = json.load(f).get("text", "")
                else:
                    return {"status": "skipped", "files": []}

        if not transcript_text:
            return {"status": "skipped", "files": []}

        # 3. 生成笔记（优先使用 LLM，回退到规则）
        llm_cfg = cfg.get("llm", {})
        use_llm = llm_cfg.get("enabled", False)

        if use_llm:
            from src.notes.llm_formatter import format_note_with_llm
            llm_note = format_note_with_llm(
                raw_text=transcript_text,
                video_title=video.title,
                teacher=teacher,
            )
            if llm_note:
                # LLM 整理成功
                if args.format in ("md", "both"):
                    result["files"].append(export_llm_note(
                        llm_note, course_name=course_name, teacher=teacher,
                        raw_text=transcript_text,
                    ))
                if args.format in ("docx", "both"):
                    # LLM 结果转为 Note 对象给 docx 导出
                    from src.notes.formatter import Note, NoteSection
                    note = Note(title=llm_note.title, raw_text=transcript_text)
                    for s in llm_note.sections:
                        note.sections.append(NoteSection(
                            title=s["title"], content=s["content"],
                            key_points=s.get("key_points", []),
                        ))
                    result["files"].append(export_docx(note, course_name=course_name, teacher=teacher))
                logger.info("[OK] LLM 笔记生成: %s -> %s", video.title, result["files"])
            else:
                # LLM 失败，回退到规则
                logger.warning("LLM 整理失败，回退到规则模式")
                use_llm = False

        if not use_llm:
            # 规则模式
            cleaned = clean_transcript(transcript_text)
            note = format_note(text=cleaned, video_title=video.title, teacher=teacher)

            if args.format in ("md", "both"):
                result["files"].append(export_markdown(note, course_name=course_name, teacher=teacher))
            if args.format in ("docx", "both"):
                result["files"].append(export_docx(note, course_name=course_name, teacher=teacher))
            logger.info("[OK] 笔记生成: %s -> %s", video.title, result["files"])

    except Exception as e:
        logger.error("处理失败 '%s': %s", video.title, e)
        result["status"] = "error"

    return result


def reformat_cached(args):
    """用 LLM 重新整理已有的转写缓存（无需登录）"""
    import glob
    cfg = load_config()
    cache_dir = cfg["data"]["cache"]

    # 找所有转写缓存文件
    transcript_files = glob.glob(os.path.join(cache_dir, "*_transcript.json"))
    if not transcript_files:
        print("\n未找到转写缓存，请先处理视频。")
        return

    from src.notes.llm_formatter import format_note_with_llm
    from src.notes.markdown import export_llm_note
    from src.notes.formatter import Note, NoteSection
    from src.notes.docx_writer import export_docx

    print(f"\n找到 {len(transcript_files)} 个转写缓存，开始 LLM 整理...\n")

    for tf in transcript_files:
        with open(tf, "r", encoding="utf-8") as f:
            data = json.load(f)

        text = data.get("text", "")
        if not text:
            continue

        # 从文件名推断视频标题
        basename = os.path.basename(tf).replace("_transcript.json", "")
        video_title = basename.replace("_", " ")

        print(f"  整理: {video_title} ({len(text)} 字)...")

        llm_note = format_note_with_llm(raw_text=text, video_title=video_title)
        if not llm_note:
            print(f"    LLM 整理失败，跳过")
            continue

        files = []
        if args.format in ("md", "both"):
            files.append(export_llm_note(llm_note, raw_text=text))
        if args.format in ("docx", "both"):
            note = Note(title=llm_note.title, raw_text=text)
            for s in llm_note.sections:
                note.sections.append(NoteSection(
                    title=s["title"], content=s["content"],
                    key_points=s.get("key_points", []),
                ))
            files.append(export_docx(note))

        print(f"    完成: {files}")

    print("\n整理完成！")


def main():
    args = parse_args()
    cfg = load_config()

    print("\n" + "=" * 50)
    print("  智慧校园视频笔记工具")
    print("=" * 50)

    # --reformat 模式：直接用 LLM 整理缓存，无需登录
    if args.reformat:
        reformat_cached(args)
        return

    state = load_state(cfg["data"]["state"])

    try:
        # ── 步骤 1: 登录 ──
        logger.info("[1/3] 登录平台...")
        from src.scraper.auth import Authenticator
        auth = Authenticator()
        ctx = auth.login(force=args.force_login)

        # ── 步骤 2: 获取课程列表 ──
        logger.info("[2/3] 获取课程列表...")
        from src.scraper.courses import CourseExplorer
        explorer = CourseExplorer(ctx)
        courses = explorer.list_courses()

        if not courses:
            print("\n未找到任何课程，请检查登录状态。")
            return

        # ── 步骤 3: 用户选择课程 ──
        selected_courses = step_select_course(courses)

        # ── 步骤 4: 对每个课程选择视频并处理 ──
        print("\n[3/3] 开始处理...")
        total = 0
        success = 0

        for course in selected_courses:
            videos = explorer.get_course_videos(course)
            if not videos:
                print(f"\n课程 [{course.title}] 没有视频，跳过。")
                continue

            selected_videos = step_select_videos(videos, course.title)
            if not selected_videos:
                continue

            print(f"\n>> 处理 [{course.title}] 的 {len(selected_videos)} 个视频...")

            for vi, video in enumerate(selected_videos, 1):
                total += 1

                if video.video_id in state["processed"]:
                    print(f"  [{vi}/{len(selected_videos)}] 跳过已处理: {video.title}")
                    continue

                print(f"  [{vi}/{len(selected_videos)}] {video.title}")
                result = process_video(
                    video=video,
                    course_name=course.title,
                    teacher=course.teacher,
                    ctx=ctx,
                    args=args,
                    cache_dir=cfg["data"]["cache"],
                )

                state["processed"][video.video_id] = {
                    "title": video.title,
                    "course": course.title,
                    "status": result["status"],
                    "files": result["files"],
                    "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
                save_state(cfg["data"]["state"], state)

                if result["status"] == "ok":
                    success += 1

        # ── 完成 ──
        print("\n" + "=" * 50)
        print(f"  处理完成！共 {total} 个视频，成功 {success} 个")
        print("=" * 50)

        auth.close()

    except KeyboardInterrupt:
        print("\n用户中断，保存状态...")
        save_state(cfg["data"]["state"], state)
        sys.exit(1)
    except Exception as e:
        logger.error("出错: %s", e, exc_info=True)
        save_state(cfg["data"]["state"], state)
        sys.exit(1)


if __name__ == "__main__":
    main()
