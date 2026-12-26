from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

import requests

from .paths import CONFIG_DIR, load_json
from .storage import load_data, save_data
from .timeutil import now_dt, now_iso, parse_date


def _rules() -> dict[str, Any]:
    return load_json(CONFIG_DIR / "rules.json")


def normalize_ratio_input(value: Any) -> tuple[str, str]:
    """Accept codes (low/normal/high) or the Chinese labels used by the form."""
    rules = _rules()
    allowed = rules["cow"]["allowed_values"]
    value = str(value or "").strip()
    if value in allowed:
        return value, allowed[value]
    for code, label in allowed.items():
        if value == label:
            return code, label
    raise ValueError("母牛占比只能是 低 / 正常 / 偏高（或 low / normal / high）")


def normalize_month(month: str | None) -> str:
    current = now_dt().date()
    if not month or not str(month).strip():
        return f"{current.year:04d}-{current.month:02d}"
    month = str(month).strip()
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise ValueError("月份必须为 YYYY-MM，例如 2026-12")
    if month > f"{current.year:04d}-{current.month:02d}":
        raise ValueError("不能录入未来月份")
    return month


def set_manual_entry(
    *,
    value: str,
    month: str | None,
    recorded_by: str,
    note: str = "",
    channel: str = "cli",
    issue_number: int | None = None,
) -> dict[str, Any]:
    """Write zhu_mother_ratio_manual, replace the same month, and return a receipt."""
    code, label = normalize_ratio_input(value)
    month_key = normalize_month(month)
    data = load_data("zhucheng_local.json")
    manual = data.setdefault("zhu_mother_ratio_manual", {})
    manual.setdefault("field", "zhu_mother_ratio_manual")
    history = list(manual.get("history") or [])
    record: dict[str, Any] = {
        "month": month_key,
        "value": code,
        "label": label,
        "recorded_at": now_iso(),
        "recorded_by": str(recorded_by or "unknown")[:120],
        "note": str(note or "").strip()[:500],
        "channel": str(channel or "cli")[:40],
    }
    if issue_number is not None:
        record["issue_number"] = int(issue_number)
    replaced = False
    new_history: list[dict[str, Any]] = []
    for old in history:
        if old.get("month") == month_key:
            replaced = True
            continue
        new_history.append(old)
    new_history.append(record)
    new_history.sort(key=lambda x: x.get("month") or "")
    latest = new_history[-1]
    manual["history"] = new_history
    manual["value"] = latest["value"]
    manual["label"] = latest["label"]
    manual["effective_month"] = latest["month"]
    manual["updated_at"] = latest.get("recorded_at")
    manual["updated_by"] = latest.get("recorded_by")
    manual["updated_channel"] = latest.get("channel")
    save_data("zhucheng_local.json", data)
    return {
        "month": month_key,
        "value": code,
        "label": label,
        "replaced": replaced,
        "recorded_at": record["recorded_at"],
        "history_months": [x.get("month") for x in new_history[-12:]],
    }


def _section_map(body: str) -> dict[str, str]:
    """Parse the Markdown produced by a GitHub Issue Form into heading -> value."""
    sections: dict[str, str] = {}
    current: str | None = None
    buf: list[str] = []
    for raw in (body or "").replace("\r\n", "\n").split("\n"):
        if raw.startswith("### "):
            if current is not None:
                sections[current] = "\n".join(buf).strip()
            current = raw[4:].strip()
            buf = []
        elif current is not None:
            buf.append(raw)
    if current is not None:
        sections[current] = "\n".join(buf).strip()
    return {
        k: (" ".join(v.split()) if "\n" not in v.strip() else v.strip())
        for k, v in sections.items()
    }


def parse_issue_form(body: str) -> dict[str, Any] | None:
    """Return parsed manual-entry fields, or None when the issue is not this form."""
    sections = _section_map(body or "")
    ratio_heading = next((h for h in sections if "母牛占比" in h), None)
    if ratio_heading is None:
        return None
    ratio_raw = sections.get(ratio_heading, "").strip()
    if not ratio_raw or ratio_raw in {"_No response_", "No response"}:
        raise ValueError("未选择母牛占比判断（低 / 正常 / 偏高）")
    code, label = normalize_ratio_input(ratio_raw)
    month_heading = next((h for h in sections if "生效月份" in h or h.startswith("月份")), None)
    month_raw = sections.get(month_heading, "").strip() if month_heading else ""
    month = normalize_month(month_raw if month_raw not in {"_No response_", "No response", ""} else None)
    note_heading = next((h for h in sections if "备注" in h), None)
    note = sections.get(note_heading, "").strip() if note_heading else ""
    if note in {"_No response_", "No response"}:
        note = ""
    # The checkbox is a hard confirmation that this is a manual judgment rather
    # than something inferred from an automatic feed.
    confirm_heading = next((h for h in sections if "数据确认" in h or "确认" in h), None)
    confirm_value = sections.get(confirm_heading, "") if confirm_heading else ""
    if "[x]" not in confirm_value.lower() and "☑" not in confirm_value:
        raise ValueError("缺少“这是人工判断”的确认勾选")
    return {
        "month": month,
        "value": code,
        "label": label,
        "note": note[:500],
        "confirmed": True,
    }


def handle_issue_event(event: dict[str, Any]) -> dict[str, Any]:
    """Apply a GitHub issue-form event. The caller checks author association."""
    issue = event.get("issue") or {}
    if "pull_request" in issue:
        return {"handled": False, "reason": "pull_request"}
    body = issue.get("body") or ""
    parsed = parse_issue_form(body)
    if parsed is None:
        return {"handled": False, "reason": "not_a_cow_ratio_form"}
    actor = (issue.get("user") or {}).get("login") or "unknown"
    receipt = set_manual_entry(
        value=parsed["value"],
        month=parsed["month"],
        recorded_by=f"github:{actor}",
        note=parsed["note"],
        channel="github_issue",
        issue_number=issue.get("number"),
    )
    return {
        "handled": True,
        "receipt": receipt,
        "actor": actor,
        "issue_number": issue.get("number"),
        "issue_url": issue.get("html_url"),
    }


def comment_and_close_issue(
    repo: str,
    issue_number: int,
    *,
    token: str,
    body: str,
    close: bool = True,
) -> tuple[bool, str]:
    """Post a receipt comment using the workflow's GITHUB_TOKEN (no extra secrets)."""
    if not repo or not issue_number or not token:
        return False, "missing repo/issue/token"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    try:
        resp = requests.post(
            f"https://api.github.com/repos/{repo}/issues/{issue_number}/comments",
            headers=headers,
            json={"body": body},
            timeout=30,
        )
        if resp.status_code not in {200, 201}:
            return False, f"comment HTTP {resp.status_code}: {resp.text[:200]}"
        if close:
            resp2 = requests.patch(
                f"https://api.github.com/repos/{repo}/issues/{issue_number}",
                headers=headers,
                json={"state": "closed"},
                timeout=30,
            )
            if resp2.status_code not in {200, 201}:
                return True, f"commented; close HTTP {resp2.status_code}"
        return True, "commented"
    except Exception as exc:
        return False, str(exc)
