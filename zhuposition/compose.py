from __future__ import annotations

import re
from typing import Any

from .paths import source_by_id
from .signals import evaluate_cow, evaluate_pig, source_tag
from .timeutil import age_days, parse_date, weekday_cn


def strip_num(value: float | int | None, digits: int = 2) -> str:
    if value is None:
        return "—"
    text = f"{float(value):.{digits}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def money(value: float | int | None) -> str:
    if value is None:
        return "—"
    return f"{float(value):.2f}"


def pct1(value: float | int | None, plus: bool = True) -> str:
    if value is None:
        return "—"
    return f"{float(value):+.1f}%" if plus else f"{float(value):.1f}%"


def pct2(value: float | int | None, plus: bool = True) -> str:
    if value is None:
        return "—"
    return f"{float(value):+.2f}%" if plus else f"{float(value):.2f}%"


def tags_in(text: str) -> list[str]:
    return re.findall(r"\[[^\]]+\]", text)


def _obs_tag(obs: dict[str, Any], sources: dict[str, Any]) -> str:
    sid = obs.get("source_id") or "SD_XM_ZHUCHENG_ANALYSIS"
    return source_tag(sid, obs.get("published_at") or obs.get("as_of_date"), sources)


def _obs_date(obs: dict[str, Any]) -> str | None:
    return obs.get("published_at") or obs.get("as_of_date")


def _local_latest(
    local: dict[str, Any], kind: str, as_of: str, source_id: str = "SD_XM_ZHUCHENG_ANALYSIS"
) -> dict[str, Any] | None:
    items = []
    for x in local.get("official_series", {}).get(kind, []):
        if x.get("source_id") != source_id:
            continue
        pub = parse_date(x.get("published_at") or x.get("as_of_date"))
        if pub is not None and pub <= parse_date(as_of):
            items.append(x)
    items.sort(key=lambda x: (x.get("published_at") or "", x.get("as_of_date") or ""))
    return items[-1] if items else None


def _a_short(a: dict[str, Any], sources: dict[str, Any]) -> str:
    latest = a.get("latest")
    if not latest or not a.get("evaluable") or a.get("mode") == "unavailable":
        return f"产能方向{a.get('state', '数据不足')} {missing_tag_or(a.get('source_tags'))}"
    val = strip_num(latest.get("value"))
    mom = pct1(a.get("latest_mom_pct"))
    tag = _obs_tag(latest, sources)
    if a.get("mode") == "national_proxy":
        return f"{a.get('fallback_warning')}：全国能繁母猪 {val} 万头、环比 {mom} {tag}"
    return f"诸城能繁母猪 {val} 万头、环比 {mom} {tag}"


def missing_tag_or(tags: list[str] | None) -> str:
    return tags[0] if tags else "[诸城本地·待补]"


def _c_short(c: dict[str, Any], sources: dict[str, Any]) -> str:
    if not c.get("evaluable"):
        return f"出栏压力{c.get('state', '数据不足')}（{c.get('why', '数据缺失')}）{missing_tag_or(c.get('source_tags'))}"
    price = c.get("price") or {}
    cost = c.get("cost") or {}
    stock = c.get("stock") or {}
    pv = c.get("price_vs_cost") or {}
    ptag = source_tag(c.get("price_source_id") or "ZHUWANG_ZHUCENG", price.get("as_of_date"), sources)
    ctag = source_tag("SD_XM_ZHUCHENG_ANALYSIS", cost.get("published_at"), sources)
    stag = source_tag("SD_XM_ZHUCHENG_ANALYSIS", stock.get("published_at"), sources)
    low, high = cost.get("low", cost.get("value")), cost.get("high", cost.get("value"))
    if pv.get("below_cost"):
        cmp_word = "低于"
    elif pv.get("above_cost"):
        cmp_word = "高于"
    else:
        cmp_word = "处于"
    cost_word = "本地综合成本"
    mean = c.get("recent_stock_mean")
    mc = c.get("mean_comparison") or {}
    stock_cmp = "高于" if mc.get("above_mean") else ("低于" if mc.get("below_mean") else "处于")
    return (
        f"出栏均价 {money(price.get('value'))} 元/公斤 {ptag} {cmp_word}{cost_word} "
        f"{money(low)}–{money(high)} 元/公斤 {ctag}；存栏 {strip_num(stock.get('value'))} 万头"
        f"{stock_cmp}近期均值 {strip_num(mean)} 万头 {stag}"
    )


def _b_short(b: dict[str, Any], sources: dict[str, Any]) -> str:
    tag = missing_tag_or(b.get("source_tags"))
    if b.get("mode") == "local" and b.get("state_key") == "local_weak":
        phrase = (b.get("local_check") or {}).get("phrase_found") or "补栏意愿低迷"
        return f"最新诸城专项分析明确出现“{phrase}” {tag}"
    if b.get("mode") == "province" and b.get("state_key") == "province_bottom":
        return f"山东省级代理仔猪价连续2周不创新低 {tag}"
    return f"补栏意愿{b.get('state', '数据不足')} {tag}"


def _ratio_short(ratio: dict[str, Any], sources: dict[str, Any]) -> str:
    tag = missing_tag_or(ratio.get("source_tags"))
    if ratio.get("evaluable"):
        state = "已从深度亏损区回升" if ratio.get("recovered") else "未满足回升确认"
        return f"诸城猪粮比 {float(ratio.get('value', 0)):.2f}，{state} {tag}"
    return f"猪粮比数据不足 {tag}"


def _pig_summary(pig: dict[str, Any], sources: dict[str, Any]) -> str:
    a = pig["signals"]["A"]
    b = pig["signals"]["B"]
    c = pig["signals"]["C"]
    ratio = pig["ratio"]
    a_short = _a_short(a, sources)
    c_short = _c_short(c, sources)
    pid = pig.get("rule_id")
    if pid in {"P-EXIT-PRESS", "P-EXIT-IMPROVE"}:
        return f"猪：{a_short}；{c_short}；{pig.get('output')}：{pig.get('one_liner')}。"
    if pid == "P-HOLD":
        return f"猪：{a_short}；{_b_short(b, sources)}；{pig.get('output')}：{pig.get('one_liner')}。"
    if pid == "P-RESTOCK":
        return (
            f"猪：{a_short}；{_b_short(b, sources)}；{_ratio_short(ratio, sources)}；"
            f"{pig.get('output')}：{pig.get('one_liner')}。"
        )
    # Pause path: show the evaluated states, then the precise missing/conflict reason.
    reason = pig.get("rule_reason") or pig.get("condition_text") or ""
    parts = [a_short, _c_short(c, sources)]
    if b.get("evaluable") or b.get("mode") == "local":
        parts.append(_b_short(b, sources))
    parts.append(_ratio_short(ratio, sources))
    missing = pig.get("missing_items") or []
    if missing:
        reason = (reason + " " if reason else "") + "缺口：" + "、".join(missing)
    return f"猪：{'；'.join(parts)}；{reason}；{pig.get('output')}。"


def _manual_tag(cow: dict[str, Any], sources: dict[str, Any]) -> str:
    manual = cow.get("manual") or {}
    if manual.get("valid") and manual.get("history"):
        rec = manual["history"][-1]
        date_str = rec.get("recorded_at") or manual.get("updated_at") or (
            (manual.get("effective_month") or "") + "-01"
        )
        parsed = parse_date(date_str)
        return source_tag("MANUAL_COW_RATIO", parsed.isoformat() if parsed else date_str, sources)
    return "[诸城本地·待补]"


def _cow_summary(cow: dict[str, Any], sources: dict[str, Any]) -> str:
    manual = cow.get("manual") or {}
    mt = _manual_tag(cow, sources)
    if manual.get("valid"):
        manual_text = (
            f"母牛占比手动字段为“{manual.get('label')}”"
            f"（{manual.get('effective_month')}，偏高连续 {manual.get('streak_months', 0)} 个月） {mt}"
        )
    else:
        manual_text = f"母牛占比手动字段未录入 {mt}"
    price = cow.get("price") or {}
    if price.get("evaluable"):
        yoy = price.get("yoy_pct")
        zone = {
            "high": "处于盈利区",
            "low": "处于亏损/微利区",
            "mid": "处于盈亏平衡附近",
        }.get(price.get("calibration_code"), "价格仅作辅助")  # type: ignore[arg-type]
        yoy_text = f"、同比 {pct2(yoy)}" if yoy is not None else ""
        proxy = (
            "（牛价为山东省级代理，非诸城单点；省级替代，本地数据待补）"
            if price.get("is_province_proxy")
            else ""
        )
        price_text = (
            f"山东活牛均价 {money(price.get('value'))} 元/公斤{yoy_text} "
            f"{price.get('source_tag')} {zone}{proxy}"
        )
    else:
        price_text = f"山东省级活牛价缺失或过期 [诸城本地·待补]"
    verdict = cow.get("output") or ""
    return (
        f"牛：{manual_text}；{price_text}；结论：{verdict} {mt}；"
        f"{cow.get('core_signal_note')}。"
    )


def _top_a(a: dict[str, Any], sources: dict[str, Any]) -> dict[str, Any]:
    state = a.get("state") or "数据不足"
    tone = a.get("tone") or "yellow"
    latest = a.get("latest") or {}
    tag = _obs_tag(latest, sources) if latest else "[诸城本地·待补]"
    if a.get("evaluable") and a.get("mode") == "local":
        val = strip_num(latest.get("value"))
        mom = pct1(a.get("latest_mom_pct"))
        if a.get("state_key") == "none":
            hist = a.get("history") or []
            prev_obs = hist[-2] if len(hist) >= 2 else None
            prev = pct1(a.get("prev_mom_pct"))
            prev_tag = _obs_tag(prev_obs, sources) if prev_obs else ""
            text = (
                f"诸城能繁母猪 {val} 万头、环比 {mom} {tag}；前值 {prev} {prev_tag}，"
                "未形成“连续两次降幅扩大”，也未转正或收窄 → 未确认。"
            )
        else:
            text = f"诸城能繁母猪 {val} 万头、环比 {mom} {tag} → {state}。"
    elif a.get("evaluable") and a.get("mode") == "national_proxy":
        text = (
            f"全国能繁母猪 {strip_num(latest.get('value'))} 万头、环比 "
            f"{pct1(a.get('latest_mom_pct'))} {tag} → {state}。"
            f"{a.get('fallback_warning')}。"
        )
    else:
        text = f"产能方向数据不足：{a.get('why', '本地与全国代理均不可评估')} [诸城本地·待补]。"
    nat = a.get("national_reference")
    reference_text = ""
    if a.get("evaluable") and a.get("mode") == "local" and nat and nat.get("evaluable") and nat.get("latest"):
        nl = nat["latest"]
        reference_text = (
            f"全国参考：{nl.get('quarter', '最新季度')} 能繁母猪 {strip_num(nl.get('value'))} 万头、"
            f"环比 {pct1(nat.get('latest_mom_pct'))} {nat.get('source_tags', [''])[0]} → {nat.get('state')}；"
            "本地数据有效，未启用全国代理。"
        )
    return {
        "key": "pig_capacity",
        "index": "01",
        "label": "猪·产能方向",
        "state": state,
        "tone": tone,
        "text": text,
        "reference_text": reference_text,
        "source_tags": tags_in(text + " " + reference_text) or [tag],
        "rule_refs": [a.get("rule_id")] if a.get("rule_id") else [],
        "rule_note": "月度 · 以诸城能繁母猪环比为第一依据",
    }


def _top_c(c: dict[str, Any], sources: dict[str, Any]) -> dict[str, Any]:
    state = c.get("state") or "数据不足"
    tone = c.get("tone") or "yellow"
    if not c.get("evaluable"):
        text = f"出栏压力数据不足：{c.get('why', '本地数据缺失')} [诸城本地·待补]。"
    else:
        text = _c_short(c, sources) + f" → {state}。"
    return {
        "key": "pig_pressure",
        "index": "02",
        "label": "猪·出栏压力",
        "state": state,
        "tone": tone,
        "text": text,
        "reference_text": "",
        "source_tags": tags_in(text) or [missing_tag_or(c.get("source_tags"))],
        "rule_refs": [c.get("rule_id")] if c.get("rule_id") else [],
        "rule_note": "周度 / 日价滚动 · 诸城出栏均价 vs 诸城综合成本 + 存栏 vs 近期均值",
    }


def _top_pig(pig: dict[str, Any], sources: dict[str, Any], pig_summary: str) -> dict[str, Any]:
    text = pig_summary[2:] if pig_summary.startswith("猪：") else pig_summary
    source_tags = tags_in(text)
    # A pause without evaluable source tags still needs an explicit source label.
    if not source_tags:
        source_tags = ["[诸城本地·待补]"]
    rule_note = f"命中规则 {pig.get('rule_id')} · {pig.get('condition_text')}"
    if pig.get("pause_trigger") and pig.get("rule_reason"):
        rule_note += f" · {pig.get('rule_reason')}"
    return {
        "key": "pig_overall",
        "index": "03",
        "label": "猪·综合建议",
        "state": pig.get("output") or "暂停操作",
        "tone": pig.get("tone") or "yellow",
        "text": text,
        "reference_text": "",
        "source_tags": source_tags,
        "rule_refs": [pig.get("rule_id")] if pig.get("rule_id") else [],
        "rule_note": rule_note,
    }


def _top_cow(cow: dict[str, Any], sources: dict[str, Any], cow_summary: str) -> dict[str, Any]:
    text = cow_summary[2:] if cow_summary.startswith("牛：") else cow_summary
    return {
        "key": "cow_overall",
        "index": "04",
        "label": "牛·综合建议",
        "state": cow.get("output") or "暂停操作 / 母牛信号缺失",
        "tone": cow.get("tone") or "red",
        "text": text,
        "reference_text": "",
        "source_tags": tags_in(text) or ["[诸城本地·待补]"],
        "rule_refs": [cow.get("rule_id")] if cow.get("rule_id") else [],
        "rule_note": (
            "低频 · 手动母牛占比为主，价格仅辅助 · "
            f"连续偏高 ≥ {cow['manual'].get('required_months')} 个月才确认"
        ),
    }


def _build_local_data(ctx: dict[str, Any], a: dict[str, Any], c: dict[str, Any], cow: dict[str, Any], as_of: str, sources: dict[str, Any]) -> list[dict[str, Any]]:
    rules = ctx["rules"]
    local = ctx["local"]
    rows: list[dict[str, Any]] = []

    def add(
        field: str,
        label: str,
        *,
        value: str,
        unit: str = "",
        observed: str | None = None,
        published: str | None = None,
        limit: int | None = None,
        status: str,
        status_label: str,
        source_tag_text: str,
        note: str = "",
        quote: str | None = None,
        url: str | None = None,
    ) -> None:
        age = age_days(as_of, observed)
        rows.append(
            {
                "field": field,
                "label": label,
                "value": value,
                "unit": unit,
                "observed_date": observed,
                "published_at": published,
                "age_days": age,
                "limit_days": limit,
                "status": status,
                "status_label": status_label,
                "source_tag": source_tag_text,
                "note": note,
                "quote": quote,
                "url": url,
            }
        )

    stock = _local_latest(local, "stock", as_of)
    stock_limit = int(rules["freshness_days"]["local_stock"])
    stock_age = age_days(as_of, stock.get("as_of_date")) if stock else None
    stock_fresh = bool(stock_age is not None and 0 <= stock_age <= stock_limit)
    add(
        "stock_total",
        "生猪存栏",
        value=strip_num(stock.get("value")) if stock else "—",
        unit="万头",
        observed=stock.get("as_of_date") if stock else None,
        published=stock.get("published_at") if stock else None,
        limit=stock_limit,
        status="valid" if stock_fresh else ("stale" if stock else "missing"),
        status_label="有效" if stock_fresh else ("已过期" if stock else "待补"),
        source_tag_text=source_tag("SD_XM_ZHUCHENG_ANALYSIS", _obs_date(stock) if stock else None, sources)
        if stock
        else "[诸城本地·待补]",
        note="存栏总量 · 近期均值用此前最多 3 次存栏" if stock else "诸城生猪存栏缺失",
        quote=(stock or {}).get("quote"),
        url=(stock or {}).get("url"),
    )
    sow = _local_latest(local, "sow", as_of)
    sow_limit = int(rules["freshness_days"]["local_sow"])
    sow_age = age_days(as_of, sow.get("as_of_date")) if sow else None
    sow_fresh = bool(sow_age is not None and 0 <= sow_age <= sow_limit)
    add(
        "sow",
        "能繁母猪存栏",
        value=strip_num(sow.get("value")) if sow else "—",
        unit="万头",
        observed=sow.get("as_of_date") if sow else None,
        published=sow.get("published_at") if sow else None,
        limit=sow_limit,
        status="valid" if sow_fresh else ("stale" if sow else "missing"),
        status_label="有效" if sow_fresh else ("已过期" if sow else "待补"),
        source_tag_text=source_tag("SD_XM_ZHUCHENG_ANALYSIS", _obs_date(sow) if sow else None, sources)
        if sow
        else "[诸城本地·待补]",
        note=(
            f"官方环比 {pct1(sow.get('mom_pct'))}" if sow and sow.get("mom_pct") is not None
            else ("官方未给出环比" if sow else "诸城能繁母猪存栏缺失")
        ),
        quote=(sow or {}).get("quote"),
        url=(sow or {}).get("url"),
    )
    price = c.get("price") or {}
    price_limit = int(rules["freshness_days"]["local_hog_price"])
    p_obs = price.get("as_of_date")
    p_age = age_days(as_of, p_obs) if p_obs else None
    p_fresh = bool(c.get("price") and p_age is not None and 0 <= p_age <= price_limit)
    if not price:
        # Show the latest raw local daily price if the evaluator could not select one.
        zrows = [r for r in local.get("zhuwang_daily", []) if r.get("date") and r["date"] <= as_of and r.get("outer") is not None]
        zrows.sort(key=lambda r: r["date"])
        if zrows:
            z = zrows[-1]
            price = {"value": z["outer"], "as_of_date": z["date"], "published_at": z["date"], "source_id": "ZHUWANG_ZHUCENG", "quote": f"生猪(外三元) {z['outer']} 元/公斤", "url": z.get("source_url")}
            p_obs, p_age = z["date"], age_days(as_of, z["date"])
            p_fresh = bool(p_age is not None and 0 <= p_age <= price_limit)
            price_source = "ZHUWANG_ZHUCENG"
        else:
            price_source = "ZHUWANG_ZHUCENG"
    else:
        price_source = c.get("price_source_id") or price.get("source_id") or "ZHUWANG_ZHUCENG"
    add(
        "hog_price",
        "生猪出栏均价（外三元）",
        value=money(price.get("value")) if price else "—",
        unit="元/公斤",
        observed=price.get("as_of_date") if price else None,
        published=price.get("published_at") if price else None,
        limit=price_limit,
        status="valid" if p_fresh else ("stale" if price else "missing"),
        status_label="有效" if p_fresh else ("已过期" if price else "待补"),
        source_tag_text=source_tag(price_source, price.get("as_of_date") if price else None, sources)
        if price
        else "[诸城本地·待补]",
        note=(
            "本地价格按 专项分析 > 中国养猪网 > 搜猪网 顺位取数"
            if p_fresh and price_source == "ZHUWANG_ZHUCENG"
            else "中国养猪网公开外三元日报"
        ),
        quote=price.get("quote"),
        url=price.get("url"),
    )
    cost = c.get("cost") or {}
    cost_limit = int(rules["freshness_days"]["local_cost"])
    c_age = age_days(as_of, cost.get("as_of_date")) if cost else None
    c_fresh = bool(cost and c_age is not None and 0 <= c_age <= cost_limit)
    if cost:
        lo = cost.get("low", cost.get("value"))
        hi = cost.get("high", cost.get("value"))
        cost_display = f"{money(lo)}–{money(hi)}" if lo != hi else money(lo)
    else:
        cost_display = "—"
    add(
        "cost",
        "生猪养殖综合成本",
        value=cost_display,
        unit="元/公斤",
        observed=cost.get("as_of_date") if cost else None,
        published=cost.get("published_at") if cost else None,
        limit=cost_limit,
        status="valid" if c_fresh else ("stale" if cost else "missing"),
        status_label="有效" if c_fresh else ("已过期" if cost else "待补"),
        source_tag_text=source_tag("SD_XM_ZHUCHENG_ANALYSIS", _obs_date(cost) if cost else None, sources)
        if cost
        else "[诸城本地·待补]",
        note=(
            f"综合成本区间 {money(cost.get('low'))}–{money(cost.get('high'))} 元/公斤；判断时价格须落在区间外才确认"
            if cost else "诸城综合成本缺失"
        ),
        quote=cost.get("quote"),
        url=cost.get("url"),
    )
    local_beef = local.get("beef_price") or []
    if local_beef:
        lb = sorted(local_beef, key=lambda x: x.get("as_of_date") or "")[-1]
        lb_age = age_days(as_of, lb.get("as_of_date"))
        lb_limit = int(rules["freshness_days"].get("local_beef_price", 7))
        add(
            "local_beef_price",
            "诸城活牛出栏均价（单点）",
            value=money(lb.get("value")),
            unit="元/公斤",
            observed=lb.get("as_of_date"),
            published=lb.get("published_at") or lb.get("as_of_date"),
            limit=lb_limit,
            status="valid" if lb_age is not None and 0 <= lb_age <= lb_limit else "stale",
            status_label="有效" if lb_age is not None and 0 <= lb_age <= lb_limit else "已过期",
            source_tag_text=source_tag(lb.get("source_id", "SD_XM_ZHUCHENG_ANALYSIS"), lb.get("published_at") or lb.get("as_of_date"), sources),
        )
    else:
        add(
            "local_beef_price",
            "诸城活牛出栏均价（单点）",
            value="—",
            unit="元/公斤",
            limit=int(rules["freshness_days"].get("local_beef_price", 7)),
            status="missing",
            status_label="待补",
            source_tag_text="[诸城本地·待补]",
            note="诸城单点牛价缺失，以山东省级代理",
        )
    manual = cow.get("manual") or {}
    if manual.get("valid"):
        add(
            "zhu_mother_ratio_manual",
            "zhu_mother_ratio_manual",
            value=str(manual.get("label")),
            observed=manual.get("effective_month"),
            published=manual.get("updated_at") or manual.get("effective_month"),
            limit=None,
            status="valid",
            status_label="有效",
            source_tag_text=_manual_tag(cow, sources),
            note=(
                f"{manual.get('effective_month')} · 偏高连续 {manual.get('streak_months', 0)} 个月"
                if manual.get("value") == "high"
                else f"{manual.get('effective_month')} · 每月手动录入一次"
            ),
        )
    else:
        add(
            "zhu_mother_ratio_manual",
            "zhu_mother_ratio_manual",
            value="未录入" if not manual.get("history") else "已过期",
            observed=manual.get("effective_month"),
            limit=None,
            status="missing",
            status_label="待补",
            source_tag_text="[诸城本地·待补]",
            note="暂停操作 / 母牛信号缺失",
        )
    return rows


def _build_national_ref(a: dict[str, Any]) -> dict[str, Any] | None:
    ref = a.get("national_reference") if a.get("mode") == "local" else a
    if not ref:
        return None
    latest = ref.get("latest") or {}
    return {
        "quarter": latest.get("quarter"),
        "period_end": latest.get("period_end") or latest.get("as_of_date"),
        "value": latest.get("value"),
        "mom_pct": ref.get("latest_mom_pct"),
        "published_at": latest.get("published_at"),
        "yoy_pct": latest.get("yoy_pct"),
        "source_tag": (ref.get("source_tags") or [""])[0],
        "state": ref.get("state"),
        "evaluable": ref.get("evaluable", False),
        "used_as_trigger": bool(a.get("mode") == "national_proxy" and a.get("evaluable")),
        "why": ref.get("why"),
    }


def _build_province_reference(ctx: dict[str, Any], as_of: str, sources: dict[str, Any]) -> dict[str, Any] | None:
    weeks = []
    for w in ctx["province"].get("weeks", []):
        pub = parse_date(w.get("published_at"))
        if pub is not None and pub <= parse_date(as_of):
            weeks.append(w)
    if not weeks:
        return None
    weeks.sort(key=lambda w: w.get("published_at") or "")
    w = weeks[-1]
    age = age_days(as_of, w.get("published_at"))
    limit = int(ctx["rules"]["freshness_days"]["province_weekly"])
    fresh = bool(age is not None and 0 <= age <= limit)
    return {
        "week": w.get("week"),
        "published_at": w.get("published_at"),
        "title": w.get("title"),
        "url": w.get("url"),
        "hog_price": w.get("hog_price"),
        "hog_yoy_pct": w.get("hog_yoy_pct"),
        "hog_wow_pct": w.get("hog_wow_pct"),
        "piglet_price": w.get("piglet_price"),
        "piglet_yoy_pct": w.get("piglet_yoy_pct"),
        "piglet_wow_pct": w.get("piglet_wow_pct"),
        "pig_grain_ratio": w.get("pig_grain_ratio"),
        "live_cattle_price": w.get("live_cattle_price"),
        "live_cattle_yoy_pct": w.get("live_cattle_yoy_pct"),
        "live_cattle_wow_pct": w.get("live_cattle_wow_pct"),
        "live_cattle_breakeven_low": w.get("live_cattle_breakeven_low"),
        "live_cattle_breakeven_high": w.get("live_cattle_breakeven_high"),
        "hog_profit_loss_note": w.get("hog_profit_loss_note"),
        "source_tag": source_tag("SD_XM_WEEKLY", w.get("published_at"), sources),
        "fresh": fresh,
        "age_days": age,
    }


def _build_cross_validation(
    ctx: dict[str, Any], as_of: str, sources: dict[str, Any], rules: dict[str, Any]
) -> dict[str, Any]:
    cross = ctx.get("cross") or {}
    local = ctx.get("local") or {}
    max_diff = float(rules.get("cross_validation", {}).get("max_same_day_diff_pct", 3.0))
    zhuwang = {
        r["date"]: float(r["outer"])
        for r in local.get("zhuwang_daily", [])
        if r.get("date") and r.get("outer") is not None and r["date"] <= as_of
    }

    def compare(date_value: str | None, value: float | None) -> dict[str, Any]:
        if not date_value or value is None:
            return {"status": "unavailable", "status_label": "无报价", "tone": "neutral"}
        cnw = zhuwang.get(date_value)
        if cnw is None:
            return {
                "status": "no_same_day_reference",
                "status_label": "无同日中国养猪网报价，不能同日比对",
                "tone": "neutral",
                "compared_date": date_value,
            }
        diff = round(float(value) - cnw, 2)
        pct = round(diff / cnw * 100, 2) if cnw else None
        consistent = bool(pct is not None and abs(pct) <= max_diff)
        return {
            "status": "consistent" if consistent else "divergent",
            "status_label": (
                f"一致（同日价差 {diff:+.2f} 元/公斤，{pct:+.2f}%，阈值 ≤{max_diff:g}%）"
                if consistent
                else f"分歧（同日价差 {diff:+.2f} 元/公斤，{pct:+.2f}%，超过 ≤{max_diff:g}% 阈值）"
            ),
            "tone": "good" if consistent else "warn",
            "compared_date": date_value,
            "cnw_value": cnw,
            "value": float(value),
            "diff": diff,
            "diff_pct": pct,
        }

    zh = (cross or {}).get("zhue") or {}
    zrows_sorted = sorted(
        [r for r in (zh.get("rows") or []) if r.get("date") and r["date"] <= as_of],
        key=lambda r: r["date"],
        reverse=True,
    )
    zlatest = (
        zrows_sorted[0]
        if zrows_sorted
        else ((zh.get("latest") or {}) if (zh.get("latest") or {}).get("date", "") <= as_of else {})
    )
    zcmp = compare(zlatest.get("date"), zlatest.get("value"))
    zentry = {
        "source_id": "ZHUE_ZHUCENG",
        "latest": zlatest,
        "source_tag": source_tag("ZHUE_ZHUCENG", zlatest.get("date"), sources) if zlatest else "[诸城本地·待补]",
        "comparison": zcmp,
        "recent": zh.get("rows", [])[:8],
    }
    sz = (cross or {}).get("soozhu") or {}
    slatest = sz.get("latest_zhucheng")
    if slatest and slatest.get("date") and slatest["date"] > as_of:
        slatest = None
    if slatest:
        scmp = compare(slatest.get("date"), slatest.get("value"))
        sentry = {
            "source_id": "SOOZHU_SHANDONG_COUNTY",
            "latest": slatest,
            "source_tag": source_tag("SOOZHU_SHANDONG_COUNTY", slatest.get("date"), sources),
            "comparison": scmp,
        }
    else:
        sentry = {
            "source_id": "SOOZHU_SHANDONG_COUNTY",
            "latest": None,
            "source_tag": "[诸城本地·待补]",
            "comparison": {
                "status": "not_in_recent_tables",
                "status_label": (
                    f"已扫描 {sz.get('candidates_scanned', 0)} 篇近期山东分县表；"
                    "公开表中最近未出现“潍坊市—诸城市”行，未用其他县行替代"
                ),
                "tone": "neutral",
            },
        }
    return {
        "threshold_pct": max_diff,
        "zhue": zentry,
        "soozhu": sentry,
        "note": "交叉验证仅比较本地报价是否互相接近，任何一项都不进入 A/B/C 信号触发。",
    }


def _build_source_ledger(
    ctx: dict[str, Any], pig: dict[str, Any], cow: dict[str, Any], cross: dict[str, Any]
) -> list[dict[str, Any]]:
    rules = ctx["rules"]
    a = pig["signals"]["A"]
    manual = cow.get("manual") or {}
    ledger: list[dict[str, Any]] = []
    for s in sorted(ctx["sources"].get("sources", []), key=lambda x: x.get("priority", 99)):
        item = dict(s)
        sid = s["id"]
        if sid == "MANUAL_COW_RATIO":
            if manual.get("valid"):
                usage, tone = "牛端核心信号 · 已录入", "used"
            else:
                usage, tone = "牛端核心信号 · 待补", "missing"
        elif sid == "MOA_SOW":
            usage, tone = (
                ("全国官方代理 · 正在替代本地信号", "fallback")
                if a.get("mode") == "national_proxy"
                else ("全国官方参考 · 本地有效时不触发", "reference")
            )
        elif sid == "ZHUWANG_ZHUCENG":
            usage, tone = "本地日价与猪粮比 · 信号输入", "used"
        elif sid == "SD_XM_ZHUCHENG_ANALYSIS":
            usage, tone = "本地第一优先 · 存栏/母猪/成本/文字", "used"
        elif sid == "ZHUE_ZHUCENG":
            usage, tone = "交叉验证 · 不触发", "cross"
        elif sid == "SOOZHU_SHANDONG_COUNTY":
            usage, tone = "本地价格第 4 顺位 · 交叉验证", "cross"
        elif sid == "SD_XM_WEEKLY":
            usage, tone = "省级信号 B 仔猪价 · 省价方向参考", "used"
        elif sid == "SD_CATTLE_WEEKLY":
            usage, tone = "山东活牛价辅助校准 · 非诸城单点", "calibration"
        elif sid == "SD_XM_REGIONAL_BEEF":
            usage, tone = "区域参照 · 不进信号", "reference"
        else:
            usage, tone = "已登记", "neutral"
        item["usage_label"] = usage
        item["usage_tone"] = tone
        ledger.append(item)
    return ledger


def _build_rule_digest(rules: dict[str, Any]) -> dict[str, Any]:
    a = rules["signal_a"]
    b = rules["signal_b"]
    g = rules["pig_grain_recovery"]
    c = rules["signal_c"]
    cow = rules["cow"]
    f = rules["freshness_days"]
    return {
        "version": rules["version"],
        "freshness": [
            {"label": "诸城出栏猪价", "days": f["local_hog_price"]},
            {"label": "诸城生猪/能繁母猪存栏", "days": f["local_stock"]},
            {"label": "诸城综合成本", "days": f["local_cost"]},
            {"label": "诸城专项分析文字", "days": f["local_narrative"]},
            {"label": "山东省级周报 / 活牛价", "days": f["province_weekly"]},
            {"label": "全国官方能繁母猪季度", "days": f["national_sow"]},
        ],
        "signals": [
            {
                "key": "A",
                "title": "信号 A · 产能方向",
                "cadence": "月度",
                "lines": [
                    f"最近 {a['accelerate_consecutive_more_negative'] + 1} 个官方能繁母猪环比均为负，且后两次降幅依次扩大 → 去化加速。",
                    "最新环比转正/持平，或最近两次均为负且最新降幅收窄 → 去化减速/企稳。",
                    "本地缺失或过期才用全国官方季度环比代理；输出固定标注“全国代理，诸城本地产能信号缺失”。",
                ],
                "source": "SD_XM_ZHUCHENG_ANALYSIS / MOA_SOW",
                "validity": f"本地 {f['local_sow']} 天；全国官方 {f['national_sow']} 天",
            },
            {
                "key": "B",
                "title": "信号 B · 补栏意愿",
                "cadence": "周度",
                "lines": [
                    f"最新一期诸城专项分析（{f['local_narrative']} 天内）明确出现“补栏意愿低迷 / 弱 / 不足” → 补栏意愿弱，本地文字优先。",
                    f"无本地偏弱文字覆盖时：山东省级周报仔猪销售均价最近 {b['province_piglet_no_new_low_weeks']} 周均不低于各自此前 {b['province_piglet_lookback_weeks']} 周最低值 → 补栏意愿可能触底。",
                ],
                "source": "SD_XM_ZHUCHENG_ANALYSIS（本地文字优先） / SD_XM_WEEKLY（省级仔猪价）",
                "validity": f"山东省级周报 {f['province_weekly']} 天；本地文字 {f['local_narrative']} 天",
            },
            {
                "key": "G",
                "title": "补栏确认 · 猪粮比回升",
                "cadence": "日价滚动",
                "lines": [
                    f"最新诸城猪粮比 ≥ {g['deep_loss_ceiling']:.2f}，回看 {g['lookback_days']} 日曾低于 {g['deep_loss_ceiling']:.2f}，且较低点回升 ≥ {g['min_rebound_points']:.2f} 个比值点 → 从深度亏损区回升。",
                    f"回看窗口至少 {g['min_observations_in_lookback']} 个观测；省级猪粮比仅参考，不替代本地触发。",
                ],
                "source": "ZHUWANG_ZHUCENG · 诸城猪粮比；规则 PIG-GRAIN-RECOVERY",
                "validity": f"本地日价 {f['local_hog_price']} 天",
            },
            {
                "key": "C",
                "title": "信号 C · 出栏压力",
                "cadence": "周度 / 日价滚动",
                "lines": [
                    f"本地最新存栏高于此前最多 {c['stock_recent_mean_prior_observations']} 次存栏均值，且本地出栏均价低于综合成本区间下沿 → 出栏压力大。",
                    "本地最新存栏低于近期均值，且出栏均价高于综合成本区间上沿 → 出栏窗口改善。",
                    "价格落在成本区间内或只满足一边 → 不触发方向；省级价格与成本仅作方向参考。",
                ],
                "source": "SD_XM_ZHUCHENG_ANALYSIS（存栏/成本） + ZHUWANG_ZHUCENG（日价，按本地顺位）",
                "validity": f"存栏 {f['local_stock']} 天；猪价 {f['local_hog_price']} 天；成本 {f['local_cost']} 天",
            },
        ],
        "decision": [
            {
                "title": "猪端输出映射",
                "lines": [r["condition_text"] + " → " + r["output"] for r in rules["pig_decision"]["rules"]]
                + ["A/B/C 或猪粮比存在不可评估项、或同时命中多条方向规则 → 暂停操作。"],
            },
            {
                "title": "牛端极简规则",
                "lines": [
                    f"zhu_mother_ratio_manual 为空或过期 → 暂停操作 / 母牛信号缺失。",
                    f"“低 / 正常” → 母牛端未确认收缩，牛端补栏窗口尚未打开，不因牛价短期上涨而追入。",
                    f"“偏高”且连续 ≥ {cow['high_min_consecutive_months']} 个月（持续一个季度以上）→ 牛端补栏窗口偏向打开，但需结合牛价是否已脱离亏损区。",
                    f"山东省级代理活牛价连续 {cow['low_price_sustained_weeks']} 周 < {cow['low_price_yuan_kg']:g} 元/公斤 → 牛端仍处亏损/微利区，补栏需极度谨慎。",
                    f"山东省级代理活牛价 > {cow['high_price_yuan_kg']:g} 元/公斤且同比为正 → 牛端盈利区，但补栏决策仍以母牛字段为准，不以价格单独触发。",
                ],
            },
        ],
        "ai": rules.get("ai_extraction", {}).get("role", ""),
    }


def _build_charts(ctx: dict[str, Any], pig: dict[str, Any], cow: dict[str, Any], as_of: str, sources: dict[str, Any]) -> dict[str, Any]:
    local = ctx["local"]
    a, c = pig["signals"]["A"], pig["signals"]["C"]
    charts: dict[str, Any] = {}
    start120 = parse_date(as_of).toordinal() - 120  # type: ignore[union-attr]
    rows = sorted(
        [
            r
            for r in local.get("zhuwang_daily", [])
            if r.get("date") and r["date"] <= as_of and r.get("outer") is not None
            and parse_date(r["date"]).toordinal() >= start120  # type: ignore[union-attr]
        ],
        key=lambda r: r["date"],
    )
    pv = c.get("price_vs_cost") or {}
    charts["hog_price"] = {
        "key": "hog_price",
        "title": "诸城出栏价（外三元）",
        "subtitle": "近 120 天 · 对照本地综合成本区间",
        "unit": "元/公斤",
        "points": [{"date": r["date"], "value": float(r["outer"])} for r in rows],
        "band": (
            {"low": pv.get("cost_low"), "high": pv.get("cost_high"), "label": "本地综合成本区间"}
            if pv else None
        ),
        "latest": {"value": rows[-1]["outer"], "date": rows[-1]["date"]} if rows else None,
        "source_tag": source_tag("ZHUWANG_ZHUCENG", rows[-1]["date"], sources) if rows else "[诸城本地·待补]",
        "note": "只展示当前位置；区间来自诸城专项分析，非预测。",
    }
    ratio = pig["ratio"]
    charts["pig_grain"] = {
        "key": "pig_grain",
        "title": "诸城猪粮比",
        "subtitle": f"近 {ctx['rules']['pig_grain_recovery']['lookback_days']} 天 · 深度亏损线 {ctx['rules']['pig_grain_recovery']['deep_loss_ceiling']:.2f}",
        "unit": ": 1",
        "points": ratio.get("series", []),
        "threshold": ratio.get("thresholds", {}).get("deep_loss_ceiling"),
        "latest": {"value": ratio.get("value"), "date": ratio.get("as_of_date")} if ratio.get("value") is not None else None,
        "source_tag": (ratio.get("source_tags") or [""])[0],
        "note": "不是预测；仅看当前是否满足补栏窗口的第三重确认。",
    }
    sow_points = []
    for obs in a.get("history", []):
        if obs.get("mom_pct") is not None:
            sow_points.append(
                {
                    "date": obs.get("published_at") or obs.get("as_of_date"),
                    "label": (obs.get("published_at") or obs.get("as_of_date") or "")[5:10],
                    "value": float(obs["mom_pct"]),
                    "value_text": pct1(obs["mom_pct"]),
                }
            )
    charts["sow_mom"] = {
        "key": "sow_mom",
        "title": "诸城能繁母猪存栏环比",
        "subtitle": "官方专项分析逐期发布 · 不推算、不插值",
        "unit": "%",
        "points": sow_points,
        "threshold": 0.0,
        "source_tag": (a.get("source_tags") or [""])[0],
        "note": "相邻点之间不是月度连续序列时，不视为连续两个月；涨跌判断以公示环比为准。",
    }
    weeks = []
    for w in ctx["province"].get("weeks", []):
        if w.get("published_at") and w["published_at"] <= as_of:
            weeks.append(w)
    weeks.sort(key=lambda w: w.get("published_at") or "")
    charts["piglet"] = {
        "key": "piglet",
        "title": "山东仔猪销售均价",
        "subtitle": "省级代理 · 周度 · 用于信号 B 的“连续 2 周不创新低”",
        "unit": "元/公斤",
        "points": [
            {"date": w.get("published_at"), "label": f"W{w.get('week')}", "value": w.get("piglet_price")}
            for w in weeks[-20:]
            if w.get("piglet_price") is not None
        ],
        "source_tag": source_tag("SD_XM_WEEKLY", weeks[-1].get("published_at") if weeks else None, sources),
        "note": "山东省级代理，不是诸城单点；仅按规则用于补栏意愿的周度判定。",
    }
    charts["live_cattle"] = {
        "key": "live_cattle",
        "title": "山东活牛出栏均价",
        "subtitle": "山东省畜牧总站周报 · 省级代理",
        "unit": "元/公斤",
        "points": [
            {"date": w.get("published_at"), "label": f"W{w.get('week')}", "value": w.get("live_cattle_price")}
            for w in weeks
            if w.get("live_cattle_price") is not None
        ],
        "thresholds": [ctx["rules"]["cow"]["low_price_yuan_kg"], ctx["rules"]["cow"]["high_price_yuan_kg"]],
        "source_tag": (cow.get("price") or {}).get("source_tag") or "[山东省级代理·待补]",
        "note": "牛价为山东省级代理，非诸城单点；仅作价格辅助校准，不单独触发。",
    }
    return charts


def _build_local_narrative(ctx: dict[str, Any], as_of: str) -> dict[str, Any]:
    """Latest local-analysis text facts shown beside the freshness card.

    The profit/loss sentences are verbatim extracts from the *pre-forecast* part
    of the article. They are context, not a rule trigger; if the newest article
    does not state a current profit/loss situation, we say so instead of
    carrying an older statement forward as if it were current.
    """
    articles = [
        a
        for a in ctx["local"].get("local_articles", [])
        if a.get("published_at") and a["published_at"] <= as_of
    ]
    articles.sort(key=lambda x: x.get("published_at") or "")
    if not articles:
        return {
            "latest_article": None,
            "profit_status": {
                "has_statement": False,
                "quotes": [],
                "last_explicit_at": None,
                "last_explicit_quotes": [],
                "note": "暂无诸城专项分析原文",
            },
        }
    latest = articles[-1]
    latest_quotes = list(latest.get("profit_status_quotes") or [])
    explicit_earlier = None
    for a in reversed(articles[:-1]):
        if a.get("profit_status_quotes"):
            explicit_earlier = a
            break
    if latest_quotes:
        note = "以下为最新一期专项分析在“后市预测”段落之前的原文摘录。"
    elif explicit_earlier:
        note = (
            "最新一期专项分析未直接给出当期盈亏状态，不推断；下方是最近一次明确文字，"
            "仅为历史原文，不代表判断日状态。"
        )
    else:
        note = "最新一期专项分析未直接给出当期盈亏状态，不推断。"
    return {
        "latest_article": {
            "title": latest.get("title"),
            "published_at": latest.get("published_at"),
            "url": latest.get("url"),
        },
        "profit_status": {
            "has_statement": bool(latest_quotes),
            "quotes": latest_quotes[:2],
            "last_explicit_at": explicit_earlier.get("published_at") if explicit_earlier else None,
            "last_explicit_quotes": (explicit_earlier.get("profit_status_quotes") or [])[:2]
            if explicit_earlier
            else [],
            "note": note,
        },
    }


def build_dashboard(
    ctx: dict[str, Any],
    *,
    as_of: str,
    generated_at: str,
    repo_url: str | None = None,
    health: dict[str, Any] | None = None,
) -> dict[str, Any]:
    rules, sources = ctx["rules"], ctx["sources"]
    pig = evaluate_pig(ctx, as_of)
    cow = evaluate_cow(ctx, as_of)
    a, b, c, ratio = pig["signals"]["A"], pig["signals"]["B"], pig["signals"]["C"], pig["ratio"]
    pig_summary = _pig_summary(pig, sources)
    cow_summary = _cow_summary(cow, sources)
    summary = f"{pig_summary}{cow_summary}".strip()
    top_rows = [
        _top_a(a, sources),
        _top_c(c, sources),
        _top_pig(pig, sources, pig_summary),
        _top_cow(cow, sources, cow_summary),
    ]
    local_rows = _build_local_data(ctx, a, c, cow, as_of, sources)
    data_waiting = [r["label"] for r in local_rows if r["status"] != "valid"]
    national = _build_national_ref(a)
    province = _build_province_reference(ctx, as_of, sources)
    cross = _build_cross_validation(ctx, as_of, sources, rules)
    ledger = _build_source_ledger(ctx, pig, cow, cross)
    digest = _build_rule_digest(rules)
    charts = _build_charts(ctx, pig, cow, as_of, sources)
    generated_date = parse_date(as_of) or parse_date(generated_at)
    as_of_display = (
        f"{generated_date.year}.{generated_date.month:02d}.{generated_date.day:02d}"
        if generated_date
        else as_of
    )
    return {
        "schema_version": "1.0",
        "generated_at": generated_at,
        "as_of_date": as_of,
        "display": {
            "small_date": as_of_display,
            "weekday": weekday_cn(as_of),
            "as_of_label": f"{as_of[:4]}年{int(as_of[5:7])}月{int(as_of[8:10])}日",
        },
        "meta": {
            "title": "诸城牛猪行情位置判断工具",
            "subtitle": "不是价格预测，也不是交易信号。只回答一件事：现在处在什么位置，以及为什么。",
            "rules_version": rules["version"],
            "engine_version": "1.0.0",
            "repo_url": repo_url,
            "issue_template_url": f"{repo_url}/issues/new?template=cow_ratio.yml" if repo_url else None,
            "method": "公开数据 → 固定阈值规则 → 带来源的结论",
        },
        "headline": {
            "pig": pig["output"],
            "cow": cow["output"],
            "tone": pig["tone"],
            "data_waiting_count": len(data_waiting),
            "data_waiting": data_waiting,
        },
        "summary": summary,
        "top_rows": top_rows,
        "pig": {
            "output": pig["output"],
            "tone": pig["tone"],
            "rule_id": pig["rule_id"],
            "one_liner": pig["one_liner"],
            "condition_text": pig["condition_text"],
            "rule_reason": pig["rule_reason"],
            "pause_trigger": pig["pause_trigger"],
            "pause_reason": pig["pause_reason"],
            "gate_pass": pig["gate_pass"],
            "gate_fields": pig["gate_fields"],
            "gate_missing": pig["gate_missing"],
            "missing_items": pig["missing_items"],
            "conflict_rule_ids": pig["conflict_rule_ids"],
            "rule_table": pig["rule_table"],
            "potential_rule_ids": pig["potential_rule_ids"],
            "signals": {"A": a, "B": b, "C": c},
            "ratio": ratio,
        },
        "cow": cow,
        "local_data": local_rows,
        "data_waiting": data_waiting,
        "national_reference": national,
        "province_reference": province,
        "cross_validation": cross,
        "sources_ledger": ledger,
        "chart_data": charts,
        "rule_digest": digest,
        "regional_references": ctx.get("regional", {}).get("references", []),
        "local_narrative": _build_local_narrative(ctx, as_of),
        "source_health": health or {},
        "boundaries": [
            "不输出价格预测数值。源文中的“后市预测”段落不进入数据与页面。",
            "不用 AI 生成判断。所有结论可追溯到 rules.json 的规则编号与带来源、带日期的数据点。",
            "牛端不以任何自动数据替代 zhu_mother_ratio_manual；字段缺失时锁定“暂停操作 / 母牛信号缺失”。",
            "诸城本地数据在有效期内绝不被省级覆盖；缺失时显式标注“省级代理”“省级替代，本地数据待补”。",
            "只接入公开网页 / 公开接口；没有付费行情终端、登录或私有数据源。",
            "LLM 仅做公告文本提取并标记 need_review；人工复核前不进入正式信号。",
        ],
        "disclaimer": "本工具只做公开数据的规则化位置判断，不预测价格，不构成投资、交易或生产决策建议。请结合自身成本、现金流与风险管理独立判断。",
    }
