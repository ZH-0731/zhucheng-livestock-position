from __future__ import annotations

import time
import traceback
from typing import Any, Callable

from . import collectors
from .engine import compute_dashboard
from .storage import load_data, save_data
from .timeutil import now_iso, today_iso


def _specs(mode: str, full_weekly: bool) -> list[tuple[str, str, Callable[..., dict[str, Any]], dict[str, Any]]]:
    daily = [
        ("zhuwang", "ZHUWANG_ZHUCENG", collectors.collect_zhuwang, {}),
        ("zhue", "ZHUE_ZHUCENG", collectors.collect_zhue, {}),
        ("soozhu", "SOOZHU_SHANDONG_COUNTY", collectors.collect_soozhu, {}),
        ("weekly", "SD_XM_WEEKLY", collectors.collect_shandong_weekly, {"full": full_weekly}),
    ]
    weekly = [
        ("weekly", "SD_XM_WEEKLY", collectors.collect_shandong_weekly, {"full": full_weekly}),
    ]
    monthly = [
        ("zhucheng_analysis", "SD_XM_ZHUCHENG_ANALYSIS", collectors.collect_zhucheng_analysis, {}),
        ("moa_sow", "MOA_SOW", collectors.collect_moa_sow, {}),
        ("regional_beef", "SD_XM_REGIONAL_BEEF", collectors.collect_regional_beef, {}),
    ]
    if mode == "daily":
        return daily
    if mode == "weekly":
        return weekly
    if mode == "monthly":
        return monthly
    if mode == "all":
        # Avoid calling the weekly collector twice.
        return [
            ("zhuwang", "ZHUWANG_ZHUCENG", collectors.collect_zhuwang, {}),
            ("zhue", "ZHUE_ZHUCENG", collectors.collect_zhue, {}),
            ("soozhu", "SOOZHU_SHANDONG_COUNTY", collectors.collect_soozhu, {}),
            ("weekly", "SD_XM_WEEKLY", collectors.collect_shandong_weekly, {"full": True}),
            ("zhucheng_analysis", "SD_XM_ZHUCHENG_ANALYSIS", collectors.collect_zhucheng_analysis, {}),
            ("moa_sow", "MOA_SOW", collectors.collect_moa_sow, {}),
            ("regional_beef", "SD_XM_REGIONAL_BEEF", collectors.collect_regional_beef, {}),
        ]
    return []


def run_collectors(mode: str, as_of: str | None = None) -> dict[str, Any]:
    """Run one cadence; a single failed public source never stops the others."""
    as_of = as_of or today_iso()
    health = load_data("source_health.json")
    if not isinstance(health.get("runs"), list):
        health["runs"] = []
    results: dict[str, Any] = {}
    for key, source_id, func, kwargs in _specs(mode, full_weekly=False):
        started = time.time()
        try:
            res = func(as_of, **kwargs)
            result = {
                "ok": True,
                "source_id": source_id,
                **res,
            }
        except Exception as exc:  # public source outage -> a data-waiting row, not a crash
            result = {
                "ok": False,
                "source_id": source_id,
                "records": 0,
                "message": f"{type(exc).__name__}: {exc}",
                "warnings": [],
                "traceback": traceback.format_exc()[-1800:],
            }
        result["duration_ms"] = int((time.time() - started) * 1000)
        results[key] = result
    last_run = {
        "at": now_iso(),
        "mode": mode,
        "as_of": as_of,
        "results": results,
    }
    health["last_run"] = last_run
    health.setdefault("collectors", {})
    for key, res in results.items():
        sid = res.get("source_id") or key
        prev = health["collectors"].get(sid) or {}
        health["collectors"][sid] = {
            "last_status": "ok" if res.get("ok") else "failed",
            "last_attempt_at": last_run["at"],
            "last_ok_at": last_run["at"] if res.get("ok") else prev.get("last_ok_at"),
            "records": res.get("records", 0),
            "message": res.get("message", ""),
        }
    health["runs"] = (health.get("runs") or [])[-29:] + [
        {
            "at": last_run["at"],
            "mode": mode,
            "as_of": as_of,
            "results": {
                k: {
                    "ok": v.get("ok"),
                    "records": v.get("records"),
                    "message": v.get("message"),
                }
                for k, v in results.items()
            },
        }
    ]
    save_data("source_health.json", health)
    return last_run


def run_update(
    mode: str = "all",
    *,
    as_of: str | None = None,
    repo_url: str | None = None,
    write: bool = True,
) -> dict[str, Any]:
    """Collect according to cadence, then deterministically compute + render data."""
    if mode not in {"daily", "weekly", "monthly", "all", "build", "manual-only"}:
        raise ValueError(f"unknown mode: {mode}")
    collect = None
    if mode not in {"build", "manual-only"}:
        collect = run_collectors(mode, as_of)
    dashboard = compute_dashboard(
        as_of=as_of, repo_url=repo_url, write=write
    )
    return {"mode": mode, "collectors": collect, "dashboard": dashboard}
