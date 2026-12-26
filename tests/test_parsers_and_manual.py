from __future__ import annotations

from datetime import date

import pytest

from zhuposition.manual import (
    normalize_month,
    normalize_ratio_input,
    parse_issue_form,
    set_manual_entry,
)
from zhuposition.parsers import (
    extract_local_analysis,
    extract_profit_status_quotes,
    infer_as_of,
    parse_rate_pair,
    parse_soozhu_shandong_table,
    parse_weekly_report,
    parse_zhuwang_panel,
)


def test_infer_as_of_uses_current_sentence_only():
    assert infer_as_of("截至10月末，全市生猪存栏总量", "2026-11-10") == "2026-10-31"
    assert infer_as_of("9月上旬商品肥猪出栏均价", "2026-09-18") == "2026-09-10"
    # The earlier 5月初 is in a prior sentence; it must not date a later cost line.
    assert (
        infer_as_of("5月初全市生猪存栏53万头。当前本地生猪养殖综合成本", "2026-05-13")
        == "2026-05-13"
    )
    assert infer_as_of("12月底，全市", "2027-01-05") == "2026-12-31"


def test_extract_local_analysis_from_current_style_text():
    article = {
        "title": "诸城市近期生猪生产形势分析",
        "url": "https://example.test/a",
        "published_at": "2026-12-10",
        "body_text": (
            "目前，全市生猪存栏总量58.7万头，环比增长6.4%；"
            "能繁母猪存栏5.2万头，环比小幅下降1.6%。"
            "价格监测显示，11月底商品肥猪出栏均价9.91元/公斤，同比上升2.5%。"
        ),
    }
    out = extract_local_analysis(article, "SD_XM_ZHUCHENG_ANALYSIS")
    assert out["observations"]["stock"][0]["value"] == 58.7
    assert out["observations"]["stock"][0]["as_of_date"] == "2026-12-10"
    assert out["observations"]["sow"][0]["mom_pct"] == -1.6
    assert out["observations"]["hog_price"][0]["as_of_date"] == "2026-11-30"
    assert out["observations"]["hog_price"][0]["value"] == 9.91
    assert "cost" not in out["extracted_fields"]


def test_extract_cost_range_and_point():
    range_article = {
        "published_at": "2026-07-23",
        "url": "https://example.test/range",
        "title": "fixture",
        "body_text": "目前整体养殖成本稳定在10.5-11.5元/公斤区间，仍高于猪价。",
    }
    out = extract_local_analysis(range_article, "SD_XM_ZHUCHENG_ANALYSIS")["observations"]["cost"][0]
    assert (out["low"], out["high"], out["as_of_date"]) == (10.5, 11.5, "2026-07-23")

    point_article = {
        "published_at": "2026-05-13",
        "url": "https://example.test/point",
        "title": "fixture",
        "body_text": "当前本地生猪养殖综合成本维持在12元/公斤上下，高于出栏价格。",
    }
    out2 = extract_local_analysis(point_article, "SD_XM_ZHUCHENG_ANALYSIS")["observations"]["cost"][0]
    assert (out2["low"], out2["high"], out2["as_of_date"]) == (12.0, 12.0, "2026-05-13")


def test_weekly_report_parser_fields():
    body = (
        "第51周（12月14日-12月20日），全省肥猪出栏均价为9.67元/公斤，"
        "同比降低16.71%，环比升高1.26%。本周，我省仔猪销售均价为14.37元/公斤，"
        "同比降低33.19%，环比降低0.21%。本周我省猪粮比价为4.22:1，"
        "同比降低14.17%，环比升高1.26%。第51周，全省活牛出栏均价33.86元/公斤，"
        "同比升高27.20%，环比升高0.80%。按肉牛养殖27元/公斤的盈亏平衡区间来测算。"
    )
    rec = parse_weekly_report(
        {
            "title": "第51周山东省畜产品市场行情分析",
            "url": "https://example.test/w51",
            "published_at": "2026-12-21",
            "body_text": body,
        },
        "SD_XM_WEEKLY",
    )
    assert rec["week"] == 51
    assert rec["hog_price"] == 9.67
    assert rec["hog_wow_pct"] == 1.26
    assert rec["piglet_price"] == 14.37
    assert rec["piglet_yoy_pct"] == -33.19
    assert rec["pig_grain_ratio"] == 4.22
    assert rec["live_cattle_price"] == 33.86
    assert rec["live_cattle_yoy_pct"] == 27.2
    assert rec["live_cattle_breakeven_low"] == 27.0


def test_profit_quote_extractor_drops_forecast_section():
    body = (
        "行业整体处于小幅亏损状态，每头亏损约300元。"
        "\n三、后市预测及建议\n"
        "年底可能出现阶段性盈利窗口，预计猪价上涨。"
    )
    quotes = extract_profit_status_quotes(body)
    assert len(quotes) == 1
    assert "小幅亏损" in quotes[0]
    assert "盈利窗口" not in " ".join(quotes)


def test_soozhu_table_only_returns_shandong_rows():
    html = """
    <table>
      <tr><th>省</th><th>市</th><th>县</th><th>价格</th><th>单位</th></tr>
      <tr><td>山东省</td><td>潍坊市</td><td>诸城市</td><td>10.20</td><td>元/公斤</td></tr>
      <tr><td>江苏省</td><td>潍坊市</td><td>诸城市</td><td>9.00</td><td>元/公斤</td></tr>
    </table>
    """
    rows = parse_soozhu_shandong_table(html)
    assert len(rows) == 1
    assert (rows[0]["city"], rows[0]["county"], rows[0]["value"]) == ("潍坊市", "诸城市", 10.2)


def test_zhuwang_panel_parser():
    html = """
    <div class="nine-box">
      <div class="panel-box"><div class="describe-box">生猪(外三元)</div><div class="value-box">10.10</div></div>
      <div class="panel-box"><div class="describe-box">生猪(内三元)</div><div class="value-box">8.97</div></div>
      <div class="panel-box"><div class="describe-box">生猪(土杂猪)</div><div class="value-box">8.83</div></div>
      <div class="panel-box"><div class="describe-box">玉米(饲料原料)</div><div class="value-box">2,069</div></div>
      <div class="panel-box"><div class="describe-box">豆粕(饲料原料)</div><div class="value-box">3480</div></div>
    </div>
    <div class="ratio-box">猪粮比 4.88:1 生猪价格与玉米价格比值</div>
    <div class="date-box">2026年12月26日</div>
    <title>诸城市今日猪价</title>
    """
    rec = parse_zhuwang_panel(html)
    assert rec["date"] == "2026-12-26"
    assert rec["outer"] == 10.1
    assert rec["corn"] == 2069.0
    assert rec["pig_grain_ratio"] == 4.88


def test_issue_form_parser_and_confirmation():
    body = """### 母牛占比判断

偏高

### 生效月份（YYYY-MM）

2026-12

### 备注（可选）

周边交易市场观察

### 数据确认

- [X] 我确认这是对诸城及周边交易市场/牛群中母牛占比的粗略人工判断，不是从自动数据推断。
"""
    parsed = parse_issue_form(body)
    assert parsed is not None
    assert parsed["value"] == "high"
    assert parsed["month"] == "2026-12"
    assert parsed["note"] == "周边交易市场观察"

    bad = body.replace("[X]", "[ ]")
    with pytest.raises(ValueError):
        parse_issue_form(bad)
    assert parse_issue_form("a normal issue without the form") is None


def test_normalize_inputs_rejects_invalid_values_and_future_months():
    assert normalize_ratio_input("偏高") == ("high", "偏高")
    assert normalize_ratio_input("normal") == ("normal", "正常")
    with pytest.raises(ValueError):
        normalize_ratio_input("very high")
    with pytest.raises(ValueError):
        normalize_month("2026-13")
    with pytest.raises(ValueError):
        normalize_month("2099-01")


def test_set_manual_entry_replaces_same_month_and_keeps_history(tmp_path, monkeypatch):
    # Point the data writer at an isolated project data file for this test.
    import zhuposition.storage as storage

    data_file = tmp_path / "zhucheng_local.json"
    original_load = storage.load_data
    original_save = storage.save_data
    state = {"zhucheng_local.json": original_load("zhucheng_local.json")}

    def fake_load(name):
        return state[name]

    def fake_save(name, data, **kwargs):
        state[name] = data

    monkeypatch.setattr(storage, "load_data", fake_load)
    monkeypatch.setattr(storage, "save_data", fake_save)
    # manual.py imported the functions by name, so patch there as well.
    import zhuposition.manual as manual_mod

    monkeypatch.setattr(manual_mod, "load_data", fake_load)
    monkeypatch.setattr(manual_mod, "save_data", fake_save)
    monkeypatch.setattr(manual_mod, "now_iso", lambda: "2026-12-26T09:00:00+08:00")
    r1 = set_manual_entry(value="偏高", month="2026-12", recorded_by="tester")
    assert r1["value"] == "high" and r1["month"] == "2026-12" and r1["replaced"] is False
    r2 = set_manual_entry(value="normal", month="2026-12", recorded_by="tester2")
    assert r2["replaced"] is True
    manual = state["zhucheng_local.json"]["zhu_mother_ratio_manual"]
    assert len(manual["history"]) == 1
    assert manual["value"] == "normal"
    assert manual["updated_by"] == "tester2"
