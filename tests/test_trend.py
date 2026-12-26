from __future__ import annotations

import json
from pathlib import Path

from zhuposition.engine import load_context
from zhuposition.trend import build_trend

ROOT = Path(__file__).resolve().parent.parent


def _load_trend():
    return json.loads((ROOT / "data" / "trend.json").read_text(encoding="utf-8"))


def test_trend_js_matches_machine_readable_json_and_neighbours():
    trend = _load_trend()
    docs_copy = json.loads((ROOT / "docs" / "data" / "trend.json").read_text(encoding="utf-8"))
    assert docs_copy == trend
    js = (ROOT / "docs" / "assets" / "trend-data.js").read_text(encoding="utf-8").strip()
    prefix = "window.__TREND__ = "
    assert js.startswith("/* Generated") and prefix in js
    assert json.loads(js[js.index(prefix) + len(prefix):].rstrip(";").strip()) == trend


def test_the_page_has_exactly_one_switchable_chart_and_two_outlook_cards():
    trend = _load_trend()
    chart = trend["chart"]
    assert chart["default"] == "hog"
    assert [tab["id"] for tab in chart["tabs"]] == ["hog", "cattle"]
    assert set(chart["series"]) == {"hog", "cattle"}
    hog = chart["series"]["hog"]
    cattle = chart["series"]["cattle"]
    assert len(hog["lines"]) == 2
    assert len(cattle["lines"]) == 1
    assert len(hog["lines"][0]["points"]) >= 360, "daily local price should cover one year"
    assert len(hog["lines"][1]["points"]) >= 52, "weekly province price should cover one year"
    assert len(trend["outlook"]["cards"]) == 2
    assert [card["id"] for card in trend["outlook"]["cards"]] == ["hog", "cattle"]
    assert len(trend["advice"]) >= 3
    assert all("source" in item for card in trend["outlook"]["cards"] for item in card["evidence"])
    assert trend["outlook"]["quote"]["text"]
    assert "2026-12-10" in trend["outlook"]["quote"]["source"]
    assert "不是确定性预测" in trend["outlook"]["caveat"]


def test_trend_points_come_from_the_stored_sources_not_from_new_guesses():
    trend = _load_trend()
    local = json.loads((ROOT / "data" / "zhucheng_local.json").read_text(encoding="utf-8"))
    as_of = trend["as_of_date"]
    last_daily = [row for row in local["zhuwang_daily"] if row["date"] <= as_of][-1]
    hog_line = trend["chart"]["series"]["hog"]["lines"][0]
    assert hog_line["points"][-1]["date"] == last_daily["date"]
    assert hog_line["points"][-1]["value"] == round(last_daily["outer"], 2)
    assert trend["hero"]["facts"][0]["value"] == f'{last_daily["outer"]:.2f}'

    for series in trend["chart"]["series"].values():
        for line in series["lines"]:
            dates = [p["date"] for p in line["points"]]
            values = [p["value"] for p in line["points"]]
            assert dates == sorted(dates), f"{line['id']} dates must be ordered"
            assert all(isinstance(v, (int, float)) for v in values)
            assert line["latest"] == line["points"][-1]


def test_trend_is_reproducible_from_current_context_and_dashboard():
    trend = _load_trend()
    dashboard = json.loads((ROOT / "data" / "dashboard.json").read_text(encoding="utf-8"))
    rebuilt = build_trend(load_context(), dashboard)
    assert rebuilt == trend
    assert rebuilt["meta"]["repo_url"] and "github.com/ZH-0731/zhucheng-livestock-position" in rebuilt["meta"]["repo_url"]
    assert len(rebuilt["sources"]) >= 4
    assert any("成本" in item["used_for"] for item in rebuilt["sources"])
    assert any("农业农村部" == item["issuer"] for item in rebuilt["sources"])


def test_outlook_keeps_facts_opinion_and_scenario_separate():
    trend = _load_trend()
    outlook = trend["outlook"]
    assert outlook["lead"].startswith("把事实和情景分开看")
    assert "基准判断" in outlook["cards"][0]["lead"]
    assert "官方" in outlook["quote"]["label"]
    assert outlook["quote"]["text"] != outlook["cards"][0]["lead"]
    for card in outlook["cards"]:
        assert card["conditions"] and {c["kind"] for c in card["conditions"]} == {"up", "down"}
    assert "没有目标价" in outlook["caveat"]
    assert "不是 AI 预测" in " ".join(trend["notes"])
