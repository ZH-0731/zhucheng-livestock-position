from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from .engine import compute_dashboard
from .llm import approve_queue_item, reject_queue_item
from .manual import (
    comment_and_close_issue,
    handle_issue_event,
    set_manual_entry,
)
from .paths import load_json
from .pipeline import run_update
from .storage import load_data
from .timeutil import today_iso


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _repo_default() -> str | None:
    return os.getenv("GITHUB_REPOSITORY") or None


def cmd_update(args: argparse.Namespace) -> int:
    result = run_update(
        args.mode,
        as_of=args.as_of or today_iso(),
        repo_url=args.repo or _repo_default(),
        write=True,
    )
    dashboard = result["dashboard"]
    print(f"mode={args.mode} as_of={dashboard['as_of_date']}")
    print("猪端:", dashboard["headline"]["pig"], "|", dashboard["pig"]["rule_id"])
    print("牛端:", dashboard["headline"]["cow"], "|", dashboard["cow"]["rule_id"])
    if result.get("collectors"):
        print("\n采集结果:")
        for key, item in result["collectors"]["results"].items():
            print(f"- {key}: {'OK' if item.get('ok') else 'FAILED'} · {item.get('records')} · {item.get('message')}")
            for warning in item.get("warnings") or []:
                print(f"    warning: {warning}")
    print("\n一句话摘要:")
    print(dashboard["summary"])
    return 0


def cmd_manual_set(args: argparse.Namespace) -> int:
    try:
        receipt = set_manual_entry(
            value=args.value,
            month=args.month,
            recorded_by=args.by or os.getenv("GITHUB_ACTOR") or os.getenv("USERNAME") or os.getenv("USER") or "local",
            note=args.note or "",
            channel="cli",
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print("已写入 zhu_mother_ratio_manual：")
    _print_json(receipt)
    if not args.no_rebuild:
        dash = compute_dashboard(
            as_of=today_iso(), repo_url=args.repo or _repo_default(), write=True
        )
        print("\n牛端规则已重算：", dash["cow"]["output"], "|", dash["cow"]["rule_id"])
        print("一句话摘要:")
        print(dash["summary"])
    else:
        print("已写入；未重建站点（由后续 compute/build 完成）。")
    return 0


def cmd_manual_status(args: argparse.Namespace) -> int:
    data = load_data("zhucheng_local.json")
    manual = data.get("zhu_mother_ratio_manual") or {}
    _print_json(
        {
            "field": manual.get("field", "zhu_mother_ratio_manual"),
            "value": manual.get("value"),
            "label": manual.get("label"),
            "effective_month": manual.get("effective_month"),
            "updated_at": manual.get("updated_at"),
            "updated_by": manual.get("updated_by"),
            "history": manual.get("history", []),
        }
    )
    return 0


def _queue_by_id(item_id: str) -> dict[str, Any] | None:
    queue = load_data("review_queue.json")
    return next((x for x in queue.get("items", []) if x.get("id") == item_id), None)


def cmd_handle_issue(args: argparse.Namespace) -> int:
    from .manual import parse_issue_form
    from .engine import normalize_repo_url

    path = Path(args.event)
    event = json.loads(path.read_text(encoding="utf-8-sig"))
    issue = event.get("issue") or {}
    repo = args.repo or _repo_default() or ""
    token = os.getenv("GITHUB_TOKEN") or ""
    try:
        result = handle_issue_event(event)
    except ValueError as exc:
        msg = f"母牛占比录入未生效：{exc}。请编辑本 Issue 修正后保存（会重新触发），或重新提交表单。"
        print(msg, file=sys.stderr)
        if args.comment and args.issue_number:
            comment_and_close_issue(repo, int(args.issue_number), token=token, body=msg, close=False)
        return 2
    if not result.get("handled"):
        print(f"非母牛占比表单，无操作：{result.get('reason')}")
        return 0
    # Recompute the deterministic cow rule immediately after manual entry.
    dash = compute_dashboard(as_of=today_iso(), repo_url=repo, write=True)
    receipt = result["receipt"]
    print(
        f"已录入 {receipt['month']} zhu_mother_ratio_manual={receipt['value']} "
        f"({receipt['label']}) by {result.get('actor')}"
    )
    print("牛端规则已重算：", dash["cow"]["output"], "|", dash["cow"]["rule_id"])
    if args.comment:
        pages_url = args.pages_url or (
            f"https://{repo.split('/')[0].lower()}.github.io/{repo.split('/')[1]}/" if "/" in repo else ""
        )
        body = (
            f"已记录 {receipt['month']} 的 `zhu_mother_ratio_manual`：**{receipt['label']}**。\n\n"
            f"牛端已按确定性规则重算：`{dash['cow']['output']}`（规则 {dash['cow']['rule_id']}）。\n"
            f"本 Issue 的录入已进入 [zhucheng_local.json](https://github.com/{repo})，"
            "Actions 将部署更新后的仪表盘。\n\n"
            + (f"仪表盘：{pages_url}\n" if pages_url else "")
            + "如需更正同月数据：编辑本 Issue 的月份/占比后保存，会覆盖同月记录并重新计算。"
        )
        ok, info = comment_and_close_issue(
            repo, int(result["issue_number"]), token=token, body=body, close=True
        )
        print("GitHub 回执:", "ok" if ok else "skipped/failed", info)
    return 0


def cmd_review_list(args: argparse.Namespace) -> int:
    queue = load_data("review_queue.json")
    items = []
    for item in queue.get("items", []):
        if args.status and item.get("status") != args.status:
            continue
        items.append(
            {
                "id": item.get("id"),
                "status": item.get("status"),
                "need_review": item.get("need_review"),
                "article": item.get("article"),
                "extraction": item.get("extraction"),
                "validation_errors": (item.get("validation") or {}).get("errors", []),
                "queued_at": item.get("queued_at"),
            }
        )
    _print_json(items)
    return 0


def cmd_review_approve(args: argparse.Namespace) -> int:
    try:
        result = approve_queue_item(args.id, args.reviewer, force=args.force)
    except (KeyError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print("已人工复核通过：")
    _print_json(result)
    dash = compute_dashboard(as_of=today_iso(), repo_url=args.repo or _repo_default(), write=True)
    print("已重算仪表盘:", dash["headline"]["pig"], "|", dash["headline"]["cow"])
    return 0


def cmd_review_show(args: argparse.Namespace) -> int:
    item = _queue_by_id(args.id)
    if not item:
        print("not found", file=sys.stderr)
        return 2
    _print_json(item)
    return 0


def cmd_review_reject(args: argparse.Namespace) -> int:
    try:
        result = reject_queue_item(args.id, args.reviewer, args.reason or "")
    except KeyError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    _print_json(result)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m zhuposition",
        description="诸城牛猪行情位置判断工具",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("update", help="采集合规公开数据 → 规则计算 → 重建仪表盘数据")
    p.add_argument("--mode", choices=["daily", "weekly", "monthly", "all", "build", "manual-only"], default="all")
    p.add_argument("--as-of", default=None, help="判断日 YYYY-MM-DD；默认北京时间当天")
    p.add_argument("--repo", default=None, help="GitHub owner/repo 或 URL，用于页面录入按钮")
    p.set_defaults(func=cmd_update)

    p = sub.add_parser("compute", help="不抓取，仅用现有数据重算并重建仪表盘数据")
    p.add_argument("--as-of", default=None)
    p.add_argument("--repo", default=None)
    p.set_defaults(func=cmd_update, mode="build")

    pm = sub.add_parser("manual", help="手动字段 zhu_mother_ratio_manual")
    msub = pm.add_subparsers(dest="manual_command", required=True)
    ms = msub.add_parser("set", help="录入或覆盖某个月的母牛占比")
    ms.add_argument("--value", required=True, help="低/正常/偏高，或 low/normal/high")
    ms.add_argument("--month", default=None, help="YYYY-MM；默认当前北京时间月份")
    ms.add_argument("--note", default="")
    ms.add_argument("--by", default=None)
    ms.add_argument("--repo", default=None)
    ms.add_argument("--no-rebuild", action="store_true")
    ms.set_defaults(func=cmd_manual_set)
    mst = msub.add_parser("status", help="查看手动字段与历史")
    mst.set_defaults(func=cmd_manual_status)

    p = sub.add_parser("handle-issue", help="处理 GitHub Issue Form 的母牛占比录入事件")
    p.add_argument("--event", required=True, help="GitHub event JSON 路径")
    p.add_argument("--repo", default=None)
    p.add_argument("--issue-number", type=int, default=None)
    p.add_argument("--comment", action="store_true")
    p.add_argument("--pages-url", default=None)
    p.set_defaults(func=cmd_handle_issue)

    pr = sub.add_parser("review", help="DeepSeek 提取结果的人工复核队列")
    rsub = pr.add_subparsers(dest="review_command", required=True)
    rl = rsub.add_parser("list", help="列出待复核条目")
    rl.add_argument("--status", default=None)
    rl.set_defaults(func=cmd_review_list)
    rs = rsub.add_parser("show", help="查看单条抽取")
    rs.add_argument("id")
    rs.set_defaults(func=cmd_review_show)
    ra = rsub.add_parser("approve", help="人工复核通过并合并进正式本地数据")
    ra.add_argument("id")
    ra.add_argument("--reviewer", required=True)
    ra.add_argument("--force", action="store_true")
    ra.add_argument("--repo", default=None)
    ra.set_defaults(func=cmd_review_approve)
    rr = rsub.add_parser("reject", help="拒绝一条 LLM 抽取")
    rr.add_argument("id")
    rr.add_argument("--reviewer", required=True)
    rr.add_argument("--reason", default="")
    rr.set_defaults(func=cmd_review_reject)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except Exception:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
