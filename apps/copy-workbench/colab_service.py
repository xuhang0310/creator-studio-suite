# -*- coding: utf-8 -*-
"""
Colab CLI Resource Service (colab_service.py)
Wraps official `colab` CLI commands to inspect account compute-unit quota,
eligible GPUs/TPUs, active sessions, hardware telemetry, history logs,
and safe on-demand capacity probing with automatic VM teardown.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_COLAB_EXE = Path(
    os.getenv("COLAB_EXE")
    or shutil.which("colab")
    or str(Path.home() / ".local" / "bin" / ("colab.exe" if os.name == "nt" else "colab"))
)

# Reference catalog aligned with `colab new --help` and `colab_cli/client.py`
# HIGH_MEM_ONLY_ACCELERATORS = {L4, V5E1, V6E1}
RESOURCE_CATALOG: List[Dict[str, Any]] = [
    {
        "id": "G4",
        "kind": "gpu",
        "variant": "GPU",
        "cli_flag": "--gpu",
        "cli_value": "G4",
        "display_name": "NVIDIA RTX PRO 6000",
        "short_name": "G4",
        "architecture": "Blackwell Server",
        "vram_label": "96 GB GDDR7",
        "vram_gb": 96,
        "tier": "flagship",
        "recommended_high_vram": True,
        "high_mem_supported": True,
        "est_rate_hint": "Pro+ / 高阶算力",
        "use_cases": "96G 超大显存, MiniMax-H3 全速 / 重型视频模型 / 70B 推理微调",
    },
    {
        "id": "H100",
        "kind": "gpu",
        "variant": "GPU",
        "cli_flag": "--gpu",
        "cli_value": "H100",
        "display_name": "NVIDIA H100 SXM",
        "short_name": "H100",
        "architecture": "Hopper FP8",
        "vram_label": "80 GB HBM3",
        "vram_gb": 80,
        "tier": "flagship",
        "recommended_high_vram": True,
        "high_mem_supported": True,
        "est_rate_hint": "~11.8 - 13.5 CU/hr",
        "use_cases": "80G HBM3 顶级带宽, 极速视频扩散推理 / 大模型训练",
    },
    {
        "id": "A100",
        "kind": "gpu",
        "variant": "GPU",
        "cli_flag": "--gpu",
        "cli_value": "A100",
        "display_name": "NVIDIA A100",
        "short_name": "A100",
        "architecture": "Ampere",
        "vram_label": "40 GB / 80 GB HBM2e",
        "vram_gb": 40,
        "tier": "pro",
        "recommended_high_vram": True,
        "high_mem_supported": True,
        "est_rate_hint": "~5.4 - 11.8 CU/hr",
        "use_cases": "高性价比大显存主力, ComfyUI / 数字人批量生成 / 微调",
    },
    {
        "id": "L4",
        "kind": "gpu",
        "variant": "GPU",
        "cli_flag": "--gpu",
        "cli_value": "L4",
        "display_name": "NVIDIA L4",
        "short_name": "L4",
        "architecture": "Ada Lovelace",
        "vram_label": "24 GB GDDR6",
        "vram_gb": 24,
        "tier": "mid",
        "recommended_high_vram": False,
        "high_mem_supported": False,
        "est_rate_hint": "~1.9 - 4.8 CU/hr",
        "use_cases": "24G 单规格主机 (--high-mem 无效), 中等模型推理与轻量任务",
    },
    {
        "id": "T4",
        "kind": "gpu",
        "variant": "GPU",
        "cli_flag": "--gpu",
        "cli_value": "T4",
        "display_name": "NVIDIA T4",
        "short_name": "T4",
        "architecture": "Turing",
        "vram_label": "16 GB GDDR6",
        "vram_gb": 16,
        "tier": "entry",
        "recommended_high_vram": False,
        "high_mem_supported": True,
        "est_rate_hint": "~1.2 - 2.0 CU/hr",
        "use_cases": "低消耗入门 GPU, 语音转写 Whisper / 脚本调试 / 轻推理",
    },
    {
        "id": "V6E1",
        "kind": "tpu",
        "variant": "TPU",
        "cli_flag": "--tpu",
        "cli_value": "V6E1",
        "display_name": "Cloud TPU v6e-1",
        "short_name": "V6E1",
        "architecture": "Trillium (v6e)",
        "vram_label": "32 GB HBM",
        "vram_gb": 32,
        "tier": "tpu",
        "recommended_high_vram": False,
        "high_mem_supported": False,
        "est_rate_hint": "TPU 单核高吞吐",
        "use_cases": "JAX / Flax / PyTorch XLA 大吞吐矩阵训练与推理",
    },
    {
        "id": "V5E1",
        "kind": "tpu",
        "variant": "TPU",
        "cli_flag": "--tpu",
        "cli_value": "V5E1",
        "display_name": "Cloud TPU v5e-1",
        "short_name": "V5E1",
        "architecture": "TPU v5e",
        "vram_label": "16 GB HBM",
        "vram_gb": 16,
        "tier": "tpu",
        "recommended_high_vram": False,
        "high_mem_supported": False,
        "est_rate_hint": "TPU 轻量训练",
        "use_cases": "JAX / XLA 轻量实验与分布式验证",
    },
    {
        "id": "CPU",
        "kind": "cpu",
        "variant": "DEFAULT",
        "cli_flag": None,
        "cli_value": None,
        "display_name": "Standard / High-RAM CPU",
        "short_name": "CPU",
        "architecture": "x86_64 Cloud VM",
        "vram_label": "无独立 GPU",
        "vram_gb": 0,
        "tier": "cpu",
        "recommended_high_vram": False,
        "high_mem_supported": True,
        "est_rate_hint": "~0.07 - 0.11 CU/hr",
        "use_cases": "极低消耗数据清洗, FFmpeg 处理, 文件中转与常规脚本",
    },
]

CATALOG_BY_ID: Dict[str, Dict[str, Any]] = {item["id"]: item for item in RESOURCE_CATALOG}

HARDWARE_PROBE_SCRIPT = r'''
import json, os, platform, shutil, subprocess

info = {
    "hostname": platform.node(),
    "python": platform.python_version(),
    "cpu_cores": os.cpu_count(),
    "cpu_model": "",
    "ram_total_gb": None,
    "ram_avail_gb": None,
    "ram_used_gb": None,
    "disk_total_gb": None,
    "disk_free_gb": None,
    "disk_used_gb": None,
    "gpus": [],
    "tpu": {},
}

try:
    with open("/proc/cpuinfo", "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            if line.lower().startswith("model name"):
                info["cpu_model"] = line.split(":", 1)[1].strip()
                break
except Exception:
    pass

try:
    mem = {}
    with open("/proc/meminfo", "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            parts = line.split()
            if len(parts) >= 2:
                mem[parts[0].rstrip(":")] = int(parts[1])
    total_kb = mem.get("MemTotal", 0)
    avail_kb = mem.get("MemAvailable", mem.get("MemFree", 0))
    if total_kb:
        info["ram_total_gb"] = round(total_kb / (1024 * 1024), 2)
        info["ram_avail_gb"] = round(avail_kb / (1024 * 1024), 2)
        info["ram_used_gb"] = round((total_kb - avail_kb) / (1024 * 1024), 2)
except Exception:
    pass

try:
    target = "/content" if os.path.exists("/content") else "/"
    du = shutil.disk_usage(target)
    info["disk_total_gb"] = round(du.total / (1024 ** 3), 2)
    info["disk_free_gb"] = round(du.free / (1024 ** 3), 2)
    info["disk_used_gb"] = round(du.used / (1024 ** 3), 2)
except Exception:
    pass

try:
    p = subprocess.run(
        [
            "nvidia-smi",
            "--query-gpu=name,memory.total,memory.used,memory.free,driver_version,utilization.gpu,temperature.gpu",
            "--format=csv,noheader,nounits",
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if p.returncode == 0 and p.stdout.strip():
        for raw in p.stdout.strip().splitlines():
            cols = [c.strip() for c in raw.split(",")]
            if len(cols) >= 5:
                def _num(v):
                    try:
                        return float(v)
                    except Exception:
                        return None
                info["gpus"].append({
                    "name": cols[0],
                    "vram_total_mb": _num(cols[1]),
                    "vram_used_mb": _num(cols[2]),
                    "vram_free_mb": _num(cols[3]),
                    "driver": cols[4],
                    "util_pct": _num(cols[5]) if len(cols) > 5 else None,
                    "temp_c": _num(cols[6]) if len(cols) > 6 else None,
                })
except Exception:
    pass

try:
    tpu_env = {k: os.environ[k] for k in ("COLAB_TPU_ADDR", "TPU_NAME", "XRT_TPU_CONFIG") if k in os.environ}
    accel_devs = []
    if os.path.isdir("/dev"):
        accel_devs = [n for n in os.listdir("/dev") if n.startswith("accel") or n.startswith("vfio")]
    if tpu_env or accel_devs:
        info["tpu"] = {"env": tpu_env, "devices": sorted(accel_devs)[:8]}
except Exception:
    pass

print("__PROBE_JSON__:" + json.dumps(info, ensure_ascii=False))
'''

# Runtime state (in-memory caches & locks)
_probe_lock = threading.Lock()
_state_lock = threading.Lock()
_probe_results: Dict[str, Dict[str, Any]] = {}
_batch_jobs: Dict[str, Dict[str, Any]] = {}
_session_hw_cache: Dict[str, Dict[str, Any]] = {}
_account_cache: Dict[str, Any] = {}
_account_cache_ts: float = 0.0

SESSION_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")
SESSION_LINE_RE = re.compile(
    r"^\[(?P<name>[^\]]+)\]\s+(?P<endpoint>\S+)\s*\|\s*Hardware:\s*(?P<hardware>[^|]+?)\s*\|\s*Shape:\s*(?P<shape>[^|]+?)\s*\|\s*Variant:\s*(?P<variant>[^|]+?)(?:\s*\|\s*Status:\s*(?P<status>.+))?$"
)
UPDATE_BANNER_RE = re.compile(r"A new version of Colab CLI is available:\s*([0-9A-Za-z._+-]+)")


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def resolve_colab_exe() -> str:
    found = shutil.which("colab")
    if found:
        return found
    if DEFAULT_COLAB_EXE.exists():
        return str(DEFAULT_COLAB_EXE)
    raise FileNotFoundError("未找到 colab CLI，请确认已安装 google-colab-cli 并加入 PATH。")


def _clean_banner_lines(text: str) -> Tuple[List[str], Optional[str]]:
    latest_ver: Optional[str] = None
    cleaned: List[str] = []
    for raw in text.splitlines():
        line = raw.rstrip("\r\n")
        m = UPDATE_BANNER_RE.search(line)
        if m:
            latest_ver = m.group(1)
            continue
        if line.startswith("[colab] Run 'colab update'") or line.startswith("[colab] To silence this check"):
            continue
        cleaned.append(line)
    return cleaned, latest_ver


def run_colab(
    args: List[str],
    *,
    timeout: int = 30,
    extra_env: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    exe = resolve_colab_exe()
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["NO_COLOR"] = "1"
    env["TERM"] = "dumb"
    env.setdefault("COLAB_CLI_RETRY_BACKOFF", "1")
    if extra_env:
        env.update(extra_env)

    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            [exe, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            creationflags=creationflags,
        )
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": proc.stdout or "",
            "stderr": proc.stderr or "",
            "timed_out": False,
            "elapsed_ms": elapsed_ms,
            "cmd": "colab " + " ".join(args),
        }
    except subprocess.TimeoutExpired as e:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        out_s = e.stdout.decode("utf-8", errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err_s = e.stderr.decode("utf-8", errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        return {
            "ok": False,
            "returncode": -1,
            "stdout": out_s,
            "stderr": err_s,
            "timed_out": True,
            "elapsed_ms": elapsed_ms,
            "cmd": "colab " + " ".join(args),
        }


def _extract_json_after_marker(text: str, marker: str) -> Optional[Dict[str, Any]]:
    idx = text.rfind(marker)
    if idx < 0:
        return None
    tail = text[idx + len(marker):]
    brace = tail.find("{")
    if brace < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(tail[brace:])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def fetch_usage() -> Dict[str, Any]:
    """Run `colab --logtostderr usage` to read live CCU balance, burn rate, and eligible GPUs/TPUs."""
    res = run_colab(["--logtostderr", "usage"], timeout=25)
    stdout_lines, latest_ver = _clean_banner_lines(res["stdout"])
    _, latest_err = _clean_banner_lines(res["stderr"])
    latest_ver = latest_ver or latest_err

    # 1) Parse exact JSON payload logged by colab_cli.client from GET /tun/m/ccu-info
    raw_json = _extract_json_after_marker(res["stderr"], "Response Body:")

    balance: Optional[float] = None
    rate_hourly: Optional[float] = None
    assignments_count: Optional[int] = None
    eligible_gpus: Optional[List[str]] = None
    eligible_tpus: Optional[List[str]] = None
    ineligible_gpus: List[str] = []
    ineligible_tpus: List[str] = []
    extra_fields: Dict[str, Any] = {}

    if raw_json:
        if "currentBalance" in raw_json:
            balance = float(raw_json["currentBalance"])
        if "consumptionRateHourly" in raw_json:
            rate_hourly = float(raw_json["consumptionRateHourly"])
        if "assignmentsCount" in raw_json:
            assignments_count = int(raw_json["assignmentsCount"])
        if isinstance(raw_json.get("eligibleGpus"), list):
            eligible_gpus = [str(g).upper() for g in raw_json["eligibleGpus"]]
        if isinstance(raw_json.get("eligibleTpus"), list):
            eligible_tpus = [str(t).upper() for t in raw_json["eligibleTpus"]]
        if isinstance(raw_json.get("ineligibleGpus"), list):
            ineligible_gpus = [str(g).upper() for g in raw_json["ineligibleGpus"]]
        if isinstance(raw_json.get("ineligibleTpus"), list):
            ineligible_tpus = [str(t).upper() for t in raw_json["ineligibleTpus"]]
        known = {
            "currentBalance",
            "consumptionRateHourly",
            "assignmentsCount",
            "eligibleGpus",
            "eligibleTpus",
            "ineligibleGpus",
            "ineligibleTpus",
        }
        extra_fields = {k: v for k, v in raw_json.items() if k not in known}

    # 2) Fallback parsing from stdout lines
    for line in stdout_lines:
        m_bal = re.search(r"Current balance:\s*([0-9.]+)", line)
        if m_bal and balance is None:
            balance = float(m_bal.group(1))
        m_rate = re.search(r"Usage rate:\s*([0-9.]+)", line)
        if m_rate and rate_hourly is None:
            rate_hourly = float(m_rate.group(1))
        m_cnt = re.search(r"Active assignments:\s*(\d+)", line)
        if m_cnt and assignments_count is None:
            assignments_count = int(m_cnt.group(1))

    est_hours_left: Optional[float] = None
    if balance is not None and rate_hourly is not None and rate_hourly > 0:
        est_hours_left = round(balance / rate_hourly, 2)

    error_msg = None
    if not res["ok"]:
        err_lines = [l for l in res["stderr"].splitlines() if "Warning:" in l or "Error" in l or "failed" in l.lower()]
        error_msg = err_lines[-1] if err_lines else (res["stderr"].strip()[-300:] or "colab usage 执行失败")

    return {
        "ok": res["ok"] and balance is not None,
        "balance": balance,
        "consumption_rate_hourly": rate_hourly,
        "assignments_count": assignments_count,
        "est_hours_left": est_hours_left,
        "eligible_gpus": eligible_gpus,
        "eligible_tpus": eligible_tpus,
        "ineligible_gpus": ineligible_gpus,
        "ineligible_tpus": ineligible_tpus,
        "extra_fields": extra_fields,
        "raw_ccu_json": raw_json,
        "raw_stdout": "\n".join(stdout_lines).strip(),
        "latest_version": latest_ver,
        "elapsed_ms": res["elapsed_ms"],
        "error": error_msg,
    }


def _parse_session_lines(lines: List[str]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for line in lines:
        s = line.strip()
        if not s:
            continue
        if s.startswith("Last Execution:") and items:
            items[-1]["last_execution"] = s.replace("Last Execution:", "", 1).strip()
            continue
        m = SESSION_LINE_RE.match(s)
        if m:
            d = m.groupdict()
            name = d["name"].strip()
            hw = d["hardware"].strip().upper()
            items.append({
                "name": name,
                "endpoint": d["endpoint"].strip(),
                "hardware": hw,
                "shape": d["shape"].strip(),
                "variant": d["variant"].strip().upper(),
                "status": d["status"].strip() if d.get("status") else "ACTIVE",
                "is_orphan": name == "?",
                "last_execution": None,
                "raw_line": s,
            })
    return items


def fetch_sessions() -> Dict[str, Any]:
    """Combine `colab sessions` (server truth) and `colab status` (IDLE/BUSY & last execution)."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_sess = pool.submit(run_colab, ["sessions"], timeout=25)
        f_stat = pool.submit(run_colab, ["status"], timeout=25)
        r_sess = f_sess.result()
        r_stat = f_stat.result()

    sess_lines, ver1 = _clean_banner_lines(r_sess["stdout"])
    stat_lines, ver2 = _clean_banner_lines(r_stat["stdout"])

    server_items = _parse_session_lines(sess_lines)
    status_items = _parse_session_lines(stat_lines)

    status_by_endpoint = {it["endpoint"]: it for it in status_items}
    status_by_name = {it["name"]: it for it in status_items if not it["is_orphan"]}

    merged: List[Dict[str, Any]] = []
    seen_endpoints = set()
    for it in server_items:
        st = status_by_endpoint.get(it["endpoint"]) or status_by_name.get(it["name"])
        if st:
            it["status"] = st["status"]
            it["last_execution"] = st["last_execution"]
        with _state_lock:
            it["hardware_info"] = _session_hw_cache.get(it["name"])
        merged.append(it)
        seen_endpoints.add(it["endpoint"])

    # In case status returned anything not already in server list
    for st in status_items:
        if st["endpoint"] not in seen_endpoints:
            with _state_lock:
                st["hardware_info"] = _session_hw_cache.get(st["name"])
            merged.append(st)

    return {
        "ok": r_sess["ok"],
        "items": merged,
        "raw_sessions": "\n".join(sess_lines).strip(),
        "raw_status": "\n".join(stat_lines).strip(),
        "latest_version": ver1 or ver2,
        "elapsed_ms": max(r_sess["elapsed_ms"], r_stat["elapsed_ms"]),
        "error": (r_sess["stderr"].strip() or None) if not r_sess["ok"] else None,
    }


def fetch_version() -> Dict[str, Any]:
    res = run_colab(["version"], timeout=10)
    lines, latest = _clean_banner_lines(res["stdout"])
    ver = ""
    for line in lines:
        if line.lower().startswith("version:"):
            ver = line.split(":", 1)[1].strip()
            break
    return {
        "ok": res["ok"],
        "version": ver or "unknown",
        "latest_version": latest,
        "raw": "\n".join(lines).strip(),
    }


def fetch_account(check_apis: bool = False, force: bool = False) -> Dict[str, Any]:
    """Run `colab whoami` (and optionally `colab test-public-api`). Cached briefly to stay fast."""
    global _account_cache, _account_cache_ts
    now = time.time()
    if not force and not check_apis and _account_cache and (now - _account_cache_ts < 120):
        return dict(_account_cache)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_who = pool.submit(run_colab, ["whoami"], timeout=20)
        f_api = pool.submit(run_colab, ["test-public-api"], timeout=25) if check_apis else None
        r_who = f_who.result()
        r_api = f_api.result() if f_api else None

    who_lines, _ = _clean_banner_lines(r_who["stdout"])
    email = None
    auth_provider = None
    expires_in = None
    scopes: List[str] = []
    for line in who_lines:
        s = line.strip()
        if s.startswith("Auth provider:"):
            auth_provider = s.split(":", 1)[1].strip()
        elif s.startswith("Email:"):
            email = s.split(":", 1)[1].strip()
        elif s.startswith("Expires in:"):
            expires_in = s.split(":", 1)[1].strip()
        elif s.startswith("- "):
            scopes.append(s[2:].strip())

    tunnel_ok = _account_cache.get("tunnel_api_ok")
    public_ok = _account_cache.get("public_api_ok")
    raw_api = _account_cache.get("raw_api", "")
    if r_api is not None:
        api_lines, _ = _clean_banner_lines(r_api["stdout"])
        raw_api = "\n".join(api_lines).strip()
        for line in api_lines:
            if "Public API" in line:
                public_ok = "OK" in line
            elif "Tunnel API" in line:
                tunnel_ok = "OK" in line

    result = {
        "ok": r_who["ok"] and bool(email),
        "email": email,
        "auth_provider": auth_provider,
        "expires_in": expires_in,
        "scopes": scopes,
        "tunnel_api_ok": tunnel_ok,
        "public_api_ok": public_ok,
        "raw_whoami": "\n".join(who_lines).strip(),
        "raw_api": raw_api,
        "checked_at": now_iso(),
        "error": (r_who["stderr"].strip() or None) if not r_who["ok"] else None,
    }
    _account_cache = dict(result)
    _account_cache_ts = now
    return result


def get_overview(include_account: bool = True) -> Dict[str, Any]:
    """Zero-cost full overview: usage + eligible accelerators + active sessions + CLI version."""
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_usage = pool.submit(fetch_usage)
        f_sess = pool.submit(fetch_sessions)
        f_ver = pool.submit(fetch_version)
        f_acc = pool.submit(fetch_account, False, False) if include_account else None

        usage = f_usage.result()
        sessions = f_sess.result()
        ver = f_ver.result()
        account = f_acc.result() if f_acc else None

    eligible_gpus = usage.get("eligible_gpus")
    eligible_tpus = usage.get("eligible_tpus")
    ineligible_gpus = set(usage.get("ineligible_gpus") or [])
    ineligible_tpus = set(usage.get("ineligible_tpus") or [])

    active_counts: Dict[str, int] = {}
    for s in sessions["items"]:
        hw = (s.get("hardware") or "CPU").upper()
        active_counts[hw] = active_counts.get(hw, 0) + 1

    # Also detect any new unexpected GPU/TPU returned by Google Colab not yet in RESOURCE_CATALOG
    catalog = [dict(c) for c in RESOURCE_CATALOG]
    known_ids = set(CATALOG_BY_ID.keys())
    for g in (eligible_gpus or []):
        if g not in known_ids:
            catalog.append({
                "id": g,
                "kind": "gpu",
                "variant": "GPU",
                "cli_flag": "--gpu",
                "cli_value": g,
                "display_name": f"NVIDIA {g}",
                "short_name": g,
                "architecture": "Colab GPU",
                "vram_label": "待实测",
                "vram_gb": 0,
                "tier": "pro",
                "recommended_high_vram": False,
                "high_mem_supported": True,
                "est_rate_hint": "以实测为准",
                "use_cases": "Colab 账号返回的新增可用 GPU 型号",
            })
            known_ids.add(g)
    for t in (eligible_tpus or []):
        if t not in known_ids:
            catalog.append({
                "id": t,
                "kind": "tpu",
                "variant": "TPU",
                "cli_flag": "--tpu",
                "cli_value": t,
                "display_name": f"Cloud TPU {t}",
                "short_name": t,
                "architecture": "Cloud TPU",
                "vram_label": "待实测",
                "vram_gb": 0,
                "tier": "tpu",
                "recommended_high_vram": False,
                "high_mem_supported": False,
                "est_rate_hint": "以实测为准",
                "use_cases": "Colab 账号返回的新增可用 TPU 型号",
            })
            known_ids.add(t)

    resources: List[Dict[str, Any]] = []
    with _state_lock:
        probe_snapshot = dict(_probe_results)

    for item in catalog:
        rid = item["id"]
        if item["kind"] == "gpu":
            if eligible_gpus is not None:
                eligible: Optional[bool] = rid in eligible_gpus and rid not in ineligible_gpus
            else:
                eligible = None
        elif item["kind"] == "tpu":
            if eligible_tpus is not None:
                eligible = rid in eligible_tpus and rid not in ineligible_tpus
            else:
                eligible = None
        else:
            eligible = True

        item["eligible"] = eligible
        item["active_count"] = active_counts.get(rid, 0)
        item["last_probe"] = probe_snapshot.get(rid)
        resources.append(item)

    latest_version = (
        usage.get("latest_version")
        or sessions.get("latest_version")
        or ver.get("latest_version")
    )

    gpu_total = sum(1 for r in resources if r["kind"] == "gpu")
    gpu_eligible = sum(1 for r in resources if r["kind"] == "gpu" and r["eligible"] is True)
    tpu_total = sum(1 for r in resources if r["kind"] == "tpu")
    tpu_eligible = sum(1 for r in resources if r["kind"] == "tpu" and r["eligible"] is True)
    high_vram_eligible = sum(
        1 for r in resources if r["recommended_high_vram"] and r["eligible"] is True
    )

    return {
        "ok": usage["ok"] or sessions["ok"],
        "fetched_at": now_iso(),
        "duration_ms": int((time.perf_counter() - t0) * 1000),
        "cli": {
            "exe": resolve_colab_exe(),
            "version": ver["version"],
            "latest_version": latest_version,
            "update_available": bool(latest_version and latest_version != ver["version"]),
        },
        "usage": usage,
        "sessions": sessions["items"],
        "sessions_raw": {
            "sessions": sessions["raw_sessions"],
            "status": sessions["raw_status"],
        },
        "account": account,
        "summary": {
            "gpu_eligible": gpu_eligible,
            "gpu_total": gpu_total,
            "tpu_eligible": tpu_eligible,
            "tpu_total": tpu_total,
            "high_vram_eligible": high_vram_eligible,
            "active_sessions": len(sessions["items"]),
        },
        "resources": resources,
        "probe_busy": _probe_lock.locked(),
    }


def _validate_session_name(name: str) -> str:
    clean = (name or "").strip()
    if not SESSION_NAME_RE.match(clean):
        raise ValueError("会话名仅允许字母、数字、下划线和短横线，且以字母或数字开头（1-48 字符）。")
    return clean


def _build_new_args(
    accelerator: str,
    session_name: str,
    high_mem: bool = False,
    config_path: Optional[str] = None,
) -> List[str]:
    acc = (accelerator or "CPU").strip().upper()
    args: List[str] = []
    if config_path:
        args.extend(["--config", config_path])
    args.extend(["new", "-s", session_name])
    spec = CATALOG_BY_ID.get(acc)
    if acc == "CPU" or acc == "NONE":
        pass
    elif spec and spec["cli_flag"]:
        args.extend([spec["cli_flag"], spec["cli_value"]])
    elif acc in ("V5E1", "V6E1"):
        args.extend(["--tpu", acc])
    else:
        args.extend(["--gpu", acc])
    if high_mem and (not spec or spec.get("high_mem_supported", True)):
        args.append("--high-mem")
    return args


def _inspect_via_exec(session_name: str, config_path: Optional[str] = None, timeout: int = 45) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="colab_hw_") as tmp:
        script_path = Path(tmp) / "probe_hw.py"
        script_path.write_text(HARDWARE_PROBE_SCRIPT, encoding="utf-8")
        args: List[str] = []
        if config_path:
            args.extend(["--config", config_path])
        args.extend(["exec", "-s", session_name, "-f", str(script_path)])
        res = run_colab(args, timeout=timeout)

    parsed = None
    for line in res["stdout"].splitlines():
        if "__PROBE_JSON__:" in line:
            raw = line.split("__PROBE_JSON__:", 1)[1].strip()
            try:
                parsed = json.loads(raw)
                break
            except Exception:
                pass
    return {
        "ok": res["ok"] and parsed is not None,
        "hardware": parsed,
        "elapsed_ms": res["elapsed_ms"],
        "stdout": res["stdout"].strip(),
        "stderr": res["stderr"].strip(),
    }


def _classify_alloc_failure(res: Dict[str, Any]) -> Tuple[str, str]:
    combined = (res.get("stdout", "") + "\n" + res.get("stderr", "")).lower()
    if res.get("timed_out"):
        return "timeout", "申请超时，该规格当前可能排队紧张或暂无现货"
    if "precondition failed" in combined or "412" in combined or "capacity" in combined or "too many active" in combined:
        return "busy_or_capacity", "后端返回 412（当前无空闲库存，或并发实例数已达上限）"
    if "rejected accelerator" in combined or "no quota" in combined or "entitlement" in combined or "400" in combined:
        return "no_entitlement", "账号暂无该加速器配额或订阅权限"
    if "401" in combined or "403" in combined or "unauthorized" in combined:
        return "auth_error", "认证失效，请先在终端重新授权 colab CLI"
    lines = [l.strip() for l in (res.get("stderr") or res.get("stdout") or "").splitlines() if l.strip()]
    short_err = lines[-1][:180] if lines else "分配失败"
    return "error", short_err


def probe_accelerator(
    accelerator: str,
    *,
    high_mem: bool = False,
    timeout_sec: int = 35,
    inspect_hardware: bool = True,
) -> Dict[str, Any]:
    """
    Live real-time inventory probe for one accelerator.
    Uses an isolated temporary `--config` file, disables retries for fast feedback,
    optionally reads real GPU/RAM/CPU/Disk specs via `colab exec`, and ALWAYS
    terminates the probe VM in `finally` to prevent idle compute-unit burn.
    """
    acc = (accelerator or "CPU").strip().upper()
    timeout_sec = max(15, min(int(timeout_sec), 90))

    if not _probe_lock.acquire(blocking=False):
        raise RuntimeError("已有实测探测任务正在运行，请等待当前探测完成并自动释放后再试。")

    t0 = time.perf_counter()
    probe_name = f"probe_{acc.lower()}_{uuid.uuid4().hex[:4]}"
    allocated = False
    cleaned_up = True
    cleanup_output = ""
    hw_info = None
    alloc_res: Dict[str, Any] = {}
    exec_res: Optional[Dict[str, Any]] = None

    try:
        with tempfile.TemporaryDirectory(prefix="colab_probe_") as tmp:
            cfg_path = str(Path(tmp) / "sessions.json")
            new_args = _build_new_args(acc, probe_name, high_mem=high_mem, config_path=cfg_path)
            alloc_res = run_colab(
                new_args,
                timeout=timeout_sec,
                extra_env={"COLAB_CLI_ASSIGN_RETRIES": "0", "COLAB_CLI_RETRY_BACKOFF": "1"},
            )
            alloc_sec = round(alloc_res["elapsed_ms"] / 1000.0, 2)

            if alloc_res["ok"]:
                allocated = True
                cleaned_up = False
                if inspect_hardware:
                    exec_res = _inspect_via_exec(probe_name, config_path=cfg_path, timeout=45)
                    if exec_res["ok"]:
                        hw_info = exec_res["hardware"]

                status_code = "available"
                message = f"此刻有现货（分配耗时 {alloc_sec}s），已自动释放实例"
            else:
                status_code, message = _classify_alloc_failure(alloc_res)

            # Always tear down the probe session if created (or if config recorded anything)
            if allocated or Path(cfg_path).exists():
                stop_res = run_colab(["--config", cfg_path, "stop", "-s", probe_name], timeout=25)
                if not stop_res["ok"] and allocated:
                    stop_res = run_colab(["--config", cfg_path, "stop", "--all"], timeout=25)
                cleaned_up = stop_res["ok"] or ("not found" in (stop_res["stdout"] + stop_res["stderr"]).lower()) or ("no active" in (stop_res["stdout"] + stop_res["stderr"]).lower())
                cleanup_output = (stop_res["stdout"] + "\n" + stop_res["stderr"]).strip()
    finally:
        _probe_lock.release()

    total_sec = round(time.perf_counter() - t0, 2)
    summary_hw = _summarize_hw_text(hw_info)

    record = {
        "accelerator": acc,
        "high_mem": high_mem,
        "status": status_code,
        "available": status_code == "available",
        "message": message,
        "alloc_sec": round(alloc_res.get("elapsed_ms", 0) / 1000.0, 2),
        "total_sec": total_sec,
        "cleaned_up": cleaned_up,
        "hardware": hw_info,
        "hardware_summary": summary_hw,
        "checked_at": now_iso(),
        "raw": {
            "alloc_cmd": alloc_res.get("cmd", ""),
            "alloc_stdout": alloc_res.get("stdout", "").strip(),
            "alloc_stderr": alloc_res.get("stderr", "").strip(),
            "cleanup_output": cleanup_output,
        },
    }
    with _state_lock:
        _probe_results[acc] = record
    return record


def _summarize_hw_text(hw: Optional[Dict[str, Any]]) -> str:
    if not hw:
        return ""
    parts: List[str] = []
    gpus = hw.get("gpus") or []
    if gpus:
        g = gpus[0]
        vram = f"{int(round(g['vram_total_mb'] / 1024))}GB VRAM" if g.get("vram_total_mb") else ""
        parts.append(f"{g.get('name', 'GPU')} {vram}".strip())
    elif hw.get("tpu"):
        parts.append("Cloud TPU Detected")
    if hw.get("ram_total_gb"):
        parts.append(f"{hw['ram_total_gb']}GB RAM")
    if hw.get("cpu_cores"):
        parts.append(f"{hw['cpu_cores']} vCPU")
    if hw.get("disk_free_gb"):
        parts.append(f"{hw['disk_free_gb']}GB 可用磁盘")
    return " | ".join(parts)


def start_batch_probe(
    accelerators: List[str],
    *,
    high_mem: bool = False,
    timeout_sec: int = 35,
    inspect_hardware: bool = True,
) -> Dict[str, Any]:
    """Run sequential live capacity probes one by one so concurrent-VM limits are never hit."""
    targets = []
    seen = set()
    for a in accelerators:
        u = str(a).strip().upper()
        if u and u not in seen:
            targets.append(u)
            seen.add(u)
    if not targets:
        raise ValueError("请至少选择一个要探测的计算规格。")

    with _state_lock:
        for existing in _batch_jobs.values():
            if existing["state"] == "running":
                raise RuntimeError("已有批量探测任务正在运行，请等待完成或先取消。")

        job_id = uuid.uuid4().hex[:10]
        job = {
            "job_id": job_id,
            "state": "running",
            "cancel_requested": False,
            "targets": targets,
            "high_mem": high_mem,
            "current_index": 0,
            "current_target": targets[0],
            "results": [],
            "started_at": now_iso(),
            "finished_at": None,
            "logs": [f"[{now_iso()}] 开始串行实测 {len(targets)} 个规格: {', '.join(targets)}（逐个开机验证并立即自动释放）"],
        }
        _batch_jobs[job_id] = job

    def _worker():
        for idx, acc in enumerate(targets):
            with _state_lock:
                if _batch_jobs[job_id]["cancel_requested"]:
                    _batch_jobs[job_id]["logs"].append(f"[{now_iso()}] 用户中止了剩余探测队列。")
                    _batch_jobs[job_id]["state"] = "cancelled"
                    _batch_jobs[job_id]["current_target"] = None
                    _batch_jobs[job_id]["finished_at"] = now_iso()
                    return
                _batch_jobs[job_id]["current_index"] = idx
                _batch_jobs[job_id]["current_target"] = acc
                _batch_jobs[job_id]["logs"].append(f"[{now_iso()}] ({idx + 1}/{len(targets)}) 正在探测 {acc} ...")

            try:
                rec = probe_accelerator(
                    acc,
                    high_mem=high_mem,
                    timeout_sec=timeout_sec,
                    inspect_hardware=inspect_hardware,
                )
            except Exception as exc:
                rec = {
                    "accelerator": acc,
                    "status": "error",
                    "available": False,
                    "message": str(exc),
                    "total_sec": 0,
                    "cleaned_up": True,
                    "checked_at": now_iso(),
                }

            tag = "有现货" if rec.get("available") else rec.get("status", "不可用")
            hw_txt = f" | {rec.get('hardware_summary')}" if rec.get("hardware_summary") else ""
            with _state_lock:
                _batch_jobs[job_id]["results"].append(rec)
                _batch_jobs[job_id]["logs"].append(
                    f"[{now_iso()}] {acc} -> {tag} ({rec.get('total_sec', 0)}s){hw_txt} | {rec.get('message', '')}"
                )

        with _state_lock:
            _batch_jobs[job_id]["state"] = "completed"
            _batch_jobs[job_id]["current_target"] = None
            _batch_jobs[job_id]["finished_at"] = now_iso()
            avail = [r["accelerator"] for r in _batch_jobs[job_id]["results"] if r.get("available")]
            _batch_jobs[job_id]["logs"].append(
                f"[{now_iso()}] 探测全部完成，当前实测可用: {', '.join(avail) if avail else '无'}（所有测试实例均已释放）。"
            )

    threading.Thread(target=_worker, daemon=True).start()
    return dict(job)


def get_batch_job(job_id: str) -> Optional[Dict[str, Any]]:
    with _state_lock:
        job = _batch_jobs.get(job_id)
        return dict(job) if job else None


def get_latest_batch_job() -> Optional[Dict[str, Any]]:
    with _state_lock:
        if not _batch_jobs:
            return None
        last_key = list(_batch_jobs.keys())[-1]
        return dict(_batch_jobs[last_key])


def cancel_batch_job(job_id: str) -> Dict[str, Any]:
    with _state_lock:
        job = _batch_jobs.get(job_id)
        if not job:
            raise KeyError("未找到对应的批量探测任务。")
        job["cancel_requested"] = True
        return dict(job)


def launch_session(
    accelerator: str,
    *,
    session_name: Optional[str] = None,
    high_mem: bool = False,
    timeout_sec: int = 60,
) -> Dict[str, Any]:
    acc = (accelerator or "CPU").strip().upper()
    name = _validate_session_name(session_name or f"{acc.lower()}_{uuid.uuid4().hex[:4]}")
    args = _build_new_args(acc, name, high_mem=high_mem)
    res = run_colab(args, timeout=max(20, min(int(timeout_sec), 120)), extra_env={"COLAB_CLI_ASSIGN_RETRIES": "1"})
    out_lines, _ = _clean_banner_lines(res["stdout"])
    err_lines, _ = _clean_banner_lines(res["stderr"])

    if not res["ok"]:
        code, msg = _classify_alloc_failure(res)
        return {
            "ok": False,
            "session": name,
            "accelerator": acc,
            "status_code": code,
            "message": msg,
            "elapsed_sec": round(res["elapsed_ms"] / 1000.0, 2),
            "stdout": "\n".join(out_lines).strip(),
            "stderr": "\n".join(err_lines).strip(),
        }

    return {
        "ok": True,
        "session": name,
        "accelerator": acc,
        "high_mem": high_mem,
        "message": f"实例 {name} ({acc}) 已就绪，注意用完后及时停止避免空转扣费。",
        "elapsed_sec": round(res["elapsed_ms"] / 1000.0, 2),
        "stdout": "\n".join(out_lines).strip(),
        "stderr": "\n".join(err_lines).strip(),
    }


def stop_session(session_name: str) -> Dict[str, Any]:
    name = _validate_session_name(session_name)
    res = run_colab(["stop", "-s", name], timeout=30)
    with _state_lock:
        _session_hw_cache.pop(name, None)
    out_lines, _ = _clean_banner_lines(res["stdout"])
    return {
        "ok": res["ok"],
        "session": name,
        "message": "\n".join(out_lines).strip() or res["stderr"].strip(),
        "elapsed_ms": res["elapsed_ms"],
    }


def stop_all_sessions() -> Dict[str, Any]:
    res = run_colab(["stop", "--all"], timeout=45)
    with _state_lock:
        _session_hw_cache.clear()
    out_lines, _ = _clean_banner_lines(res["stdout"])
    return {
        "ok": res["ok"],
        "message": "\n".join(out_lines).strip() or res["stderr"].strip(),
        "elapsed_ms": res["elapsed_ms"],
    }


def restart_session_kernel(session_name: str) -> Dict[str, Any]:
    name = _validate_session_name(session_name)
    res = run_colab(["restart-kernel", "-s", name], timeout=35)
    out_lines, _ = _clean_banner_lines(res["stdout"])
    return {
        "ok": res["ok"],
        "session": name,
        "message": "\n".join(out_lines).strip() or res["stderr"].strip() or "内核已重启",
        "elapsed_ms": res["elapsed_ms"],
    }


def get_session_url(session_name: str) -> Dict[str, Any]:
    name = _validate_session_name(session_name)
    res = run_colab(["url", "-s", name], timeout=15)
    lines, _ = _clean_banner_lines(res["stdout"])
    url = ""
    for line in lines:
        if line.strip().startswith("http"):
            url = line.strip()
            break
    return {
        "ok": res["ok"] and bool(url),
        "session": name,
        "url": url,
        "error": (res["stderr"].strip() or "\n".join(lines).strip()) if not url else None,
    }


def inspect_active_session(session_name: str) -> Dict[str, Any]:
    name = _validate_session_name(session_name)
    res = _inspect_via_exec(name, timeout=45)
    if res["ok"] and res["hardware"]:
        payload = {
            **res["hardware"],
            "summary": _summarize_hw_text(res["hardware"]),
            "checked_at": now_iso(),
        }
        with _state_lock:
            _session_hw_cache[name] = payload
        return {"ok": True, "session": name, "hardware": payload, "elapsed_ms": res["elapsed_ms"]}
    return {
        "ok": False,
        "session": name,
        "hardware": None,
        "error": res["stderr"] or res["stdout"] or "硬件体检执行失败",
        "elapsed_ms": res["elapsed_ms"],
    }


def list_history_sessions() -> Dict[str, Any]:
    res = run_colab(["log"], timeout=15)
    lines, _ = _clean_banner_lines(res["stdout"])
    sessions: List[str] = []
    for line in lines:
        s = line.strip()
        if not s or s.startswith("[colab]"):
            continue
        sessions.append(s)
    return {"ok": res["ok"], "sessions": sessions}


def get_session_history(session_name: str, limit: int = 40) -> Dict[str, Any]:
    name = _validate_session_name(session_name)
    limit = max(5, min(int(limit), 200))
    res = run_colab(["log", "-s", name, "-n", str(limit)], timeout=15)
    lines, _ = _clean_banner_lines(res["stdout"])
    events = [l for l in lines if l.strip()]
    return {"ok": res["ok"], "session": name, "events": events}
