# -*- coding: utf-8 -*-
"""
自媒体创作工作台 · 对标爆款拆解与极速复刻引擎 (remix_engine.py)
核心流水线：
1. 获取视频：支持粘贴抖音/B站/通用分享口令链接（yt-dlp / 移动端直链解析）+ 本地 MP4 拖拽秒入库兜底
2. 自动拆骨：FFmpeg 提音频 -> faster-whisper 离线极速转出【逐句带秒数口播稿 + 原片语速】 -> OpenCV 按句抽关键帧 + 拼分镜速览图
3. 极速复刻：生成 1:1 像素级节奏复刻 Brief（喂给 AI 秒出同结构新稿），并支持一键生成今日新项目 + xili-remotion script.json 分镜骨架
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import kb_engine as kb

BENCHMARKS_DIR = Path(os.getenv("CREATOR_BENCHMARKS_DIR") or (kb.DATA_DIR / "benchmarks")).resolve()
WHISPER_TURBO_DIR = Path(os.getenv("WHISPER_TURBO_DIR") or (kb.DATA_DIR / "models" / "whisper-large-v3-turbo"))
WHISPER_MODEL_DIR = Path(os.getenv("WHISPER_MODEL_DIR") or (kb.DATA_DIR / "models" / "whisper-base"))
COOKIES_TXT_PATH = kb.DATA_DIR / "cookies.txt"
FFMPEG_BIN = os.getenv("FFMPEG_BIN") or (
    r"C:\ffmpeg\bin\ffmpeg.exe" if Path(r"C:\ffmpeg\bin\ffmpeg.exe").exists() else (shutil.which("ffmpeg") or "ffmpeg")
)

_WHISPER_MODEL = None
_WHISPER_DEVICE = None
_WHISPER_LOCK = threading.Lock()
_JOB_LOCK = threading.Lock()
_JOBS: Dict[str, Dict[str, Any]] = {}
_EXECUTOR = ThreadPoolExecutor(max_workers=3, thread_name_prefix="remix_worker")


def init_remix_db() -> None:
    kb.init_db()
    BENCHMARKS_DIR.mkdir(parents=True, exist_ok=True)
    with kb.get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS benchmarks (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                platform_source TEXT NOT NULL DEFAULT 'douyin',
                source_url TEXT NOT NULL DEFAULT '',
                video_rel TEXT NOT NULL DEFAULT '',
                cover_rel TEXT NOT NULL DEFAULT '',
                storyboard_rel TEXT NOT NULL DEFAULT '',
                duration_sec REAL NOT NULL DEFAULT 0,
                char_count INTEGER NOT NULL DEFAULT 0,
                chars_per_sec REAL NOT NULL DEFAULT 0,
                full_transcript TEXT NOT NULL DEFAULT '',
                segments_json TEXT NOT NULL DEFAULT '[]',
                pacing_summary TEXT NOT NULL DEFAULT '',
                remix_topic TEXT NOT NULL DEFAULT '',
                remix_script TEXT NOT NULL DEFAULT '',
                created_project_id TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT 'creative',
                feishu_doc_token TEXT NOT NULL DEFAULT '',
                feishu_doc_url TEXT NOT NULL DEFAULT '',
                feishu_synced_at TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        # Safe schema migration for existing DBs
        cols = {r[1] for r in conn.execute("PRAGMA table_info(benchmarks)").fetchall()}
        if "category" not in cols:
            conn.execute("ALTER TABLE benchmarks ADD COLUMN category TEXT NOT NULL DEFAULT 'creative'")
        if "feishu_doc_token" not in cols:
            conn.execute("ALTER TABLE benchmarks ADD COLUMN feishu_doc_token TEXT NOT NULL DEFAULT ''")
        if "feishu_doc_url" not in cols:
            conn.execute("ALTER TABLE benchmarks ADD COLUMN feishu_doc_url TEXT NOT NULL DEFAULT ''")
        if "feishu_synced_at" not in cols:
            conn.execute("ALTER TABLE benchmarks ADD COLUMN feishu_synced_at TEXT NOT NULL DEFAULT ''")


def _bench_rel(p: Path) -> str:
    return p.relative_to(BENCHMARKS_DIR).as_posix()


def extract_url_and_caption(raw_text: str) -> Tuple[str, str]:
    """Extract URL and optional caption from Douyin/Bilibili share text."""
    s = (raw_text or "").strip()
    m = re.search(r"(https?://[^\s<>\"'，。！？）】\]]+)", s)
    if not m:
        return "", s
    url = m.group(1).rstrip(".,;!?")
    caption = s.replace(m.group(0), "").strip()
    # Clean Douyin share boilerplate
    caption = re.sub(r"^\d+\.\d+\s*[A-Za-z0-9@:/]+\s*", "", caption)
    caption = re.sub(r"复制打开抖音[，,]?\s*看看", "", caption).strip(" \t\r\n-—")
    return url, caption[:100]


def _try_douyin_mobile_share(url: str, out_mp4: Path) -> Optional[str]:
    """
    Ported from E:/workspace/douyin-video-analysis/backend/app/services/douyin.py:
    Uses httpx.Client with mobile Safari UA, preserves redirect session/cookies,
    checks both the redirected page and iesdouyin share page for window._ROUTER_DATA,
    and streams the MP4 with Referer + Accept-Encoding: identity.
    Never attempts to bypass CAPTCHAs or verification gates.
    """
    if "douyin.com" not in url and "iesdouyin.com" not in url:
        return None
    import httpx

    headers = {
        "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) AppleWebKit/605.1.15 Version/17.0 Mobile/15E148 Safari/604.1",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    router_re = re.compile(r"window\._ROUTER_DATA\s*=\s*(.*?)</script>", re.DOTALL)

    def extract_item_from_html(html_text: str) -> Optional[Dict[str, Any]]:
        m = router_re.search(html_text)
        if not m:
            return None
        try:
            router_data = json.loads(m.group(1).strip().rstrip(";"))
            loader_data = router_data.get("loaderData") or {}
            page_data = loader_data.get("video_(id)/page") or loader_data.get("note_(id)/page")
            if not isinstance(page_data, dict):
                for val in loader_data.values():
                    if isinstance(val, dict) and "videoInfoRes" in val:
                        page_data = val
                        break
            if not isinstance(page_data, dict) or "videoInfoRes" not in page_data:
                return None
            items = page_data["videoInfoRes"].get("item_list") or []
            return items[0] if items else None
        except Exception:
            return None

    try:
        timeout = httpx.Timeout(25.0, connect=10.0)
        with httpx.Client(headers=headers, follow_redirects=True, timeout=timeout, trust_env=False) as client:
            r1 = client.get(url)
            r1.raise_for_status()
            final_url = str(r1.url)
            item = extract_item_from_html(r1.text)

            if not item:
                m_id = re.search(r"/(?:video|note)/(\d+)", final_url)
                if m_id:
                    video_id = m_id.group(1)
                else:
                    segs = re.findall(r"/(\d{10,})", final_url)
                    video_id = segs[-1] if segs else ""
                if video_id:
                    for kind in ("video", "note"):
                        r2 = client.get(f"https://www.iesdouyin.com/share/{kind}/{video_id}")
                        if r2.status_code == 200:
                            item = extract_item_from_html(r2.text)
                            if item:
                                break

            if not item:
                return None

            urls = ((item.get("video") or {}).get("play_addr") or {}).get("url_list") or []
            if not urls:
                return None
            dl_url = next((u for u in urls if u.startswith("https://")), urls[0])
            candidates = [dl_url.replace("playwm", "play"), dl_url] if "playwm" in dl_url else [dl_url]
            dl_headers = {**headers, "Referer": "https://www.douyin.com/", "Accept-Encoding": "identity"}

            for cand in candidates:
                total = 0
                try:
                    with client.stream("GET", cand, headers=dl_headers, timeout=httpx.Timeout(30.0, read=90.0)) as resp:
                        resp.raise_for_status()
                        with out_mp4.open("wb") as fp:
                            for chunk in resp.iter_bytes(1024 * 1024):
                                total += len(chunk)
                                fp.write(chunk)
                    if total >= 30_000:
                        desc = re.sub(r'[\\/:*?"<>|]', "_", (item.get("desc") or "").strip())
                        return desc[:100] or "抖音对标视频"
                except Exception:
                    out_mp4.unlink(missing_ok=True)
                    continue
    except Exception:
        out_mp4.unlink(missing_ok=True)
        return None
    return None


def _download_via_ytdlp(url: str, out_mp4: Path) -> str:
    import yt_dlp

    attempts: List[Dict[str, Any]] = []
    if COOKIES_TXT_PATH.exists():
        attempts.append({"cookiefile": str(COOKIES_TXT_PATH)})
    attempts.append({"cookiesfrombrowser": ("edge",)})
    attempts.append({"cookiesfrombrowser": ("chrome",)})
    attempts.append({})

    last_err = ""
    for extra in attempts:
        if out_mp4.exists():
            out_mp4.unlink(missing_ok=True)
        ydl_opts = {
            "outtmpl": str(out_mp4),
            "format": "mp4/bestvideo[ext=mp4]+bestaudio[ext=m4a]/best",
            "merge_output_format": "mp4",
            "ffmpeg_location": str(Path(FFMPEG_BIN).parent) if Path(FFMPEG_BIN).exists() else None,
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "socket_timeout": 15,
            **extra,
        }
        ydl_opts = {k: v for k, v in ydl_opts.items() if v is not None}
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
                if out_mp4.exists() and out_mp4.stat().st_size > 30_000:
                    return (info.get("title") or info.get("description") or "对标视频")[:100]
        except Exception as e:
            last_err = str(e)
            continue

    raise RuntimeError(
        f"链接直接拉取受限（平台可能需要登录态或触发了网页防爬验证）：{last_err[:160]}。\n"
        "👉 最稳兜底：直接把手机/电脑保存下来的 MP4 视频文件拖进右侧上传框，1 秒即可开始拆解！"
    )


def _get_whisper_model():
    global _WHISPER_MODEL, _WHISPER_DEVICE
    if _WHISPER_MODEL is not None:
        return _WHISPER_MODEL, _WHISPER_DEVICE

    from faster_whisper import WhisperModel

    if (WHISPER_TURBO_DIR / "model.bin").exists():
        model_ref = str(WHISPER_TURBO_DIR)
    elif (WHISPER_MODEL_DIR / "model.bin").exists():
        model_ref = str(WHISPER_MODEL_DIR)
    else:
        model_ref = "base"
    for device, ctype in [("cuda", "float16"), ("cpu", "int8")]:
        try:
            model = WhisperModel(model_ref, device=device, compute_type=ctype, cpu_threads=8)
            if device == "cuda":
                import numpy as np
                _ = list(model.transcribe(np.zeros(16000, dtype=np.float32), language="zh")[0])
            _WHISPER_MODEL = model
            _WHISPER_DEVICE = device
            return _WHISPER_MODEL, _WHISPER_DEVICE
        except Exception:
            continue
    raise RuntimeError("无法初始化本地 faster-whisper 语音模型")


def _tag_segment_role(idx: int, total: int, start: float, duration_total: float) -> str:
    if idx == 0 or start < 4.5:
        return "黄金3秒 Hook"
    if idx == total - 1 or (duration_total > 15 and start >= duration_total - 8):
        return "结尾钩子 CTA"
    ratio = start / max(duration_total, 1.0)
    if ratio < 0.35:
        return "痛点 / 冲突放大"
    if ratio < 0.72:
        return "核心干货 / 反转"
    return "实证 / 认知收口"


def _extract_frames_and_storyboard(
    video_path: Path,
    bench_dir: Path,
    segments: List[Dict[str, Any]],
    duration_sec: float,
) -> Tuple[str, str]:
    import cv2
    from PIL import Image, ImageDraw, ImageFont

    frames_dir = bench_dir / "frames"
    frames_dir.mkdir(exist_ok=True)

    cap = cv2.VideoCapture(str(video_path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if duration_sec <= 0 and total_frames > 0:
        duration_sec = round(total_frames / fps, 1)

    def grab_at(sec_t: float, out_file: Path) -> bool:
        frame_no = max(0, min(int(sec_t * fps), max(total_frames - 1, 0)))
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_no)
        ok, frame = cap.read()
        if not ok or frame is None:
            return False
        h, w = frame.shape[:2]
        max_h = 540
        if h > max_h:
            scale = max_h / h
            frame = cv2.resize(frame, (int(w * scale), max_h), interpolation=cv2.INTER_AREA)
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        Image.fromarray(rgb).save(str(out_file), format="JPEG", quality=85)
        return True

    # Cover at ~0.6s
    cover_file = bench_dir / "cover.jpg"
    grab_at(min(0.6, max(duration_sec * 0.1, 0.1)), cover_file)

    # Extract one frame per segment (or evenly spaced if no spoken segments)
    thumbs: List[Tuple[Path, str]] = []
    if segments:
        for i, seg in enumerate(segments):
            mid = (seg["start"] + seg["end"]) / 2.0
            fp = frames_dir / f"seg_{i+1:02d}.jpg"
            if grab_at(mid, fp):
                seg["frame_rel"] = _bench_rel(fp)
                thumbs.append((fp, f"{seg['start']:.1f}s-{seg['end']:.1f}s"))
    else:
        steps = min(8, max(4, int(duration_sec // 5) or 4))
        for i in range(steps):
            t = (duration_sec / steps) * (i + 0.5)
            fp = frames_dir / f"shot_{i+1:02d}.jpg"
            if grab_at(t, fp):
                thumbs.append((fp, f"{t:.1f}s"))

    cap.release()

    # Build clean contact sheet storyboard.jpg (max 12 frames)
    sb_file = bench_dir / "storyboard.jpg"
    pick = thumbs[:12]
    if pick:
        sample_im = Image.open(pick[0][0])
        tw, th = sample_im.size
        cols = min(4, len(pick))
        rows = (len(pick) + cols - 1) // cols
        pad = 12
        label_h = 28
        canvas_w = pad + cols * (tw + pad)
        canvas_h = pad + rows * (th + label_h + pad)
        canvas = Image.new("RGB", (canvas_w, canvas_h), (248, 249, 250))
        draw = ImageDraw.Draw(canvas)
        try:
            font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 14)
        except Exception:
            font = ImageFont.load_default()

        for idx, (img_p, lbl) in enumerate(pick):
            r = idx // cols
            c = idx % cols
            x = pad + c * (tw + pad)
            y = pad + r * (th + label_h + pad)
            im = Image.open(img_p).resize((tw, th))
            canvas.paste(im, (x, y))
            draw.text((x + 4, y + th + 5), f"#{idx+1}  {lbl}", fill=(30, 35, 45), font=font)
        canvas.save(str(sb_file), format="JPEG", quality=86)

    cover_rel = _bench_rel(cover_file) if cover_file.exists() else ""
    sb_rel = _bench_rel(sb_file) if sb_file.exists() else ""
    return cover_rel, sb_rel


def analyze_video_into_benchmark(
    bench_id: str,
    bench_dir: Path,
    video_path: Path,
    title: str,
    source_url: str = "",
    platform_source: str = "douyin",
    category: str = "creative",
    on_stage: Optional[Callable[[str, int, str], None]] = None,
) -> Dict[str, Any]:
    init_remix_db()
    duration_sec = kb.get_mp4_duration_sec(video_path) or 0.0

    # 1. Extract 16kHz mono WAV via FFmpeg
    if on_stage:
        on_stage("audio", 35, "提取人声音频轨...")
    wav_path = bench_dir / "audio_16k.wav"
    has_audio = False
    try:
        subprocess.run(
            [FFMPEG_BIN, "-y", "-i", str(video_path), "-vn", "-ac", "1", "-ar", "16000", str(wav_path)],
            check=True,
            capture_output=True,
            timeout=60,
        )
        has_audio = wav_path.exists() and wav_path.stat().st_size > 1000
    except Exception:
        has_audio = False

    # 2. Transcribe via faster-whisper (serialized with lock for thread-safe RAM usage)
    segments: List[Dict[str, Any]] = []
    if has_audio:
        if on_stage:
            on_stage("transcribing", 58, "large-v3-turbo 识别口播时间轴...")
        with _WHISPER_LOCK:
            model, _ = _get_whisper_model()
            raw_segs, info = model.transcribe(
                str(wav_path),
                language="zh",
                beam_size=5,
                vad_filter=True,
                word_timestamps=True,
                condition_on_previous_text=True,
                initial_prompt="以下是简体中文科技自媒体短视频口播，常见词：Claude、ChatGPT、Gemini、OpenAI、Anthropic、Grok、马斯克、编程智能体、大模型、提示词。",
            )
            raw_segs = list(raw_segs)
        if duration_sec <= 0 and getattr(info, "duration", 0):
            duration_sec = round(float(info.duration), 1)

        # Split into crisp 4~10s shot units using word_timestamps + punctuation
        words_flat = []
        for s in raw_segs:
            if getattr(s, "words", None):
                for w in s.words:
                    wt = (w.word or "").strip()
                    if wt:
                        words_flat.append((float(w.start), float(w.end), wt))
            elif (s.text or "").strip():
                words_flat.append((float(s.start), float(s.end), s.text.strip()))

        buf_start = None
        buf_end = 0.0
        buf_chars: List[str] = []
        for idx_w, (ws, we, wt) in enumerate(words_flat):
            if buf_start is None:
                buf_start = ws
            buf_end = we
            buf_chars.append(wt)
            joined = "".join(buf_chars).replace("１", "，")
            dur = buf_end - buf_start
            next_gap = (words_flat[idx_w + 1][0] - we) if idx_w + 1 < len(words_flat) else 9.9
            ends_punct = bool(re.search(r"[，。！？；,.!?;]$", wt))
            if (dur >= 4.0 and (ends_punct or next_gap >= 0.28)) or dur >= 9.0 or len(joined) >= 36:
                segments.append({
                    "start": round(buf_start, 1),
                    "end": round(buf_end, 1),
                    "duration": round(max(dur, 0.5), 1),
                    "text": joined.strip("，, "),
                    "frame_rel": "",
                    "role": "",
                })
                buf_start = None
                buf_chars = []
        if buf_chars and buf_start is not None:
            joined = "".join(buf_chars).replace("１", "，").strip("，, ")
            if joined:
                segments.append({
                    "start": round(buf_start, 1),
                    "end": round(buf_end, 1),
                    "duration": round(max(buf_end - buf_start, 0.5), 1),
                    "text": joined,
                    "frame_rel": "",
                    "role": "",
                })
        wav_path.unlink(missing_ok=True)

    for idx, seg in enumerate(segments):
        seg["index"] = idx + 1
        seg["role"] = _tag_segment_role(idx, len(segments), seg["start"], duration_sec)

    # 3. Extract keyframes + storyboard sheet
    if on_stage:
        on_stage("frames", 86, "抽取关键帧分镜并落盘...")
    cover_rel, sb_rel = _extract_frames_and_storyboard(video_path, bench_dir, segments, duration_sec)

    full_transcript = "\n".join(s["text"] for s in segments)
    cn_chars = len(re.findall(r"[\u4e00-\u9fa5]", full_transcript))
    en_words = len(re.findall(r"[A-Za-z0-9]+", full_transcript))
    char_count = cn_chars + en_words
    chars_per_sec = round(char_count / duration_sec, 2) if duration_sec > 0 else 0.0

    # Auto-title from Hook if title is generic
    if (not title or title in ("对标视频", "抖音对标视频", "source")) and segments:
        title = segments[0]["text"][:32]

    pacing_summary = (
        f"总长 {duration_sec:.1f}s · 共 {len(segments)} 个口播分镜 · "
        f"净字数 {char_count} 字 · 原片语速 {chars_per_sec} 字/秒"
    )

    cat = category if category in ("creative", "product") else "creative"
    ts = kb.now_iso()
    with kb.get_conn() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO benchmarks (
                id, title, platform_source, source_url, video_rel, cover_rel, storyboard_rel,
                duration_sec, char_count, chars_per_sec, full_transcript, segments_json,
                pacing_summary, remix_topic, remix_script, created_project_id, category, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', '', ?, ?, ?)
            """,
            (
                bench_id,
                title or bench_id,
                platform_source,
                source_url,
                _bench_rel(video_path),
                cover_rel,
                sb_rel,
                duration_sec,
                char_count,
                chars_per_sec,
                full_transcript,
                json.dumps(segments, ensure_ascii=False),
                pacing_summary,
                cat,
                ts,
                ts,
            ),
        )
    b = get_benchmark(bench_id)
    if b:
        _export_benchmark_files(b)
    return b


def _export_benchmark_files(b: Dict[str, Any]) -> None:
    """Persist readable transcript Markdown + meta.json directly alongside source.mp4 on disk."""
    bdir = BENCHMARKS_DIR / b["id"]
    if not bdir.exists():
        return
    md_lines = [
        f"# {b['title']}",
        "",
        f"- **归档 ID**：`{b['id']}`",
        f"- **来源链接**：{b.get('source_url') or '本地 MP4 导入'}",
        f"- **节奏参数**：{b.get('pacing_summary') or ''}",
        f"- **原视频文件**：`source.mp4`",
        f"- **分镜速览图**：`storyboard.jpg`",
        "",
        "## 一、完整口播纯享稿",
        "",
        b.get("full_transcript") or "（无语音文案）",
        "",
        "## 二、逐句时间轴拆解",
        "",
    ]
    for s in b.get("segments") or []:
        md_lines.append(
            f"- `[{s['start']:05.1f}s - {s['end']:05.1f}s]` **{s['role']}**：{s['text']}"
        )
    if b.get("remix_script"):
        md_lines += [
            "",
            f"## 三、复刻草稿（{b.get('remix_topic') or '未命名'}）",
            "",
            b["remix_script"],
            "",
        ]
    (bdir / "口播文案.md").write_text("\n".join(md_lines), encoding="utf-8")
    (bdir / "meta.json").write_text(json.dumps(b, ensure_ascii=False, indent=2), encoding="utf-8")
    sync_benchmarks_index()


def sync_benchmarks_index() -> None:
    """Keep a clean human + AI readable master index of all saved benchmark videos on disk."""
    BENCHMARKS_DIR.mkdir(parents=True, exist_ok=True)
    items = list_benchmarks()
    lines = [
        "# 对标爆款视频库总览（BENCHMARKS INDEX）",
        "",
        f"> 更新时间：`{kb.now_iso()}` ｜ 累计收藏：**{len(items)} 条**",
        "",
        "| 日期 | ID | 分组 | 标题 | 时长 | 净字数 | 语速 | 状态 | 文案文件 |",
        "| :--- | :--- | :--- | :--- | ---: | ---: | ---: | :--- | :--- |",
    ]
    for b in items:
        st = f"已复刻 (`{b['created_project_id']}`)" if b.get("created_project_id") else "待复刻"
        cat_lbl = "产品设计" if b.get("category") == "product" else "创意"
        t_clean = (b["title"] or "").replace("|", "｜").replace("\n", " ")[:36]
        lines.append(
            f"| `{(b.get('created_at') or '')[:10]}` | `{b['id']}` | {cat_lbl} | {t_clean} | {b['duration_sec']:.0f}s | {b['char_count']} | {b['chars_per_sec']}/s | {st} | `{b['id']}/口播文案.md` |"
        )
    lines.append("")
    (BENCHMARKS_DIR / "INDEX.md").write_text("\n".join(lines), encoding="utf-8")


def ingest_from_url(raw_text: str, category: str = "creative") -> Dict[str, Any]:
    init_remix_db()
    url, caption = extract_url_and_caption(raw_text)
    if not url:
        raise ValueError("未识别到有效链接，请粘贴包含 http/https 的抖音分享口令或直接拖入 MP4 文件")

    bench_id = "bm_" + dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:18]
    bench_dir = BENCHMARKS_DIR / bench_id
    bench_dir.mkdir(parents=True, exist_ok=True)
    out_mp4 = bench_dir / "source.mp4"

    plat = "douyin" if ("douyin" in url or "iesdouyin" in url) else "web"
    try:
        fetched_title = _try_douyin_mobile_share(url, out_mp4)
        if not fetched_title or not out_mp4.exists():
            fetched_title = _download_via_ytdlp(url, out_mp4)
    except Exception:
        shutil.rmtree(bench_dir, ignore_errors=True)
        raise

    final_title = caption or fetched_title or "对标视频"
    return analyze_video_into_benchmark(
        bench_id, bench_dir, out_mp4, final_title,
        source_url=url, platform_source=plat, category=category,
    )


def ingest_many_urls(raw_text: str, category: str = "creative") -> Dict[str, Any]:
    """Support pasting 1 or multiple Douyin/video share links at once (separated by newlines)."""
    lines = [ln.strip() for ln in (raw_text or "").splitlines() if ln.strip()]
    chunks: List[str] = []
    buf: List[str] = []
    for ln in lines:
        buf.append(ln)
        if re.search(r"https?://", ln):
            chunks.append(" ".join(buf))
            buf = []
    if buf and re.search(r"https?://", " ".join(buf)):
        chunks.append(" ".join(buf))
    if not chunks:
        chunks = [raw_text.strip()]

    succeeded: List[Dict[str, Any]] = []
    failed: List[Dict[str, str]] = []
    for chunk in chunks:
        try:
            succeeded.append(ingest_from_url(chunk, category=category))
        except Exception as e:
            failed.append({"input": chunk[:80], "error": str(e)})
    if not succeeded and failed:
        raise RuntimeError(failed[0]["error"])
    return {"succeeded": succeeded, "failed": failed}


def build_multi_remix_prompt(
    bench_ids: List[str],
    target_topic: str = "",
    target_style: str = "犀利AI米白橙标",
) -> str:
    """Fuse hooks, pacing, and structure from 2+ viral benchmark videos into one superior recreation prompt."""
    benches = [get_benchmark(bid) for bid in bench_ids]
    benches = [b for b in benches if b is not None]
    if not benches:
        raise ValueError("请至少选择 1 条对标视频")
    if len(benches) == 1:
        return build_remix_prompt(benches[0]["id"], target_topic=target_topic, target_style=target_style)

    topic_str = target_topic.strip() or "（请在此填入你要创作的主题与暗线）"
    lines = [
        f"# 多爆款融合复刻任务：{topic_str}",
        "",
        f"- **融合参考数量**：`{len(benches)}` 条对标爆款",
        f"- **目标视觉画风**：`{target_style}`（遵循 `_workbench/kb/STYLE_PLAYBOOK.md` 人设与 0 硬广暗线）",
        "",
        "## 一、已选对标爆款结构拆解",
        "",
    ]
    for i, b in enumerate(benches, 1):
        segs = b.get("segments") or []
        hook = segs[0]["text"] if segs else ""
        cta = segs[-1]["text"] if len(segs) > 1 else ""
        lines += [
            f"### 爆款 {i}：{b['title']}（`{b['id']}`）",
            f"- **节奏**：{b['pacing_summary']}",
            f"- **黄金开头 Hook**：{hook}",
            f"- **结尾互动 CTA**：{cta}",
            f"- **完整文案文件**：`{BENCHMARKS_DIR.as_posix()}/{b['id']}/口播文案.md`",
            f"- **分镜速览图**：`{BENCHMARKS_DIR.as_posix()}/{b['id']}/storyboard.jpg`",
            "",
        ]

    lines += [
        "## 二、融合复刻指令（直接发给 AI 执行）",
        f"请综合吸收上面 {len(benches)} 条爆款的**最强开场钩子 + 中段冲突/反转节奏 + 最高转化评论区收尾**，围绕我的新主题 **「{topic_str}」** 写出一套全新的爆款短视频脚本：",
        "1. **取长补短**：明确说明本次分别借鉴了哪条爆款的开头、中段节奏和结尾钩子；",
        f"2. **彻底原创换皮**：全部用 `{kb.CREATOR_NAME}` 接地气大白话重写（零公文腔、零违禁敏感词、绝不照搬原句）；",
        "3. **精准控时**：控制在 **58~70 秒（约 270~330 字，云希 `+22%`）**；",
        "4. **同步交付**：封面三行大字 + 视频号描述文案（带 `#标签`）+ 逐幕分镜口播净稿，并可直接创建新目录用 Remotion 渲染成片。",
        "",
    ]
    return "\n".join(lines)


def ingest_from_file(filename: str, file_bytes: bytes, title: str = "", category: str = "creative") -> Dict[str, Any]:
    init_remix_db()
    bench_id = "bm_" + dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:18]
    bench_dir = BENCHMARKS_DIR / bench_id
    bench_dir.mkdir(parents=True, exist_ok=True)
    out_mp4 = bench_dir / "source.mp4"
    out_mp4.write_bytes(file_bytes)

    clean_title = title.strip() or Path(filename).stem
    return analyze_video_into_benchmark(
        bench_id, bench_dir, out_mp4, clean_title,
        source_url="", platform_source="local_mp4", category=category,
    )


def ingest_from_local_path(local_path: str, title: str = "") -> Dict[str, Any]:
    p = Path(local_path)
    if not p.exists():
        raise FileNotFoundError(local_path)
    return ingest_from_file(p.name, p.read_bytes(), title=title or p.stem)


def _row_to_bench(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    d["segments"] = json.loads(d.pop("segments_json", "[]") or "[]")
    bdir = BENCHMARKS_DIR / d["id"]
    d["dir_abs_path"] = str(bdir.resolve())
    d["video_abs_path"] = str((BENCHMARKS_DIR / d["video_rel"]).resolve()) if d.get("video_rel") else str((bdir / "source.mp4").resolve())
    d["transcript_abs_path"] = str((bdir / "口播文案.md").resolve())
    d.setdefault("feishu_doc_token", "")
    d.setdefault("feishu_doc_url", "")
    d.setdefault("feishu_synced_at", "")
    return d


def list_benchmarks() -> List[Dict[str, Any]]:
    init_remix_db()
    with kb.get_conn() as conn:
        rows = conn.execute("SELECT * FROM benchmarks ORDER BY created_at DESC").fetchall()
        return [_row_to_bench(r) for r in rows]


def get_benchmark(bench_id: str) -> Optional[Dict[str, Any]]:
    init_remix_db()
    with kb.get_conn() as conn:
        row = conn.execute("SELECT * FROM benchmarks WHERE id = ?", (bench_id,)).fetchone()
        return _row_to_bench(row) if row else None


def delete_benchmark(bench_id: str) -> bool:
    init_remix_db()
    b = get_benchmark(bench_id)
    if not b:
        return False
    with kb.get_conn() as conn:
        conn.execute("DELETE FROM benchmarks WHERE id = ?", (bench_id,))
    bdir = BENCHMARKS_DIR / bench_id
    if bdir.exists() and bdir.parent == BENCHMARKS_DIR:
        shutil.rmtree(bdir, ignore_errors=True)
    sync_benchmarks_index()
    return True


def delete_benchmarks_batch(bench_ids: List[str]) -> int:
    """Batch delete benchmark records and their local cache directories."""
    ids = list(dict.fromkeys(bid.strip() for bid in bench_ids if bid and bid.strip()))
    if not ids:
        return 0
    init_remix_db()
    deleted_ids: List[str] = []
    with kb.get_conn() as conn:
        for bid in ids:
            row = conn.execute("SELECT id FROM benchmarks WHERE id = ?", (bid,)).fetchone()
            if not row:
                continue
            conn.execute("DELETE FROM benchmarks WHERE id = ?", (bid,))
            deleted_ids.append(bid)
    for bid in deleted_ids:
        bdir = BENCHMARKS_DIR / bid
        if bdir.exists() and bdir.parent == BENCHMARKS_DIR:
            shutil.rmtree(bdir, ignore_errors=True)
    if deleted_ids:
        sync_benchmarks_index()
    return len(deleted_ids)


def update_benchmark_feishu(
    bench_id: str,
    doc_token: str,
    doc_url: str,
    synced_at: str,
) -> Optional[Dict[str, Any]]:
    init_remix_db()
    with kb.get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE benchmarks
               SET feishu_doc_token = ?,
                   feishu_doc_url = ?,
                   feishu_synced_at = ?,
                   updated_at = ?
             WHERE id = ?
            """,
            (doc_token, doc_url, synced_at, kb.now_iso(), bench_id),
        )
        if cur.rowcount == 0:
            return None
    b = get_benchmark(bench_id)
    if b:
        _export_benchmark_files(b)
    return b


def retranscribe_benchmark(bench_id: str) -> Dict[str, Any]:
    """Re-run ASR & keyframe extraction on an existing benchmark using the current best Whisper model."""
    b = get_benchmark(bench_id)
    if not b:
        raise ValueError("对标视频不存在")
    bench_dir = BENCHMARKS_DIR / bench_id
    video_path = BENCHMARKS_DIR / b["video_rel"]
    if not video_path.exists():
        raise FileNotFoundError("原视频文件不存在")
    old_topic = b.get("remix_topic", "")
    old_script = b.get("remix_script", "")
    updated = analyze_video_into_benchmark(
        bench_id=bench_id,
        bench_dir=bench_dir,
        video_path=video_path,
        title=b["title"],
        source_url=b.get("source_url", ""),
        platform_source=b.get("platform_source", "douyin"),
        category=b.get("category", "creative"),
    )
    if old_topic or old_script:
        updated = save_remix_draft(bench_id, old_topic, old_script) or updated
    return updated


def save_remix_draft(
    bench_id: str,
    remix_topic: Optional[str] = None,
    remix_script: Optional[str] = None,
    category: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    init_remix_db()
    sets: List[str] = ["updated_at = ?"]
    vals: List[Any] = [kb.now_iso()]
    if remix_topic is not None:
        sets.append("remix_topic = ?")
        vals.append(remix_topic)
    if remix_script is not None:
        sets.append("remix_script = ?")
        vals.append(remix_script)
    if category in ("creative", "product"):
        sets.append("category = ?")
        vals.append(category)
    vals.append(bench_id)
    with kb.get_conn() as conn:
        cur = conn.execute(f"UPDATE benchmarks SET {', '.join(sets)} WHERE id = ?", vals)
        if cur.rowcount == 0:
            return None
    b = get_benchmark(bench_id)
    if b:
        _export_benchmark_files(b)
    return b


def build_remix_prompt(bench_id: str, target_topic: str = "", target_style: str = "犀利AI米白橙标") -> str:
    """Generate a ready-to-run 1:1 structural recreation prompt for AI."""
    b = get_benchmark(bench_id)
    if not b:
        raise ValueError("对标视频不存在")
    segs = b["segments"]
    topic_str = target_topic.strip() or b["remix_topic"] or "（请在此填写你要替换成的主题/产品暗线）"

    lines = [
        f"# 爆款 1:1 像素级结构复刻任务：{topic_str}",
        "",
        "## 一、对标原片骨架参数（严格复刻其节奏与钩子结构！）",
        f"- **原片标题**：{b['title']}",
        f"- **节奏画像**：{b['pacing_summary']}",
        f"- **分镜速览图**：`{BENCHMARKS_DIR.as_posix()}/{b['storyboard_rel']}`",
        f"- **目标视觉画风**：`{target_style}`（结合 `kb/STYLE_PLAYBOOK.md` 人设与 0 硬广暗线）",
        "",
        "## 二、原片逐句时间轴拆解（请逐幕对位换皮！）",
        "",
    ]
    for s in segs:
        lines.append(
            f"- **[{s['start']:04.1f}s - {s['end']:04.1f}s | {s['duration']:.1f}s | {s['role']}]**：{s['text']}"
        )

    lines += [
        "",
        "## 三、复刻执行要求（直接发给 AI 执行）",
        f"1. **保留 100% 爆款骨架**：严格对齐上面原片每一幕的**秒数占比、句式冲击力、情绪转折点**（原片前 {segs[0]['end'] if segs else 4:.1f} 秒怎么抓眼球，新稿前 {segs[0]['end'] if segs else 4:.1f} 秒就用同等力度的反常识/痛点钩子抓眼球）。",
        f"2. **彻底换皮不撞原创**：把主题完全替换为 **「{topic_str}」**，绝不照抄原片具体词句，全部改成 `{kb.CREATOR_NAME}` 接地气大白话口吻（零公文腔、零敏感词）。",
        f"3. **字数严控**：全篇净字数控制在 **{max(180, b['char_count'] - 25)} ~ {b['char_count'] + 25} 字**（适配云希 `+22%` 约 {b['duration_sec']:.0f} 秒）。",
        "4. **一步到位交付**：请输出 ① 封面三行大字、② 视频号发布描述（带 `#标签`）、③ 逐幕对位口播净稿，并可直接创建新目录用 Remotion 渲染成片。",
        "",
    ]
    return "\n".join(lines)


def create_project_from_benchmark(
    bench_id: str,
    topic: str,
    remix_script: str = "",
    style_tag: str = "犀利AI米白橙标",
    clone_template_from: str = "2026-11-19_视频号AI新闻/xili-remotion",
) -> Dict[str, Any]:
    """Create a formal project directory from a benchmark analysis + rewritten script, pre-building script.json if xili-remotion is cloned."""
    b = get_benchmark(bench_id)
    if not b:
        raise ValueError("对标视频不存在")

    res = kb.create_project_scaffold(
        topic=topic,
        content_type="video_news",
        style_tag=style_tag,
        reference_ids=[],
        clone_template_from=clone_template_from if (kb.WORKSPACE_ROOT / clone_template_from).exists() else "",
    )
    proj = res["project"]
    proj_dir = kb.WORKSPACE_ROOT / proj["folder_path"]

    # Save benchmark decomposition report inside the new project for easy reference
    prompt_md = build_remix_draft_doc(b, topic, remix_script)
    (proj_dir / "对标原片拆解与复刻稿.md").write_text(prompt_md, encoding="utf-8")

    # If user already wrote/pasted a remix script, populate the main script md & xili-remotion/content/script.json
    script_text = (remix_script or b.get("remix_script") or "").strip()
    if script_text:
        d_str = proj["date"]
        script_md = proj_dir / f"视频号新闻脚本_{d_str}.md"
        script_md.write_text(
            f"# 视频号复刻定稿：{topic}（{d_str}）\n\n> 对标原片：{b['title']}（{b['pacing_summary']}）\n\n## 定稿口播净稿\n\n{script_text}\n",
            encoding="utf-8",
        )
        # Also populate xili-remotion/content/script.json lines skeleton if cloned
        sjson_path = proj_dir / "xili-remotion" / "content" / "script.json"
        if sjson_path.exists():
            try:
                sj = json.loads(sjson_path.read_text(encoding="utf-8"))
                paras = [p.strip(" >") for p in re.split(r"\n\s*\n+", script_text) if p.strip()]
                sj["title"] = topic
                for idx, seg in enumerate(sj.get("segments", [])):
                    if idx < len(paras):
                        sents = [x.strip() for x in re.split(r"(?<=[。！？；])", paras[idx]) if x.strip()]
                        seg["lines"] = [{"text": s} for s in (sents or [paras[idx]])]
                sjson_path.write_text(json.dumps(sj, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                pass

    with kb.get_conn() as conn:
        conn.execute(
            "UPDATE benchmarks SET remix_topic = ?, remix_script = ?, created_project_id = ?, updated_at = ? WHERE id = ?",
            (topic, script_text, proj["id"], kb.now_iso(), bench_id),
        )

    kb.scan_workspace()
    kb.update_project_meta(proj["id"], {"status": "draft", "style_tag": style_tag, "title": topic})
    return {"project": kb.get_project(proj["id"]), "benchmark": get_benchmark(bench_id)}


def build_remix_draft_doc(b: Dict[str, Any], topic: str, remix_script: str) -> str:
    rows = [
        f"# 对标爆款拆解档案：{topic}",
        "",
        f"- **对标原片**：{b['title']}",
        f"- **来源链接**：{b['source_url'] or '本地导入 MP4'}",
        f"- **原片节奏**：{b['pacing_summary']}",
        f"- **原片缓存**：`{BENCHMARKS_DIR.as_posix()}/{b['video_rel']}`",
        f"- **分镜速览**：`{BENCHMARKS_DIR.as_posix()}/{b['storyboard_rel']}`",
        "",
        "## 一、原片逐句时间轴",
        "",
    ]
    for s in b["segments"]:
        rows.append(f"- `[{s['start']:04.1f}s - {s['end']:04.1f}s]` **{s['role']}**：{s['text']}")
    rows += [
        "",
        "## 二、本次 1:1 复刻新稿",
        "",
        remix_script or "（待填写或发给 AI 生成）",
        "",
    ]
    return "\n".join(rows)


# ---------------- Concurrent Background Job Queue ----------------

def _create_job(label: str, category: str = "creative") -> Dict[str, Any]:
    jid = "job_" + uuid.uuid4().hex[:10]
    now_t = time.time()
    job = {
        "id": jid,
        "label": label[:46] or "对标视频",
        "category": category,
        "stage": "queued",
        "progress": 8,
        "message": "排队等待处理...",
        "bench_id": "",
        "error": "",
        "started_at": now_t,
        "finished_at": None,
        "created_at": kb.now_iso(),
    }
    with _JOB_LOCK:
        _JOBS[jid] = job
    return dict(job)


def _update_job(jid: str, **kwargs: Any) -> None:
    with _JOB_LOCK:
        if jid in _JOBS:
            _JOBS[jid].update(kwargs)


def list_jobs() -> List[Dict[str, Any]]:
    now_t = time.time()
    with _JOB_LOCK:
        items = list(_JOBS.values())
    items.sort(key=lambda x: x["started_at"], reverse=True)
    out: List[Dict[str, Any]] = []
    for j in items[:30]:
        end_t = j["finished_at"] or now_t
        row = dict(j)
        row["elapsed_sec"] = round(max(0.0, end_t - j["started_at"]), 1)
        out.append(row)
    return out


def clear_finished_jobs() -> int:
    removed = 0
    with _JOB_LOCK:
        for jid in list(_JOBS.keys()):
            if _JOBS[jid]["stage"] in ("done", "error"):
                del _JOBS[jid]
                removed += 1
    return removed


def _split_url_chunks(raw_text: str) -> List[str]:
    lines = [ln.strip() for ln in (raw_text or "").splitlines() if ln.strip()]
    chunks: List[str] = []
    buf: List[str] = []
    for ln in lines:
        buf.append(ln)
        if re.search(r"https?://", ln):
            chunks.append(" ".join(buf))
            buf = []
    if buf and re.search(r"https?://", " ".join(buf)):
        chunks.append(" ".join(buf))
    return chunks or ([raw_text.strip()] if raw_text.strip() else [])


def submit_url_jobs(raw_text: str, category: str = "creative") -> List[Dict[str, Any]]:
    init_remix_db()
    chunks = _split_url_chunks(raw_text)
    if not chunks:
        raise ValueError("请先粘贴至少一条有效链接")

    created: List[Dict[str, Any]] = []
    for chunk in chunks:
        url, caption = extract_url_and_caption(chunk)
        if not url:
            continue
        label = caption or url
        job = _create_job(label, category=category)
        jid = job["id"]
        created.append(job)

        def _worker(job_id: str = jid, u: str = url, cap: str = caption, cat: str = category) -> None:
            bench_id = "bm_" + dt.datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:4]
            bench_dir = BENCHMARKS_DIR / bench_id
            bench_dir.mkdir(parents=True, exist_ok=True)
            out_mp4 = bench_dir / "source.mp4"
            plat = "douyin" if ("douyin" in u or "iesdouyin" in u) else "web"
            try:
                _update_job(job_id, stage="downloading", progress=20, message="正在拉取无水印视频...")
                fetched_title = _try_douyin_mobile_share(u, out_mp4)
                if not fetched_title or not out_mp4.exists():
                    fetched_title = _download_via_ytdlp(u, out_mp4)
                final_title = cap or fetched_title or "对标视频"
                _update_job(job_id, label=final_title[:46])
                b = analyze_video_into_benchmark(
                    bench_id, bench_dir, out_mp4, final_title,
                    source_url=u, platform_source=plat, category=cat,
                    on_stage=lambda st, pct, msg: _update_job(job_id, stage=st, progress=pct, message=msg),
                )
                _update_job(
                    job_id, stage="done", progress=100,
                    message=f"拆解完成（{b['duration_sec']:.0f}s · {b['char_count']}字）",
                    bench_id=b["id"], label=b["title"][:46], finished_at=time.time(),
                )
            except Exception as e:
                shutil.rmtree(bench_dir, ignore_errors=True)
                _update_job(job_id, stage="error", progress=100, message="拆解失败", error=str(e), finished_at=time.time())

        _EXECUTOR.submit(_worker)

    if not created:
        raise ValueError("未识别到有效链接，请粘贴包含 http/https 的抖音分享口令")
    return created


def submit_file_job(filename: str, file_bytes: bytes, category: str = "creative") -> Dict[str, Any]:
    init_remix_db()
    clean_title = Path(filename).stem
    job = _create_job(clean_title, category=category)
    jid = job["id"]

    def _worker() -> None:
        bench_id = "bm_" + dt.datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:4]
        bench_dir = BENCHMARKS_DIR / bench_id
        bench_dir.mkdir(parents=True, exist_ok=True)
        out_mp4 = bench_dir / "source.mp4"
        try:
            _update_job(jid, stage="audio", progress=25, message="写入本地视频...")
            out_mp4.write_bytes(file_bytes)
            b = analyze_video_into_benchmark(
                bench_id, bench_dir, out_mp4, clean_title,
                source_url="", platform_source="local_mp4", category=category,
                on_stage=lambda st, pct, msg: _update_job(jid, stage=st, progress=pct, message=msg),
            )
            _update_job(
                jid, stage="done", progress=100,
                message=f"拆解完成（{b['duration_sec']:.0f}s · {b['char_count']}字）",
                bench_id=b["id"], label=b["title"][:46], finished_at=time.time(),
            )
        except Exception as e:
            shutil.rmtree(bench_dir, ignore_errors=True)
            _update_job(jid, stage="error", progress=100, message="拆解失败", error=str(e), finished_at=time.time())

    _EXECUTOR.submit(_worker)
    return job


def submit_retranscribe_job(bench_id: str) -> Dict[str, Any]:
    b = get_benchmark(bench_id)
    if not b:
        raise ValueError("对标视频不存在")
    job = _create_job(f"重新识别：{b['title'][:36]}", category=b.get("category", "creative"))
    jid = job["id"]

    def _worker() -> None:
        try:
            bench_dir = BENCHMARKS_DIR / bench_id
            video_path = BENCHMARKS_DIR / b["video_rel"]
            old_topic = b.get("remix_topic", "")
            old_script = b.get("remix_script", "")
            updated = analyze_video_into_benchmark(
                bench_id=bench_id,
                bench_dir=bench_dir,
                video_path=video_path,
                title=b["title"],
                source_url=b.get("source_url", ""),
                platform_source=b.get("platform_source", "douyin"),
                category=b.get("category", "creative"),
                on_stage=lambda st, pct, msg: _update_job(jid, stage=st, progress=pct, message=msg),
            )
            if old_topic or old_script:
                updated = save_remix_draft(bench_id, old_topic, old_script) or updated
            _update_job(
                jid, stage="done", progress=100,
                message=f"重新识别完成（{updated['char_count']}字）",
                bench_id=bench_id, finished_at=time.time(),
            )
        except Exception as e:
            _update_job(jid, stage="error", progress=100, message="重新识别失败", error=str(e), finished_at=time.time())

    _EXECUTOR.submit(_worker)
    return job
