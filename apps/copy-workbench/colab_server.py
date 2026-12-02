# -*- coding: utf-8 -*-
"""
Colab CLI 资源监控与可用性控制台 · FastAPI Router & 独立服务 (colab_server.py)
可独立运行于 http://127.0.0.1:8766 ，也可直接挂载到主工作台 server.py (/colab)。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent))
import colab_service as colab_svc  # noqa: E402

WEB_DIR = Path(__file__).resolve().parent / "web"

router = APIRouter()


class ProbeReq(BaseModel):
    accelerator: str
    high_mem: bool = False
    timeout_sec: int = 35
    inspect_hardware: bool = True


class BatchProbeReq(BaseModel):
    accelerators: List[str]
    high_mem: bool = False
    timeout_sec: int = 35
    inspect_hardware: bool = True


class LaunchReq(BaseModel):
    accelerator: str
    session_name: Optional[str] = None
    high_mem: bool = False
    timeout_sec: int = 60


@router.get("/colab", response_class=HTMLResponse)
def colab_console_page() -> HTMLResponse:
    page = WEB_DIR / "colab.html"
    if not page.exists():
        raise HTTPException(status_code=404, detail="Colab console UI not found")
    return HTMLResponse(page.read_text(encoding="utf-8"))


@router.get("/api/colab/overview")
def api_colab_overview(include_account: bool = Query(True)) -> Dict[str, Any]:
    try:
        return colab_svc.get_overview(include_account=include_account)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/api/colab/account")
def api_colab_account(
    check_apis: bool = Query(False),
    force: bool = Query(False),
) -> Dict[str, Any]:
    try:
        return colab_svc.fetch_account(check_apis=check_apis, force=force)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/api/colab/probe")
def api_colab_probe(req: ProbeReq) -> Dict[str, Any]:
    try:
        return colab_svc.probe_accelerator(
            req.accelerator,
            high_mem=req.high_mem,
            timeout_sec=req.timeout_sec,
            inspect_hardware=req.inspect_hardware,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/api/colab/probe/batch")
def api_colab_probe_batch(req: BatchProbeReq) -> Dict[str, Any]:
    try:
        return colab_svc.start_batch_probe(
            req.accelerators,
            high_mem=req.high_mem,
            timeout_sec=req.timeout_sec,
            inspect_hardware=req.inspect_hardware,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.get("/api/colab/probe/batch/latest")
def api_colab_probe_batch_latest() -> Dict[str, Any]:
    return {"job": colab_svc.get_latest_batch_job()}


@router.get("/api/colab/probe/batch/{job_id}")
def api_colab_probe_batch_status(job_id: str) -> Dict[str, Any]:
    job = colab_svc.get_batch_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Batch probe job not found")
    return job


@router.post("/api/colab/probe/batch/{job_id}/cancel")
def api_colab_probe_batch_cancel(job_id: str) -> Dict[str, Any]:
    try:
        return colab_svc.cancel_batch_job(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/api/colab/sessions/launch")
def api_colab_launch_session(req: LaunchReq) -> Dict[str, Any]:
    try:
        return colab_svc.launch_session(
            req.accelerator,
            session_name=req.session_name,
            high_mem=req.high_mem,
            timeout_sec=req.timeout_sec,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/api/colab/sessions/stop-all")
def api_colab_stop_all() -> Dict[str, Any]:
    return colab_svc.stop_all_sessions()


@router.post("/api/colab/sessions/{session_name}/stop")
def api_colab_stop_session(session_name: str) -> Dict[str, Any]:
    try:
        return colab_svc.stop_session(session_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/api/colab/sessions/{session_name}/restart-kernel")
def api_colab_restart_kernel(session_name: str) -> Dict[str, Any]:
    try:
        return colab_svc.restart_session_kernel(session_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/api/colab/sessions/{session_name}/inspect")
def api_colab_inspect_session(session_name: str) -> Dict[str, Any]:
    try:
        return colab_svc.inspect_active_session(session_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/api/colab/sessions/{session_name}/url")
def api_colab_session_url(session_name: str) -> Dict[str, Any]:
    try:
        return colab_svc.get_session_url(session_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/api/colab/logs")
def api_colab_logs() -> Dict[str, Any]:
    return colab_svc.list_history_sessions()


@router.get("/api/colab/logs/{session_name}")
def api_colab_log_detail(session_name: str, limit: int = Query(40)) -> Dict[str, Any]:
    try:
        return colab_svc.get_session_history(session_name, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# Standalone FastAPI app
app = FastAPI(title="Colab CLI 资源监控台", version="1.0.0")

if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

app.include_router(router)


@app.get("/", response_class=HTMLResponse)
def standalone_root() -> HTMLResponse:
    return colab_console_page()


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("COLAB_MONITOR_PORT", "8766"))
    print(f"启动 Colab CLI 资源监控台: http://127.0.0.1:{port}")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")
