from __future__ import annotations

import copy
from datetime import date, timedelta
from typing import Any

import pytest

from zhuposition.engine import load_context
from zhuposition.timeutil import previous_month


AS_OF = "2026-12-26"


def _obs(
    value: float,
    date_str: str,
    source_id: str = "SD_XM_ZHUCHENG_ANALYSIS",
    **extra: Any,
) -> dict[str, Any]:
    return {
        "value": value,
        "as_of_date": date_str,
        "published_at": date_str,
        "source_id": source_id,
        "url": "https://example.test/" + date_str,
        "title": "fixture",
        "quote": "fixture",
        "unit": "万头",
        **extra,
    }


def _province_weeks(ending: date = date(2026, 12, 21), n: int = 40) -> list[dict[str, Any]]:
    weeks = []
    for i in range(n):
        day = ending - timedelta(days=7 * (n - 1 - i))
        # A low at the 4th and 3rd from last point, then two non-new-lows.
        if i == n - 4:
            piglet = 13.99
        elif i == n - 3:
            piglet = 13.99
        elif i == n - 2:
            piglet = 14.40
        elif i == n - 1:
            piglet = 14.37
        else:
            piglet = 15.20 - (i % 5) * 0.05
        weeks.append(
            {
                "week": 1 + i % 52,
                "title": f"第{1 + i % 52}周山东省畜产品市场行情分析",
                "url": "https://example.test/week-" + day.isoformat(),
                "published_at": day.isoformat(),
                "source_id": "SD_XM_WEEKLY",
                "hog_price": 9.67,
                "hog_yoy_pct": -16.71,
                "hog_wow_pct": 1.26,
                "piglet_price": piglet,
                "piglet_yoy_pct": -33.19,
                "piglet_wow_pct": -0.21 if i == n - 1 else 0.0,
                "pig_grain_ratio": 4.22,
                "live_cattle_price": 33.86,
                "live_cattle_yoy_pct": 27.2,
                "live_cattle_wow_pct": 0.8,
            }
        )
    return weeks


def base_ctx() -> dict[str, Any]:
    ctx = load_context()
    local = {
        "schema_version": 1,
        "region": "山东省潍坊市诸城市",
        "updated_at": AS_OF,
        "zhu_mother_ratio_manual": {
            "field": "zhu_mother_ratio_manual",
            "value": None,
            "label": None,
            "effective_month": None,
            "updated_at": None,
            "updated_by": None,
            "history": [],
        },
        "local_articles": [
            {
                "id": "old",
                "title": "诸城市近期生猪生产形势分析",
                "url": "https://example.test/old",
                "published_at": "2026-09-18",
                "body_text": "养殖户补栏意愿低迷，生猪及能繁母猪存栏持续回落。",
                "extracted_fields": ["stock", "sow", "hog_price"],
                "extraction_method": "rule",
            },
            {
                "id": "latest",
                "title": "诸城市近期生猪生产形势分析",
                "url": "https://example.test/latest",
                "published_at": "2026-12-10",
                "body_text": "目前，全市生猪存栏总量58.7万头，能繁母猪存栏5.2万头，环比下降1.6%。"
                "规模养殖主体加快空栏补栏、新建栏位投产，市场养殖信心得到一定提振。",
                "extracted_fields": ["stock", "sow", "hog_price"],
                "extraction_method": "rule",
            },
        ],
        "official_series": {
            "stock": [
                _obs(65.83, "2026-07-23"),
                _obs(50.20, "2026-09-18"),
                _obs(55.20, "2026-11-10"),
                _obs(58.70, "2026-12-10"),
            ],
            "sow": [
                _obs(5.6, "2026-09-18", mom_pct=-3.1),
                _obs(5.6, "2026-11-10", mom_pct=4.5),
                _obs(5.2, "2026-12-10", mom_pct=-1.6),
            ],
            "hog_price": [
                {"value": 9.91, "as_of_date": "2026-11-30", "published_at": "2026-12-10", "source_id": "SD_XM_ZHUCHENG_ANALYSIS", "url": "https://example.test/latest", "title": "fixture", "quote": "fixture", "unit": "元/公斤"}
            ],
            "cost": [
                {"kind": "cost", "value": 10.5, "low": 10.5, "high": 11.5, "as_of_date": "2026-07-23", "published_at": "2026-07-23", "source_id": "SD_XM_ZHUCHENG_ANALYSIS", "url": "https://example.test/cost", "title": "fixture", "quote": "fixture"}
            ],
        },
        "zhuwang_daily": [],
        "beef_price": [],
    }
    end = date(2026, 12, 26)
    # Daily local prices with enough pig-grain history for the 60-day lookback.
    for i in range(75):
        d = end - timedelta(days=74 - i)
        ratio = 4.2 + (i / 74) * 0.68  # ends at 4.88; still below 5.0
        local["zhuwang_daily"].append(
            {
                "date": d.isoformat(),
                "outer": 10.10 if i == 74 else 9.8,
                "inner": 8.97,
                "local_breed": 8.83,
                "corn": 2069.0,
                "soybean_meal": 3480.0,
                "pig_grain_ratio": round(ratio, 2) if i < 74 else 4.88,
                "source_id": "ZHUWANG_ZHUCENG",
            }
        )
    national = {
        "series": [
            {"quarter": "2025Q4", "period_end": "2025-12-31", "value": 3961.0, "mom_pct": -1.8, "published_at": "2026-01-28", "url": "https://example.test/q4", "title": "q4", "source_id": "MOA_SOW"},
            {"quarter": "2026Q1", "period_end": "2026-03-31", "value": 3904.0, "mom_pct": -1.5, "published_at": "2026-04-24", "url": "https://example.test/q1", "title": "q1", "source_id": "MOA_SOW"},
            {"quarter": "2026Q2", "period_end": "2026-06-30", "value": 3780.0, "mom_pct": -3.2, "published_at": "2026-07-23", "url": "https://example.test/q2", "title": "q2", "source_id": "MOA_SOW"},
            {"quarter": "2026Q3", "period_end": "2026-09-30", "value": 3602.0, "mom_pct": -4.7, "published_at": "2026-10-29", "url": "https://example.test/q3", "title": "q3", "source_id": "MOA_SOW"},
        ]
    }
    ctx["local"] = local
    ctx["province"] = {"weeks": _province_weeks()}
    ctx["national"] = national
    ctx["cross"] = {}
    ctx["regional"] = {"references": []}
    ctx["review_queue"] = {"items": []}
    ctx["health"] = {}
    return ctx


def choose_articles(ctx: dict[str, Any], weak: bool) -> None:
    latest = ctx["local"]["local_articles"][-1]
    latest["body_text"] = (
        "养殖户补栏意愿低迷，生猪及能繁母猪存栏持续回落。"
        if weak
        else "目前，全市生猪存栏总量58.7万头，能繁母猪存栏5.2万头，环比下降1.6%。"
    )


def set_sow(ctx: dict[str, Any], moms: list[float]) -> None:
    dates = ["2026-09-18", "2026-11-10", "2026-12-10"]
    ctx["local"]["official_series"]["sow"] = [
        _obs(5.6, dates[i], mom_pct=moms[i]) for i in range(3)
    ]


def set_manual(ctx: dict[str, Any], value: str | None, months: list[str] | None = None) -> None:
    manual = ctx["local"]["zhu_mother_ratio_manual"]
    if value is None:
        manual["history"] = []
        manual["value"] = manual["label"] = manual["effective_month"] = None
        return
    labels = {"low": "低", "normal": "正常", "high": "偏高"}
    history = []
    for month in months or ["2026-12"]:
        history.append(
            {
                "month": month,
                "value": value,
                "label": labels[value],
                "recorded_at": "2026-12-26T09:00:00+08:00",
                "recorded_by": "test",
            }
        )
    manual["history"] = history
    manual["value"] = value
    manual["label"] = labels[value]
    manual["effective_month"] = history[-1]["month"]
    manual["updated_at"] = "2026-12-26T09:00:00+08:00"
    manual["updated_by"] = "test"


@pytest.fixture()
def ctx() -> dict[str, Any]:
    return base_ctx()


@pytest.fixture()
def current_ctx() -> dict[str, Any]:
    """A synthetic snapshot equivalent to the checked-in 2026-12-26 data."""
    c = base_ctx()
    return c
