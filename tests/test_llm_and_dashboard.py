from __future__ import annotations

import copy

from conftest import AS_OF, base_ctx, set_manual, set_sow

from zhuposition.compose import build_dashboard
from zhuposition.llm import approve_queue_item, validate_extracted_fields
from zhuposition.timeutil import weekday_cn


def test_llm_validation_is_explicit_only_and_quote_must_be_verbatim():
    body = "目前，全市生猪存栏总量58.7万头。养殖户补栏意愿低迷。"
    good = validate_extracted_fields(
        {
            "stock_total_wan": 58.7,
            "sow_wan": None,
            "sow_mom_pct": None,
            "hog_price_yuan_kg": None,
            "cost_low_yuan_kg": None,
            "cost_high_yuan_kg": None,
            "weak_restock_quote": "养殖户补栏意愿低迷",
            "profit_status": None,
            "explicit_as_of": None,
        },
        body,
    )
    assert good["valid"] is True
    assert good["fields"]["stock_total_wan"] == 58.7

    bad = validate_extracted_fields(
        {
            "stock_total_wan": 99999,
            "weak_restock_quote": "补栏窗口已打开",
        },
        body,
    )
    assert bad["valid"] is False
    assert any("超出合理范围" in e for e in bad["errors"])
    assert any("不是正文逐字摘录" in e for e in bad["errors"])
    assert bad["fields"]["weak_restock_quote"] is None


def test_dashboard_current_snapshot_is_complete_and_traceable():
    ctx = base_ctx()
    dash = build_dashboard(
        ctx,
        as_of=AS_OF,
        generated_at="2026-12-26T09:30:00+08:00",
        repo_url="https://github.com/example/zhucheng-livestock-position",
    )
    assert dash["headline"]["pig"] == "出栏窗口（压力型）"
    assert dash["headline"]["cow"] == "暂停操作 / 母牛信号缺失"
    assert len(dash["top_rows"]) == 4
    assert [r["label"] for r in dash["top_rows"]] == [
        "猪·产能方向",
        "猪·出栏压力",
        "猪·综合建议",
        "牛·综合建议",
    ]
    assert all(r["tone"] in {"red", "yellow", "green"} for r in dash["top_rows"])
    assert all("[" in r["text"] and "]" in r["text"] for r in dash["top_rows"])
    assert dash["summary"].startswith("猪：") and "牛：" in dash["summary"]
    assert "牛端信号以手动母牛占比为主，价格仅辅助" in dash["top_rows"][3]["text"]
    assert "牛价为山东省级代理，非诸城单点" in dash["top_rows"][3]["text"]
    assert "省级替代，本地数据待补" in dash["top_rows"][3]["text"]
    assert dash["top_rows"][3]["state"] == "暂停操作 / 母牛信号缺失"
    assert dash["cow"]["manual"]["valid"] is False
    assert dash["pig"]["rule_table"][2]["matched"] is True
    assert "P-EXIT-PRESS" in dash["top_rows"][2]["rule_note"]
    assert dash["meta"]["issue_template_url"].endswith("cow_ratio.yml")
    # All decisions / conclusions carry a source label in the rendered copy.
    for row in dash["top_rows"]:
        assert "[" in row["text"] and "]" in row["text"]


def test_dashboard_top_four_stay_in_order_after_manual_entry():
    ctx = base_ctx()
    set_manual(ctx, "high", ["2026-10", "2026-11", "2026-12"])
    dash = build_dashboard(ctx, as_of=AS_OF, generated_at="2026-12-26T09:30:00+08:00")
    assert len(dash["top_rows"]) == 4
    assert dash["cow"]["tone"] == "green"
    assert dash["headline"]["cow"].startswith("牛端补栏窗口偏向打开")
    assert "母牛占比手动字段为“偏高”" in dash["summary"]


def test_dashboard_exposes_machine_readable_cross_validation():
    ctx = base_ctx()
    ctx["cross"] = {
        "zhue": {
            "latest": {"date": "2025-01-15", "value": 10.1},
            "rows": [],
        }
    }
    dash = build_dashboard(ctx, as_of=AS_OF, generated_at="2026-12-26T09:30:00+08:00")
    comp = dash["cross_validation"]["zhue"]["comparison"]
    assert comp["status"] == "no_same_day_reference"  # no 12-25 CNW in synthetic data
    assert dash["cross_validation"]["soozhu"]["comparison"]["status"] == "not_in_recent_tables"


def test_llm_extraction_never_enters_signal_until_human_approval(monkeypatch):
    import zhuposition.llm as llm

    item = {
        "id": "abc123",
        "status": "pending",
        "need_review": True,
        "article": {"title": "t", "url": "https://example.test/a", "published_at": "2026-12-26"},
        "extraction": {
            "stock_total_wan": 61.2,
            "sow_wan": 5.5,
            "sow_mom_pct": 1.2,
            "hog_price_yuan_kg": 10.3,
            "cost_low_yuan_kg": 10.6,
            "cost_high_yuan_kg": 11.2,
        },
        "validation": {"valid": True, "errors": []},
        "model": "deepseek-chat",
    }
    state = {
        "review_queue.json": {"items": [item]},
        "zhucheng_local.json": {
            "official_series": {"stock": [], "sow": [], "hog_price": [], "cost": []},
            "zhu_mother_ratio_manual": {},
        },
    }
    monkeypatch.setattr(llm, "load_data", lambda name: state[name])
    monkeypatch.setattr(llm, "save_data", lambda name, data, **kw: state.__setitem__(name, data))
    result = approve_queue_item("abc123", "reviewer")
    assert result["status"] == "approved"
    assert state["review_queue.json"]["items"][0]["need_review"] is False
    local = state["zhucheng_local.json"]
    assert local["official_series"]["stock"][0]["value"] == 61.2
    assert local["official_series"]["sow"][0]["mom_pct"] == 1.2
    assert local["official_series"]["cost"][0]["high"] == 11.2
    assert local["official_series"]["stock"][0]["extraction_method"] == "llm_reviewed"
    assert local["official_series"]["stock"][0]["reviewed_by"] == "reviewer"
