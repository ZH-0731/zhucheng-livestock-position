"""Build the simplified one-chart price-trend + outlook page data.

The old position dashboard stays deterministic and intact.  This module adds a
smaller, reader-facing layer: one switchable price chart and a clearly labelled
scenario outlook.  Nothing here is an LLM forecast: the wording is generated
from the stored official/public observations and always names its source.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from statistics import mean
from typing import Any


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _as_date(value: Any) -> date | None:
    text = str(value or "")[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _fmt(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _fmt_pct(value: float | None, digits: int = 1) -> str:
    return "—" if value is None else f"{value:+.{digits}f}%"


def _pct(new: float | None, old: float | None) -> float | None:
    if new is None or old in (None, 0):
        return None
    return (new - old) / old * 100.0


def _cn_date(value: Any) -> str:
    d = _as_date(value)
    return f"{d.year}年{d.month}月{d.day}日" if d else "日期未知"


def _short_date(value: Any) -> str:
    d = _as_date(value)
    return f"{d.month}月{d.day}日" if d else "—"


def _point_before(points: list[dict[str, Any]], target: date) -> dict[str, Any] | None:
    found = None
    for point in points:
        d = _as_date(point.get("date"))
        if d is not None and d <= target:
            found = point
    return found


def _trailing_rises(points: list[dict[str, Any]]) -> int:
    rises = 0
    for i in range(len(points) - 1, 0, -1):
        if points[i]["value"] > points[i - 1]["value"]:
            rises += 1
        else:
            break
    return rises


def _trailing_negative_quarters(series: list[dict[str, Any]]) -> int:
    count = 0
    for item in reversed(series):
        mom = _num(item.get("mom_pct"))
        if mom is not None and mom < 0:
            count += 1
        else:
            break
    return count


def _local_points(local: dict[str, Any], start: date, end: date) -> list[dict[str, Any]]:
    points: list[dict[str, Any]] = []
    for item in local.get("zhuwang_daily") or []:
        d = _as_date(item.get("date"))
        value = _num(item.get("outer"))
        if d is not None and value is not None and start <= d <= end:
            points.append({"date": item["date"], "value": round(value, 2)})
    points.sort(key=lambda p: p["date"])
    return points


def _weekly_points(
    weeks: list[dict[str, Any]], key: str, start: date, end: date
) -> list[dict[str, Any]]:
    points: list[dict[str, Any]] = []
    for item in sorted(weeks, key=lambda x: str(x.get("published_at") or "")):
        d = _as_date(item.get("published_at"))
        value = _num(item.get(key))
        if d is not None and value is not None and start <= d <= end:
            point: dict[str, Any] = {"date": item["published_at"], "value": round(value, 2)}
            if item.get("week") is not None:
                point["label"] = f"第{item['week']}周"
            points.append(point)
    return points


def _weekly_latest(weeks: list[dict[str, Any]], as_of: date) -> dict[str, Any] | None:
    eligible = [
        w for w in weeks
        if _as_date(w.get("published_at")) is not None
        and _as_date(w.get("published_at")) <= as_of
    ]
    return max(eligible, key=lambda x: str(x.get("published_at") or "")) if eligible else None


def _official_outlook_quote(article: dict[str, Any] | None) -> str | None:
    """Pull the prognosis paragraph from the latest official local analysis.

    The paragraph is kept as a *quotation* on the page, separate from this
    project's scenario wording.  If the page has no future-outlook section we
    omit the quote rather than inventing one.
    """
    if not article:
        return None
    body = str(article.get("body_text") or "")
    for marker in (
        "三、后市预测及建议", "三、后市预测", "三、后市行情预测",
        "后市预测及建议", "后市预测", "后市行情预测",
    ):
        index = body.find(marker)
        if index >= 0:
            tail = body[index + len(marker):].strip()
            paragraph = re.split(r"\n?\s*(?:四、|一是)", tail, maxsplit=1)[0]
            paragraph = re.sub(r"\s+", " ", paragraph).strip()
            if paragraph:
                return paragraph[:320]
    return None


def _stat(label: str, value: str, unit: str, sub: str) -> dict[str, str]:
    return {"label": label, "value": value, "unit": unit, "sub": sub}


def build_trend(ctx: dict[str, Any], dashboard: dict[str, Any]) -> dict[str, Any]:
    """Return the complete, JSON-serialisable payload for the simplified page."""
    as_of_text = str(dashboard.get("as_of_date") or "")
    as_of = _as_date(as_of_text) or date.today()
    start = as_of - timedelta(days=365)
    local = ctx.get("local") or {}
    weeks_all = ctx.get("province", {}).get("weeks") or []
    latest_week = _weekly_latest(weeks_all, as_of)
    latest_article = None
    articles = sorted(
        local.get("local_articles") or [],
        key=lambda x: str(x.get("published_at") or ""),
    )
    if articles:
        latest_article = articles[-1]
    quote_text = _official_outlook_quote(latest_article)

    daily = _local_points(local, start, as_of)
    if not daily:
        raise ValueError("没有可用于趋势图的诸城生猪日价")
    local_latest = daily[-1]
    price = local_latest["value"]
    local_7d = _point_before(daily, as_of - timedelta(days=7))
    local_30d = _point_before(daily, as_of - timedelta(days=30))
    local_1y = _point_before(daily, start)
    pct_7d = _pct(price, local_7d["value"] if local_7d else None)
    pct_30d = _pct(price, local_30d["value"] if local_30d else None)
    pct_1y = _pct(price, local_1y["value"] if local_1y else None)
    local_low_point = min(daily, key=lambda p: p["value"])
    local_high_point = max(daily, key=lambda p: p["value"])
    local_low, local_high = local_low_point["value"], local_high_point["value"]

    hog_weekly = _weekly_points(weeks_all, "hog_price", start, as_of)
    piglet_weekly = _weekly_points(weeks_all, "piglet_price", start, as_of)
    cattle_weekly = _weekly_points(weeks_all, "live_cattle_price", start, as_of)
    if not hog_weekly or not cattle_weekly:
        raise ValueError("没有可用于趋势图的山东周报价格")
    hog_latest = hog_weekly[-1]
    piglet_latest = piglet_weekly[-1]
    cattle_latest = cattle_weekly[-1]
    hog_low_point = min(hog_weekly, key=lambda p: p["value"])
    hog_high_point = max(hog_weekly, key=lambda p: p["value"])
    piglet_low_point = min(piglet_weekly, key=lambda p: p["value"])
    cattle_low_point = min(cattle_weekly, key=lambda p: p["value"])
    cattle_high_point = max(cattle_weekly, key=lambda p: p["value"])
    hog_4w = _pct(hog_latest["value"], hog_weekly[-5]["value"] if len(hog_weekly) >= 5 else None)
    piglet_4w = _pct(piglet_latest["value"], piglet_weekly[-5]["value"] if len(piglet_weekly) >= 5 else None)
    cattle_4w = _pct(cattle_latest["value"], cattle_weekly[-5]["value"] if len(cattle_weekly) >= 5 else None)
    cattle_rises = _trailing_rises(cattle_weekly)
    hog_rises = _trailing_rises(hog_weekly)
    piglet_above_low = _pct(piglet_latest["value"], piglet_low_point["value"])
    hog_above_low = _pct(hog_latest["value"], hog_low_point["value"])

    official = local.get("official_series") or {}
    stock_series = sorted(official.get("stock") or [], key=lambda x: str(x.get("as_of_date") or ""))
    sow_series = sorted(official.get("sow") or [], key=lambda x: str(x.get("as_of_date") or ""))
    cost_series = sorted(official.get("cost") or [], key=lambda x: str(x.get("as_of_date") or ""))
    stock = stock_series[-1] if stock_series else {}
    sow = sow_series[-1] if sow_series else {}
    cost = cost_series[-1] if cost_series else {}
    prior_stock = [float(x["value"]) for x in stock_series[-4:-1] if _num(x.get("value")) is not None]
    stock_mean = mean(prior_stock) if prior_stock else None
    stock_value = _num(stock.get("value"))
    sow_value = _num(sow.get("value"))
    sow_mom = _num(sow.get("mom_pct"))
    if sow_mom is None and len(sow_series) >= 2:
        previous_sow = _num(sow_series[-2].get("value"))
        sow_mom = _pct(sow_value, previous_sow)
    sow_prev_mom = _num(sow_series[-2].get("mom_pct")) if len(sow_series) >= 2 else None
    cost_low = _num(cost.get("low")) or _num(cost.get("value"))
    cost_high = _num(cost.get("high")) or _num(cost.get("value"))
    cost_date = cost.get("published_at") or cost.get("as_of_date") or ""

    national_series = sorted(
        ctx.get("national", {}).get("series") or [],
        key=lambda x: str(x.get("period_end") or x.get("quarter") or ""),
    )
    national = national_series[-1] if national_series else {}
    national_value = _num(national.get("value"))
    national_mom = _num(national.get("mom_pct"))
    national_yoy = _num(national.get("yoy_pct"))
    national_neg_streak = _trailing_negative_quarters(national_series)
    national_q = national.get("quarter") or "—"
    national_date = national.get("published_at") or ""

    province_record = latest_week or {}
    week_no = province_record.get("week")
    weekly_date = province_record.get("published_at") or hog_latest["date"]
    hog_yoy = _num(province_record.get("hog_yoy_pct"))
    hog_wow = _num(province_record.get("hog_wow_pct"))
    piglet_yoy = _num(province_record.get("piglet_yoy_pct"))
    piglet_wow = _num(province_record.get("piglet_wow_pct"))
    cattle_yoy = _num(province_record.get("live_cattle_yoy_pct"))
    cattle_wow = _num(province_record.get("live_cattle_wow_pct"))
    cattle_breakeven = _num(province_record.get("live_cattle_breakeven_low")) or _num(
        province_record.get("live_cattle_breakeven_high")
    )
    pig_grain_weekly = _num(province_record.get("pig_grain_ratio"))
    pig_grain_local = _num((local.get("zhuwang_daily") or [{}])[-1].get("pig_grain_ratio"))
    loss_note = str(province_record.get("hog_profit_loss_note") or "")

    low_cost_gap = (cost_low - price) if cost_low is not None else None
    stock_gap_pct = _pct(stock_value, stock_mean)
    sow_direction = "回落" if sow_mom is not None and sow_mom < 0 else "回升"
    price_direction = "低于" if cost_low is not None and price < cost_low else "高于"
    price_is_low = cost_low is not None and price < cost_low
    stock_is_high = stock_value is not None and stock_mean is not None and stock_value > stock_mean
    cattle_is_high = cattle_breakeven is not None and cattle_latest["value"] >= cattle_breakeven

    # --- hero -----------------------------------------------------------
    hero_facts = [
        {
            "label": "诸城生猪出栏价",
            "value": _fmt(price, 2),
            "unit": "元/公斤",
            "note": f"{price_direction}本地成本区间 {_fmt(cost_low, 2)}–{_fmt(cost_high, 2)} 元/公斤",
            "tag": f"中国养猪网 · {local_latest['date']}",
            "tone": "down" if price_is_low else "up",
            "href": "#trend",
        },
        {
            "label": "山东活牛均价",
            "value": _fmt(cattle_latest["value"], 2),
            "unit": "元/公斤",
            "note": f"同比 {_fmt_pct(cattle_yoy, 2)} · 连续 {cattle_rises} 期周报上涨",
            "tag": f"山东省级代理 · {cattle_latest['date']}",
            "tone": "up" if cattle_is_high else "neutral",
            "href": "#trend",
        },
        {
            "label": "诸城能繁母猪",
            "value": _fmt(sow_value, 1),
            "unit": "万头",
            "note": f"环比 {_fmt_pct(sow_mom)}，前值 {_fmt_pct(sow_prev_mom)} · 单月{sow_direction}",
            "tag": f"诸城本地 · {sow.get('as_of_date') or '—'}",
            "tone": "warn",
            "href": "#outlook",
        },
    ]
    summary_prefix = (
        f"截至 {as_of_text}：诸城生猪出栏价 {_fmt(price, 2)} 元/公斤，"
        f"{price_direction}本地综合成本区间 {_fmt(cost_low, 2)}–{_fmt(cost_high, 2)} 元/公斤；"
        f"山东活牛均价 {_fmt(cattle_latest['value'], 2)} 元/公斤，同比 {_fmt_pct(cattle_yoy, 2)}。"
    )

    # --- chart ----------------------------------------------------------
    local_source_url = (local.get("zhuwang_daily") or [{}])[-1].get("source_url") or ""
    web_sources = [
        {
            "title": latest_article.get("title") if latest_article else "",
            "issuer": "山东省畜牧兽医局网站",
            "date": latest_article.get("published_at") if latest_article else "",
            "url": latest_article.get("url") if latest_article else "",
            "used_for": "诸城存栏、能繁母猪、官方后市研判",
        },
        {
            "title": province_record.get("title") or "第51周山东省畜产品市场行情分析",
            "issuer": "山东省畜牧兽医局",
            "date": weekly_date,
            "url": province_record.get("url") or "",
            "used_for": "山东生猪、仔猪、活牛周价与盈亏参考",
        },
        {
            "title": "诸城生猪价格（外三元）日度公开报价",
            "issuer": "中国养猪网",
            "date": local_latest["date"],
            "url": local_source_url,
            "used_for": "诸城本地日价、猪粮比",
        },
        {
            "title": cost.get("title") or "诸城市2026年上半年生猪生产形势分析",
            "issuer": "山东省畜牧兽医局网站",
            "date": cost_date,
            "url": cost.get("url") or "",
            "used_for": "本地综合成本区间",
        },
        {
            "title": national.get("title") or "全国能繁母猪存栏",
            "issuer": "农业农村部",
            "date": national_date,
            "url": national.get("url") or "",
            "used_for": "全国能繁母猪季度背景",
        },
    ]

    hog_series = {
        "id": "hog",
        "label": "生猪",
        "eyebrow": "HOG · LOCAL DAILY + PROVINCE WEEKLY",
        "title": "诸城生猪出栏价",
        "unit": "元/公斤",
        "range_label": f"近一年 · {start.year}.{start.month:02d}–{as_of.year}.{as_of.month:02d}",
        "lines": [
            {
                "id": "zhucheng_hog",
                "label": "诸城本地 · 日价",
                "period": "日",
                "style": "solid",
                "tone": "forest",
                "points": daily,
                "latest": local_latest,
                "source": "中国养猪网 · " + local_latest["date"],
            },
            {
                "id": "shandong_hog",
                "label": "山东周报 · 生猪",
                "period": "周",
                "style": "dashed",
                "tone": "gold",
                "points": hog_weekly,
                "latest": hog_latest,
                "source": f"山东省畜牧兽医局 · {weekly_date}",
            },
        ],
        "band": {
            "label": "本地综合成本区间",
            "low": cost_low,
            "high": cost_high,
            "date": cost_date,
            "note": "最新公布的官方口径，非实时成本",
        },
        "reference_lines": [],
        "stats": [
            _stat("本地最新价", _fmt(price, 2), "元/公斤", f"较 7 日前 {_fmt_pct(pct_7d)} · {_short_date(local_latest['date'])}"),
            _stat("山东周报", _fmt(hog_latest["value"], 2), "元/公斤", f"周环比 {_fmt_pct(hog_wow, 2)} · 同比 {_fmt_pct(hog_yoy, 2)}"),
            _stat("近一年区间", f"{_fmt(local_low, 2)}–{_fmt(local_high, 2)}", "元/公斤", f"一年涨跌 {_fmt_pct(pct_1y)}"),
        ],
        "reading": (
            f"本地价 {_fmt(price, 2)} 元/公斤，较一年前 {_fmt_pct(pct_1y)}、较 30 日前 {_fmt_pct(pct_30d)}；"
            f"山东周报 {_fmt(hog_latest['value'], 2)} 元/公斤，同比 {_fmt_pct(hog_yoy, 2)}，距近一年高点 {_fmt(hog_high_point['value'], 2)}。"
        ),
        "notes": [
            "实线：中国养猪网诸城本地日度公开报价（非官方统计）；虚线：山东省畜牧兽医局周报省级均价（非诸城单点）。两者口径不同，不可混为同一个价格。",
            f"成本区间来自 {cost_date} 的官方分析，是截至制作时最新公布的本地口径，不是实时成本；请结合自家核算使用。",
        ],
    }

    cattle_refs: list[dict[str, Any]] = []
    if cattle_breakeven is not None:
        cattle_refs.append({
            "label": "周报盈亏平衡参考",
            "value": cattle_breakeven,
            "note": "山东省畜牧兽医局第51周周报",
        })
    cattle_series = {
        "id": "cattle",
        "label": "活牛",
        "eyebrow": "LIVE CATTLE · PROVINCE WEEKLY",
        "title": "山东活牛均价",
        "unit": "元/公斤",
        "range_label": f"近一年 · {start.year}.{start.month:02d}–{as_of.year}.{as_of.month:02d}",
        "lines": [
            {
                "id": "shandong_cattle",
                "label": "山东省级 · 活牛",
                "period": "周",
                "style": "solid",
                "tone": "forest",
                "points": cattle_weekly,
                "latest": cattle_latest,
                "source": f"山东省畜牧兽医局 · {weekly_date}",
            },
        ],
        "band": None,
        "reference_lines": cattle_refs,
        "stats": [
            _stat("山东最新", _fmt(cattle_latest["value"], 2), "元/公斤", f"周环比 {_fmt_pct(cattle_wow, 2)} · {_short_date(cattle_latest['date'])}"),
            _stat("近 4 周", _fmt_pct(cattle_4w), "", f"从 {_fmt(cattle_weekly[-5]['value'], 2) if len(cattle_weekly) >= 5 else '—'} 升至 {_fmt(cattle_latest['value'], 2)}"),
            _stat("同比 / 连涨", _fmt_pct(cattle_yoy, 2), "", f"连续 {cattle_rises} 期周报上涨 · 近一年最高"),
        ],
        "reading": (
            f"山东活牛 {_fmt(cattle_latest['value'], 2)} 元/公斤，较四周前 {_fmt_pct(cattle_4w)}，同比 {_fmt_pct(cattle_yoy, 2)}；"
            f"近一年区间 {_fmt(cattle_low_point['value'], 2)}–{_fmt(cattle_high_point['value'], 2)}，最新即最高。"
        ),
        "notes": [
            "仅有山东省级周报数据，不是诸城单点成交价。诸城单点活牛价缺失，不能把省均价当作本地实际价格。",
            "周报盈亏平衡参考约 27.0 元/公斤；实际成本因场而异。母牛占比字段未录入，不用价格代替本地母牛数据。",
        ],
    }
    if cattle_breakeven is not None:
        cattle_refs[0]["label"] = f"周报盈亏平衡 {_fmt(cattle_breakeven, 2)}"

    # --- outlook --------------------------------------------------------
    hog_up_conditions = (
        f"转强确认：山东周报猪价连续数周回升（最新 {_fmt(hog_latest['value'], 2)} 元/公斤，周环比 {_fmt_pct(hog_wow, 2)}）；"
        f"诸城能繁母猪环比连续为负（最新 {_fmt(sow_value, 1)} 万头，{_fmt_pct(sow_mom)}，前值 {_fmt_pct(sow_prev_mom)}）；"
        f"仔猪价持续回升（最新 {_fmt(piglet_latest['value'], 2)} 元/公斤，仅比 52 周低点 {_fmt(piglet_low_point['value'], 2)} 高 {_fmt(piglet_above_low, 1)}%）。"
    )
    hog_down_risk = (
        f"下行风险：节后消费回落，或本地价跌破近一年低点 {_fmt(local_low, 2)} 元/公斤、"
        f"山东周报跌破 {_fmt(hog_low_point['value'], 2)} 元/公斤，低位弱势可能延长；"
        f"存栏 {_fmt(stock_value, 1)} 万头仍高于此前三次均值 {_fmt(stock_mean, 2)} 万头。"
    )
    hog_medium = (
        f"中期背景：农业农村部数据显示，全国能繁母猪 {national_q} 为 {_fmt(national_value, 0)} 万头，"
        f"环比 {_fmt_pct(national_mom)}、同比 {_fmt_pct(national_yoy)}"
        + (f"，已连续 {national_neg_streak} 个季度环比下降" if national_neg_streak else "")
        + "。产能去化对远月供给是边际利好，但传导有时滞；诸城本地能繁母猪仅单月环比转负，尚需连续确认。"
    )
    if price_is_low and stock_is_high:
        hog_title = "低位震荡，反弹未确认"
        hog_lead = "基准判断：未来 4–8 周，本地猪价更可能在成本线下方低位反复；节前备货可能带来阶段性反弹，但供给偏宽、持续上涨的证据不足。"
    elif price_is_low:
        hog_title = "成本线下修复，等确认"
        hog_lead = "基准判断：价格仍在成本线下方，短期以修复为主；只有供给端继续收缩、周报价格连续走强，才提高向上判断的分量。"
    elif cost_high is not None and price <= cost_high:
        hog_title = "成本线附近震荡"
        hog_lead = "基准判断：价格回到成本线附近后，短期更可能震荡；关键是能繁母猪和仔猪价格能否继续给出同向信号。"
    else:
        hog_title = "价格修复，关注供给回升"
        hog_lead = "基准判断：价格已在成本线上方，利润改善可能带动补栏和供给回升；重点观察后续周价能否守住成本线。"
    hog_card = {
        "id": "hog",
        "tag": "生猪",
        "horizon": "短期 · 未来 4–8 周",
        "title": hog_title,
        "lead": hog_lead,
        "evidence": [
            {
                "text": (
                    f"本地出栏价 {_fmt(price, 2)} 元/公斤（{local_latest['date']}），较 7 日前 {_fmt_pct(pct_7d)}、"
                    f"较 30 日前 {_fmt_pct(pct_30d)}；{price_direction}最新公布的本地成本区间 "
                    f"{_fmt(cost_low, 2)}–{_fmt(cost_high, 2)} 元/公斤。"
                ),
                "source": f"中国养猪网 · {local_latest['date']}；山东省畜牧兽医局 · {cost_date}",
            },
            {
                "text": (
                    f"山东周报第 {week_no if week_no is not None else '—'} 周生猪价 {_fmt(hog_latest['value'], 2)} 元/公斤，"
                    f"周环比 {_fmt_pct(hog_wow, 2)}、同比 {_fmt_pct(hog_yoy, 2)}；仔猪价 {_fmt(piglet_latest['value'], 2)} 元/公斤，"
                    f"较 52 周低点 {_fmt(piglet_low_point['value'], 2)} 高 {_fmt(piglet_above_low, 1)}%；猪粮比 {_fmt(pig_grain_weekly, 2)}。"
                ),
                "source": f"山东省畜牧兽医局 · {weekly_date}",
            },
            {
                "text": (
                    f"诸城生猪存栏 {_fmt(stock_value, 1)} 万头（{stock.get('as_of_date') or '—'}），"
                    f"较此前三次均值 {_fmt(stock_mean, 2)} 万头高 {_fmt(stock_gap_pct, 1)}%；能繁母猪 {_fmt(sow_value, 1)} 万头，"
                    f"环比 {_fmt_pct(sow_mom)}（前值 {_fmt_pct(sow_prev_mom)}）。"
                ),
                "source": f"山东省畜牧兽医局网站 · {sow.get('as_of_date') or '—'}",
            },
        ],
        "conditions": [
            {"kind": "up", "label": "转强要看到什么", "text": hog_up_conditions},
            {"kind": "down", "label": "下行的风险", "text": hog_down_risk},
        ],
        "medium": hog_medium,
    }

    cattle_lead = (
        f"基准判断：山东活牛最新 {_fmt(cattle_latest['value'], 2)} 元/公斤，周环比 {_fmt_pct(cattle_wow, 2)}、"
        f"同比 {_fmt_pct(cattle_yoy, 2)}，连续 {cattle_rises} 期周报上涨，短期价格动能偏强；"
        "但这是省级均价，不是诸城单点，且本地母牛与单点价格数据仍缺，不能把价格强势直接当成补栏依据。"
    )
    cattle_card = {
        "id": "cattle",
        "tag": "活牛",
        "horizon": "短期 · 未来 4–8 周",
        "title": "高位偏强，但不构成扩栏依据" if cattle_is_high else "价格偏弱，谨慎经营",
        "lead": cattle_lead,
        "evidence": [
            {
                "text": (
                    f"山东活牛 {_fmt(cattle_latest['value'], 2)} 元/公斤（{cattle_latest['date']}），"
                    f"周环比 {_fmt_pct(cattle_wow, 2)}、同比 {_fmt_pct(cattle_yoy, 2)}，连续 {cattle_rises} 期周报上涨。"
                ),
                "source": f"山东省畜牧兽医局 · {weekly_date}",
            },
            {
                "text": (
                    f"近一年周报区间 {_fmt(cattle_low_point['value'], 2)}–{_fmt(cattle_high_point['value'], 2)} 元/公斤，"
                    f"最新值就是区间最高；周报参考盈亏平衡 {_fmt(cattle_breakeven, 2)} 元/公斤。"
                ),
                "source": f"山东省畜牧兽医局 · {weekly_date}",
            },
            {
                "text": (
                    "诸城单点活牛价缺失，能繁母猪/母牛占比的人工字段未录入；不能用山东省级价格替代本地单点价格，"
                    "也不能用价格代替本地产能数据。"
                ),
                "source": f"诸城本地 · 待补（数据截至 {as_of_text}）",
            },
        ],
        "conditions": [
            {
                "kind": "up",
                "label": "高位延续的条件",
                "text": f"山东周报活牛价继续上涨或维持高位，且不跌破周报盈亏平衡参考 {_fmt(cattle_breakeven, 2)} 元/公斤。",
            },
            {
                "kind": "down",
                "label": "需要警惕的回落",
                "text": "若周报由涨转跌、跌破盈亏平衡线，或本地实际成交走弱，应重新评估；本地价格与母牛数据缺失本身也是风险。",
            },
        ],
        "medium": "补栏前先补齐本地数据：诸城单点活牛价、母牛存栏占比、当地实际养殖成本。只看省级价格上升，不足以确认本地扩栏有利。",
    }
    summary = (
        summary_prefix
        + f"本页基准判断：猪端「{hog_card['title']}」，牛端「{cattle_card['title']}」。"
    )

    outlook = {
        "lead": (
            "把事实和情景分开看：以下“基准判断”是本页根据最新公开资料写出的条件情景，不是价格保证。"
            "卡内的确认条件或风险条件一旦变化，观点也应调整。"
        ),
        "quote": (
            {
                "text": quote_text,
                "label": "最新官方文章的后市原文",
                "source": f"山东省畜牧兽医局网站 · {latest_article.get('title')} · {latest_article.get('published_at')}",
                "url": latest_article.get("url"),
            }
            if quote_text and latest_article
            else None
        ),
        "cards": [hog_card, cattle_card],
        "caveat": (
            "这是条件情景，不是确定性预测：没有目标价，也没有概率承诺。"
            "价格还会受疫病、政策、饲料、消费、天气等影响，实际可能明显偏离。"
        ),
    }

    # --- advice ---------------------------------------------------------
    confirmations = (
        "能繁母猪连续两次环比下降、仔猪价格持续回升、山东周报猪价稳定回到成本线之上"
    )
    advice = [
        {
            "audience": "生猪 · 出栏",
            "title": "有序出栏，不压栏赌涨",
            "text": (
                f"本地出栏价 {_fmt(price, 2)} 元/公斤，{price_direction}最新公布的综合成本区间 "
                f"{_fmt(cost_low, 2)}–{_fmt(cost_high, 2)}（{cost_date}）。达到出栏体重的猪按计划分批出栏，"
                "避免集中抛售，也避免二次育肥赌价。"
            ),
        },
        {
            "audience": "生猪 · 补栏",
            "title": "先等三个确认，再谈扩大补栏",
            "text": (
                f"{confirmations}，三条未同时出现前，只做现金流允许的必要补栏。"
                f"当前山东周报生猪 {_fmt(hog_latest['value'], 2)} 元/公斤，较近一年低点 "
                f"{_fmt(hog_low_point['value'], 2)} 仅高 {_fmt(hog_above_low, 1)}%。"
            ),
        },
        {
            "audience": "活牛 · 经营",
            "title": "高位分批兑现，不把省价当补栏依据",
            "text": (
                f"山东活牛 {_fmt(cattle_latest['value'], 2)} 元/公斤，处近一年高位（连续 {cattle_rises} 期周报上涨）。"
                "有存栏的可分体重、按订单锁定利润；补栏前先补齐诸城单点价格和母牛占比，不能仅凭当前高价扩栏。"
            ),
        },
        {
            "audience": "成本 · 风控",
            "title": "用自己的完全成本，而不是平均成本",
            "text": (
                f"官方成本区间 {_fmt(cost_low, 2)}–{_fmt(cost_high, 2)} 元/公斤是 {cost_date} 的公布值，不是实时成本。"
                "用自家饲料、仔猪或母猪折旧、人工与成活率重新核算保本线；同时关注现金流和疫病防控。"
            ),
        },
    ]

    return {
        "schema_version": "1.0",
        "generated_at": dashboard.get("generated_at"),
        "as_of_date": as_of_text,
        "as_of_label": _cn_date(as_of_text),
        "generated_label": str(dashboard.get("generated_at") or "")[:16].replace("T", " "),
        "meta": {
            "title": "诸城牛猪价格趋势与前瞻",
            "version": "1.0.0",
            "repo_url": (dashboard.get("meta") or {}).get("repo_url"),
            "method": "公开与官方数据 → 趋势统计 → 条件情景（静态模板，无 AI 预测）",
        },
        "hero": {
            "summary": summary,
            "facts": hero_facts,
        },
        "chart": {
            "default": "hog",
            "tabs": [
                {"id": "hog", "label": "生猪", "caption": "诸城日价 × 山东周报"},
                {"id": "cattle", "label": "活牛", "caption": "山东省级周报"},
            ],
            "series": {"hog": hog_series, "cattle": cattle_series},
        },
        "outlook": outlook,
        "advice": advice,
        "sources": web_sources,
        "notes": [
            "图表只画已经公布的数据；省级周报是山东全省平均，不能当成诸城单点成交价。",
            "本地日价来自公开市场报价，不是官方统计；本地综合成本区间取最新公布值，可能滞后于现实。",
            "“未来走向”是本页基于当前资料生成的条件情景，不是 AI 预测；官方后市原文单独引用并标注来源。",
            "活牛目前只有山东省级周报价格，诸城单点牛价和母牛占比缺失；价格高不等于本地补栏有利。",
        ],
        "disclaimer": (
            "本页是基于公开信息的价格趋势、条件情景与一般经营提示，不构成投资、交易或生产决策建议。"
            "不保证任何价格方向或幅度；请结合自身成本、现金流与风险承受能力独立判断。"
        ),
    }
