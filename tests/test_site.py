from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_static_site_has_the_one_chart_page_and_offline_assets():
    html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    for node_id in (
        "tHeroSummary", "tHeroSnapshot", "tChart", "tChartTabs", "tChartLegend",
        "tOutlookCards", "tAdviceGrid", "tSourceList", "tNotesList",
    ):
        assert f'id="{node_id}"' in html
    assert "assets/trend.js" in html and "assets/trend-data.js" in html
    assert "assets/trend.css" in html and "assets/styles.css" in html
    assert "assets/chat.js" in html and "assets/chat.css" in html
    # The old position-dashboard is intentionally no longer loaded on the homepage.
    assert "assets/app.js" not in html and "assets/dashboard-data.js" not in html
    assert "条件情景" in html and "不是预言" in html
    # The app is offline-first and does not load external fonts / scripts.
    assert "http://" not in html.split("<script src=")[-1] and "https://" not in html.split("<script src=")[-1]


def test_generated_dashboard_js_matches_machine_readable_json():
    json_path = ROOT / "data" / "dashboard.json"
    js_path = ROOT / "docs" / "assets" / "dashboard-data.js"
    assert json_path.exists() and js_path.exists()
    dashboard = json.loads(json_path.read_text(encoding="utf-8"))
    js = js_path.read_text(encoding="utf-8").strip()
    prefix = "window.__DASHBOARD__ = "
    assert js.startswith("/* Generated")
    payload = js[js.index(prefix) + len(prefix) :].rstrip(";").strip()
    assert json.loads(payload) == dashboard
    assert len(dashboard["top_rows"]) == 4
    assert all(row["tone"] in {"red", "yellow", "green"} for row in dashboard["top_rows"])
    assert all("[" in row["text"] and "]" in row["text"] for row in dashboard["top_rows"])
    assert dashboard["summary"].startswith("猪：") and "牛：" in dashboard["summary"]
    assert "牛端信号以手动母牛占比为主，价格仅辅助" in dashboard["top_rows"][3]["text"]
    assert len(dashboard["local_data"]) == 6
    # No price forecast or target price is part of the generated judgment.
    serialized = json.dumps(dashboard, ensure_ascii=False)
    for forbidden in ("预计下月", "目标价", "预测猪价", "下月猪价预计"):
        assert forbidden not in serialized


def test_workflow_has_required_cadences_and_manual_gate():
    text = (ROOT / ".github" / "workflows" / "update.yml").read_text(encoding="utf-8")
    for cron in ('"45 8 * * *"', '"0 0 * * 1"', '"0 2 15 * *"'):
        assert cron in text
    assert "issues:" in text and "workflow_dispatch:" in text
    assert "author_association" in text
    assert "DEEPSEEK_API_KEY" in text
    assert "actions/deploy-pages@v4" in text
    assert "python -m pytest" in text
    # CI must not run a handler for arbitrary issue bodies: both title and body guards are present.
    assert "contains(github.event.issue.title, '母牛占比')" in text
    assert "母牛占比判断" in text


def test_issue_template_and_config_make_manual_field_explicit():
    tpl = (ROOT / ".github" / "ISSUE_TEMPLATE" / "cow_ratio.yml").read_text(encoding="utf-8")
    assert "zhu_mother_ratio_manual" in tpl
    for word in ("母牛占比判断", "生效月份", "低", "正常", "偏高"):
        assert word in tpl
    assert "不是从自动数据推断" in tpl
    rules = json.loads((ROOT / "config" / "rules.json").read_text(encoding="utf-8"))
    assert rules["cow"]["manual_field"] == "zhu_mother_ratio_manual"
    assert rules["cow"]["high_min_consecutive_months"] == 3
    assert rules["freshness_days"]["local_hog_price"] == 7
    assert rules["freshness_days"]["local_stock"] == 90
    assert rules["freshness_days"]["local_cost"] == 180
    assert rules["ai_extraction"]["only_review_status_enters_signal"] is True


def test_all_nine_sources_are_in_priority_order():
    sources = json.loads((ROOT / "config" / "sources.json").read_text(encoding="utf-8"))["sources"]
    assert len(sources) == 9
    assert [s["priority"] for s in sources] == list(range(1, 10))
    assert "xm.shandong.gov.cn" in sources[0]["url"]
    assert "zhujia.zhuwang.com.cn/pigin-370782.shtml" == sources[1]["url"].split("://", 1)[1]
    assert "bj.zhue.com.cn" in sources[2]["url"]
    assert "soozhu.com" in sources[3]["discovery_url"]
    assert "SD_CATTLE_WEEKLY" == sources[6]["id"]
    assert "MANUAL_COW_RATIO" == sources[8]["id"]
    assert sources[2]["cross_validation_only"] is True
