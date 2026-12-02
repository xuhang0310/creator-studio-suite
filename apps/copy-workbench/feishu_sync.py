# -*- coding: utf-8 -*-
"""
飞书云文档同步引擎 (feishu_sync.py)
通过本地已登录的 `lark-cli`（--as user）将「对标复刻」文案直接存入用户的飞书云文档，
支持选择目标文件夹、一键新建目录、单条直存/原地更新与批量串行存入。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import kb_engine as kb
import remix_engine as remix

DEFAULT_FOLDER_NAME = "对标复刻文案库"


class FeishuSyncError(RuntimeError):
    """Raised when a lark-cli call fails or returns ok != true."""


def init_feishu_settings_db() -> None:
    kb.init_db()
    with kb.get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS workbench_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )


def _get_setting(key: str, default: str = "") -> str:
    init_feishu_settings_db()
    with kb.get_conn() as conn:
        row = conn.execute("SELECT value FROM workbench_settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def _set_setting(key: str, value: str) -> None:
    init_feishu_settings_db()
    with kb.get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO workbench_settings (key, value, updated_at) VALUES (?, ?, ?)",
            (key, str(value), kb.now_iso()),
        )


def parse_folder_token(raw: str) -> str:
    """Extract Feishu Drive folder token from a URL or bare token string."""
    s = (raw or "").strip()
    if not s:
        return ""
    m = re.search(r"/drive/folder/([A-Za-z0-9_-]+)", s)
    if m:
        return m.group(1)
    # Bare token (letters, digits, underscore, hyphen)
    m2 = re.fullmatch(r"[A-Za-z0-9_-]{8,64}", s)
    if m2:
        return s
    raise FeishuSyncError("无法识别飞书文件夹链接或 Token，请粘贴完整的 /drive/folder/xxx 链接或文件夹 Token。")


def get_feishu_config() -> Dict[str, Any]:
    token = _get_setting("feishu_folder_token", "")
    name = _get_setting("feishu_folder_name", "")
    url = _get_setting("feishu_folder_url", "")
    inc_sb = _get_setting("feishu_include_storyboard", "0") == "1"
    return {
        "folder_token": token,
        "folder_name": name,
        "folder_url": url or (f"https://my.feishu.cn/drive/folder/{token}" if token else ""),
        "include_storyboard": inc_sb,
    }


def save_feishu_config(
    folder_token: Optional[str] = None,
    folder_name: Optional[str] = None,
    folder_url: Optional[str] = None,
    include_storyboard: Optional[bool] = None,
) -> Dict[str, Any]:
    if folder_token is not None:
        clean_tok = parse_folder_token(folder_token) if folder_token.strip() else ""
        _set_setting("feishu_folder_token", clean_tok)
        if folder_name is not None:
            _set_setting("feishu_folder_name", folder_name.strip())
        elif not clean_tok:
            _set_setting("feishu_folder_name", "")
        if folder_url is not None:
            _set_setting("feishu_folder_url", folder_url.strip())
        else:
            _set_setting(
                "feishu_folder_url",
                f"https://my.feishu.cn/drive/folder/{clean_tok}" if clean_tok else "",
            )
    elif folder_name is not None:
        _set_setting("feishu_folder_name", folder_name.strip())

    if include_storyboard is not None:
        _set_setting("feishu_include_storyboard", "1" if include_storyboard else "0")

    return get_feishu_config()


def _lark_cmd_base() -> List[str]:
    """
    Resolve `lark-cli` executable.
    On Windows npm installs `lark-cli.CMD`; invoke `node run.js` directly when present
    to avoid cmd.exe mangling UTF-8 titles or `%VAR%` / `&` characters.
    """
    cli = shutil.which("lark-cli")
    if not cli:
        raise FeishuSyncError("本机未检测到 lark-cli，请确认已安装并加入系统 PATH。")
    cli_path = Path(cli)
    if cli_path.suffix.lower() in (".cmd", ".bat"):
        node = shutil.which("node")
        run_js = cli_path.parent / "node_modules" / "@larksuite" / "cli" / "scripts" / "run.js"
        if node and run_js.exists():
            return [node, str(run_js)]
    return [str(cli_path)]


def _parse_json_output(raw: str) -> Optional[Dict[str, Any]]:
    s = (raw or "").strip()
    if not s:
        return None
    try:
        parsed = json.loads(s)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        # Try extracting the last JSON object if CLI printed warnings before JSON
        start = s.find("{")
        end = s.rfind("}")
        if start >= 0 and end > start:
            try:
                parsed = json.loads(s[start : end + 1])
                return parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError:
                return None
    return None


def _run_lark(
    args: List[str],
    *,
    stdin_text: Optional[str] = None,
    cwd: Optional[Path] = None,
    timeout: int = 90,
) -> Dict[str, Any]:
    cmd = _lark_cmd_base() + args
    try:
        proc = subprocess.run(
            cmd,
            input=stdin_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(cwd) if cwd else None,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise FeishuSyncError(f"调用 lark-cli 超时（>{timeout}s），请检查网络连接后重试。") from exc
    except OSError as exc:
        raise FeishuSyncError(f"启动 lark-cli 失败：{exc}") from exc

    out_json = _parse_json_output(proc.stdout)
    err_json = _parse_json_output(proc.stderr)

    # lark-shared output contract: check exit code 0 AND ok == true (never code == 0)
    if proc.returncode == 0 and out_json is not None:
        if "ok" not in out_json or out_json.get("ok") is True:
            return out_json

    err_obj = (err_json or out_json or {}).get("error")
    if isinstance(err_obj, dict):
        msg = err_obj.get("message") or "飞书接口调用失败"
        hint = err_obj.get("hint") or ""
        missing = err_obj.get("missing_scopes") or []
        parts = [str(msg)]
        if missing:
            parts.append(f"缺少权限：{', '.join(str(x) for x in missing)}")
        if hint:
            parts.append(str(hint))
        raise FeishuSyncError("；".join(parts))

    detail = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
    raise FeishuSyncError(f"lark-cli 执行失败：{detail[:400]}")


def get_feishu_status() -> Dict[str, Any]:
    cfg = get_feishu_config()
    try:
        _lark_cmd_base()
    except FeishuSyncError as e:
        return {
            "installed": False,
            "connected": False,
            "user_name": "",
            "brand": "feishu",
            "note": str(e),
            **cfg,
        }

    try:
        payload = _run_lark(["auth", "status"], timeout=15)
        user_info = ((payload.get("identities") or {}).get("user") or {})
        available = bool(user_info.get("available"))
        return {
            "installed": True,
            "connected": available,
            "user_name": str(user_info.get("userName") or ""),
            "brand": str(payload.get("brand") or "feishu"),
            "token_status": str(user_info.get("status") or ""),
            "note": str(payload.get("note") or user_info.get("message") or ""),
            **cfg,
        }
    except FeishuSyncError as e:
        return {
            "installed": True,
            "connected": False,
            "user_name": "",
            "brand": "feishu",
            "note": str(e),
            **cfg,
        }


def list_feishu_folders(parent_folder_token: str = "") -> List[Dict[str, Any]]:
    args = ["drive", "files", "list", "--as", "user"]
    if parent_folder_token.strip():
        args += ["--params", json.dumps({"folder_token": parse_folder_token(parent_folder_token)})]
    payload = _run_lark(args, timeout=30)
    files = ((payload.get("data") or {}).get("files") or [])
    folders: List[Dict[str, Any]] = []
    for item in files:
        if item.get("type") != "folder":
            continue
        folders.append(
            {
                "token": str(item.get("token") or ""),
                "name": str(item.get("name") or "未命名文件夹"),
                "url": str(item.get("url") or ""),
                "modified_time": str(item.get("modified_time") or ""),
            }
        )
    return folders


def create_feishu_folder(name: str, parent_folder_token: str = "", set_as_default: bool = True) -> Dict[str, Any]:
    clean_name = (name or "").strip()
    if not clean_name:
        raise FeishuSyncError("文件夹名称不能为空。")
    args = ["drive", "+create-folder", "--as", "user", "--name", clean_name]
    if parent_folder_token.strip():
        args += ["--folder-token", parse_folder_token(parent_folder_token)]
    payload = _run_lark(args, timeout=30)
    data = payload.get("data") or {}
    token = str(data.get("token") or "")
    url = str(data.get("url") or (f"https://my.feishu.cn/drive/folder/{token}" if token else ""))
    if not token:
        raise FeishuSyncError("创建飞书文件夹成功但未返回 token。")
    if set_as_default:
        save_feishu_config(folder_token=token, folder_name=clean_name, folder_url=url)
    return {"token": token, "name": clean_name, "url": url}


def ensure_target_folder(explicit_folder_token: str = "") -> Tuple[str, str, str]:
    """
    Resolve target Feishu folder (token, name, url).
    Priority: explicit argument -> saved workbench setting -> existing '对标复刻文案库' -> create '对标复刻文案库'.
    """
    if explicit_folder_token and explicit_folder_token.strip():
        tok = parse_folder_token(explicit_folder_token)
        return tok, "", f"https://my.feishu.cn/drive/folder/{tok}"

    cfg = get_feishu_config()
    if cfg["folder_token"]:
        return cfg["folder_token"], cfg["folder_name"] or DEFAULT_FOLDER_NAME, cfg["folder_url"]

    folders = list_feishu_folders()
    for f in folders:
        if f["name"] == DEFAULT_FOLDER_NAME and f["token"]:
            save_feishu_config(folder_token=f["token"], folder_name=f["name"], folder_url=f["url"])
            return f["token"], f["name"], f["url"]

    created = create_feishu_folder(DEFAULT_FOLDER_NAME, set_as_default=True)
    return created["token"], created["name"], created["url"]


# ---------------- Strict Markdown Escaping (per lark-doc-md.md) ----------------

_MD_INLINE_RE = re.compile(r"([\\`*_[\]$~<])")
_MD_LINE_PREFIX_RE = re.compile(r"^(\s*)([#+\->])")


def _escape_md_inline(text: str) -> str:
    return _MD_INLINE_RE.sub(r"\\\1", text or "")


def _escape_md_block(text: str) -> str:
    out_lines: List[str] = []
    for raw_line in (text or "").replace("\r\n", "\n").split("\n"):
        escaped = _escape_md_inline(raw_line)
        escaped = _MD_LINE_PREFIX_RE.sub(r"\1\\\2", escaped)
        out_lines.append(escaped)
    return "\n".join(out_lines)


def build_benchmark_markdown(b: Dict[str, Any], include_storyboard: bool = False) -> Tuple[str, str]:
    """
    Build (doc_title, markdown_body) for `lark-cli docs +create/update --doc-format markdown`.
    Title is passed via `--title` (not repeated as H1 in body).
    """
    cat_label = "产品设计" if b.get("category") == "product" else "创意"
    raw_title = (b.get("title") or b.get("id") or "对标复刻文案").replace("\n", " ").strip()
    remix_topic = (b.get("remix_topic") or "").replace("\n", " ").strip()
    if remix_topic:
        doc_title = f"[{cat_label}] {remix_topic}｜{raw_title}"
    else:
        doc_title = f"[{cat_label}] {raw_title}"
    doc_title = doc_title[:85]

    source_url = (b.get("source_url") or "").strip()
    if source_url.startswith(("http://", "https://")):
        source_md = f"[{_escape_md_inline(source_url)}]({source_url})"
    else:
        source_md = _escape_md_inline(source_url or "本地 MP4 导入")

    pacing = _escape_md_inline(
        b.get("pacing_summary")
        or f"总长 {b.get('duration_sec', 0):.1f}s · 净字数 {b.get('char_count', 0)} 字 · 语速 {b.get('chars_per_sec', 0)} 字/秒"
    )
    synced_now = kb.now_iso()

    lines: List[str] = [
        f"- **分组**：{cat_label}",
        f"- **原视频标题**：{_escape_md_inline(raw_title)}",
        f"- **来源链接**：{source_md}",
        f"- **节奏参数**：{pacing}",
        f"- **本地归档 ID**：`{b.get('id', '')}`",
        f"- **同步时间**：`{synced_now}`",
        "",
    ]

    remix_script = (b.get("remix_script") or "").strip()
    if remix_script:
        topic_suffix = f"（主题：{_escape_md_inline(remix_topic)}）" if remix_topic else ""
        lines += [
            f"## 复刻改写文案{topic_suffix}",
            "",
            _escape_md_block(remix_script),
            "",
        ]

    transcript = (b.get("full_transcript") or "").strip()
    lines += [
        "## 原片完整口播纯享稿",
        "",
        _escape_md_block(transcript) if transcript else "（无语音文案）",
        "",
    ]

    segments = b.get("segments") or []
    if segments:
        lines += [
            "## 逐句时间轴拆解",
            "",
        ]
        for s in segments:
            start = float(s.get("start") or 0)
            end = float(s.get("end") or 0)
            role = _escape_md_inline(str(s.get("role") or "片段"))
            text = _escape_md_inline(str(s.get("text") or "").strip())
            lines.append(f"- `[{start:05.1f}s - {end:05.1f}s]` **{role}**：{text}")
        lines.append("")

    if include_storyboard:
        bdir = remix.BENCHMARKS_DIR / str(b.get("id") or "")
        if (bdir / "storyboard.jpg").exists():
            lines += [
                "## 分镜速览图",
                "",
                "![分镜速览图](@./storyboard.jpg)",
                "",
            ]

    return doc_title, "\n".join(lines)


def save_benchmark_to_feishu(
    bench_id: str,
    *,
    remix_topic: Optional[str] = None,
    remix_script: Optional[str] = None,
    folder_token: str = "",
    force_new: bool = False,
    include_storyboard: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Create or update a Feishu cloud document for a benchmark via `lark-cli`.
    If `remix_topic` / `remix_script` are supplied, persist them locally first.
    """
    if remix_topic is not None or remix_script is not None:
        b = remix.save_remix_draft(
            bench_id,
            remix_topic=remix_topic,
            remix_script=remix_script,
        )
    else:
        b = remix.get_benchmark(bench_id)

    if not b:
        raise FeishuSyncError(f"对标视频不存在：{bench_id}")

    cfg = get_feishu_config()
    inc_sb = cfg["include_storyboard"] if include_storyboard is None else bool(include_storyboard)
    doc_title, md_body = build_benchmark_markdown(b, include_storyboard=inc_sb)

    bdir = remix.BENCHMARKS_DIR / b["id"]
    run_cwd = bdir if (inc_sb and bdir.exists()) else kb.WORKBENCH_DIR

    existing_token = (b.get("feishu_doc_token") or "").strip()
    existing_url = (b.get("feishu_doc_url") or "").strip()

    action = "created"
    doc_id = ""
    doc_url = ""
    warnings: List[Any] = []
    used_folder_token = ""
    used_folder_name = ""

    if existing_token and not force_new:
        try:
            payload = _run_lark(
                [
                    "docs",
                    "+update",
                    "--as",
                    "user",
                    "--doc",
                    existing_token,
                    "--command",
                    "overwrite",
                    "--doc-format",
                    "markdown",
                    "--content",
                    "-",
                ],
                stdin_text=md_body,
                cwd=run_cwd,
                timeout=90,
            )
            action = "updated"
            doc_id = existing_token
            doc_url = existing_url or f"https://my.feishu.cn/docx/{existing_token}"
            warnings = (payload.get("data") or {}).get("warnings") or []
            # Best-effort title sync when remix_topic/title changed
            try:
                _run_lark(
                    [
                        "drive",
                        "+update-title",
                        "--as",
                        "user",
                        "--token",
                        existing_token,
                        "--type",
                        "docx",
                        "--title",
                        doc_title,
                    ],
                    timeout=20,
                )
            except FeishuSyncError:
                pass
        except FeishuSyncError as exc:
            err_low = str(exc).lower()
            if any(k in err_low for k in ("not found", "not exist", "deleted", "1770002", "1061007")):
                existing_token = ""
            else:
                raise

    if not doc_id:
        used_folder_token, used_folder_name, _ = ensure_target_folder(folder_token)
        args = [
            "docs",
            "+create",
            "--as",
            "user",
            "--doc-format",
            "markdown",
            "--title",
            doc_title,
            "--content",
            "-",
        ]
        if used_folder_token:
            args += ["--parent-token", used_folder_token]
        payload = _run_lark(args, stdin_text=md_body, cwd=run_cwd, timeout=90)
        data = payload.get("data") or {}
        doc_obj = data.get("document") or {}
        doc_id = str(doc_obj.get("document_id") or "")
        doc_url = str(doc_obj.get("url") or (f"https://my.feishu.cn/docx/{doc_id}" if doc_id else ""))
        warnings = data.get("warnings") or []
        if not doc_id:
            raise FeishuSyncError("飞书文档创建完成，但未返回 document_id。")
        action = "created"

    synced_at = kb.now_iso()
    updated_bench = remix.update_benchmark_feishu(bench_id, doc_id, doc_url, synced_at)
    return {
        "ok": True,
        "action": action,
        "document_id": doc_id,
        "url": doc_url,
        "title": doc_title,
        "synced_at": synced_at,
        "folder_token": used_folder_token or cfg["folder_token"],
        "folder_name": used_folder_name or cfg["folder_name"],
        "warnings": warnings,
        "benchmark": updated_bench,
    }


def batch_save_benchmarks_to_feishu(
    bench_ids: List[str],
    *,
    folder_token: str = "",
    force_new: bool = False,
    include_storyboard: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Serially sync multiple benchmarks to Feishu to respect lark-drive's
    single-parent serial creation rule (avoids concurrent folder conflict errors).
    """
    ids = list(dict.fromkeys(bid.strip() for bid in bench_ids if bid and bid.strip()))
    if not ids:
        return {"ok": True, "succeeded": [], "failed": []}

    target_token, target_name, target_url = ensure_target_folder(folder_token)
    succeeded: List[Dict[str, Any]] = []
    failed: List[Dict[str, Any]] = []

    for bid in ids:
        try:
            res = save_benchmark_to_feishu(
                bid,
                folder_token=target_token,
                force_new=force_new,
                include_storyboard=include_storyboard,
            )
            succeeded.append(
                {
                    "bench_id": bid,
                    "action": res["action"],
                    "document_id": res["document_id"],
                    "url": res["url"],
                    "title": res["title"],
                }
            )
        except Exception as exc:
            failed.append({"bench_id": bid, "error": str(exc)})

    return {
        "ok": len(failed) == 0,
        "folder_token": target_token,
        "folder_name": target_name,
        "folder_url": target_url,
        "succeeded": succeeded,
        "failed": failed,
    }
