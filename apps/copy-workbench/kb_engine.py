# -*- coding: utf-8 -*-
"""
自媒体创作工作台 · 核心知识库与数据引擎 (kb_engine.py)
- SQLite 结构化存储（作品档案 + 视频号/公众号多时间节点指标快照）
- 自动扫描工作区历史目录，提取封面、视频、分镜、脚本、文章、模板信息
- 自动同步「人类 + AI 双读」Markdown 知识库与 catalog.json
- 智能解析公众号/视频号后台导出的 Excel / CSV / 粘贴表格，自动模糊匹配作品
- 一键生成新期项目脚手架 & 喂给 AI 的「历史爆款参考 Brief」
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import os
import re
import shutil
import sqlite3
import struct
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

WORKBENCH_DIR = Path(__file__).resolve().parent


def _load_local_env() -> None:
    env_file = WORKBENCH_DIR / ".env"
    if not env_file.exists():
        return
    for raw in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k and k not in os.environ:
            os.environ[k] = v.strip().strip('"').strip("'")


_load_local_env()

WORKSPACE_ROOT = Path(os.getenv("CREATOR_WORKSPACE_DIR") or (WORKBENCH_DIR / "workspace")).resolve()
CREATOR_NAME = os.getenv("CREATOR_NAME", "AI 创作者").strip() or "AI 创作者"
DATA_DIR = WORKBENCH_DIR / "data"
KB_DIR = WORKBENCH_DIR / "kb"
KB_ITEMS_DIR = KB_DIR / "items"
DB_PATH = DATA_DIR / "studio.db"
CATALOG_JSON_PATH = KB_DIR / "catalog.json"
INDEX_MD_PATH = KB_DIR / "INDEX.md"
PLAYBOOK_MD_PATH = KB_DIR / "STYLE_PLAYBOOK.md"

IGNORE_DIRS = {
    "_workbench",
    ".agents",
    ".agent",
    ".git",
    "__pycache__",
    "node_modules",
    ".render-cache",
    ".vscode",
}

CONTENT_TYPE_LABELS = {
    "video_news": "视频号 AI 新闻",
    "creative_video": "创意短视频 / MV",
    "article": "公众号深度图文",
    "hybrid": "视频 + 公众号双发",
}

PLATFORM_LABELS = {
    "shipinhao": "微信视频号",
    "gongzhonghao": "微信公众号",
}

DEFAULT_STYLE_PLAYBOOK = """# 个人自媒体创作方法论 & 画风资产库（STYLE PLAYBOOK）

> 本文件由创作工作台从历史已发布内容中提炼初始化，**支持在工作台内直接编辑迭代**。每次用 AI 写脚本、做视频或写公众号文章前，AI 都会优先读取本手册 + 历史高播作品卡片。

---

## 一、核心人设与表达铁律

- **定位**：`AI 自媒体实战博主`（懂技术、亲自重度实测、说大白话的实战派科技博主）
- **去 AI 味原则**：
  - 禁止公文腔、叠甲腔（绝不说“综上所述”“我们需要辩证看待”“值得注意的是”）。
  - 句句短平快、有网感、带真实体感（例：“中杯的身段，旗舰的狂”“直接贴脸硬刚”“别贪便宜踩低价特供区的坑”）。
- **「0 硬广自然种草」暗线法则**（沉淀自 `2026-11-18` / `2026-11-19` 视频号 AI 新闻）：
  - 全程 0 句叫卖，不劝买、不提“上车/包稳”。
  - 把商业转化埋进客观新闻事实里：① 顶尖新模型往往只对正规主区 Plus/Pro/Ultra 开放；② 漏洞号/低价联名特供区正在被官方锁权或清退；③ 单押一个模型已不够用，主流玩家都是御三家搭配。
  - 结尾用克制的干货钩子收口：**“我把今天实测表现和避坑清单更新进了文档，评论区留 666 发你参考。”**

---

## 二、已沉淀的 5 套成熟画风与工程模板

### 1. 犀利 AI 新闻风（视频号日更主力 · 9:16 竖屏）
- **视觉特征**：米白网格纸背景 + 黑描边硬阴影信息卡 + 橙色倾斜贴纸标签 + 飞墨红章（如「不可用」「翻车？」）+ 权威榜单与对比卡。
- **声音节奏**：Edge TTS `zh-CN-YunxiNeural`，语速 `+22%`（约 **4.8~5.0 字/秒**），总长 **58~68 秒（260~320 字）**，8 幕快切（5~12 秒/幕）。
- **封面三行大字公式**：
  - 第一行：悬念/昨日延续（例：`GPT-6.2 刚发一天就反转？`）
  - 第二行（橙色黑框斜贴纸）：今日最大炸点（例：`哈基米 4 Neon 突袭`）
  - 第三行：第二重磅或情绪锚点（例：`Claude 母公司今天敲钟上市！`）
- **可复用工程路径**：`2026-11-19_视频号AI新闻/xili-remotion`

### 2. 赛博摇滚说唱卡点 MV（高传播视觉秀 · 9:16 竖屏 60fps）
- **视觉特征**：深空赛博网格 + 霓虹青/紫/警示红动态氛围切幕 + 音频 60fps 鼓点与 12 频段频谱驱动 24 柱镜像声波 + 重鼓微震屏 + 激光斜切弹窗。
- **开场秘籍**：前 2.5 秒加电影级蓄力重鼓 Intro，先甩核心话题让路人秒懂，再炸进正歌。
- **可复用工程路径**：`2026-11-20_哈基米4Neon说唱卡点/remotion`

### 3. 国风水墨立轴（高审美炫技/文化向 · 9:16 竖屏 60fps）
- **视觉特征**：程序生成古宣纸肌理（桑皮纤维 + 茶色晕染）+ 真实毛笔行书字体 + SVG 湍流滤镜“一滴墨落纸晕开” + 朱砂印章 + 物理建模古筝配乐。
- **可复用工程路径**：`2026-11-20_兰亭序水墨5秒试片/remotion`

### 4. 历史手绘长卷 MV（大制作破圈长片 · 9:16 竖屏 30fps）
- **视觉特征**：连续横轴长卷云雾自然转场 + 骨骼动画角色随朝代换装 + 左竖排毛笔歌词 + 右竖排博物馆朱印绢签 + 局部古画人物微动。
- **可复用工程路径**：`2026-11-18_鹈鹕骑行中国古代史/film/song_借个光`

### 5. 公众号深度硬核实测长文 + 6 张信息贴图
- **结构公式**：
  1. 备选 5 个高点击标题 + 50 字内精准摘要
  2. 一针见血开场定调（反常识/金句破冰）
  3. 3~4 项硬核实测能力（必须带真实案例截图、视频卡片或跑分对比，不念通稿）
  4. 客观“不吹不黑”横向对比（御三家怎么选）
  5. 硬核避坑提醒 + 评论/后台领资料 CTA
- **视觉配图**：1 张横屏封面 + 6 张统一画风贴图（`01_cover` ~ `06_cta`）+ `公众号排版.html` 一键复制发布。
- **参考样本**：`2026-11-20_哈基米4Neon说唱卡点/文章/article.md`、`2026-10-15_Gemini4Argon`

---

## 三、交付前视觉质检 Checklist（必查）

1. **抽帧拼图自检**：视频渲染完成后必须生成 `分镜速览表.jpg`，逐格检查文字是否异常折行、字幕是否压到视频号底部交互区、元素是否重叠。
2. **TTS 读音校准**：英文缩写、小数点、版本号在 `script.json` 里单独写 `tts` 字段（如 `GPT-6.2` → `GPT 六点二`，`ANT` → `A N T`）。
3. **发布资产齐全**：主视频 `.mp4` + 竖屏封面 + 分镜速览表 + 描述文案（含 `#标签`）+ 配套 `领取资料/*.md`。
"""


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.chunks: List[str] = []
        self.skip = False

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in ("style", "script", "title"):
            self.skip = True

    def handle_endtag(self, tag: str) -> None:
        if tag in ("style", "script", "title"):
            self.skip = False
        if tag in ("p", "h1", "h2", "h3", "h4", "div", "li", "br", "tr"):
            self.chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.chunks.append(data)

    def get_text(self) -> str:
        raw = "".join(self.chunks)
        return re.sub(r"\n\s*\n+", "\n", raw).strip()


def now_iso() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_mp4_duration_sec(filepath: Path) -> Optional[float]:
    """Pure-Python MP4 moov/mvhd duration parser (fast, zero external deps)."""
    try:
        size = filepath.stat().st_size
        with filepath.open("rb") as f:
            def find_box(start: int, end: int, target: bytes) -> Optional[Tuple[int, int]]:
                pos = start
                while pos + 8 <= end:
                    f.seek(pos)
                    hdr = f.read(8)
                    if len(hdr) < 8:
                        return None
                    box_size, box_type = struct.unpack(">I4s", hdr)
                    hdr_len = 8
                    if box_size == 1:
                        ext = f.read(8)
                        if len(ext) < 8:
                            return None
                        box_size = struct.unpack(">Q", ext)[0]
                        hdr_len = 16
                    elif box_size == 0:
                        box_size = end - pos
                    if box_size < hdr_len:
                        return None
                    if box_type == target:
                        return (pos + hdr_len, min(pos + box_size, end))
                    pos += box_size
                return None

            moov = find_box(0, size, b"moov")
            if not moov:
                return None
            mvhd = find_box(moov[0], moov[1], b"mvhd")
            if not mvhd:
                return None
            f.seek(mvhd[0])
            version_flags = f.read(4)
            if len(version_flags) < 4:
                return None
            version = version_flags[0]
            if version == 1:
                data = f.read(28)
                if len(data) < 28:
                    return None
                _, _, timescale, duration = struct.unpack(">QQIQ", data)
            else:
                data = f.read(16)
                if len(data) < 16:
                    return None
                _, _, timescale, duration = struct.unpack(">IIII", data)
            if timescale > 0:
                return round(duration / timescale, 1)
    except Exception:
        return None
    return None


def get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    KB_ITEMS_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    WORKSPACE_ROOT.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    KB_ITEMS_DIR.mkdir(parents=True, exist_ok=True)
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                date TEXT NOT NULL,
                title TEXT NOT NULL,
                folder_path TEXT NOT NULL,
                content_type TEXT NOT NULL DEFAULT 'article',
                platforms_json TEXT NOT NULL DEFAULT '[]',
                style_tag TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL DEFAULT '',
                hook TEXT NOT NULL DEFAULT '',
                cta_pattern TEXT NOT NULL DEFAULT '',
                tags_json TEXT NOT NULL DEFAULT '[]',
                cover_path TEXT NOT NULL DEFAULT '',
                storyboard_path TEXT NOT NULL DEFAULT '',
                videos_json TEXT NOT NULL DEFAULT '[]',
                images_json TEXT NOT NULL DEFAULT '[]',
                docs_json TEXT NOT NULL DEFAULT '[]',
                template_path TEXT NOT NULL DEFAULT '',
                script_excerpt TEXT NOT NULL DEFAULT '',
                review_notes TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'published',
                starred INTEGER NOT NULL DEFAULT 0,
                custom_meta_locked INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS metrics_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                platform TEXT NOT NULL,
                checkpoint TEXT NOT NULL DEFAULT 'latest',
                views INTEGER NOT NULL DEFAULT 0,
                completion_rate REAL,
                likes INTEGER NOT NULL DEFAULT 0,
                shares INTEGER NOT NULL DEFAULT 0,
                favorites INTEGER NOT NULL DEFAULT 0,
                comments INTEGER NOT NULL DEFAULT 0,
                leads_666 INTEGER NOT NULL DEFAULT 0,
                new_followers INTEGER NOT NULL DEFAULT 0,
                source TEXT NOT NULL DEFAULT 'manual',
                note TEXT NOT NULL DEFAULT '',
                recorded_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_metrics_project_platform
                ON metrics_snapshots(project_id, platform, recorded_at DESC, id DESC);

            CREATE TABLE IF NOT EXISTS ignored_projects (
                id TEXT PRIMARY KEY,
                deleted_at TEXT NOT NULL
            );
            """
        )
    if not PLAYBOOK_MD_PATH.exists():
        PLAYBOOK_MD_PATH.write_text(DEFAULT_STYLE_PLAYBOOK, encoding="utf-8")


def _rel(path: Path) -> str:
    return path.relative_to(WORKSPACE_ROOT).as_posix()


def _extract_html_text(path: Path, max_chars: int = 3000) -> str:
    try:
        raw = path.read_text(encoding="utf-8", errors="ignore")
        parser = _HTMLTextExtractor()
        parser.feed(raw)
        return parser.get_text()[:max_chars]
    except Exception:
        return ""


def _read_text_safe(path: Path, max_chars: int = 4000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")[:max_chars]
    except Exception:
        return ""


def _parse_project_folder(folder: Path) -> Optional[Dict[str, Any]]:
    name = folder.name
    # Collect relevant files (skip node_modules / .render-cache / out)
    videos: List[Dict[str, Any]] = []
    images: List[Dict[str, Any]] = []
    docs: List[Dict[str, Any]] = []
    all_files: List[Path] = []
    template_path = ""

    for root, dirs, files in os.walk(folder):
        dirs[:] = [
            d for d in dirs
            if d not in IGNORE_DIRS and d != "out" and not d.startswith(".")
        ]
        rpath = Path(root)
        # Detect reusable render template folder
        if not template_path:
            if rpath.name in ("xili-remotion", "remotion") and (rpath / "package.json").exists():
                template_path = _rel(rpath)
            elif (rpath / "render_mv.py").exists():
                template_path = _rel(rpath)

        depth = len(rpath.relative_to(folder).parts)
        if depth > 3:
            continue

        for fname in sorted(files):
            fp = rpath / fname
            all_files.append(fp)
            ext = fp.suffix.lower()
            rel_p = _rel(fp)
            if ext == ".mp4":
                # Skip duplicate "-1.mp4" if primary exists, still include but sort primary first
                dur = get_mp4_duration_sec(fp)
                videos.append({
                    "name": fname,
                    "path": rel_p,
                    "size_mb": round(fp.stat().st_size / (1024 * 1024), 2),
                    "duration_sec": dur,
                    "depth": depth,
                })
            elif ext in (".png", ".jpg", ".jpeg", ".webp"):
                role = "image"
                low = fname.lower()
                if "分镜" in fname or "contact" in low:
                    role = "storyboard"
                elif "封面" in fname or "cover" in low or "海报" in fname:
                    role = "cover"
                elif "贴图" in rel_p:
                    role = "sticker"
                images.append({
                    "name": fname,
                    "path": rel_p,
                    "role": role,
                    "depth": depth,
                })
            elif ext in (".md", ".html", ".json", ".srt", ".docx"):
                if fname in ("package.json", "package-lock.json", "tsconfig.json"):
                    continue
                if "cover_template.html" in fname:
                    continue
                role = "doc"
                if "脚本" in fname or fname == "script.json":
                    role = "script"
                elif fname == "article.md" or "公众号文章" in fname:
                    role = "article"
                elif "公众号排版" in fname:
                    role = "wechat_html"
                elif "情报池" in fname:
                    role = "intel"
                elif "领取资料" in rel_p or "提示词" in fname or "指南" in fname:
                    role = "lead_magnet"
                elif fname.lower() == "readme.md":
                    role = "readme"
                elif ext == ".srt":
                    role = "subtitle"
                elif "demos/" in rel_p:
                    role = "demo_html"
                docs.append({
                    "name": fname,
                    "path": rel_p,
                    "role": role,
                    "depth": depth,
                })

    if not all_files:
        return None  # Skip completely empty placeholder folders

    # Sort videos: shallow depth first, non "-1.mp4" first, larger main cut first
    videos.sort(key=lambda v: (v["depth"], "-1.mp4" in v["name"], "试片" in v["name"] and len(videos) > 1, -v["size_mb"]))
    for v in videos:
        v.pop("depth", None)

    # Pick cover & storyboard
    cover_candidates = [img for img in images if img["role"] == "cover"]
    cover_candidates.sort(key=lambda i: (i["depth"], "横屏" in i["name"], not i["name"].endswith(".png")))
    cover_path = cover_candidates[0]["path"] if cover_candidates else (images[0]["path"] if images else "")

    sb_candidates = [img for img in images if img["role"] == "storyboard"]
    storyboard_path = sb_candidates[0]["path"] if sb_candidates else ""

    for img in images:
        img.pop("depth", None)
    for d in docs:
        d.pop("depth", None)

    # Parse date & base topic from folder name
    m = re.match(r"^(\d{4}-\d{2}-\d{2})[_-](.+)$", name)
    date_str = m.group(1) if m else dt.datetime.fromtimestamp(folder.stat().st_mtime).strftime("%Y-%m-%d")
    topic_raw = m.group(2) if m else name

    # Determine content_type, platforms, style_tag
    has_video = len(videos) > 0
    has_article = any(d["role"] in ("article", "wechat_html") for d in docs)
    has_scaffold_brief = any(d["name"] == "今日选题与参考.md" for d in docs)
    is_scratch_name = any(kw in name for kw in ("素材", "草稿", "临时", "备份"))
    if not has_video and not has_article and not has_scaffold_brief:
        if is_scratch_name or not cover_path:
            return None  # Skip pure scratch/material folders with no deliverables

    has_news_script = (
        any("新闻脚本" in d["name"] or "视频号脚本" in d["name"] for d in docs)
        or "AI新闻" in name
        or "xili-remotion" in template_path
    )

    if has_video and has_article:
        content_type = "hybrid"
        platforms = ["shipinhao", "gongzhonghao"]
    elif has_news_script:
        content_type = "video_news"
        platforms = ["shipinhao"]
    elif has_video:
        content_type = "creative_video"
        platforms = ["shipinhao"]
    else:
        content_type = "article"
        platforms = ["gongzhonghao"]

    style_tag = "深度硬核图文"
    if "xili-remotion" in template_path or has_news_script:
        style_tag = "犀利AI米白橙标"
    elif "国风" in name and "3D" in name.upper():
        style_tag = "国风3D卡点MV"
    elif "说唱" in name:
        style_tag = "赛博摇滚卡点MV + 深度测评" if has_article else "赛博摇滚卡点MV"
    elif "卡点" in name:
        style_tag = "电影级丝滑卡点"
    elif "水墨" in name or "兰亭" in name:
        style_tag = "国风水墨立轴"
    elif "3D动画" in name or "故事3D" in name:
        style_tag = "3D故事动画"
    elif "Blender" in name or "3D" in name.upper():
        style_tag = "Blender 3D视觉" if has_video else "3D视觉贴图"
    elif "鹈鹕" in name or "长卷" in name:
        style_tag = "历史手绘长卷MV"
    elif "漫剧" in name:
        style_tag = "AI工具实操图文"
    elif "视频号" in name and has_video:
        style_tag = "视频号短视频"

    # Extract rich text, title, hook, summary, CTA
    title = topic_raw
    hook = ""
    summary = ""
    cta_pattern = ""
    excerpt_parts: List[str] = []

    script_json_doc = next((d for d in docs if d["name"] == "script.json"), None)
    script_md_doc = next((d for d in docs if d["role"] == "script" and d["name"].endswith(".md")), None)
    article_md_doc = next((d for d in docs if d["role"] == "article" and d["name"].endswith(".md")), None)
    article_docx_doc = next((d for d in docs if d["name"].endswith(".docx")), None)
    wechat_html_doc = next((d for d in docs if d["role"] == "wechat_html"), None)
    readme_doc = next((d for d in docs if d["role"] == "readme"), None)

    if article_docx_doc and title == topic_raw:
        try:
            import docx as _docx
            doc_obj = _docx.Document(str(WORKSPACE_ROOT / article_docx_doc["path"]))
            paras = [p.text.strip() for p in doc_obj.paragraphs if p.text.strip()]
            if paras and 6 <= len(paras[0]) <= 80:
                title = paras[0]
        except Exception:
            pass

    if script_json_doc:
        try:
            sj = json.loads((WORKSPACE_ROOT / script_json_doc["path"]).read_text(encoding="utf-8"))
            if sj.get("title"):
                title = sj["title"]
            segs = sj.get("segments", [])
            if segs:
                first_lines = [ln.get("text", "") for ln in segs[0].get("lines", [])]
                hook = "".join(first_lines).strip()
                last_lines = [ln.get("text", "") for ln in segs[-1].get("lines", [])]
                cta_pattern = "".join(last_lines).strip()
                all_lines = [ln.get("text", "") for s in segs for ln in s.get("lines", [])]
                excerpt_parts.append("【口播脚本】" + " ".join(all_lines))
        except Exception:
            pass

    if script_md_doc:
        txt = _read_text_safe(WORKSPACE_ROOT / script_md_doc["path"], 3500)
        excerpt_parts.append(txt[:2000])
        m_desc = re.search(r"视频号(?:描述|发布)文案\*?\*?[：:]\s*\n\s*(.+)", txt)
        if m_desc and not summary:
            summary = m_desc.group(1).strip()
        if not hook:
            m_hook = re.search(r"\*\*1\.\s*Hook\*\*.*?\n", txt)
            if m_hook:
                hook = m_hook.group(0).strip()

    if article_md_doc:
        txt = _read_text_safe(WORKSPACE_ROOT / article_md_doc["path"], 3500)
        excerpt_parts.append(txt[:2000])
        m_h1 = re.search(r"^#\s+(.+)$", txt, re.M)
        if m_h1:
            t_clean = m_h1.group(1).replace("公众号文章：", "").strip()
            if title == topic_raw:
                title = t_clean
        m_abs = re.search(r"公众号摘要建议[^\n]*\n>\s*(.+)", txt)
        if m_abs:
            summary = m_abs.group(1).strip()
        if not hook:
            m_first_h2 = re.search(r"^##\s+[一二三1-9、.\s]*(.+)$", txt, re.M)
            if m_first_h2:
                hook = m_first_h2.group(1).strip()

    if wechat_html_doc and (not summary or title == topic_raw):
        htxt = _extract_html_text(WORKSPACE_ROOT / wechat_html_doc["path"], 2500)
        if htxt:
            excerpt_parts.append(htxt[:1800])
            lines = [ln.strip() for ln in htxt.splitlines() if ln.strip() and "wechat_layout" not in ln and "作者：" not in ln]
            if lines:
                if title == topic_raw and len(lines[0]) >= 6 and len(lines[0]) <= 60:
                    title = lines[0]
                if not hook and len(lines) > 1:
                    hook = lines[1][:120]
                if not summary:
                    summary = " ".join(lines[1:4])[:180]

    if readme_doc and not summary:
        rtxt = _read_text_safe(WORKSPACE_ROOT / readme_doc["path"], 2500)
        excerpt_parts.append(rtxt[:1800])
        m_h1 = re.search(r"^#\s+(.+)$", rtxt, re.M)
        if m_h1 and title == topic_raw:
            title = m_h1.group(1).strip()
        lines = [
            re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", ln).strip("-# *")
            for ln in rtxt.splitlines()
            if ln.strip() and not ln.startswith("#")
        ]
        if lines:
            summary = " ".join(lines[:2])[:200]
            if not hook:
                hook = lines[0][:120]

    # Fallback: if there is any markdown doc and summary is still empty, extract from first md
    if not summary:
        any_md = next((d for d in docs if d["name"].endswith(".md")), None)
        if any_md:
            mtxt = _read_text_safe(WORKSPACE_ROOT / any_md["path"], 2500)
            excerpt_parts.append(mtxt[:1800])
            m_h1 = re.search(r"^#\s+(.+)$", mtxt, re.M)
            if m_h1 and title == topic_raw:
                title = m_h1.group(1).strip()
            lines = [
                re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", ln).strip("-# *> ")
                for ln in mtxt.splitlines()
                if ln.strip() and not ln.startswith("#") and not ln.startswith("---")
            ]
            if lines:
                summary = " ".join(lines[:2])[:200]
                if not hook:
                    hook = lines[0][:120]

    # Clean markdown links from hook & summary
    hook = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", hook).strip()
    summary = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", summary).strip()

    if not summary:
        if "兰亭" in name:
            title = "《兰亭序 · 一滴墨入兰亭》5秒水墨立轴试片"
            summary = "60fps 纯代码 Remotion 国风水墨短片：程序生成古宣纸肌理、SVG 墨滴晕开动画与物理建模五声音阶古筝配乐。"
            hook = "一滴墨落宣纸毛边晕开，行书如行云流水"
        else:
            summary = f"{topic_raw}（包含 {len(videos)} 个视频、{len(images)} 张视觉素材、{len(docs)} 份文档）"

    if not cta_pattern:
        full_blob = "\n".join(excerpt_parts)
        if "666" in full_blob:
            cta_pattern = "评论区留 666 领资料/避坑指南"
        elif any(d["role"] == "lead_magnet" for d in docs):
            cta_pattern = "文末/后台领取配套资料包"

    # Extract tags
    tags: List[str] = []
    blob_all = f"{name} {title} {summary} " + "\n".join(excerpt_parts)
    for kw in [
        "哈基米", "Gemini", "GPT-6.2", "Claude", "GrokBot", "OpenAI", "AI新闻",
        "Remotion", "说唱卡点", "水墨国风", "漫剧分镜", "鹈鹕骑行", "账号风控", "御三家", "666领资料"
    ]:
        if kw.lower() in blob_all.lower() and kw not in tags:
            tags.append(kw)
    if not tags:
        tags.append(style_tag)

    return {
        "id": name,
        "date": date_str,
        "title": title,
        "folder_path": name,
        "content_type": content_type,
        "platforms": platforms,
        "style_tag": style_tag,
        "summary": summary[:360],
        "hook": hook[:240],
        "cta_pattern": cta_pattern[:160],
        "tags": tags[:10],
        "cover_path": cover_path,
        "storyboard_path": storyboard_path,
        "videos": videos,
        "images": images[:30],
        "docs": docs[:30],
        "template_path": template_path,
        "script_excerpt": "\n\n".join(excerpt_parts)[:5000],
    }


def scan_workspace() -> Dict[str, Any]:
    """Scan workspace folders and upsert into SQLite without clobbering user edits/metrics."""
    init_db()
    added = 0
    updated = 0
    removed = 0
    skipped_empty: List[str] = []
    seen_ids: set[str] = set()
    ts = now_iso()

    with get_conn() as conn:
        ignored_ids = {r["id"] for r in conn.execute("SELECT id FROM ignored_projects").fetchall()}
        for entry in sorted(WORKSPACE_ROOT.iterdir(), key=lambda p: p.name):
            if not entry.is_dir():
                continue
            if entry.name in IGNORE_DIRS or entry.name.startswith(".") or entry.name.startswith("_"):
                continue
            if entry.name in ignored_ids:
                continue
            parsed = _parse_project_folder(entry)
            if parsed is None:
                skipped_empty.append(entry.name)
                continue
            seen_ids.add(parsed["id"])

            existing = conn.execute(
                "SELECT id, custom_meta_locked FROM projects WHERE id = ?",
                (parsed["id"],),
            ).fetchone()

            if existing is None:
                init_status = "draft"
                conn.execute(
                    """
                    INSERT INTO projects (
                        id, date, title, folder_path, content_type, platforms_json,
                        style_tag, summary, hook, cta_pattern, tags_json,
                        cover_path, storyboard_path, videos_json, images_json, docs_json,
                        template_path, script_excerpt, review_notes, status, starred,
                        custom_meta_locked, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, 0, 0, ?, ?)
                    """,
                    (
                        parsed["id"],
                        parsed["date"],
                        parsed["title"],
                        parsed["folder_path"],
                        parsed["content_type"],
                        json.dumps(parsed["platforms"], ensure_ascii=False),
                        parsed["style_tag"],
                        parsed["summary"],
                        parsed["hook"],
                        parsed["cta_pattern"],
                        json.dumps(parsed["tags"], ensure_ascii=False),
                        parsed["cover_path"],
                        parsed["storyboard_path"],
                        json.dumps(parsed["videos"], ensure_ascii=False),
                        json.dumps(parsed["images"], ensure_ascii=False),
                        json.dumps(parsed["docs"], ensure_ascii=False),
                        parsed["template_path"],
                        parsed["script_excerpt"],
                        init_status,
                        ts,
                        ts,
                    ),
                )
                added += 1
            else:
                if existing["custom_meta_locked"]:
                    # Refresh discovered file assets only, keep user-edited metadata intact
                    conn.execute(
                        """
                        UPDATE projects SET
                            cover_path = CASE WHEN cover_path = '' THEN ? ELSE cover_path END,
                            storyboard_path = ?,
                            videos_json = ?,
                            images_json = ?,
                            docs_json = ?,
                            template_path = ?,
                            script_excerpt = ?,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            parsed["cover_path"],
                            parsed["storyboard_path"],
                            json.dumps(parsed["videos"], ensure_ascii=False),
                            json.dumps(parsed["images"], ensure_ascii=False),
                            json.dumps(parsed["docs"], ensure_ascii=False),
                            parsed["template_path"],
                            parsed["script_excerpt"],
                            ts,
                            parsed["id"],
                        ),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE projects SET
                            date = ?, title = ?, content_type = ?, platforms_json = ?,
                            style_tag = ?, summary = ?, hook = ?, cta_pattern = ?,
                            tags_json = ?, cover_path = ?, storyboard_path = ?,
                            videos_json = ?, images_json = ?, docs_json = ?,
                            template_path = ?, script_excerpt = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            parsed["date"],
                            parsed["title"],
                            parsed["content_type"],
                            json.dumps(parsed["platforms"], ensure_ascii=False),
                            parsed["style_tag"],
                            parsed["summary"],
                            parsed["hook"],
                            parsed["cta_pattern"],
                            json.dumps(parsed["tags"], ensure_ascii=False),
                            parsed["cover_path"],
                            parsed["storyboard_path"],
                            json.dumps(parsed["videos"], ensure_ascii=False),
                            json.dumps(parsed["images"], ensure_ascii=False),
                            json.dumps(parsed["docs"], ensure_ascii=False),
                            parsed["template_path"],
                            parsed["script_excerpt"],
                            ts,
                            parsed["id"],
                        ),
                    )
                updated += 1

        # Remove stale projects whose folders were deleted or excluded (keep if metrics exist? no, if folder is gone remove cleanly)
        existing_rows = conn.execute("SELECT id FROM projects").fetchall()
        for r in existing_rows:
            if r["id"] not in seen_ids:
                conn.execute("DELETE FROM projects WHERE id = ?", (r["id"],))
                removed += 1

    sync_markdown_kb()
    return {"added": added, "updated": updated, "removed": removed, "skipped_empty": skipped_empty}


def _row_to_project(row: sqlite3.Row, conn: sqlite3.Connection) -> Dict[str, Any]:
    pid = row["id"]
    snaps = conn.execute(
        """
        SELECT * FROM metrics_snapshots
        WHERE project_id = ?
        ORDER BY recorded_at DESC, id DESC
        """,
        (pid,),
    ).fetchall()

    latest: Dict[str, Optional[Dict[str, Any]]] = {"shipinhao": None, "gongzhonghao": None}
    history: List[Dict[str, Any]] = []
    for s in snaps:
        item = dict(s)
        history.append(item)
        plat = item["platform"]
        if plat in latest and latest[plat] is None:
            latest[plat] = item

    sph_views = latest["shipinhao"]["views"] if latest["shipinhao"] else 0
    gzh_reads = latest["gongzhonghao"]["reads" if "reads" in latest["gongzhonghao"] else "views"] if latest["gongzhonghao"] else 0
    total_exposure = (sph_views or 0) + (gzh_reads or 0)

    return {
        "id": pid,
        "date": row["date"],
        "title": row["title"],
        "folder_path": row["folder_path"],
        "content_type": row["content_type"],
        "content_type_label": CONTENT_TYPE_LABELS.get(row["content_type"], row["content_type"]),
        "platforms": json.loads(row["platforms_json"] or "[]"),
        "style_tag": row["style_tag"],
        "summary": row["summary"],
        "hook": row["hook"],
        "cta_pattern": row["cta_pattern"],
        "tags": json.loads(row["tags_json"] or "[]"),
        "cover_path": row["cover_path"],
        "storyboard_path": row["storyboard_path"],
        "videos": json.loads(row["videos_json"] or "[]"),
        "images": json.loads(row["images_json"] or "[]"),
        "docs": json.loads(row["docs_json"] or "[]"),
        "template_path": row["template_path"],
        "script_excerpt": row["script_excerpt"],
        "review_notes": row["review_notes"],
        "status": row["status"],
        "starred": bool(row["starred"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "metrics_latest": latest,
        "metrics_history": list(reversed(history)),  # chronological for charts
        "total_exposure": total_exposure,
        "shipinhao_views": sph_views or 0,
        "gongzhonghao_reads": gzh_reads or 0,
        "leads_666": (latest["shipinhao"]["leads_666"] if latest["shipinhao"] else 0) or 0,
        "completion_rate": latest["shipinhao"]["completion_rate"] if latest["shipinhao"] else None,
    }


def list_projects(
    q: str = "",
    content_type: str = "",
    platform: str = "",
    style_tag: str = "",
    sort_by: str = "date",
) -> List[Dict[str, Any]]:
    init_db()
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM projects ORDER BY date DESC, id DESC").fetchall()
        items = [_row_to_project(r, conn) for r in rows]

    if q:
        ql = q.strip().lower()
        items = [
            it for it in items
            if ql in it["title"].lower()
            or ql in it["id"].lower()
            or ql in it["summary"].lower()
            or ql in it["hook"].lower()
            or ql in it["style_tag"].lower()
            or ql in it["review_notes"].lower()
            or ql in it["script_excerpt"].lower()
            or any(ql in t.lower() for t in it["tags"])
        ]
    if content_type:
        items = [it for it in items if it["content_type"] == content_type]
    if platform:
        items = [it for it in items if platform in it["platforms"]]
    if style_tag:
        items = [it for it in items if style_tag in it["style_tag"]]

    if sort_by == "views":
        items.sort(key=lambda x: (x["shipinhao_views"], x["total_exposure"], x["date"]), reverse=True)
    elif sort_by == "reads":
        items.sort(key=lambda x: (x["gongzhonghao_reads"], x["total_exposure"], x["date"]), reverse=True)
    elif sort_by == "exposure":
        items.sort(key=lambda x: (x["total_exposure"], x["date"]), reverse=True)
    elif sort_by == "leads":
        items.sort(key=lambda x: (x["leads_666"], x["shipinhao_views"], x["date"]), reverse=True)
    elif sort_by == "starred":
        items.sort(key=lambda x: (x["starred"], x["total_exposure"], x["date"]), reverse=True)
    else:
        items.sort(key=lambda x: (x["date"], x["id"]), reverse=True)
    return items


def get_project(project_id: str) -> Optional[Dict[str, Any]]:
    init_db()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not row:
            return None
        return _row_to_project(row, conn)


def update_project_meta(project_id: str, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    init_db()
    allowed = {
        "title", "date", "content_type", "style_tag", "summary",
        "hook", "cta_pattern", "review_notes", "status", "starred",
    }
    lock_fields = {"title", "date", "content_type", "style_tag", "summary", "hook", "cta_pattern", "tags", "platforms"}
    sets: List[str] = ["updated_at = ?"]
    vals: List[Any] = [now_iso()]
    if any(k in payload for k in lock_fields):
        sets.append("custom_meta_locked = 1")

    for k in allowed:
        if k in payload:
            sets.append(f"{k} = ?")
            vals.append(int(bool(payload[k])) if k == "starred" else payload[k])
    if "tags" in payload:
        sets.append("tags_json = ?")
        vals.append(json.dumps(payload["tags"], ensure_ascii=False))
    if "platforms" in payload:
        sets.append("platforms_json = ?")
        vals.append(json.dumps(payload["platforms"], ensure_ascii=False))

    vals.append(project_id)
    with get_conn() as conn:
        cur = conn.execute(f"UPDATE projects SET {', '.join(sets)} WHERE id = ?", vals)
        if cur.rowcount == 0:
            return None
    sync_markdown_kb()
    return get_project(project_id)


def delete_project(project_id: str, delete_files: bool = False) -> bool:
    """Remove a project from the workbench DB/KB, optionally deleting its local folder."""
    init_db()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, folder_path FROM projects WHERE id = ?",
            (project_id,),
        ).fetchone()
        if not row:
            return False
        folder_path = row["folder_path"]
        conn.execute("DELETE FROM metrics_snapshots WHERE project_id = ?", (project_id,))
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        if delete_files:
            conn.execute("DELETE FROM ignored_projects WHERE id = ?", (project_id,))
        else:
            conn.execute(
                "INSERT OR REPLACE INTO ignored_projects (id, deleted_at) VALUES (?, ?)",
                (project_id, now_iso()),
            )

    if delete_files and folder_path:
        target = (WORKSPACE_ROOT / folder_path).resolve()
        root = WORKSPACE_ROOT.resolve()
        if target.parent == root and target.exists() and target.is_dir():
            shutil.rmtree(target)

    sync_markdown_kb()
    return True


def delete_projects_batch(project_ids: List[str], delete_files: bool = False) -> int:
    """Batch remove projects from the workbench DB/KB, optionally deleting local folders."""
    ids = list(dict.fromkeys(pid.strip() for pid in project_ids if pid and pid.strip()))
    if not ids:
        return 0
    init_db()
    ts = now_iso()
    to_remove_folders: List[str] = []
    deleted = 0
    with get_conn() as conn:
        for pid in ids:
            row = conn.execute(
                "SELECT id, folder_path FROM projects WHERE id = ?",
                (pid,),
            ).fetchone()
            if not row:
                continue
            deleted += 1
            if row["folder_path"]:
                to_remove_folders.append(row["folder_path"])
            conn.execute("DELETE FROM metrics_snapshots WHERE project_id = ?", (pid,))
            conn.execute("DELETE FROM projects WHERE id = ?", (pid,))
            if delete_files:
                conn.execute("DELETE FROM ignored_projects WHERE id = ?", (pid,))
            else:
                conn.execute(
                    "INSERT OR REPLACE INTO ignored_projects (id, deleted_at) VALUES (?, ?)",
                    (pid, ts),
                )

    if delete_files and to_remove_folders:
        root = WORKSPACE_ROOT.resolve()
        for folder_path in to_remove_folders:
            target = (WORKSPACE_ROOT / folder_path).resolve()
            if target.parent == root and target.exists() and target.is_dir():
                shutil.rmtree(target)

    if deleted > 0:
        sync_markdown_kb()
    return deleted


def log_metrics(
    project_id: str,
    platform: str,
    views: int = 0,
    completion_rate: Optional[float] = None,
    likes: int = 0,
    shares: int = 0,
    favorites: int = 0,
    comments: int = 0,
    leads_666: int = 0,
    new_followers: int = 0,
    checkpoint: str = "latest",
    source: str = "manual",
    note: str = "",
    recorded_at: Optional[str] = None,
) -> Dict[str, Any]:
    init_db()
    if platform not in ("shipinhao", "gongzhonghao"):
        raise ValueError(f"Unsupported platform: {platform}")
    ts = recorded_at or now_iso()
    with get_conn() as conn:
        row = conn.execute("SELECT id, platforms_json FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not row:
            raise ValueError(f"Project not found: {project_id}")
        # Ensure platform is in project's platforms list & auto-mark published when views > 0
        plats = json.loads(row["platforms_json"] or "[]")
        if platform not in plats:
            plats.append(platform)
            conn.execute(
                "UPDATE projects SET platforms_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(plats, ensure_ascii=False), now_iso(), project_id),
            )
        if int(views or 0) > 0:
            conn.execute(
                "UPDATE projects SET status = 'published', updated_at = ? WHERE id = ?",
                (now_iso(), project_id),
            )
        cur = conn.execute(
            """
            INSERT INTO metrics_snapshots (
                project_id, platform, checkpoint, views, completion_rate,
                likes, shares, favorites, comments, leads_666, new_followers,
                source, note, recorded_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                project_id,
                platform,
                checkpoint or "latest",
                int(views or 0),
                float(completion_rate) if completion_rate is not None and completion_rate != "" else None,
                int(likes or 0),
                int(shares or 0),
                int(favorites or 0),
                int(comments or 0),
                int(leads_666 or 0),
                int(new_followers or 0),
                source or "manual",
                note or "",
                ts,
            ),
        )
        snap_id = cur.lastrowid

    sync_markdown_kb()
    proj = get_project(project_id)
    return {"snapshot_id": snap_id, "project": proj}


def delete_metric_snapshot(snapshot_id: int) -> bool:
    init_db()
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM metrics_snapshots WHERE id = ?", (snapshot_id,))
        ok = cur.rowcount > 0
    if ok:
        sync_markdown_kb()
    return ok


def get_dashboard_summary() -> Dict[str, Any]:
    projects = list_projects(sort_by="date")
    total_projects = len(projects)
    total_sph_views = sum(p["shipinhao_views"] for p in projects)
    total_gzh_reads = sum(p["gongzhonghao_reads"] for p in projects)
    total_leads = sum(p["leads_666"] for p in projects)
    total_likes = sum(
        ((p["metrics_latest"]["shipinhao"] or {}).get("likes", 0) or 0)
        + ((p["metrics_latest"]["gongzhonghao"] or {}).get("likes", 0) or 0)
        for p in projects
    )
    total_shares = sum(
        ((p["metrics_latest"]["shipinhao"] or {}).get("shares", 0) or 0)
        + ((p["metrics_latest"]["gongzhonghao"] or {}).get("shares", 0) or 0)
        for p in projects
    )
    total_followers = sum(
        ((p["metrics_latest"]["shipinhao"] or {}).get("new_followers", 0) or 0)
        + ((p["metrics_latest"]["gongzhonghao"] or {}).get("new_followers", 0) or 0)
        for p in projects
    )
    comp_rates = [p["completion_rate"] for p in projects if p["completion_rate"] is not None]
    avg_completion = round(sum(comp_rates) / len(comp_rates), 1) if comp_rates else None

    video_count = sum(1 for p in projects if len(p["videos"]) > 0)
    article_count = sum(1 for p in projects if "gongzhonghao" in p["platforms"])
    tracked_count = sum(1 for p in projects if p["total_exposure"] > 0)
    published_count = sum(1 for p in projects if p["status"] == "published")

    top_videos = sorted(
        [p for p in projects if "shipinhao" in p["platforms"] or len(p["videos"]) > 0],
        key=lambda x: (x["shipinhao_views"], x["leads_666"], x["date"]),
        reverse=True,
    )[:6]
    top_articles = sorted(
        [p for p in projects if "gongzhonghao" in p["platforms"]],
        key=lambda x: (x["gongzhonghao_reads"], x["date"]),
        reverse=True,
    )[:6]

    timeline = [
        {
            "id": p["id"],
            "date": p["date"],
            "title": p["title"],
            "shipinhao_views": p["shipinhao_views"],
            "gongzhonghao_reads": p["gongzhonghao_reads"],
            "leads_666": p["leads_666"],
        }
        for p in sorted(projects, key=lambda x: (x["date"], x["id"]))
    ]

    styles = sorted(list({p["style_tag"] for p in projects if p["style_tag"]}))

    return {
        "stats": {
            "total_projects": total_projects,
            "published_count": published_count,
            "video_count": video_count,
            "article_count": article_count,
            "tracked_count": tracked_count,
            "total_sph_views": total_sph_views,
            "total_gzh_reads": total_gzh_reads,
            "total_exposure": total_sph_views + total_gzh_reads,
            "total_leads_666": total_leads,
            "total_likes": total_likes,
            "total_shares": total_shares,
            "total_followers": total_followers,
            "avg_completion_rate": avg_completion,
        },
        "top_videos": top_videos,
        "top_articles": top_articles,
        "timeline": timeline,
        "styles": styles,
    }


def _fmt_num(n: Optional[int]) -> str:
    if not n:
        return "待录入"
    if n >= 10000:
        return f"{n / 10000:.2f}万 ({n:,})"
    return f"{n:,}"


def sync_markdown_kb() -> None:
    """Export SQLite data into human + AI readable Markdown KB and catalog.json."""
    KB_ITEMS_DIR.mkdir(parents=True, exist_ok=True)
    summary_data = get_dashboard_summary()
    projects = list_projects(sort_by="date")

    # 1. catalog.json
    catalog_payload = {
        "generated_at": now_iso(),
        "workspace_root": str(WORKSPACE_ROOT),
        "stats": summary_data["stats"],
        "projects": [
            {
                "id": p["id"],
                "date": p["date"],
                "title": p["title"],
                "content_type": p["content_type"],
                "platforms": p["platforms"],
                "style_tag": p["style_tag"],
                "summary": p["summary"],
                "hook": p["hook"],
                "cta_pattern": p["cta_pattern"],
                "tags": p["tags"],
                "cover_path": p["cover_path"],
                "storyboard_path": p["storyboard_path"],
                "videos": p["videos"],
                "template_path": p["template_path"],
                "review_notes": p["review_notes"],
                "status": p["status"],
                "starred": p["starred"],
                "metrics_latest": p["metrics_latest"],
                "shipinhao_views": p["shipinhao_views"],
                "gongzhonghao_reads": p["gongzhonghao_reads"],
                "leads_666": p["leads_666"],
                "completion_rate": p["completion_rate"],
            }
            for p in projects
        ],
    }
    CATALOG_JSON_PATH.write_text(
        json.dumps(catalog_payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # 2. Per-item Markdown cards (and prune orphaned cards)
    active_card_names = {f"{p['id']}.md" for p in projects}
    for old_md in KB_ITEMS_DIR.glob("*.md"):
        if old_md.name not in active_card_names:
            old_md.unlink(missing_ok=True)
    for p in projects:
        sph = p["metrics_latest"]["shipinhao"]
        gzh = p["metrics_latest"]["gongzhonghao"]
        lines = [
            f"# {p['title']}",
            "",
            f"- **项目 ID / 目录**：`{p['id']}`",
            f"- **发布日期**：`{p['date']}` ｜ **类型**：`{p['content_type_label']}` ｜ **画风模板**：`{p['style_tag']}`",
            f"- **发布平台**：{', '.join(PLATFORM_LABELS.get(x, x) for x in p['platforms']) or '未指定'}",
            f"- **标签**：{' '.join('`' + t + '`' for t in p['tags'])}",
            f"- **星标参考**：{'⭐ 重点爆款/参考样本' if p['starred'] else '常规档案'}",
            "",
            "## 一、数据表现（最新快照）",
            "",
        ]
        if sph:
            comp = f"{sph['completion_rate']}%" if sph["completion_rate"] is not None else "-"
            lines.append(
                f"- **微信视频号**（`{sph['checkpoint']}` @ {sph['recorded_at']}）：播放 **{_fmt_num(sph['views'])}** ｜ 完播率 **{comp}** ｜ 点赞 **{sph['likes']}** ｜ 转发 **{sph['shares']}** ｜ 收藏/推荐 **{sph['favorites']}** ｜ 评论 **{sph['comments']}** ｜ 666线索 **{sph['leads_666']}** ｜ 涨粉 **{sph['new_followers']}**"
            )
        else:
            lines.append("- **微信视频号**：尚未录入数据")

        if gzh:
            lines.append(
                f"- **微信公众号**（`{gzh['checkpoint']}` @ {gzh['recorded_at']}）：阅读 **{_fmt_num(gzh['views'])}** ｜ 点赞/在看 **{gzh['likes']}** ｜ 转发 **{gzh['shares']}** ｜ 收藏 **{gzh['favorites']}** ｜ 留言 **{gzh['comments']}** ｜ 涨粉 **{gzh['new_followers']}**"
            )
        elif "gongzhonghao" in p["platforms"]:
            lines.append("- **微信公众号**：尚未录入数据")

        lines += [
            "",
            "## 二、内容结构与钩子",
            "",
            f"- **一句话摘要**：{p['summary'] or '（暂无）'}",
            f"- **开场 Hook / 核心切入**：{p['hook'] or '（暂无）'}",
            f"- **转化 / CTA 话术**：{p['cta_pattern'] or '（暂无）'}",
            f"- **可复用渲染模板**：`{p['template_path'] or '无'}`",
            "",
            "## 三、核心资产清单",
            "",
        ]
        if p["cover_path"]:
            lines.append(f"- 封面：`{p['cover_path']}`")
        if p["storyboard_path"]:
            lines.append(f"- 分镜速览：`{p['storyboard_path']}`")
        for v in p["videos"]:
            dur = f"{v['duration_sec']}s" if v.get("duration_sec") else "未知时长"
            lines.append(f"- 视频：`{v['path']}`（{dur} · {v['size_mb']} MB）")
        for d in p["docs"][:10]:
            lines.append(f"- 文档（{d['role']}）：`{d['path']}`")

        lines += [
            "",
            "## 四、复盘与经验沉淀",
            "",
            p["review_notes"] or "（暂未填写复盘笔记，可在工作台详情页补充或让 AI 写入）",
            "",
            "## 五、脚本 / 正文节选（供 AI 检索风格）",
            "",
            "```text",
            (p["script_excerpt"] or "（无正文节选）")[:2400],
            "```",
            "",
        ]
        (KB_ITEMS_DIR / f"{p['id']}.md").write_text("\n".join(lines), encoding="utf-8")

    # 3. Master INDEX.md
    st = summary_data["stats"]
    idx = [
        "# 自媒体历史内容知识库总览（INDEX）",
        "",
        f"> 最后同步时间：`{now_iso()}` ｜ 累计入库：**{st['total_projects']} 期**（视频 **{st['video_count']}** · 图文 **{st['article_count']}**）｜ 视频号总播放：**{_fmt_num(st['total_sph_views'])}** ｜ 公众号总阅读：**{_fmt_num(st['total_gzh_reads'])}** ｜ 666 线索合计：**{st['total_leads_666']}**",
        "",
        "## 一、视频号表现排行（参考历史视频优先看这里）",
        "",
        "| 排名 | 日期 | 作品标题 | 画风模板 | 视频号播放 | 完播率 | 666线索 | 知识卡片 |",
        "| :--- | :--- | :--- | :--- | ---: | ---: | ---: | :--- |",
    ]
    for i, p in enumerate(summary_data["top_videos"], 1):
        comp = f"{p['completion_rate']}%" if p["completion_rate"] is not None else "-"
        star = "⭐ " if p["starred"] else ""
        idx.append(
            f"| {i} | `{p['date']}` | {star}{p['title']} | `{p['style_tag']}` | {_fmt_num(p['shipinhao_views'])} | {comp} | {p['leads_666']} | `items/{p['id']}.md` |"
        )

    idx += [
        "",
        "## 二、公众号文章表现排行",
        "",
        "| 排名 | 日期 | 文章标题 | 画风类型 | 公众号阅读 | 点赞/转发 | 知识卡片 |",
        "| :--- | :--- | :--- | :--- | ---: | :--- | :--- |",
    ]
    for i, p in enumerate(summary_data["top_articles"], 1):
        gzh = p["metrics_latest"]["gongzhonghao"] or {}
        lr = f"{gzh.get('likes', 0)} / {gzh.get('shares', 0)}" if gzh else "-"
        star = "⭐ " if p["starred"] else ""
        idx.append(
            f"| {i} | `{p['date']}` | {star}{p['title']} | `{p['style_tag']}` | {_fmt_num(p['gongzhonghao_reads'])} | {lr} | `items/{p['id']}.md` |"
        )

    idx += [
        "",
        "## 三、全量作品档案（按时间倒序）",
        "",
        "| 日期 | 目录 / ID | 类型 | 画风 | 播放 / 阅读 | 核心 Hook |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for p in projects:
        perf = f"视:{p['shipinhao_views']:,} / 文:{p['gongzhonghao_reads']:,}" if p["total_exposure"] > 0 else "待录入"
        hk = (p["hook"] or p["summary"] or "").replace("|", "｜").replace("\n", " ")[:48]
        idx.append(
            f"| `{p['date']}` | `{p['id']}` | {p['content_type_label']} | `{p['style_tag']}` | {perf} | {hk} |"
        )

    idx += [
        "",
        "## 四、常用 CLI 命令（AI 对话 & 终端快捷操作）",
        "",
        "```bash",
        "# 1. 扫描新做的文件夹并同步知识库",
        "python _workbench/cli.py scan",
        "",
        "# 2. 写入视频号播放量（支持 1.8万 自动解析）",
        'python _workbench/cli.py log-metrics --project 2026-11-19_视频号AI新闻 --platform shipinhao --views 1.8万 --completion 36.5 --likes 420 --shares 115 --comments 98 --leads 82',
        "",
        "# 3. 写入公众号阅读量",
        'python _workbench/cli.py log-metrics --project 2026-11-20_哈基米4Neon说唱卡点 --platform gongzhonghao --views 5600 --likes 128 --shares 94 --favorites 210',
        "",
        "# 4. 查看历史爆款与参考上下文",
        "python _workbench/cli.py top --platform shipinhao --limit 5",
        "```",
        "",
    ]
    INDEX_MD_PATH.write_text("\n".join(idx), encoding="utf-8")


# ---------------- Number Parsing & Excel/CSV Smart Metrics Import ----------------

def parse_cn_number(val: Any) -> int:
    if val is None:
        return 0
    s = str(val).strip().replace(",", "").replace(" ", "").replace("次", "").replace("人", "")
    if not s or s in ("-", "--", "无", "nan", "None"):
        return 0
    m = re.match(r"^([0-9]+(?:\.[0-9]+)?)\s*([万wW千kK亿]?)$", s)
    if m:
        num = float(m.group(1))
        unit = m.group(2).lower()
        if unit in ("万", "w"):
            num *= 10000
        elif unit in ("千", "k"):
            num *= 1000
        elif unit == "亿":
            num *= 100000000
        return int(round(num))
    digits = re.findall(r"[0-9]+", s)
    return int(digits[0]) if digits else 0


def parse_percent(val: Any) -> Optional[float]:
    if val is None:
        return None
    s = str(val).strip().replace(" ", "")
    if not s or s in ("-", "--", "无", "nan", "None"):
        return None
    has_pct = "%" in s
    s = s.replace("%", "")
    try:
        num = float(s)
        # Excel stores percentages like 0.365 for 36.5%
        if not has_pct and 0 < num <= 1.0:
            num *= 100.0
        return round(num, 2)
    except ValueError:
        return None


COLUMN_ALIASES = {
    "title": ["标题", "视频描述", "内容标题", "文章标题", "作品标题", "作品名称", "视频名称", "图文标题", "项目", "项目id", "title", "project", "名称"],
    "date": ["发布时间", "发表时间", "发布日期", "日期", "创建时间", "date", "time"],
    "platform": ["平台", "渠道", "platform"],
    "views": ["播放量", "播放数", "播放次数", "浏览量", "阅读量", "阅读数", "阅读次数", "总阅读人数", "总阅读次数", "图文页阅读人数", "图文页阅读次数", "views", "reads"],
    "completion_rate": ["完播率", "平均完播率", "完整播放率", "completion_rate", "completion"],
    "likes": ["点赞", "点赞数", "点赞量", "喜欢", "在看", "在看数", "likes"],
    "shares": ["转发", "转发数", "转发量", "分享", "分享人数", "分享次数", "shares"],
    "favorites": ["收藏", "收藏数", "收藏量", "推荐", "推荐数", "小红心", "favorites"],
    "comments": ["评论", "评论数", "评论量", "留言", "留言数", "comments"],
    "leads_666": ["666", "线索", "666线索", "领资料", "领资料数", "私域线索", "leads_666", "leads"],
    "new_followers": ["涨粉", "新增关注", "净增关注", "关注", "关注数", "转粉", "new_followers", "followers"],
    "checkpoint": ["节点", "统计节点", "周期", "checkpoint"],
    "note": ["备注", "说明", "note"],
}


def _map_header(headers: List[str]) -> Tuple[Dict[str, int], str]:
    mapping: Dict[str, int] = {}
    low_headers = [str(h or "").strip().lower() for h in headers]
    detected_platform = ""
    joined = " ".join(low_headers)
    if any(k in joined for k in ("完播率", "播放量", "播放数", "视频描述", "666")):
        detected_platform = "shipinhao"
    elif any(k in joined for k in ("阅读量", "总阅读", "图文页", "在看", "留言", "文章标题")):
        detected_platform = "gongzhonghao"

    for field, aliases in COLUMN_ALIASES.items():
        for idx, h in enumerate(low_headers):
            if not h:
                continue
            if any(a == h for a in aliases):
                mapping[field] = idx
                break
        if field not in mapping:
            for idx, h in enumerate(low_headers):
                if not h:
                    continue
                if any(a in h for a in aliases):
                    mapping[field] = idx
                    break
    return mapping, detected_platform


def _normalize_date(raw: Any) -> str:
    if raw is None:
        return ""
    if isinstance(raw, (dt.datetime, dt.date)):
        return raw.strftime("%Y-%m-%d")
    s = str(raw).strip()
    m = re.search(r"(\d{4})[./年-](\d{1,2})[./月-](\d{1,2})", s)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return ""


def _fuzzy_match_project(title_str: str, date_str: str, projects: List[Dict[str, Any]]) -> Tuple[Optional[str], float]:
    t = re.sub(r"[\s#【】\[\]()（）《》:：,，。!?！？\-_]+", "", title_str.lower())
    best_id = None
    best_score = 0.0
    for p in projects:
        score = 0.0
        pid_clean = re.sub(r"[\s\-_]+", "", p["id"].lower())
        pt_clean = re.sub(r"[\s#【】\[\]()（）《》:：,，。!?！？\-_]+", "", p["title"].lower())
        if t and (t == pid_clean or t == pt_clean):
            return p["id"], 1.0
        if date_str and p["date"] == date_str:
            score += 0.35
        if t:
            if t in pt_clean or pt_clean in t or t in pid_clean:
                score += 0.65
            else:
                # Bigram overlap
                t_bi = {t[i:i+2] for i in range(max(len(t) - 1, 1))}
                p_blob = pt_clean + pid_clean + "".join(p["tags"]).lower()
                p_bi = {p_blob[i:i+2] for i in range(max(len(p_blob) - 1, 1))}
                overlap = len(t_bi & p_bi) / max(len(t_bi), 1)
                score += overlap * 0.7
        if score > best_score:
            best_score = score
            best_id = p["id"]
    if best_score < 0.25:
        return None, round(best_score, 2)
    return best_id, round(min(best_score, 0.99), 2)


def parse_metrics_table(
    filename: str = "",
    file_bytes: Optional[bytes] = None,
    pasted_text: str = "",
    default_platform: str = "",
) -> Dict[str, Any]:
    """Parse uploaded .xlsx/.csv or pasted TSV/CSV text into preview rows matched to projects."""
    rows_raw: List[List[Any]] = []
    ext = Path(filename).suffix.lower() if filename else ""

    if file_bytes is not None and ext in (".xlsx", ".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
        ws = wb.active
        for r in ws.iter_rows(values_only=True):
            if any(c is not None and str(c).strip() != "" for c in r):
                rows_raw.append(list(r))
    else:
        if file_bytes is not None:
            text = None
            for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
                try:
                    text = file_bytes.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            if text is None:
                text = file_bytes.decode("utf-8", errors="ignore")
        else:
            text = pasted_text or ""

        text = text.strip()
        if not text:
            return {"headers": [], "detected_platform": default_platform, "rows": []}

        # Detect delimiter (tab vs comma)
        first_line = text.splitlines()[0]
        delim = "\t" if first_line.count("\t") >= first_line.count(",") and "\t" in first_line else ","
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        for r in reader:
            if any(c.strip() for c in r):
                rows_raw.append(r)

    if len(rows_raw) < 2:
        return {"headers": rows_raw[0] if rows_raw else [], "detected_platform": default_platform, "rows": []}

    # Find header row (sometimes WeChat exports put a summary title on row 0)
    header_idx = 0
    best_map: Dict[str, int] = {}
    detected_plat = ""
    for i in range(min(5, len(rows_raw))):
        m, dp = _map_header([str(x or "") for x in rows_raw[i]])
        if len(m) > len(best_map):
            best_map = m
            header_idx = i
            detected_plat = dp

    headers = [str(x or "").strip() for x in rows_raw[header_idx]]
    projects = list_projects()
    parsed_rows: List[Dict[str, Any]] = []

    for r in rows_raw[header_idx + 1:]:
        def cell(key: str) -> Any:
            idx = best_map.get(key)
            if idx is None or idx >= len(r):
                return None
            return r[idx]

        raw_title = str(cell("title") or "").strip()
        raw_date = _normalize_date(cell("date"))
        raw_plat = str(cell("platform") or "").strip().lower()
        plat = default_platform or detected_plat or "shipinhao"
        if any(k in raw_plat for k in ("视频号", "shipin", "channel")):
            plat = "shipinhao"
        elif any(k in raw_plat for k in ("公众号", "微信文章", "gzh", "gongzhong")):
            plat = "gongzhonghao"

        views = parse_cn_number(cell("views"))
        comp = parse_percent(cell("completion_rate"))
        likes = parse_cn_number(cell("likes"))
        shares = parse_cn_number(cell("shares"))
        favs = parse_cn_number(cell("favorites"))
        comments = parse_cn_number(cell("comments"))
        leads = parse_cn_number(cell("leads_666"))
        followers = parse_cn_number(cell("new_followers"))
        checkpoint = str(cell("checkpoint") or "").strip() or "latest"
        note = str(cell("note") or "").strip()

        if not raw_title and views == 0:
            continue

        matched_id, conf = _fuzzy_match_project(raw_title, raw_date, projects)
        parsed_rows.append({
            "raw_title": raw_title,
            "raw_date": raw_date,
            "matched_project_id": matched_id or "",
            "confidence": conf,
            "platform": plat,
            "checkpoint": checkpoint,
            "views": views,
            "completion_rate": comp,
            "likes": likes,
            "shares": shares,
            "favorites": favs,
            "comments": comments,
            "leads_666": leads,
            "new_followers": followers,
            "note": note,
        })

    return {
        "headers": headers,
        "column_map": best_map,
        "detected_platform": default_platform or detected_plat or "shipinhao",
        "rows": parsed_rows,
    }


# ---------------- Project Scaffolding & AI Reference Brief ----------------

def build_reference_brief(project_ids: List[str], new_topic: str = "", target_type: str = "video_news") -> str:
    """Generate a high-signal creation brief referencing historical works for AI or human writing."""
    refs = [get_project(pid) for pid in project_ids]
    refs = [r for r in refs if r is not None]
    lines = [
        f"# 创作参考 Brief：{new_topic or '今日新选题'}",
        "",
        f"- **目标形式**：`{CONTENT_TYPE_LABELS.get(target_type, target_type)}`",
        f"- **生成时间**：`{now_iso()}`",
        f"- **参考历史作品数**：`{len(refs)}` 篇",
        "",
        "## 一、本次对标的历史作品（请延续其爆款结构与网感）",
        "",
    ]
    for i, r in enumerate(refs, 1):
        sph = r["metrics_latest"]["shipinhao"]
        gzh = r["metrics_latest"]["gongzhonghao"]
        perf_parts = []
        if sph:
            perf_parts.append(f"视频号播放 {sph['views']:,} / 完播 {sph['completion_rate'] or '-'}% / 666线索 {sph['leads_666']}")
        if gzh:
            perf_parts.append(f"公众号阅读 {gzh['views']:,} / 点赞 {gzh['likes']} / 转发 {gzh['shares']}")
        lines += [
            f"### 参考 {i}：{r['title']}（`{r['id']}`）",
            f"- **画风模板**：`{r['style_tag']}` ｜ **可复用工程**：`{r['template_path'] or '无'}`",
            f"- **历史表现**：{'；'.join(perf_parts) or '待录入数据'}",
            f"- **开场 Hook**：{r['hook'] or '见正文'}",
            f"- **转化 CTA**：{r['cta_pattern'] or '评论区留 666'}",
            f"- **复盘笔记**：{r['review_notes'] or '无'}",
            f"- **知识卡片路径**：`_workbench/kb/items/{r['id']}.md`",
            "",
        ]

    lines += [
        "## 二、给 AI 的直接指令（可直接复制到对话里）",
        "",
        f"请结合 `_workbench/kb/STYLE_PLAYBOOK.md` 和上面列出的历史参考作品（尤其是开场 Hook、口播节奏、0 硬广暗线与结尾 666 钩子），帮我完成今天的新选题：**「{new_topic or '请填入今日选题'}」**。",
        "",
        "要求：",
        f"1. 保持「{CREATOR_NAME} ｜ AI 自媒体博主」接地气大白话风格，零 AI 公文味；",
        "2. 如制作视频号新闻，控制在 58~68 秒（260~320 字，适配云希 `+22%` 语速），同步输出封面三行大字、视频号描述文案（带 `#标签`）、分镜脚本与 `领取资料` 文档；",
        "3. 如制作公众号长文，输出 5 个备选高点击标题、50 字内摘要、正文 Markdown 及 6 张配图规划；",
        "4. 完成后运行 `python _workbench/cli.py scan` 将新作品同步入知识库。",
        "",
    ]
    return "\n".join(lines)


def create_project_scaffold(
    topic: str,
    date_str: str = "",
    content_type: str = "video_news",
    style_tag: str = "犀利AI米白橙标",
    reference_ids: Optional[List[str]] = None,
    clone_template_from: str = "",
) -> Dict[str, Any]:
    init_db()
    clean_topic = re.sub(r'[\\/:*?"<>|\s]+', "", topic).strip()
    if not clean_topic:
        raise ValueError("选题名称不能为空")
    d = date_str.strip() or dt.date.today().strftime("%Y-%m-%d")
    folder_name = f"{d}_{clean_topic}"
    target_dir = WORKSPACE_ROOT / folder_name
    if target_dir.exists():
        raise ValueError(f"目录已存在：{folder_name}")

    target_dir.mkdir(parents=True, exist_ok=False)
    (target_dir / "领取资料").mkdir(exist_ok=True)

    # Write reference brief
    brief_md = build_reference_brief(reference_ids or [], new_topic=topic, target_type=content_type)
    (target_dir / "今日选题与参考.md").write_text(brief_md, encoding="utf-8")

    # Create standard starter templates based on content_type
    if content_type in ("video_news", "creative_video", "hybrid"):
        (target_dir / f"今日情报池_{d}.md").write_text(
            f"# 今日情报池（{d}）\n\n## 候选热点 1\n- 来源：\n- 核心爆点：\n- 暗线切入角度：\n\n## 候选热点 2\n- 来源：\n- 核心爆点：\n",
            encoding="utf-8",
        )
        script_tpl = f"""# 视频号脚本 · {style_tag}（{d}）

> **衔接与暗线思路**：全程 0 句叫卖，用客观事实驱动观众产生好奇与行动。

---

## 一、包装与发布文案

- **封面三行大字**：
  - 第一行：
  - 第二行（高亮贴纸）：
  - 第三行：
  - 底部副卡：
- **视频号描述文案**：
  （在此填写发布描述，结尾自然带出评论区 666）
  `#AI新闻` `#人工智能` `#科技前沿`

---

## 二、分镜与口播脚本（目标 60 秒｜约 280~310 字｜云希 `+22%`）

| 幕次 | 预计时长 | 画面 / 视觉呈现 | 口播台词（大白话，0 硬广） |
| :--- | :--- | :--- | :--- |
| **1. Hook** | `5.0s` | | |
| **2. 核心爆点** | `10.0s` | | |
| **3. 反转/避坑** | `12.0s` | | |
| **4. 实测/对比** | `15.0s` | | |
| **5. 结论格局** | `10.0s` | | |
| **6. 结尾领资料** | `7.0s` | 弹出配套文档卡 + 评论区留 666 | 我把今天的实测与避坑清单整理进了文档，评论区留个 666，发你参考。 |

---

## 三、口播纯享净稿

> （定稿后汇总在此，工作台将自动统计字数与预估播报时长）
"""
        (target_dir / f"视频号新闻脚本_{d}.md").write_text(script_tpl, encoding="utf-8")

    if content_type in ("article", "hybrid"):
        (target_dir / "文章").mkdir(exist_ok=True)
        (target_dir / "贴图").mkdir(exist_ok=True)
        art_tpl = f"""# 公众号文章：{topic}

> **备选标题（5 个高点击角度）**：
> 1. 
> 2. 
> 3. 

> **公众号摘要建议（50 字内）**：
> 

---

作者：{CREATOR_NAME} ｜ AI 自媒体博主

## 一、开场定调（反常识/实测破冰）



## 二、核心实测与案例拆解



## 三、不吹不黑：横向对比与选型建议



## 四、避坑提醒与资料领取

"""
        (target_dir / "文章" / "article.md").write_text(art_tpl, encoding="utf-8")

    # Optionally clone lightweight Remotion template (excluding node_modules / out / .render-cache)
    cloned_template = ""
    if clone_template_from:
        src_tpl = WORKSPACE_ROOT / clone_template_from
        if src_tpl.exists() and src_tpl.is_dir():
            dst_tpl = target_dir / src_tpl.name
            shutil.copytree(
                src_tpl,
                dst_tpl,
                ignore=shutil.ignore_patterns("node_modules", "out", ".render-cache", "*.mp4"),
            )
            cloned_template = _rel(dst_tpl)

    scan_workspace()
    # Mark newly scaffolded item as draft and lock style_tag
    update_project_meta(
        folder_name,
        {
            "title": topic,
            "content_type": content_type,
            "style_tag": style_tag,
            "status": "draft",
        },
    )
    return {
        "project": get_project(folder_name),
        "cloned_template": cloned_template,
    }


def read_workspace_file(rel_path: str) -> str:
    target = (WORKSPACE_ROOT / rel_path).resolve()
    if not str(target).startswith(str(WORKSPACE_ROOT.resolve())):
        raise PermissionError("Path outside workspace")
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(rel_path)
    return target.read_text(encoding="utf-8", errors="ignore")


def write_workspace_file(rel_path: str, content: str) -> None:
    target = (WORKSPACE_ROOT / rel_path).resolve()
    if not str(target).startswith(str(WORKSPACE_ROOT.resolve())):
        raise PermissionError("Path outside workspace")
    if target.suffix.lower() not in (".md", ".txt", ".json", ".srt", ".html"):
        raise PermissionError("Only text/markdown/json/srt/html files can be edited here")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    if target != PLAYBOOK_MD_PATH:
        sync_markdown_kb()


if __name__ == "__main__":
    res = scan_workspace()
    print("Workspace scan complete:", json.dumps(res, ensure_ascii=False))
