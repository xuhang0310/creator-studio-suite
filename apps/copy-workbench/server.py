# -*- coding: utf-8 -*-
"""
自媒体创作工作台 · FastAPI 本地后端服务 (server.py)
启动后默认监听 http://127.0.0.1:8765
"""

from __future__ import annotations

import csv
import io
import mimetypes
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent))
import feishu_sync as feishu
import kb_engine as kb
import remix_engine as remix
from colab_server import router as colab_router

WEB_DIR = Path(__file__).resolve().parent / "web"

app = FastAPI(title="自媒体视频与文案创作工作台", version="1.0.0")
app.include_router(colab_router)


@app.middleware("http")
async def _no_cache_ui(request: Request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        response.headers["Pragma"] = "no-cache"
    return response


@app.on_event("startup")
def _startup() -> None:
    kb.init_db()
    remix.init_remix_db()
    feishu.init_feishu_settings_db()
    if not kb.list_projects():
        kb.scan_workspace()


if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
def index_page() -> HTMLResponse:
    idx = WEB_DIR / "index.html"
    if not idx.exists():
        raise HTTPException(status_code=404, detail="Web UI not found")
    return HTMLResponse(idx.read_text(encoding="utf-8"))


@app.get("/api/suite-links")
def api_suite_links() -> Dict[str, str]:
    return {
        "copy_workbench_url": os.getenv("COPY_WORKBENCH_URL", "http://127.0.0.1:8765"),
        "qwen_studio_url": os.getenv("QWEN_STUDIO_URL", "http://127.0.0.1:3788"),
        "creator_name": kb.CREATOR_NAME,
    }


# ---------------- Safe Path & Range Video Streaming ----------------

def _safe_workspace_path(rel_path: str) -> Path:
    clean = rel_path.lstrip("/\\")
    target = (kb.WORKSPACE_ROOT / clean).resolve()
    root = kb.WORKSPACE_ROOT.resolve()
    if not str(target).startswith(str(root)):
        raise HTTPException(status_code=403, detail="Path outside workspace")
    if not target.exists():
        raise HTTPException(status_code=404, detail=f"File not found: {rel_path}")
    return target


@app.get("/media/{rel_path:path}")
def serve_media(rel_path: str, request: Request) -> Response:
    """Serve images, HTML previews, and HTTP-Range seekable MP4 video streams."""
    target = _safe_workspace_path(rel_path)
    if target.is_dir():
        raise HTTPException(status_code=400, detail="Is a directory")

    ctype, _ = mimetypes.guess_type(str(target))
    if not ctype:
        ctype = "application/octet-stream"

    file_size = target.stat().st_size
    range_header = request.headers.get("range")

    if range_header and range_header.startswith("bytes="):
        byte_range = range_header.replace("bytes=", "").split(",")[0].strip()
        start_s, _, end_s = byte_range.partition("-")
        start = int(start_s) if start_s else 0
        end = int(end_s) if end_s else file_size - 1
        end = min(end, file_size - 1)
        if start > end or start >= file_size:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})
        chunk_len = end - start + 1

        def iter_range():
            with target.open("rb") as f:
                f.seek(start)
                remaining = chunk_len
                while remaining > 0:
                    data = f.read(min(256 * 1024, remaining))
                    if not data:
                        break
                    remaining -= len(data)
                    yield data

        headers = {
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(chunk_len),
        }
        return StreamingResponse(iter_range(), status_code=206, media_type=ctype, headers=headers)

    return FileResponse(str(target), media_type=ctype, headers={"Accept-Ranges": "bytes"})


# ---------------- Pydantic Models ----------------

class ProjectUpdateReq(BaseModel):
    title: Optional[str] = None
    date: Optional[str] = None
    content_type: Optional[str] = None
    platforms: Optional[List[str]] = None
    style_tag: Optional[str] = None
    summary: Optional[str] = None
    hook: Optional[str] = None
    cta_pattern: Optional[str] = None
    tags: Optional[List[str]] = None
    review_notes: Optional[str] = None
    status: Optional[str] = None
    starred: Optional[bool] = None


class MetricReq(BaseModel):
    project_id: str
    platform: str
    views: Any = 0
    completion_rate: Any = None
    likes: Any = 0
    shares: Any = 0
    favorites: Any = 0
    comments: Any = 0
    leads_666: Any = 0
    new_followers: Any = 0
    checkpoint: str = "latest"
    source: str = "manual"
    note: str = ""


class BatchMetricsReq(BaseModel):
    rows: List[MetricReq]


class PasteImportReq(BaseModel):
    text: str
    default_platform: str = ""


class FileSaveReq(BaseModel):
    path: str
    content: str


class BriefReq(BaseModel):
    project_ids: List[str] = []
    new_topic: str = ""
    target_type: str = "video_news"


class ScaffoldReq(BaseModel):
    topic: str
    date: str = ""
    content_type: str = "video_news"
    style_tag: str = "犀利AI米白橙标"
    reference_ids: List[str] = []
    clone_template_from: str = ""


class OpenFolderReq(BaseModel):
    rel_path: str


class BatchDeleteProjectsReq(BaseModel):
    project_ids: List[str]
    delete_files: bool = False


class BatchDeleteBenchReq(BaseModel):
    bench_ids: List[str]


# ---------------- API Endpoints ----------------

@app.get("/api/dashboard")
def api_dashboard() -> Dict[str, Any]:
    return kb.get_dashboard_summary()


@app.get("/api/projects")
def api_projects(
    q: str = Query(""),
    content_type: str = Query(""),
    platform: str = Query(""),
    style_tag: str = Query(""),
    sort_by: str = Query("date"),
) -> Dict[str, Any]:
    return {
        "items": kb.list_projects(
            q=q,
            content_type=content_type,
            platform=platform,
            style_tag=style_tag,
            sort_by=sort_by,
        )
    }


@app.get("/api/projects/{project_id}")
def api_project_detail(project_id: str) -> Dict[str, Any]:
    p = kb.get_project(project_id)
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    return p


@app.patch("/api/projects/{project_id}")
def api_project_update(project_id: str, req: ProjectUpdateReq) -> Dict[str, Any]:
    payload = {k: v for k, v in req.model_dump().items() if v is not None}
    updated = kb.update_project_meta(project_id, payload)
    if not updated:
        raise HTTPException(status_code=404, detail="Project not found")
    return updated


@app.delete("/api/projects/{project_id}")
def api_delete_project(project_id: str, delete_files: bool = Query(False)) -> Dict[str, Any]:
    ok = kb.delete_project(project_id, delete_files=delete_files)
    if not ok:
        raise HTTPException(status_code=404, detail="Project not found")
    return {"ok": True, "deleted_files": delete_files}


@app.post("/api/projects/batch-delete")
def api_batch_delete_projects(req: BatchDeleteProjectsReq) -> Dict[str, Any]:
    count = kb.delete_projects_batch(req.project_ids, delete_files=req.delete_files)
    return {"ok": True, "deleted": count, "deleted_files": req.delete_files}


@app.post("/api/scan")
def api_scan() -> Dict[str, Any]:
    res = kb.scan_workspace()
    return {"ok": True, **res}


@app.post("/api/metrics")
def api_log_metric(req: MetricReq) -> Dict[str, Any]:
    try:
        return kb.log_metrics(
            project_id=req.project_id,
            platform=req.platform,
            views=kb.parse_cn_number(req.views),
            completion_rate=kb.parse_percent(req.completion_rate) if req.completion_rate not in (None, "") else None,
            likes=kb.parse_cn_number(req.likes),
            shares=kb.parse_cn_number(req.shares),
            favorites=kb.parse_cn_number(req.favorites),
            comments=kb.parse_cn_number(req.comments),
            leads_666=kb.parse_cn_number(req.leads_666),
            new_followers=kb.parse_cn_number(req.new_followers),
            checkpoint=req.checkpoint,
            source=req.source,
            note=req.note,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/metrics/batch")
def api_log_metrics_batch(req: BatchMetricsReq) -> Dict[str, Any]:
    saved = 0
    errors: List[str] = []
    for idx, r in enumerate(req.rows, 1):
        if not r.project_id:
            continue
        try:
            kb.log_metrics(
                project_id=r.project_id,
                platform=r.platform,
                views=kb.parse_cn_number(r.views),
                completion_rate=kb.parse_percent(r.completion_rate) if r.completion_rate not in (None, "") else None,
                likes=kb.parse_cn_number(r.likes),
                shares=kb.parse_cn_number(r.shares),
                favorites=kb.parse_cn_number(r.favorites),
                comments=kb.parse_cn_number(r.comments),
                leads_666=kb.parse_cn_number(r.leads_666),
                new_followers=kb.parse_cn_number(r.new_followers),
                checkpoint=r.checkpoint,
                source=r.source,
                note=r.note,
            )
            saved += 1
        except Exception as e:
            errors.append(f"Row {idx}: {e}")
    return {"ok": True, "saved": saved, "errors": errors}


@app.delete("/api/metrics/{snapshot_id}")
def api_delete_metric(snapshot_id: int) -> Dict[str, Any]:
    ok = kb.delete_metric_snapshot(snapshot_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return {"ok": True}


@app.post("/api/metrics/import/upload")
async def api_import_upload(
    file: UploadFile = File(...),
    default_platform: str = Form(""),
) -> Dict[str, Any]:
    raw = await file.read()
    try:
        return kb.parse_metrics_table(
            filename=file.filename or "upload.csv",
            file_bytes=raw,
            default_platform=default_platform,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"解析表格失败：{e}")


@app.post("/api/metrics/import/paste")
def api_import_paste(req: PasteImportReq) -> Dict[str, Any]:
    try:
        return kb.parse_metrics_table(
            pasted_text=req.text,
            default_platform=req.default_platform,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"解析文本失败：{e}")


@app.get("/api/metrics/template.csv")
def api_metrics_template() -> Response:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "项目ID", "标题", "平台", "统计节点", "播放量/阅读量",
        "完播率(%)", "点赞/在看", "转发/分享", "收藏/推荐", "评论/留言", "666线索", "涨粉", "备注"
    ])
    for p in kb.list_projects(sort_by="date"):
        for plat in (p["platforms"] or ["shipinhao"]):
            snap = p["metrics_latest"].get(plat) or {}
            writer.writerow([
                p["id"],
                p["title"],
                "视频号" if plat == "shipinhao" else "公众号",
                "latest",
                snap.get("views", ""),
                snap.get("completion_rate", "") if plat == "shipinhao" else "",
                snap.get("likes", ""),
                snap.get("shares", ""),
                snap.get("favorites", ""),
                snap.get("comments", ""),
                snap.get("leads_666", "") if plat == "shipinhao" else "",
                snap.get("new_followers", ""),
                "",
            ])
    data = ("\ufeff" + buf.getvalue()).encode("utf-8")
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="metrics_template.csv"'},
    )


@app.get("/api/file")
def api_read_file(path: str = Query(...)) -> Dict[str, Any]:
    try:
        content = kb.read_workspace_file(path)
        return {"path": path, "content": content}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="File not found")
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))


@app.put("/api/file")
def api_save_file(req: FileSaveReq) -> Dict[str, Any]:
    try:
        kb.write_workspace_file(req.path, req.content)
        return {"ok": True, "path": req.path}
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))


@app.get("/api/playbook")
def api_get_playbook() -> Dict[str, Any]:
    kb.init_db()
    return {
        "path": "_workbench/kb/STYLE_PLAYBOOK.md",
        "content": kb.PLAYBOOK_MD_PATH.read_text(encoding="utf-8"),
    }


@app.put("/api/playbook")
def api_save_playbook(req: FileSaveReq) -> Dict[str, Any]:
    kb.PLAYBOOK_MD_PATH.write_text(req.content, encoding="utf-8")
    return {"ok": True}


@app.post("/api/brief")
def api_build_brief(req: BriefReq) -> Dict[str, Any]:
    md = kb.build_reference_brief(req.project_ids, new_topic=req.new_topic, target_type=req.target_type)
    return {"brief": md}


@app.post("/api/projects/scaffold")
def api_scaffold(req: ScaffoldReq) -> Dict[str, Any]:
    try:
        return kb.create_project_scaffold(
            topic=req.topic,
            date_str=req.date,
            content_type=req.content_type,
            style_tag=req.style_tag,
            reference_ids=req.reference_ids,
            clone_template_from=req.clone_template_from,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/open-folder")
def api_open_folder(req: OpenFolderReq) -> Dict[str, Any]:
    target = _safe_workspace_path(req.rel_path)
    folder = target if target.is_dir() else target.parent
    if os.name == "nt":
        subprocess.Popen(["explorer", str(folder)])
    return {"ok": True, "opened": str(folder)}


# ---------------- Benchmark Deconstruct & Rapid Remix Endpoints ----------------

def _safe_bench_path(rel_path: str) -> Path:
    clean = rel_path.lstrip("/\\")
    target = (remix.BENCHMARKS_DIR / clean).resolve()
    root = remix.BENCHMARKS_DIR.resolve()
    if not str(target).startswith(str(root)):
        raise HTTPException(status_code=403, detail="Path outside benchmarks")
    if not target.exists():
        raise HTTPException(status_code=404, detail=f"Benchmark media not found: {rel_path}")
    return target


@app.get("/bench-media/{rel_path:path}")
def serve_bench_media(rel_path: str, request: Request) -> Response:
    target = _safe_bench_path(rel_path)
    if target.is_dir():
        raise HTTPException(status_code=400, detail="Is a directory")
    ctype, _ = mimetypes.guess_type(str(target))
    if not ctype:
        ctype = "application/octet-stream"
    file_size = target.stat().st_size
    range_header = request.headers.get("range")
    if range_header and range_header.startswith("bytes="):
        byte_range = range_header.replace("bytes=", "").split(",")[0].strip()
        start_s, _, end_s = byte_range.partition("-")
        start = int(start_s) if start_s else 0
        end = int(end_s) if end_s else file_size - 1
        end = min(end, file_size - 1)
        if start > end or start >= file_size:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})
        chunk_len = end - start + 1

        def iter_range():
            with target.open("rb") as f:
                f.seek(start)
                remaining = chunk_len
                while remaining > 0:
                    data = f.read(min(256 * 1024, remaining))
                    if not data:
                        break
                    remaining -= len(data)
                    yield data

        headers = {
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(chunk_len),
        }
        return StreamingResponse(iter_range(), status_code=206, media_type=ctype, headers=headers)
    return FileResponse(str(target), media_type=ctype, headers={"Accept-Ranges": "bytes"})


class BenchUrlReq(BaseModel):
    text: str
    category: str = "creative"


class BenchSaveReq(BaseModel):
    remix_topic: Optional[str] = None
    remix_script: Optional[str] = None
    category: Optional[str] = None


class BenchPromptReq(BaseModel):
    target_topic: str = ""
    target_style: str = "犀利AI米白橙标"


class BenchCreateProjReq(BaseModel):
    topic: str
    remix_script: str = ""
    style_tag: str = "犀利AI米白橙标"
    clone_template_from: str = "2026-11-19_视频号AI新闻/xili-remotion"


class FeishuConfigReq(BaseModel):
    folder_token: Optional[str] = None
    folder_name: Optional[str] = None
    folder_url: Optional[str] = None
    include_storyboard: Optional[bool] = None


class FeishuCreateFolderReq(BaseModel):
    name: str
    parent_folder_token: str = ""
    set_as_default: bool = True


class BenchFeishuSaveReq(BaseModel):
    remix_topic: Optional[str] = None
    remix_script: Optional[str] = None
    folder_token: str = ""
    force_new: bool = False
    include_storyboard: Optional[bool] = None


class BenchBatchFeishuReq(BaseModel):
    bench_ids: List[str]
    folder_token: str = ""
    force_new: bool = False
    include_storyboard: Optional[bool] = None


@app.get("/api/benchmarks")
def api_list_benchmarks() -> Dict[str, Any]:
    return {"items": remix.list_benchmarks()}


@app.get("/api/benchmarks/jobs")
def api_list_bench_jobs() -> Dict[str, Any]:
    return {"items": remix.list_jobs()}


@app.delete("/api/benchmarks/jobs/finished")
def api_clear_bench_jobs() -> Dict[str, Any]:
    return {"ok": True, "removed": remix.clear_finished_jobs()}


@app.post("/api/benchmarks/jobs/url")
def api_submit_bench_url_jobs(req: BenchUrlReq) -> Dict[str, Any]:
    try:
        return {"jobs": remix.submit_url_jobs(req.text, category=req.category)}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/benchmarks/jobs/upload")
async def api_submit_bench_upload_job(
    file: UploadFile = File(...),
    category: str = Form("creative"),
) -> Dict[str, Any]:
    raw = await file.read()
    if len(raw) < 10_000:
        raise HTTPException(status_code=400, detail="上传的视频文件过小或无效")
    try:
        return {"job": remix.submit_file_job(file.filename or "douyin.mp4", raw, category=category)}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/benchmarks/{bench_id}/retranscribe-job")
def api_submit_retranscribe_job(bench_id: str) -> Dict[str, Any]:
    try:
        return {"job": remix.submit_retranscribe_job(bench_id)}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/benchmarks/{bench_id}")
def api_get_benchmark(bench_id: str) -> Dict[str, Any]:
    b = remix.get_benchmark(bench_id)
    if not b:
        raise HTTPException(status_code=404, detail="Benchmark not found")
    return b


class BenchMultiPromptReq(BaseModel):
    bench_ids: List[str]
    target_topic: str = ""
    target_style: str = "犀利AI米白橙标"


@app.post("/api/benchmarks/url")
def api_ingest_bench_url(req: BenchUrlReq) -> Dict[str, Any]:
    try:
        res = remix.ingest_many_urls(req.text, category=req.category)
        # Keep backward-compatible single-item fields + batch list
        first = res["succeeded"][0]
        return {**first, "batch": res}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/benchmarks/multi-prompt")
def api_bench_multi_prompt(req: BenchMultiPromptReq) -> Dict[str, Any]:
    try:
        return {"prompt": remix.build_multi_remix_prompt(req.bench_ids, req.target_topic, req.target_style)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/benchmarks/upload")
async def api_ingest_bench_upload(
    file: UploadFile = File(...),
    title: str = Form(""),
    category: str = Form("creative"),
) -> Dict[str, Any]:
    raw = await file.read()
    if len(raw) < 10_000:
        raise HTTPException(status_code=400, detail="上传的视频文件过小或无效")
    try:
        return remix.ingest_from_file(file.filename or "douyin.mp4", raw, title=title, category=category)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"拆解视频失败：{e}")


@app.patch("/api/benchmarks/{bench_id}")
def api_save_bench_draft(bench_id: str, req: BenchSaveReq) -> Dict[str, Any]:
    b = remix.save_remix_draft(
        bench_id,
        remix_topic=req.remix_topic,
        remix_script=req.remix_script,
        category=req.category,
    )
    if not b:
        raise HTTPException(status_code=404, detail="Benchmark not found")
    return b


@app.delete("/api/benchmarks/{bench_id}")
def api_delete_benchmark(bench_id: str) -> Dict[str, Any]:
    ok = remix.delete_benchmark(bench_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Benchmark not found")
    return {"ok": True}


@app.post("/api/benchmarks/batch-delete")
def api_batch_delete_benchmarks(req: BatchDeleteBenchReq) -> Dict[str, Any]:
    count = remix.delete_benchmarks_batch(req.bench_ids)
    return {"ok": True, "deleted": count}


@app.post("/api/benchmarks/{bench_id}/retranscribe")
def api_retranscribe_benchmark(bench_id: str) -> Dict[str, Any]:
    try:
        return remix.retranscribe_benchmark(bench_id)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"重新识别失败：{e}")


@app.post("/api/benchmarks/{bench_id}/open-folder")
def api_open_bench_folder(bench_id: str) -> Dict[str, Any]:
    bdir = (remix.BENCHMARKS_DIR / bench_id).resolve()
    if not str(bdir).startswith(str(remix.BENCHMARKS_DIR.resolve())) or not bdir.exists():
        raise HTTPException(status_code=404, detail="目录不存在")
    if os.name == "nt":
        subprocess.Popen(["explorer", str(bdir)])
    return {"ok": True, "opened": str(bdir)}


@app.post("/api/benchmarks/{bench_id}/prompt")
def api_bench_prompt(bench_id: str, req: BenchPromptReq) -> Dict[str, Any]:
    try:
        return {"prompt": remix.build_remix_prompt(bench_id, req.target_topic, req.target_style)}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/api/benchmarks/{bench_id}/create-project")
def api_bench_create_project(bench_id: str, req: BenchCreateProjReq) -> Dict[str, Any]:
    try:
        return remix.create_project_from_benchmark(
            bench_id=bench_id,
            topic=req.topic,
            remix_script=req.remix_script,
            style_tag=req.style_tag,
            clone_template_from=req.clone_template_from,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ---------------- Feishu Cloud Doc Sync (via lark-cli) ----------------

@app.get("/api/feishu/status")
def api_feishu_status() -> Dict[str, Any]:
    return feishu.get_feishu_status()


@app.get("/api/feishu/folders")
def api_feishu_folders(parent_folder_token: str = Query("")) -> Dict[str, Any]:
    try:
        items = feishu.list_feishu_folders(parent_folder_token=parent_folder_token)
        return {"ok": True, "items": items, "config": feishu.get_feishu_config()}
    except feishu.FeishuSyncError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/feishu/config")
def api_feishu_save_config(req: FeishuConfigReq) -> Dict[str, Any]:
    try:
        cfg = feishu.save_feishu_config(
            folder_token=req.folder_token,
            folder_name=req.folder_name,
            folder_url=req.folder_url,
            include_storyboard=req.include_storyboard,
        )
        return {"ok": True, "config": cfg}
    except feishu.FeishuSyncError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/feishu/folders")
def api_feishu_create_folder(req: FeishuCreateFolderReq) -> Dict[str, Any]:
    try:
        folder = feishu.create_feishu_folder(
            name=req.name,
            parent_folder_token=req.parent_folder_token,
            set_as_default=req.set_as_default,
        )
        return {"ok": True, "folder": folder, "config": feishu.get_feishu_config()}
    except feishu.FeishuSyncError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/benchmarks/{bench_id}/feishu")
def api_bench_save_feishu(bench_id: str, req: BenchFeishuSaveReq) -> Dict[str, Any]:
    try:
        return feishu.save_benchmark_to_feishu(
            bench_id,
            remix_topic=req.remix_topic,
            remix_script=req.remix_script,
            folder_token=req.folder_token,
            force_new=req.force_new,
            include_storyboard=req.include_storyboard,
        )
    except feishu.FeishuSyncError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/benchmarks/batch-feishu")
def api_bench_batch_feishu(req: BenchBatchFeishuReq) -> Dict[str, Any]:
    try:
        return feishu.batch_save_benchmarks_to_feishu(
            req.bench_ids,
            folder_token=req.folder_token,
            force_new=req.force_new,
            include_storyboard=req.include_storyboard,
        )
    except feishu.FeishuSyncError as e:
        raise HTTPException(status_code=400, detail=str(e))


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("WORKBENCH_PORT", "8765"))
    print(f"启动自媒体创作工作台：http://127.0.0.1:{port}")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")
