# -*- coding: utf-8 -*-
"""
自媒体创作工作台 · CLI 命令行工具 (cli.py)
供终端与 AI 助手（对话口令/截图识别）直接调用，读写同一个 SQLite 数据库与 Markdown 知识库。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import feishu_sync as feishu
import kb_engine as kb
import remix_engine as remix


def _resolve_project_id(query: str) -> str:
    exact = kb.get_project(query)
    if exact:
        return exact["id"]
    projects = kb.list_projects()
    pid, conf = kb._fuzzy_match_project(query, "", projects)
    if pid and conf >= 0.3:
        return pid
    ql = query.lower()
    for p in projects:
        if ql in p["id"].lower() or ql in p["title"].lower():
            return p["id"]
    raise SystemExit(f"[ERROR] 找不到匹配作品：{query}\n可用 ID：\n" + "\n".join(f"  - {p['id']} ({p['title']})" for p in projects))


def cmd_scan(args: argparse.Namespace) -> None:
    res = kb.scan_workspace()
    print(json.dumps(res, ensure_ascii=False, indent=2))


def cmd_list(args: argparse.Namespace) -> None:
    items = kb.list_projects(q=args.q or "", content_type=args.type or "", platform=args.platform or "", sort_by=args.sort)
    if args.json:
        print(json.dumps(items, ensure_ascii=False, indent=2))
        return
    print(f"共 {len(items)} 条作品（排序：{args.sort}）：")
    for p in items:
        star = "⭐" if p["starred"] else "  "
        print(
            f"{star} [{p['date']}] {p['id']} | {p['title'][:36]} | "
            f"视频号:{p['shipinhao_views']:,} 完播:{p['completion_rate'] or '-'}% 666:{p['leads_666']} | "
            f"公众号:{p['gongzhonghao_reads']:,}"
        )


def cmd_top(args: argparse.Namespace) -> None:
    sort_key = "reads" if args.platform == "gongzhonghao" else "views"
    items = kb.list_projects(platform=args.platform or "", sort_by=sort_key)[: args.limit]
    if args.json:
        print(json.dumps(items, ensure_ascii=False, indent=2))
        return
    print(f"=== 历史高表现参考榜（platform={args.platform or 'all'}, top {args.limit}）===")
    for i, p in enumerate(items, 1):
        print(f"\n{i}. {p['title']}  [{p['id']}]")
        print(f"   画风：{p['style_tag']} ｜ 模板：{p['template_path'] or '无'}")
        print(
            f"   数据：视频号播放 {p['shipinhao_views']:,}（完播 {p['completion_rate'] or '-'}% / 666线索 {p['leads_666']}）"
            f" ｜ 公众号阅读 {p['gongzhonghao_reads']:,}"
        )
        print(f"   Hook：{p['hook'] or p['summary'][:80]}")
        print(f"   CTA ：{p['cta_pattern'] or '-'}")
        if p["review_notes"]:
            print(f"   复盘：{p['review_notes']}")
        print(f"   卡片：_workbench/kb/items/{p['id']}.md")


def cmd_log_metrics(args: argparse.Namespace) -> None:
    pid = _resolve_project_id(args.project)
    views = kb.parse_cn_number(args.views)
    comp = kb.parse_percent(args.completion) if args.completion is not None else None
    res = kb.log_metrics(
        project_id=pid,
        platform=args.platform,
        views=views,
        completion_rate=comp,
        likes=kb.parse_cn_number(args.likes),
        shares=kb.parse_cn_number(args.shares),
        favorites=kb.parse_cn_number(args.favorites),
        comments=kb.parse_cn_number(args.comments),
        leads_666=kb.parse_cn_number(args.leads),
        new_followers=kb.parse_cn_number(args.followers),
        checkpoint=args.checkpoint,
        source=args.source,
        note=args.note or "",
    )
    p = res["project"]
    print(
        f"[OK] 已写入 {p['id']}（{p['title']}）的 {args.platform} 数据快照 #{res['snapshot_id']}："
        f"播放/阅读={views:,}, 完播={comp}, 点赞={kb.parse_cn_number(args.likes)}, "
        f"转发={kb.parse_cn_number(args.shares)}, 收藏={kb.parse_cn_number(args.favorites)}, "
        f"评论={kb.parse_cn_number(args.comments)}, 666={kb.parse_cn_number(args.leads)}, "
        f"涨粉={kb.parse_cn_number(args.followers)}。知识库已同步。"
    )


def cmd_import_table(args: argparse.Namespace) -> None:
    fpath = Path(args.file)
    if not fpath.exists():
        raise SystemExit(f"[ERROR] 文件不存在：{fpath}")
    parsed = kb.parse_metrics_table(
        filename=fpath.name,
        file_bytes=fpath.read_bytes(),
        default_platform=args.platform or "",
    )
    rows = parsed["rows"]
    print(f"解析到 {len(rows)} 行数据（检测平台：{parsed['detected_platform']}）：")
    committed = 0
    for idx, r in enumerate(rows, 1):
        status = f"-> 匹配 {r['matched_project_id']} ({r['confidence']})" if r["matched_project_id"] else "-> 未匹配"
        print(f"  {idx}. [{r['platform']}] {r['raw_title'][:32]} | 播放/阅读={r['views']:,} {status}")
        if args.commit and r["matched_project_id"]:
            kb.log_metrics(
                project_id=r["matched_project_id"],
                platform=r["platform"],
                views=r["views"],
                completion_rate=r["completion_rate"],
                likes=r["likes"],
                shares=r["shares"],
                favorites=r["favorites"],
                comments=r["comments"],
                leads_666=r["leads_666"],
                new_followers=r["new_followers"],
                checkpoint=r["checkpoint"] or "latest",
                source="excel_import" if fpath.suffix.lower() == ".xlsx" else "csv_import",
                note=r["note"] or f"CLI导入:{fpath.name}",
            )
            committed += 1
    if args.commit:
        print(f"[OK] 已批量写入 {committed} 条匹配记录并同步知识库。")
    else:
        print("（当前为预览模式，如需正式写入请追加 --commit）")


def cmd_note(args: argparse.Namespace) -> None:
    pid = _resolve_project_id(args.project)
    payload = {}
    if args.text is not None:
        payload["review_notes"] = args.text
    if args.star is not None:
        payload["starred"] = args.star
    p = kb.update_project_meta(pid, payload)
    print(f"[OK] 已更新 {p['id']} 复盘笔记 / 星标状态，并同步知识库。")


def cmd_status(args: argparse.Namespace) -> None:
    pid = _resolve_project_id(args.project)
    p = kb.update_project_meta(pid, {"status": args.set})
    label = "已发布" if args.set == "published" else "未发布"
    print(f"[OK] 已将 {p['id']} 设为【{label}】，并同步知识库。")


def cmd_brief(args: argparse.Namespace) -> None:
    ref_ids = [_resolve_project_id(x.strip()) for x in (args.refs or "").split(",") if x.strip()]
    if not ref_ids:
        ref_ids = [p["id"] for p in kb.list_projects(sort_by="exposure")[:3]]
    print(kb.build_reference_brief(ref_ids, new_topic=args.topic or "", target_type=args.type))


def cmd_new(args: argparse.Namespace) -> None:
    ref_ids = [_resolve_project_id(x.strip()) for x in (args.refs or "").split(",") if x.strip()]
    res = kb.create_project_scaffold(
        topic=args.topic,
        date_str=args.date or "",
        content_type=args.type,
        style_tag=args.style,
        reference_ids=ref_ids,
        clone_template_from=args.clone_template or "",
    )
    print(f"[OK] 已创建新项目：{res['project']['id']}")
    if res["cloned_template"]:
        print(f"     已复制渲染模板至：{res['cloned_template']}")


def cmd_remix(args: argparse.Namespace) -> None:
    inp = args.input.strip()
    if Path(inp).exists():
        b = remix.ingest_from_local_path(inp)
    else:
        b = remix.ingest_from_url(inp)
    print(f"[OK] 拆解完成：{b['id']} | {b['pacing_summary']}")
    print(remix.build_remix_prompt(b["id"], target_topic=args.topic, target_style=args.style))


def cmd_feishu_sync(args: argparse.Namespace) -> None:
    ids = [x.strip() for x in (args.bench or "").split(",") if x.strip()]
    if len(ids) == 1:
        res = feishu.save_benchmark_to_feishu(
            ids[0],
            folder_token=args.folder or "",
            force_new=bool(args.force_new),
            include_storyboard=True if args.storyboard else None,
        )
        print(json.dumps({k: v for k, v in res.items() if k != "benchmark"}, ensure_ascii=False, indent=2))
    else:
        res = feishu.batch_save_benchmarks_to_feishu(
            ids,
            folder_token=args.folder or "",
            force_new=bool(args.force_new),
            include_storyboard=True if args.storyboard else None,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="自媒体创作工作台 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("scan", help="扫描工作区历史目录并同步知识库").set_defaults(func=cmd_scan)

    p_list = sub.add_parser("list", help="列出历史作品")
    p_list.add_argument("--q", default="")
    p_list.add_argument("--type", default="")
    p_list.add_argument("--platform", default="")
    p_list.add_argument("--sort", default="date", choices=["date", "views", "reads", "exposure", "leads", "starred"])
    p_list.add_argument("--json", action="store_true")
    p_list.set_defaults(func=cmd_list)

    p_top = sub.add_parser("top", help="查看高表现历史作品供创作参考")
    p_top.add_argument("--platform", default="", choices=["", "shipinhao", "gongzhonghao"])
    p_top.add_argument("--limit", type=int, default=5)
    p_top.add_argument("--json", action="store_true")
    p_top.set_defaults(func=cmd_top)

    p_log = sub.add_parser("log-metrics", help="写入单条视频/文章播放量数据")
    p_log.add_argument("--project", required=True, help="作品 ID 或标题关键词（支持模糊匹配）")
    p_log.add_argument("--platform", required=True, choices=["shipinhao", "gongzhonghao"])
    p_log.add_argument("--views", required=True, help="播放量/阅读量（支持 1.8万 / 18000）")
    p_log.add_argument("--completion", default=None, help="视频号完播率，如 36.5 或 36.5%")
    p_log.add_argument("--likes", default="0")
    p_log.add_argument("--shares", default="0")
    p_log.add_argument("--favorites", default="0")
    p_log.add_argument("--comments", default="0")
    p_log.add_argument("--leads", default="0", help="666领资料线索数")
    p_log.add_argument("--followers", default="0", help="涨粉数")
    p_log.add_argument("--checkpoint", default="latest", help="统计节点：24h / 72h / 7d / latest")
    p_log.add_argument("--source", default="ai_chat", help="数据来源：ai_chat / ai_screenshot / manual")
    p_log.add_argument("--note", default="")
    p_log.set_defaults(func=cmd_log_metrics)

    p_imp = sub.add_parser("import-table", help="从 Excel/CSV 导入播放量")
    p_imp.add_argument("--file", required=True)
    p_imp.add_argument("--platform", default="", choices=["", "shipinhao", "gongzhonghao"])
    p_imp.add_argument("--commit", action="store_true")
    p_imp.set_defaults(func=cmd_import_table)

    p_note = sub.add_parser("note", help="更新复盘笔记或星标")
    p_note.add_argument("--project", required=True)
    p_note.add_argument("--text", default=None)
    p_note.add_argument("--star", type=lambda x: x.lower() in ("1", "true", "yes"), default=None)
    p_note.set_defaults(func=cmd_note)

    p_status = sub.add_parser("status", help="设置作品发布状态（published / draft）")
    p_status.add_argument("--project", required=True)
    p_status.add_argument("--set", required=True, choices=["published", "draft"])
    p_status.set_defaults(func=cmd_status)

    p_brief = sub.add_parser("brief", help="生成历史参考创作 Brief")
    p_brief.add_argument("--refs", default="", help="逗号分隔的历史作品 ID/关键词")
    p_brief.add_argument("--topic", default="")
    p_brief.add_argument("--type", default="video_news")
    p_brief.set_defaults(func=cmd_brief)

    p_new = sub.add_parser("new", help="新建一期项目脚手架")
    p_new.add_argument("--topic", required=True)
    p_new.add_argument("--date", default="")
    p_new.add_argument("--type", default="video_news", choices=["video_news", "creative_video", "article", "hybrid"])
    p_new.add_argument("--style", default="犀利AI米白橙标")
    p_new.add_argument("--refs", default="")
    p_new.add_argument("--clone-template", default="")
    p_new.set_defaults(func=cmd_new)

    p_remix = sub.add_parser("remix", help="一键拆解抖音分享链接或本地 MP4 并输出 1:1 复刻指令")
    p_remix.add_argument("--input", required=True, help="抖音分享口令/链接 或 本地 MP4 绝对路径")
    p_remix.add_argument("--topic", default="", help="你要复刻成的主题/暗线")
    p_remix.add_argument("--style", default="犀利AI米白橙标")
    p_remix.set_defaults(func=cmd_remix)

    p_feishu = sub.add_parser("feishu-sync", help="将对标复刻文案通过 lark-cli 存入飞书云文档")
    p_feishu.add_argument("--bench", required=True, help="对标视频 ID（可用逗号分隔批量存入）")
    p_feishu.add_argument("--folder", default="", help="目标飞书文件夹 URL 或 Token（留空使用已保存目录或自动创建「对标复刻文案库」）")
    p_feishu.add_argument("--force-new", action="store_true", help="强制另存为新飞书文档，不覆盖旧文档")
    p_feishu.add_argument("--storyboard", action="store_true", help="同时附带分镜速览图")
    p_feishu.set_defaults(func=cmd_feishu_sync)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
