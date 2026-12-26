from __future__ import annotations

import copy

from conftest import AS_OF, base_ctx, choose_articles, set_manual, set_sow

from zhuposition.signals import (
    evaluate_cow,
    evaluate_pig,
    evaluate_pig_grain,
    evaluate_signal_a,
    evaluate_signal_b,
    evaluate_signal_c,
)


def _ctx_holding(ctx):
    set_sow(ctx, [-1.0, -2.0, -3.0])
    choose_articles(ctx, weak=True)
    # neutralise C so that only P-HOLD can match
    ctx["local"]["official_series"]["stock"][-1]["value"] = 57.08
    return ctx


def test_sources_are_hard_ordered_and_required_limits_are_configured():
    from zhuposition.engine import load_context

    ctx = load_context()
    src = sorted(ctx["sources"]["sources"], key=lambda x: x["priority"])
    assert [x["priority"] for x in src] == list(range(1, 10))
    assert src[0]["id"] == "SD_XM_ZHUCHENG_ANALYSIS"
    assert src[-1]["id"] == "MANUAL_COW_RATIO"
    assert "pigin-370782.shtml" in next(x for x in src if x["id"] == "ZHUWANG_ZHUCENG")["url"]
    assert next(x for x in src if x["id"] == "ZHUE_ZHUCENG")["cross_validation_only"] is True
    rules = ctx["rules"]
    assert rules["freshness_days"]["local_hog_price"] == 7
    assert rules["freshness_days"]["local_stock"] == 90
    assert rules["freshness_days"]["local_sow"] == 90
    assert rules["freshness_days"]["local_cost"] == 180
    assert rules["cow"]["low_price_yuan_kg"] == 25.0
    assert rules["cow"]["high_price_yuan_kg"] == 27.0
    assert rules["cow"]["high_min_consecutive_months"] == 3


def test_signal_a_acceleration_and_stabilization():
    ctx = base_ctx()
    a = evaluate_signal_a(ctx, AS_OF)
    assert a["mode"] == "local"
    assert a["state"] == "未确认"
    assert a["evaluable"] is True

    set_sow(ctx, [-1.0, -2.0, -3.0])
    a = evaluate_signal_a(ctx, AS_OF)
    assert a["state"] == "去化加速"
    assert a["rule_id"] == "A-ACCEL"

    set_sow(ctx, [-3.0, -2.0, -1.0])
    a = evaluate_signal_a(ctx, AS_OF)
    assert a["state"] == "去化减速/企稳"
    assert a["rule_id"] == "A-STABLE"

    set_sow(ctx, [-3.0, -2.0, 0.5])
    a = evaluate_signal_a(ctx, AS_OF)
    assert a["state"] == "去化减速/企稳"


def test_signal_a_uses_national_proxy_only_when_local_missing(ctx):
    ctx["local"]["official_series"]["sow"] = []
    a = evaluate_signal_a(ctx, AS_OF)
    assert a["mode"] == "national_proxy"
    assert a["evaluable"] is True
    assert a["state"] == "去化加速"
    assert a["fallback_warning"] == "全国代理，诸城本地产能信号缺失"
    assert "[全国代理·" in a["source_tags"][0]


def test_local_valid_price_is_not_overwritten_by_province_or_lower_priority(ctx):
    c = evaluate_signal_c(ctx, AS_OF)
    assert c["evaluable"] is True
    # The 2026-11-30 official local article price is 26 days old -> expired.
    assert c["price_source_id"] == "ZHUWANG_ZHUCENG"
    assert c["price"]["value"] == 10.1
    assert any(x.get("status") == "stale" for x in c["price_trail"])

    # Add a fresh official local price: it must win over the daily feed.
    ctx["local"]["official_series"]["hog_price"].append(
        {
            "kind": "hog_price",
            "value": 10.4,
            "as_of_date": "2026-12-26",
            "published_at": "2026-12-26",
            "source_id": "SD_XM_ZHUCHENG_ANALYSIS",
            "url": "https://example.test/fresh-official",
            "title": "fixture fresh official",
            "quote": "fresh",
            "unit": "元/公斤",
        }
    )
    c2 = evaluate_signal_c(ctx, AS_OF)
    assert c2["price_source_id"] == "SD_XM_ZHUCHENG_ANALYSIS"
    assert c2["price"]["value"] == 10.4


def test_signal_b_local_weak_text_overrides_province_bottom(ctx):
    b0 = evaluate_signal_b(ctx, AS_OF)
    assert b0["mode"] == "province"
    assert b0["state"] == "补栏意愿可能触底"
    assert b0["province_check"]["met"] is True

    choose_articles(ctx, weak=True)
    b = evaluate_signal_b(ctx, AS_OF)
    assert b["mode"] == "local"
    assert b["state"] == "补栏意愿弱"
    assert b["rule_id"] == "B-LOCAL-WEAK"
    assert b["source_tags"][0].startswith("[诸城本地·")


def test_signal_b_no_new_low_requires_two_weeks_and_enough_history(ctx):
    ctx["province"]["weeks"][-1]["piglet_price"] = 13.80
    b = evaluate_signal_b(ctx, AS_OF)
    assert b["evaluable"] is True
    assert b["state"] == "未确认"
    assert b["province_check"]["met"] is False

    ctx2 = base_ctx()
    ctx2["province"]["weeks"] = ctx2["province"]["weeks"][-2:]
    b2 = evaluate_signal_b(ctx2, AS_OF)
    assert b2["evaluable"] is False
    assert b2["state"] == "数据不足"


def test_pig_grain_recovery_requires_leaving_deep_loss_zone(ctx):
    g0 = evaluate_pig_grain(ctx, AS_OF)
    assert g0["evaluable"] is True
    assert g0["recovered"] is False
    assert g0["value"] == 4.88
    assert g0["lookback_min"] < 5.0

    ctx["local"]["zhuwang_daily"][-1]["pig_grain_ratio"] = 5.30
    g1 = evaluate_pig_grain(ctx, AS_OF)
    assert g1["evaluable"] is True
    assert g1["recovered"] is True
    assert g1["rule_id"] == "PIG-GRAIN-RECOVERY"


def test_signal_c_pressure_and_improvement(ctx):
    c = evaluate_signal_c(ctx, AS_OF)
    assert c["evaluable"] is True
    assert c["state"] == "出栏压力大"
    assert c["rule_id"] == "C-PRESSURE"
    assert c["recent_stock_mean"] == 57.08
    assert c["price_vs_cost"]["below_cost"] is True

    ctx["local"]["official_series"]["stock"][-1]["value"] = 45.0
    ctx["local"]["zhuwang_daily"][-1]["outer"] = 12.0
    c2 = evaluate_signal_c(ctx, AS_OF)
    assert c2["state"] == "出栏窗口改善"
    assert c2["rule_id"] == "C-IMPROVING"


def test_signal_c_cost_interval_does_not_trigger_when_price_inside_band(ctx):
    ctx["local"]["official_series"]["cost"][-1]["value"] = 10.8
    ctx["local"]["zhuwang_daily"][-1]["outer"] = 10.8
    c = evaluate_signal_c(ctx, AS_OF)
    assert c["evaluable"] is True
    assert c["state"] == "未确认"
    assert c["price_vs_cost"]["inside_cost_band"] is True


def test_current_fixture_decision_is_exit_pressure(ctx):
    pig = evaluate_pig(ctx, AS_OF)
    assert pig["gate_pass"] is True
    assert pig["output"] == "出栏窗口（压力型）"
    assert pig["rule_id"] == "P-EXIT-PRESS"
    assert pig["potential_rule_ids"] == ["P-EXIT-PRESS"]
    assert pig["tone"] == "red"


def test_hold_mapping_requires_two_signals(ctx):
    pig = evaluate_pig(_ctx_holding(ctx), AS_OF)
    assert pig["output"] == "存栏观望"
    assert pig["rule_id"] == "P-HOLD"


def test_restock_mapping_requires_ratio_recovery_as_third_condition(ctx):
    set_sow(ctx, [-2.0, -1.5, -0.5])
    choose_articles(ctx, weak=False)
    ctx["local"]["official_series"]["stock"][-1]["value"] = 57.08
    ctx["local"]["zhuwang_daily"][-1]["pig_grain_ratio"] = 5.3
    pig = evaluate_pig(ctx, AS_OF)
    assert pig["output"] == "补栏窗口"
    assert pig["rule_id"] == "P-RESTOCK"
    assert pig["tone"] == "green"

    # Without leaving the deep-loss zone the window must not open.
    ctx["local"]["zhuwang_daily"][-1]["pig_grain_ratio"] = 4.88
    pig2 = evaluate_pig(ctx, AS_OF)
    assert pig2["rule_id"] == "P-PAUSE"


def test_conflicting_mappings_pause(ctx):
    # A accel + B local weak = P-HOLD, while C pressure = P-EXIT-PRESS.
    set_sow(ctx, [-1.0, -2.0, -3.0])
    choose_articles(ctx, weak=True)
    pig = evaluate_pig(ctx, AS_OF)
    assert pig["gate_pass"] is True
    assert set(pig["potential_rule_ids"]) == {"P-HOLD", "P-EXIT-PRESS"}
    assert pig["output"] == "暂停操作"
    assert pig["pause_trigger"] == "conflict"
    assert set(pig["conflict_rule_ids"]) == {"P-HOLD", "P-EXIT-PRESS"}


def test_missing_signal_blocks_even_a_potential_mapping(ctx):
    set_sow(ctx, [-1.0, -2.0, -3.0])
    choose_articles(ctx, weak=True)
    ctx["local"]["official_series"]["stock"][-1]["value"] = 57.08
    ctx["local"]["official_series"]["cost"] = []  # C cannot be evaluated
    pig = evaluate_pig(ctx, AS_OF)
    assert pig["gate_pass"] is False
    assert pig["gate_fields"]["C"] is False
    assert pig["potential_rule_ids"] == ["P-HOLD"]
    assert pig["selected_rule"] is None
    assert pig["output"] == "暂停操作"
    assert pig["pause_trigger"] == "missing"
    assert any("出栏压力" in x for x in pig["missing_items"])


def test_no_match_pauses_without_pretending_data_is_missing(ctx):
    set_sow(ctx, [-3.0, -2.0, 0.5])
    # province piglet now makes a new low -> neither bottom nor local weak
    ctx["province"]["weeks"][-1]["piglet_price"] = 13.5
    ctx["local"]["zhuwang_daily"][-1]["pig_grain_ratio"] = 4.88
    ctx["local"]["official_series"]["stock"][-1]["value"] = 57.08
    pig = evaluate_pig(ctx, AS_OF)
    assert pig["gate_pass"] is True
    assert pig["potential_rule_ids"] == []
    assert pig["output"] == "暂停操作"
    assert pig["pause_trigger"] == "no_match"


def test_cow_missing_manual_always_locks_to_pause(ctx):
    cow = evaluate_cow(ctx, AS_OF)
    assert cow["output"] == "暂停操作 / 母牛信号缺失"
    assert cow["rule_id"] == "BOV-MISSING-MANUAL"
    assert cow["tone"] == "red"
    assert cow["price"]["calibration_code"] == "high"
    assert "牛端盈利区" in cow["price"]["calibration_text"]


def test_cow_manual_low_normal_never_opens_window(ctx):
    set_manual(ctx, "low", ["2026-12"])
    cow = evaluate_cow(ctx, AS_OF)
    assert "牛端补栏窗口尚未打开" in cow["output"]
    assert "不因牛价短期上涨而追入" in cow["output"]
    set_manual(ctx, "normal", ["2026-12"])
    assert evaluate_cow(ctx, AS_OF)["output"] == cow["output"]


def test_cow_high_must_last_full_quarter(ctx):
    set_manual(ctx, "high", ["2026-12"])
    cow = evaluate_cow(ctx, AS_OF)
    assert "持续未满一个季度" in cow["output"]
    assert cow["manual"]["streak_months"] == 1
    assert cow["tone"] == "yellow"

    set_manual(ctx, "high", ["2026-10", "2026-11", "2026-12"])
    cow2 = evaluate_cow(ctx, AS_OF)
    assert cow2["manual"]["streak_months"] == 3
    assert cow2["output"].startswith("牛端补栏窗口偏向打开")
    assert "牛端盈利区" in cow2["output"]
    assert cow2["tone"] == "green"


def test_cow_low_price_calibration_is_warning_not_trigger(ctx):
    set_manual(ctx, "high", ["2026-10", "2026-11", "2026-12"])
    for w in ctx["province"]["weeks"][-2:]:
        w["live_cattle_price"] = 24.5
        w["live_cattle_yoy_pct"] = -5.0
    cow = evaluate_cow(ctx, AS_OF)
    assert cow["price"]["calibration_code"] == "low"
    assert "牛端仍处亏损/微利区，补栏需极度谨慎" in cow["output"]
    assert cow["tone"] == "yellow"


def test_stale_manual_is_missing_signal(ctx):
    set_manual(ctx, "high", ["2026-08", "2026-09", "2026-10"])
    cow = evaluate_cow(ctx, AS_OF)
    assert cow["manual"]["valid"] is False
    assert cow["output"] == "暂停操作 / 母牛信号缺失"
