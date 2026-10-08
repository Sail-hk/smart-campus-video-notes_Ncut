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
from src.utils.messages import safe_error_message
from src.utils.preflight import print_preflight
from src.utils.state import StateFileError, is_successful_entry, load_state, save_state


def parse_args():
    parser = argparse.ArgumentParser(description="智慧校园视频笔记工具")
    parser.add_argument("--force-login", action="store_true", help="强制重新登录")
    parser.add_argument("--skip-asr", action="store_true", help="跳过 ASR，使用已有转写")
    parser.add_argument("--reformat", action="store_true",
                        help="用 LLM 重新整理已有转写缓存（无需登录）")
    parser.add_argument("--check", action="store_true", help="只检查运行环境和配置，不登录")
    parser.add_argument("-f", "--format", choices=["md", "docx", "both"], default="both",
                        help="输出格式")
    return parser.parse_args()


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


def _has_usable_transcript_cache(path: str) -> bool:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return isinstance(data, dict) and bool(str(data.get("text", "")).strip())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError):
        return False


def _cleanup_audio_cache(audio_path: str, transcript_cache_path: str, logger) -> bool:
    """只在有效转写缓存存在时删除配对 WAV。"""
    if not audio_path or not os.path.isfile(audio_path):
        return False
    if not transcript_cache_path or not _has_usable_transcript_cache(transcript_cache_path):
        logger.warning("没有可用转写缓存，保留音频以便重试")
        return False
    try:
        os.remove(audio_path)
        logger.info("转写缓存已保留，已清理音频文件")
        return True
    except OSError as exc:
        logger.warning("无法清理音频文件（%s）", type(exc).__name__)
        return False


def _cleanup_completed_audio_cache(cache_dir: str, logger) -> int:
    """清理以前成功转写但尚未清理的 WAV 缓存。"""
    removed = 0
    try:
        names = os.listdir(cache_dir)
    except OSError as exc:
        logger.warning("无法检查旧音频缓存（%s）", type(exc).__name__)
        return removed

    for name in names:
        if not name.lower().endswith(".wav"):
            continue
        audio_path = os.path.join(cache_dir, name)
        transcript_path = os.path.splitext(audio_path)[0] + "_transcript.json"
        if _cleanup_audio_cache(audio_path, transcript_path, logger):
            removed += 1
    return removed


def _export_word_pair(note, video_title: str, course_name: str = "",
                      teacher: str = "", use_llm: bool = True) -> list[str]:
    """同一视频分别输出学习讲义和时间戳笔记。"""
    from src.notes.docx_writer import export_docx, export_study_docx
    from src.notes.study_guide import build_study_guide

    guide = build_study_guide(note, use_llm=use_llm)
    return [
        export_study_docx(note, guide, course_name=course_name, teacher=teacher,
                          file_stem=video_title),
        export_docx(note, course_name=course_name, teacher=teacher,
                    file_stem=video_title),
    ]


def process_video(video, course_name, teacher, ctx, args, cache_dir):
    """处理单个视频：提取字幕/ASR -> 清洗 -> 生成笔记"""
    from src.scraper.downloader import VideoDownloader
    from src.scraper.subtitles import SubtitleExtractor
    from src.asr.extractor import extract_audio
    from src.asr import create_transcriber
    from src.asr.transcriber import Segment, Transcript
    from src.utils.cache import video_cache_stem
    from src.utils.logger import get_logger
    from src.notes.formatter import format_transcript_note
    from src.notes.markdown import export_markdown, export_llm_note

    cfg = load_config()
    logger = get_logger("main")
    result = {"status": "ok", "files": []}
    stage = "字幕提取"
    audio_path = None
    transcript_cache_path = None

    try:
        # 1. 尝试提取平台字幕
        stage = "字幕提取"
        logger.info("[1/4] 提取平台字幕：%s", video.title)
        transcript = SubtitleExtractor(ctx).extract(video)
        if transcript and transcript.text:
            logger.info("[OK] 获取到平台字幕: %s", video.title)

        # 2. 没有字幕则获取视频流地址，直接提取音频 + ASR
        if not transcript or not transcript.text:
            audio_path = os.path.join(cache_dir, f"{video_cache_stem(video)}.wav")
            transcript_cache_path = os.path.splitext(audio_path)[0] + "_transcript.json"
            if os.path.isfile(transcript_cache_path):
                try:
                    with open(transcript_cache_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    cached_transcript = Transcript(
                        text=data.get("text", ""),
                        segments=[Segment(**segment) for segment in data.get("segments", [])],
                        language=data.get("language", "zh"),
                        duration=data.get("duration", 0.0),
                    )
                    if cached_transcript.text.strip():
                        transcript = cached_transcript
                        logger.info("使用已有转写缓存：%s", video.title)
                except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
                    logger.warning("转写缓存不可用，将重新识别（%s）", type(exc).__name__)

            if not transcript or not transcript.text:
                if args.skip_asr:
                    return {"status": "skipped", "files": []}
                # 获取视频流 URL（不下载视频）
                else:
                    stage = "获取视频流和提取音频"
                    logger.info("[2/4] 获取视频流并提取音频：%s", video.title)
                    downloader = VideoDownloader(ctx)
                    video_url = downloader.get_video_url(video)

                    # 从网络流直接提取音频（不下载视频文件）
                    audio_path = extract_audio(video_url, output_path=audio_path)
                    stage = "语音识别"
                    logger.info("[3/4] 语音识别：%s", video.title)
                    transcript = create_transcriber().transcribe(audio_path)
                    logger.info("[OK] ASR 完成: %s (%.0f秒)", video.title, transcript.duration)

        if not transcript or not transcript.text:
            return {"status": "skipped", "files": []}
        transcript_text = transcript.text
        if audio_path and not cfg.get("asr", {}).get("keep_audio", False):
            _cleanup_audio_cache(audio_path, transcript_cache_path, logger)

        # 3. 生成笔记（优先使用 LLM，回退到规则）
        llm_cfg = cfg.get("llm", {})
        use_llm = llm_cfg.get("enabled", False)
        stage = "整理和导出笔记"

        if use_llm:
            logger.info("[4/4] 整理并导出笔记：%s", video.title)
            from src.notes.llm_formatter import format_note_with_llm
            llm_note = format_note_with_llm(
                raw_text=transcript_text,
                video_title=video.title,
                teacher=teacher,
                course_name=course_name,
                transcript=transcript,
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
                    note = Note(title=llm_note.title, raw_text=transcript_text,
                                summary=llm_note.summary, key_terms=llm_note.key_terms)
                    for s in llm_note.sections:
                        note.sections.append(NoteSection(
                            title=s["title"], content=s["content"],
                            key_points=s.get("key_points", []),
                            time_ranges=s.get("time_ranges", []),
                        ))
                    result["files"].extend(_export_word_pair(
                        note, video.title, course_name, teacher, use_llm=True))
                logger.info("[OK] LLM 笔记生成: %s -> %s", video.title, result["files"])
            else:
                # LLM 失败，回退到规则
                logger.warning("LLM 整理失败，回退到规则模式")
                use_llm = False

        if not use_llm:
            logger.info("[4/4] 整理并导出笔记：%s", video.title)
            # 规则模式
            note = format_transcript_note(
                transcript, video_title=video.title, teacher=teacher,
                max_chars=llm_cfg.get("max_chunk_chars", 18000),
            )

            if args.format in ("md", "both"):
                result["files"].append(export_markdown(note, course_name=course_name, teacher=teacher))
            if args.format in ("docx", "both"):
                result["files"].extend(_export_word_pair(
                    note, video.title, course_name, teacher, use_llm=False))
            logger.info("[OK] 笔记生成: %s -> %s", video.title, result["files"])

    except Exception as e:
        result["stage"] = stage
        result["error"] = safe_error_message(e)
        logger.error("处理失败 '%s'（阶段：%s）：%s", video.title, stage, result["error"])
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

        from src.asr.transcriber import Segment, Transcript
        transcript = Transcript(
            text=text,
            segments=[Segment(**segment) for segment in data.get("segments", [])],
            language=data.get("language", "zh"),
            duration=data.get("duration", 0.0),
        )
        llm_note = format_note_with_llm(raw_text=text, video_title=video_title,
                                        transcript=transcript, require_llm=True)
        if not llm_note:
            print(f"    LLM 整理失败，跳过")
            continue

        files = []
        if args.format in ("md", "both"):
            files.append(export_llm_note(llm_note, raw_text=text))
        if args.format in ("docx", "both"):
            note = Note(title=llm_note.title, raw_text=text,
                        summary=llm_note.summary, key_terms=llm_note.key_terms)
            for s in llm_note.sections:
                note.sections.append(NoteSection(
                    title=s["title"], content=s["content"],
                    key_points=s.get("key_points", []),
                    time_ranges=s.get("time_ranges", []),
                ))
            files.extend(_export_word_pair(note, video_title, use_llm=True))

        print(f"    完成: {files}")

    print("\n整理完成！")


def main():
    args = parse_args()

    print("\n" + "=" * 50)
    print("  智慧校园视频笔记工具")
    print("=" * 50)

    try:
        cfg = load_config()
    except Exception as e:
        print(f"配置读取失败：{safe_error_message(e)}")
        print("请检查项目目录中的 config.yaml 是否存在且格式正确。")
        return 1

    if args.check:
        return 0 if print_preflight(cfg) else 1

    # --reformat 模式：直接用 LLM 整理缓存，无需登录
    if args.reformat:
        if not print_preflight(cfg, mode="reformat"):
            return 1
        reformat_cached(args)
        return 0

    if not print_preflight(cfg):
        return 1

    try:
        state = load_state(cfg["data"]["state"])
    except StateFileError as e:
        print(safe_error_message(e))
        print("为保护已有处理记录，程序没有覆盖状态文件。")
        return 1

    auth = None
    logger = None
    selected_total = success = failed = skipped = already_done = 0
    try:
        # ── 步骤 1: 登录 ──
        from src.utils.logger import get_logger
        logger = get_logger("main")
        logger.info("[1/3] 登录平台...")
        if not cfg.get("asr", {}).get("keep_audio", False):
            cleaned_count = _cleanup_completed_audio_cache(cfg["data"]["cache"], logger)
            if cleaned_count:
                logger.info("已清理 %d 个已有转写音频缓存", cleaned_count)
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
            return 0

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
                selected_total += 1

                previous = state["processed"].get(video.video_id, {})
                if is_successful_entry(previous):
                    print(f"  [{vi}/{len(selected_videos)}] 跳过已处理: {video.title}")
                    already_done += 1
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
                    "stage": result.get("stage", "完成" if result["status"] == "ok" else ""),
                    "error": result.get("error", ""),
                    "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
                save_state(cfg["data"]["state"], state)

                if result["status"] == "ok":
                    success += 1
                elif result["status"] == "error":
                    failed += 1
                    print(f"    失败：{result.get('error', '请查看 data/app.log 获取处理信息')}")
                else:
                    skipped += 1

        # ── 完成 ──
        print("\n" + "=" * 50)
        print(
            f"  处理完成！本次选择 {selected_total} 个："
            f"成功 {success}，失败 {failed}，无转写可跳过 {skipped}，"
            f"已有笔记跳过 {already_done}"
        )
        print(f"  输出目录：{cfg['output']['markdown']} / {cfg['output']['docx']}")
        print("=" * 50)
        return 0

    except KeyboardInterrupt:
        print("\n用户中断，保存状态...")
        save_state(cfg["data"]["state"], state)
        return 130
    except Exception as e:
        message = safe_error_message(e)
        if logger:
            logger.error("运行失败：%s", message)
        else:
            print(f"运行失败：{message}")
        save_state(cfg["data"]["state"], state)
        return 1
    finally:
        if auth:
            try:
                auth.close()
            except Exception as e:
                if logger:
                    logger.warning("关闭浏览器时出现问题（%s）", type(e).__name__)


if __name__ == "__main__":
    sys.exit(main())
