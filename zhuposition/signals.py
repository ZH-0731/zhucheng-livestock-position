from __future__ import annotations

import re
from datetime import date, timedelta
from statistics import mean
from typing import Any

from .paths import source_by_id
from .timeutil import (
    age_days,
    is_valid_manual_month,
    months_between,
    parse_date,
    previous_month,
)


# ---------------------------------------------------------------------------
# Small pure helpers
# ---------------------------------------------------------------------------


def scope_label(source_id: str, sources: dict[str, Any]) -> str:
    source = source_by_id(sources, source_id) or {}
    scope = source.get("scope", "")
    if "全国" in scope:
        return "全国代理"
    if "省级" in scope:
        return "山东省级代理"
    return "诸城本地"


def source_tag(source_id: str, date_value: str | None, sources: dict[str, Any]) -> str:
    return f"[{scope_label(source_id, sources)}·{date_value or '待补'}]"


def missing_tag() -> str:
    return "[诸城本地·待补]"


def _available(items: list[dict[str, Any]], as_of: str) -> list[dict[str, Any]]:
    out = []
    for item in items or []:
        published = parse_date(item.get("published_at") or item.get("as_of_date"))
        if published is not None and published > parse_date(as_of):
            continue
        out.append(item)
    return out


def _chrono(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        items,
        key=lambda x: (
            x.get("published_at") or "",
            x.get("as_of_date") or "",
            x.get("quarter") or "",
        ),
    )


def _limit_for(rules: dict[str, Any], key: str) -> int:
    return int(rules["freshness_days"][key])


def _is_fresh(as_of: str, observed: str | None, limit: int) -> tuple[bool, int | None]:
    age = age_days(as_of, observed)
    return (age is not None and 0 <= age <= limit), age


def _obs_brief(obs: dict[str, Any] | None) -> dict[str, Any] | None:
    if not obs:
        return None
    return {
        "value": obs.get("value"),
        "as_of_date": obs.get("as_of_date"),
        "published_at": obs.get("published_at"),
        "source_id": obs.get("source_id"),
        "url": obs.get("url"),
        "title": obs.get("title"),
        "quote": obs.get("quote"),
        "mom_pct": obs.get("mom_pct"),
        "low": obs.get("low"),
        "high": obs.get("high"),
    }


def _manual_code(value: Any, rules: dict[str, Any]) -> str | None:
    allowed = rules["cow"]["allowed_values"]
    if value in allowed:
        return str(value)
    for code, label in allowed.items():
        if value == label:
            return code
    return None


# ---------------------------------------------------------------------------
# A — capacity direction (monthly)
# ---------------------------------------------------------------------------


def _classify_sow_moms(mom_values: list[float], rules: dict[str, Any]) -> tuple[str, str, str]:
    """Return (state_key, rule_id, explanation) for a monthly sow mom sequence."""
    a = rules["signal_a"]
    n_accel = int(a["accelerate_consecutive_more_negative"])
    if len(mom_values) < 2:
        return "none", "A-NONE", "可评估的环比序列不足 2 个"
    latest = mom_values[-1]
    prev = mom_values[-2]
    if len(mom_values) >= n_accel + 1:
        tail = mom_values[-(n_accel + 1) :]
        if all(v < 0 for v in tail) and all(
            tail[i] < tail[i - 1] for i in range(1, len(tail))
        ):
            return (
                "accelerating",
                "A-ACCEL",
                f"最近 {n_accel + 1} 次环比 {' → '.join(f'{v:g}%' for v in tail)}：均为负且降幅连续 {n_accel} 次扩大",
            )
    zero_ok = bool(a.get("treat_zero_mom_as_stabilizing", True))
    if latest > 0 or (latest == 0 and zero_ok):
        return "stabilizing", "A-STABLE", f"最新环比 {latest:g}% 转正或企稳"
    if prev < 0 and latest < 0 and latest > prev:
        return "stabilizing", "A-STABLE", f"连续两次负环比，最新降幅由 {prev:g}% 收窄至 {latest:g}%"
    return (
        "none",
        "A-NONE",
        f"最近两次环比 {prev:g}% → {latest:g}%：未形成连续两次降幅扩大，也未转正或收窄",
    )


def _national_series(ctx: dict[str, Any], as_of: str) -> list[dict[str, Any]]:
    rules = ctx["rules"]
    rows = _available(ctx["national"].get("series", []), as_of)
    rows = [r for r in rows if parse_date(r.get("period_end")) <= parse_date(as_of)]
    rows = _chrono(rows)
    # If any official mom is absent, derive it from adjacent official values. This
    # is arithmetic on official statistics, never a third-party estimate.
    enriched: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        r = dict(row)
        if r.get("mom_pct") is None and idx > 0:
            prev_val = rows[idx - 1].get("value")
            if prev_val:
                r["mom_pct"] = round((r["value"] / prev_val - 1) * 100, 1)
        enriched.append(r)
    return enriched


def evaluate_signal_a(ctx: dict[str, Any], as_of: str) -> dict[str, Any]:
    rules, sources, local = ctx["rules"], ctx["sources"], ctx["local"]
    history_limit = int(rules["freshness_days"]["history_max_age_days"])
    sow_all = _chrono(_available(local["official_series"].get("sow", []), as_of))
    local_latest = sow_all[-1] if sow_all else None
    local_age = age_days(as_of, local_latest.get("as_of_date")) if local_latest else None
    local_fresh = bool(
        local_latest
        and local_age is not None
        and 0 <= local_age <= _limit_for(rules, "local_sow")
    )

    def _form_local() -> dict[str, Any] | None:
        if not local_latest or not local_fresh or local_latest.get("mom_pct") is None:
            return None
        usable = []
        for item in sow_all:
            if item.get("mom_pct") is None:
                continue
            age = age_days(as_of, item.get("as_of_date"))
            if age is None or age < 0 or age > history_limit:
                continue
            usable.append(item)
        if len(usable) < 2:
            return None
        if usable[-1] is not local_latest and usable[-1].get("url") != local_latest.get("url"):
            # The chronologically latest usable sequence should end at the latest
            # fresh local publication; otherwise do not pretend it does.
            if usable[-1].get("as_of_date") != local_latest.get("as_of_date"):
                return None
        moms = [float(i["mom_pct"]) for i in usable]
        state_key, rule_id, why = _classify_sow_moms(moms, rules)
        states = rules["signal_a"]["states"]
        return {
            "evaluable": True,
            "mode": "local",
            "state": states[state_key],
            "state_key": state_key,
            "rule_id": rule_id,
            "why": why,
            "latest": _obs_brief(local_latest),
            "latest_mom_pct": float(local_latest["mom_pct"]),
            "prev_mom_pct": float(usable[-2]["mom_pct"]) if len(usable) >= 2 else None,
            "history": [_obs_brief(x) for x in usable[-5:]],
            "mom_sequence": moms[-5:],
            "source_tags": [
                source_tag("SD_XM_ZHUCHENG_ANALYSIS", local_latest.get("published_at"), sources)
            ],
            "fallback_warning": None,
            "age_days": local_age,
            "valid_until_days": _limit_for(rules, "local_sow"),
        }

    local_form = _form_local()
    national = _national_series(ctx, as_of)
    nat_latest = national[-1] if national else None
    nat_age = age_days(as_of, nat_latest.get("period_end")) if nat_latest else None
    nat_fresh = bool(
        nat_latest and nat_age is not None and 0 <= nat_age <= _limit_for(rules, "national_sow")
    )
    nat_signal: dict[str, Any] | None = None
    if nat_latest and nat_fresh:
        usable = []
        for item in national:
            age = age_days(as_of, item.get("period_end"))
            if item.get("mom_pct") is None or age is None or age < 0 or age > history_limit:
                continue
            usable.append(item)
        if len(usable) >= 2:
            moms = [float(x["mom_pct"]) for x in usable]
            state_key, rule_id, why = _classify_sow_moms(moms, rules)
            nat_signal = {
                "evaluable": True,
                "mode": "national_proxy",
                "state": rules["signal_a"]["states"][state_key],
                "state_key": state_key,
                "rule_id": rule_id,
                "why": why,
                "latest": {
                    **_obs_brief(nat_latest),
                    "quarter": nat_latest.get("quarter"),
                    "period_end": nat_latest.get("period_end"),
                    "published_at": nat_latest.get("published_at"),
                },
                "latest_mom_pct": float(nat_latest["mom_pct"]),
                "prev_mom_pct": float(usable[-2]["mom_pct"]),
                "history": [
                    {
                        **_obs_brief(x),
                        "quarter": x.get("quarter"),
                        "period_end": x.get("period_end"),
                    }
                    for x in usable[-5:]
                ],
                "mom_sequence": moms[-5:],
                "source_tags": [
                    source_tag("MOA_SOW", nat_latest.get("published_at"), sources)
                ],
                "fallback_warning": rules["signal_a"]["fallback_warning"],
                "age_days": nat_age,
                "valid_until_days": _limit_for(rules, "national_sow"),
            }
        else:
            nat_signal = {
                "evaluable": False,
                "mode": "national_proxy",
                "state": rules["signal_a"]["states"]["unavailable"],
                "state_key": "unavailable",
                "rule_id": "A-UNAVAILABLE",
                "why": "全国官方季度序列不足 2 个，不能评估方向",
                "source_tags": [source_tag("MOA_SOW", nat_latest.get("published_at"), sources)]
                if nat_latest
                else [],
            }
    elif nat_latest and not nat_fresh:
        nat_signal = {
            "evaluable": False,
            "mode": "national_proxy",
            "state": rules["signal_a"]["states"]["unavailable"],
            "state_key": "unavailable",
            "rule_id": "A-UNAVAILABLE",
            "why": f"最新全国官方季度数据已过期（{nat_age} 天 > {_limit_for(rules, 'national_sow')} 天）",
            "source_tags": [source_tag("MOA_SOW", nat_latest.get("published_at"), sources)],
        }
    else:
        nat_signal = {
            "evaluable": False,
            "mode": "national_proxy",
            "state": rules["signal_a"]["states"]["unavailable"],
            "state_key": "unavailable",
            "rule_id": "A-UNAVAILABLE",
            "why": "没有可用的全国官方能繁母猪数据",
            "source_tags": [],
        }

    if local_form:
        result = local_form
        # Information-only national cross-reference; never triggers while local is fresh.
        result["national_reference"] = nat_signal
    elif local_fresh and (not local_latest or local_latest.get("mom_pct") is None):
        # Local data exists and is fresh but is not usable for a trend judgment. Do
        # not silently use a national proxy in this case.
        result = {
            "evaluable": False,
            "mode": "local",
            "state": rules["signal_a"]["states"]["unavailable"],
            "state_key": "unavailable",
            "rule_id": "A-UNAVAILABLE",
            "why": "诸城最新能繁母猪数据缺少官方环比或可用历史，不能评估产能方向",
            "latest": _obs_brief(local_latest),
            "history": [_obs_brief(x) for x in sow_all[-5:]],
            "source_tags": [
                source_tag("SD_XM_ZHUCHENG_ANALYSIS", local_latest.get("published_at"), sources)
            ]
            if local_latest
            else [missing_tag()],
            "fallback_warning": None,
            "national_reference": nat_signal,
        }
    else:
        result = dict(nat_signal)
        if result.get("evaluable"):
            result["source_tags"] = list(result.get("source_tags", []))
            result["fallback_warning"] = rules["signal_a"]["fallback_warning"]
        result["national_reference"] = None
        if not local_latest:
            result["local_missing_note"] = "诸城能繁母猪专项分析缺失，使用全国官方代理"

    result["key"] = "A"
    result["label"] = rules["signal_a"]["label"]
    result["cadence"] = rules["signal_a"]["cadence"]
    result["tone"] = rules["pig_decision"]["signal_tone"]["A"].get(result["state"], "yellow")
    result["thresholds"] = {
        "accelerate_consecutive_more_negative": rules["signal_a"][
            "accelerate_consecutive_more_negative"
        ],
        "valid_days_local": _limit_for(rules, "local_sow"),
        "valid_days_national": _limit_for(rules, "national_sow"),
        "history_max_age_days": history_limit,
    }
    return result


# ---------------------------------------------------------------------------
# B — restocking willingness (weekly)
# ---------------------------------------------------------------------------


def _piglet_condition(
    weeks: list[dict[str, Any]], as_of: str, rules: dict[str, Any]
) -> dict[str, Any]:
    b = rules["signal_b"]
    max_gap = int(rules["freshness_days"]["weekly_report_max_gap_days"])
    all_weeks = _available(weeks, as_of)
    all_weeks = sorted(all_weeks, key=lambda x: x.get("published_at") or "")
    if not all_weeks:
        return {"evaluable": False, "met": False, "why": "没有山东省级周报", "series": []}
    latest = all_weeks[-1]
    fresh, age = _is_fresh(as_of, latest.get("published_at"), _limit_for(rules, "province_weekly"))
    if not fresh:
        return {
            "evaluable": False,
            "met": False,
            "why": f"最新山东周报不在 { _limit_for(rules, 'province_weekly') } 天有效期内（{age} 天）",
            "series": [],
            "latest": latest,
        }
    # Use the strictly chronological report sequence. A missing piglet field breaks
    # the sequence and is treated as missing evidence (not filled from another week).
    series = [w for w in all_weeks if w.get("piglet_price") is not None]
    if not series or series[-1].get("url") != latest.get("url"):
        return {
            "evaluable": False,
            "met": False,
            "why": "最新一期山东周报未提取到仔猪销售均价",
            "series": series,
            "latest": latest,
        }
    k = int(b["province_piglet_no_new_low_weeks"])
    lookback = int(b["province_piglet_lookback_weeks"])
    min_prior = int(b["province_piglet_min_prior_weeks"])
    if len(series) < k + min_prior:
        return {
            "evaluable": False,
            "met": False,
            "why": f"仔猪价周序列不足（需要至少 {k + min_prior} 周，当前 {len(series)} 周）",
            "series": series,
            "latest": latest,
        }
    last_points = series[-k:]
    # These are the "连续 k 周" candidates. They must be adjacent weekly reports.
    if len(last_points) >= 2:
        gap = (
            parse_date(last_points[-1].get("published_at"))
            - parse_date(last_points[-2].get("published_at"))
        ).days
        if gap > max_gap:
            return {
                "evaluable": False,
                "met": False,
                "why": f"最近两期周报间隔 {gap} 天，超过连续周阈值 {max_gap} 天",
                "series": series,
                "latest": latest,
            }
    checks: list[dict[str, Any]] = []
    for idx in range(len(series) - k, len(series)):
        prior = series[max(0, idx - lookback) : idx][-lookback:]
        if len(prior) < min_prior:
            return {
                "evaluable": False,
                "met": False,
                "why": f"用于判断创新低的先验周数不足（需要至少 {min_prior} 周）",
                "series": series,
                "latest": latest,
            }
        low = min(float(x["piglet_price"]) for x in prior)
        low_row = min(prior, key=lambda x: float(x["piglet_price"]))
        current_context = series[idx]
        current_val = float(current_context["piglet_price"])
        checks.append(
            {
                "published_at": current_context.get("published_at"),
                "week": current_context.get("week"),
                "value": current_val,
                "prior_min": low,
                "prior_min_date": low_row.get("published_at"),
                "prior_weeks": len(prior),
                "not_new_low": current_val >= low,
            }
        )
    met = all(c["not_new_low"] for c in checks)
    return {
        "evaluable": True,
        "met": met,
        "why": (
            f"最近 {k} 周仔猪价均不低于各自此前 {lookback} 周最低值 → 连续 {k} 周不创新低"
            if met
            else f"最近 {k} 周中至少一周创出此前 {lookback} 周新低，尚未形成连续 {k} 周不创新低"
        ),
        "series": series,
        "latest": latest,
        "checks": checks,
        "latest_piglet_price": float(latest["piglet_price"]),
        "age_days": age,
    }


def evaluate_signal_b(ctx: dict[str, Any], as_of: str) -> dict[str, Any]:
    rules, sources, local = ctx["rules"], ctx["sources"], ctx["local"]
    b = rules["signal_b"]
    narrative_limit = _limit_for(rules, "local_narrative")
    articles = _available(local.get("local_articles", []), as_of)
    articles = sorted(articles, key=lambda x: x.get("published_at") or "")
    latest_article = articles[-1] if articles else None
    local_age = age_days(as_of, latest_article.get("published_at")) if latest_article else None
    local_valid = bool(local_age is not None and 0 <= local_age <= narrative_limit)
    matched_phrase: str | None = None
    if latest_article and local_valid:
        for phrase in b["local_weak_phrases"]:
            if phrase in (latest_article.get("body_text") or ""):
                matched_phrase = phrase
                break
    local_check = {
        "evaluable": bool(latest_article and local_valid),
        "valid": bool(latest_article and local_valid),
        "published_at": latest_article.get("published_at") if latest_article else None,
        "age_days": local_age,
        "valid_for_days": narrative_limit,
        "phrase_found": matched_phrase,
        "phrases": b["local_weak_phrases"],
        "title": latest_article.get("title") if latest_article else None,
        "url": latest_article.get("url") if latest_article else None,
        "note": (
            f"最新专项分析明确出现“{matched_phrase}”，按规则优先于省报仔猪价"
            if matched_phrase
            else (
                "最新专项分析未出现“补栏意愿低迷/弱/不足”表述；不拿更早文章覆盖省报仔猪价"
                if latest_article and local_valid
                else "最新专项分析缺失或超过文字信号有效期"
            )
        ),
    }
    province_check = _piglet_condition(ctx["province"].get("weeks", []), as_of, rules)
    if matched_phrase:
        state_key = "local_weak"
        state = b["local_state_weak"]
        evaluable = True
        mode = "local"
        rule_id = "B-LOCAL-WEAK"
        source_tags = [
            source_tag(
                "SD_XM_ZHUCHENG_ANALYSIS", latest_article.get("published_at"), sources
            )
        ]
        why = local_check["note"]
    elif province_check.get("evaluable"):
        evaluable = True
        mode = "province"
        if province_check.get("met"):
            state_key = "province_bottom"
            state = b["province_state_bottom"]
            rule_id = "B-PROVINCE-BOTTOM"
        else:
            state_key = "none"
            state = b["state_none"]
            rule_id = "B-NONE"
        source_tags = [
            source_tag(
                "SD_XM_WEEKLY",
                province_check.get("latest", {}).get("published_at"),
                sources,
            )
        ]
        why = province_check.get("why", "")
    else:
        state_key = "unavailable"
        state = b["state_unavailable"]
        evaluable = False
        mode = "unavailable"
        rule_id = "B-UNAVAILABLE"
        source_tags = []
        why = province_check.get("why", "没有可用的省级仔猪价或本地文字信号")

    # Attach last 16 weeks for charts/small tables.
    series = province_check.get("series") or []
    result: dict[str, Any] = {
        "key": "B",
        "label": b["label"],
        "cadence": b["cadence"],
        "evaluable": evaluable,
        "mode": mode,
        "state_key": state_key,
        "state": state,
        "rule_id": rule_id,
        "tone": "green" if state_key == "province_bottom" else "yellow",
        "why": why,
        "source_tags": source_tags,
        "local_check": local_check,
        "province_check": province_check,
        "latest_piglet_price": province_check.get("latest_piglet_price"),
        "history": [
            {
                "week": w.get("week"),
                "published_at": w.get("published_at"),
                "value": w.get("piglet_price"),
                "region": "山东省级代理",
            }
            for w in series[-16:]
        ],
        "thresholds": {
            "no_new_low_weeks": b["province_piglet_no_new_low_weeks"],
            "lookback_weeks": b["province_piglet_lookback_weeks"],
            "min_prior_weeks": b["province_piglet_min_prior_weeks"],
            "local_narrative_valid_days": narrative_limit,
        },
    }
    if not result["source_tags"]:
        result["source_tags"] = [missing_tag()]
    return result


# ---------------------------------------------------------------------------
# Pig-grain recovery confirmation
# ---------------------------------------------------------------------------


def evaluate_pig_grain(ctx: dict[str, Any], as_of: str) -> dict[str, Any]:
    rules, sources, local = ctx["rules"], ctx["sources"], ctx["local"]
    g = rules["pig_grain_recovery"]
    rows = [
        r
        for r in _available(local.get("zhuwang_daily", []), as_of)
        if r.get("date")
        and r["date"] <= as_of
        and r.get("pig_grain_ratio") is not None
    ]
    rows.sort(key=lambda r: r["date"])
    if not rows:
        return {
            "evaluable": False,
            "recovered": False,
            "value": None,
            "label": g["label"],
            "rule_id": g["rule_id"],
            "why": "没有诸城本地猪粮比",
            "source_tags": [missing_tag()],
            "thresholds": {
                "deep_loss_ceiling": g["deep_loss_ceiling"],
                "lookback_days": g["lookback_days"],
                "min_rebound_points": g["min_rebound_points"],
            },
            "series": [],
        }
    latest = rows[-1]
    fresh, age = _is_fresh(as_of, latest["date"], _limit_for(rules, "local_hog_price"))
    if not fresh:
        return {
            "evaluable": False,
            "recovered": False,
            "value": float(latest["pig_grain_ratio"]),
            "label": g["label"],
            "rule_id": g["rule_id"],
            "why": f"最新诸城猪粮比已过期（{age} 天 > {_limit_for(rules, 'local_hog_price')} 天）",
            "source_tags": [source_tag("ZHUWANG_ZHUCENG", latest["date"], sources)],
            "thresholds": {
                "deep_loss_ceiling": g["deep_loss_ceiling"],
                "lookback_days": g["lookback_days"],
                "min_rebound_points": g["min_rebound_points"],
            },
            "series": [],
        }
    start = parse_date(latest["date"]) - timedelta(days=int(g["lookback_days"]))
    window = [r for r in rows if parse_date(r["date"]) >= start]
    min_obs = int(g["min_observations_in_lookback"])
    evaluable = len(window) >= min_obs
    if not evaluable:
        return {
            "evaluable": False,
            "recovered": False,
            "value": float(latest["pig_grain_ratio"]),
            "label": g["label"],
            "rule_id": g["rule_id"],
            "why": f"回看 {g['lookback_days']} 日仅有 {len(window)} 个猪粮比观测，少于 {min_obs} 个，无法确认是否从深度亏损区回升",
            "source_tags": [source_tag("ZHUWANG_ZHUCENG", latest["date"], sources)],
            "thresholds": {
                "deep_loss_ceiling": g["deep_loss_ceiling"],
                "lookback_days": g["lookback_days"],
                "min_rebound_points": g["min_rebound_points"],
            },
            "series": [],
        }
    min_row = min(window, key=lambda r: float(r["pig_grain_ratio"]))
    min_val = float(min_row["pig_grain_ratio"])
    current = float(latest["pig_grain_ratio"])
    ceiling = float(g["deep_loss_ceiling"])
    rebound = current - min_val
    recovered = bool(
        current >= ceiling
        and min_val < ceiling
        and rebound >= float(g["min_rebound_points"])
    )
    if current < ceiling:
        why = f"最新 {current:.2f} 仍低于 {ceiling:.2f} 的深度亏损区上界，未满足“从深度亏损区回升”"
    elif min_val >= ceiling:
        why = f"回看 {g['lookback_days']} 日最低 {min_val:.2f} 未进入深度亏损区（< {ceiling:.2f}）"
    elif rebound < float(g["min_rebound_points"]):
        why = f"较区间低点仅回升 {rebound:.2f}，小于阈值 {g['min_rebound_points']:.2f}"
    else:
        why = (
            f"最新 {current:.2f} ≥ {ceiling:.2f}，且较 {g['lookback_days']} 日低点 {min_val:.2f}"
            f"（{min_row['date']}）回升 {rebound:.2f}，满足回升确认"
        )
    return {
        "evaluable": True,
        "recovered": recovered,
        "value": current,
        "label": g["label"],
        "rule_id": g["rule_id"],
        "why": why,
        "source_tags": [source_tag("ZHUWANG_ZHUCENG", latest["date"], sources)],
        "as_of_date": latest["date"],
        "age_days": age,
        "lookback_min": min_val,
        "lookback_min_date": min_row["date"],
        "lookback_observations": len(window),
        "rebound_points": round(rebound, 2),
        "thresholds": {
            "deep_loss_ceiling": ceiling,
            "lookback_days": g["lookback_days"],
            "min_rebound_points": g["min_rebound_points"],
            "min_observations_in_lookback": min_obs,
        },
        "series": [
            {"date": r["date"], "value": float(r["pig_grain_ratio"])} for r in window
        ],
    }


# ---------------------------------------------------------------------------
# C — local hog price vs local cost, plus local stock vs recent mean
# ---------------------------------------------------------------------------


def choose_local_hog_price(
    ctx: dict[str, Any], as_of: str
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Return (chosen local price observation or None, audited candidate trail)."""
    rules, sources, local, cross = (
        ctx["rules"],
        ctx["sources"],
        ctx["local"],
        ctx["cross"],
    )
    order = rules["source_selection"]["local_hog_price_source_ids"]
    limit = _limit_for(rules, "local_hog_price")
    candidates: list[dict[str, Any]] = []

    def _candidate(
        source_id: str,
        value: float | None,
        observed: str | None,
        published: str | None,
        *,
        quote: str | None = None,
        url: str | None = None,
        title: str | None = None,
        low: float | None = None,
        high: float | None = None,
    ) -> dict[str, Any]:
        age = age_days(as_of, observed)
        fresh = value is not None and age is not None and 0 <= age <= limit
        return {
            "source_id": source_id,
            "value": value,
            "as_of_date": observed,
            "published_at": published,
            "age_days": age,
            "limit_days": limit,
            "fresh": fresh,
            "quote": quote,
            "url": url,
            "title": title,
            "low": low,
            "high": high,
        }

    for source_id in order:
        obs_candidate: dict[str, Any] | None = None
        if source_id == "SD_XM_ZHUCHENG_ANALYSIS":
            items = _chrono(
                [
                    x
                    for x in _available(local["official_series"].get("hog_price", []), as_of)
                    if x.get("source_id") == source_id
                ]
            )
            if items:
                x = items[-1]
                obs_candidate = _candidate(
                    source_id,
                    float(x["value"]),
                    x.get("as_of_date"),
                    x.get("published_at"),
                    quote=x.get("quote"),
                    url=x.get("url"),
                    title=x.get("title"),
                )
        elif source_id == "ZHUWANG_ZHUCENG":
            rows = [
                r
                for r in local.get("zhuwang_daily", [])
                if r.get("date")
                and r["date"] <= as_of
                and r.get("outer") is not None
            ]
            rows.sort(key=lambda r: r["date"])
            if rows:
                r = rows[-1]
                obs_candidate = _candidate(
                    source_id,
                    float(r["outer"]),
                    r["date"],
                    r["date"],
                    quote=f"生猪(外三元) {r['outer']} 元/公斤",
                    url="https://zhujia.zhuwang.com.cn/pigprice-370782.shtml",
                    title="中国养猪网 · 诸城市生猪价格",
                )
        elif source_id == "SOOZHU_SHANDONG_COUNTY":
            sz = (cross or {}).get("soozhu") or {}
            row = sz.get("latest_zhucheng")
            if row and row.get("date") and row["date"] <= as_of:
                obs_candidate = _candidate(
                    source_id,
                    float(row["value"]),
                    row["date"],
                    row["date"],
                    quote=" | ".join(
                        [
                            row.get("province", "山东省"),
                            row.get("city", "潍坊市"),
                            row.get("county", "诸城市"),
                            str(row.get("value")),
                            row.get("unit", "元/公斤"),
                        ]
                    ),
                    url=row.get("url"),
                    title=row.get("title"),
                )
        if obs_candidate is None:
            candidates.append(
                {
                    "source_id": source_id,
                    "value": None,
                    "fresh": False,
                    "status": "no_data",
                    "status_text": "无记录",
                }
            )
            continue
        if obs_candidate["fresh"]:
            obs_candidate["status"] = "selected"
            obs_candidate["status_text"] = "采用（最高顺位本地有效价）"
            candidates.append(obs_candidate)
            chosen = {
                "kind": "hog_price",
                "value": obs_candidate["value"],
                "as_of_date": obs_candidate["as_of_date"],
                "published_at": obs_candidate["published_at"],
                "source_id": source_id,
                "url": obs_candidate["url"],
                "title": obs_candidate["title"],
                "quote": obs_candidate["quote"],
                "unit": "元/公斤",
            }
            return chosen, candidates
        obs_candidate["status"] = "stale"
        obs_candidate["status_text"] = f"过期（{obs_candidate['age_days']} 天 > {limit} 天）"
        candidates.append(obs_candidate)
    # No source in the configured priority list produced a fresh local price.
    return None, candidates


def _latest_local_cost(ctx: dict[str, Any], as_of: str) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    rules, sources = ctx["rules"], ctx["sources"]
    items = _chrono(
        _available(ctx["local"]["official_series"].get("cost", []), as_of)
    )
    if not items:
        return None, {"fresh": False, "reason": "没有诸城综合成本记录", "limit_days": _limit_for(rules, "local_cost")}
    latest = items[-1]
    fresh, age = _is_fresh(as_of, latest.get("as_of_date"), _limit_for(rules, "local_cost"))
    meta = {
        "fresh": fresh,
        "age_days": age,
        "limit_days": _limit_for(rules, "local_cost"),
        "reason": (
            "最新本地综合成本在有效期内"
            if fresh
            else f"综合成本过期（{age} 天 > {_limit_for(rules, 'local_cost')} 天）"
        ),
    }
    if not fresh:
        return latest, meta
    return latest, meta


def evaluate_signal_c(ctx: dict[str, Any], as_of: str) -> dict[str, Any]:
    rules, sources, local = ctx["rules"], ctx["sources"], ctx["local"]
    ccfg = rules["signal_c"]
    history_limit = int(rules["freshness_days"]["history_max_age_days"])
    fresh_age = _limit_for(rules, "local_stock")
    sow_stock_source = "SD_XM_ZHUCHENG_ANALYSIS"
    stock_items = _chrono(
        [
            x
            for x in _available(local["official_series"].get("stock", []), as_of)
            if x.get("source_id") == sow_stock_source
        ]
    )
    stock_latest = stock_items[-1] if stock_items else None
    stock_age = age_days(as_of, stock_latest.get("as_of_date")) if stock_latest else None
    stock_fresh = bool(
        stock_latest and stock_age is not None and 0 <= stock_age <= fresh_age
    )
    price_obs, price_trail = choose_local_hog_price(ctx, as_of)
    cost_latest, cost_meta = _latest_local_cost(ctx, as_of)
    missing: list[str] = []
    if not stock_latest:
        missing.append("诸城生猪存栏")
    elif not stock_fresh:
        missing.append(f"诸城生猪存栏（已过期 {stock_age} 天）")
    if not price_obs:
        missing.append("诸城出栏均价（本地有效价）")
    if not cost_latest:
        missing.append("诸城养殖综合成本")
    elif not cost_meta["fresh"]:
        missing.append(cost_meta["reason"])

    price_source_tags = []
    if price_obs:
        price_source_tags.append(
            source_tag(price_obs["source_id"], price_obs["as_of_date"], sources)
        )
    cost_source_tags = []
    if cost_latest:
        cost_source_tags.append(
            source_tag("SD_XM_ZHUCHENG_ANALYSIS", cost_latest.get("published_at"), sources)
        )
    stock_source_tags = []
    if stock_latest:
        stock_source_tags.append(
            source_tag("SD_XM_ZHUCHENG_ANALYSIS", stock_latest.get("published_at"), sources)
        )

    result: dict[str, Any] = {
        "key": "C",
        "label": ccfg["label"],
        "cadence": ccfg["cadence"],
        "evaluable": False,
        "mode": "local",
        "state_key": "unavailable",
        "state": ccfg["states"]["unavailable"],
        "rule_id": "C-UNAVAILABLE",
        "why": "；".join(missing) if missing else "本地数据不足，不能评估出栏压力",
        "source_tags": stock_source_tags + price_source_tags + cost_source_tags or [missing_tag()],
        "stock": _obs_brief(stock_latest),
        "stock_age_days": stock_age,
        "stock_fresh": stock_fresh,
        "stock_limit_days": fresh_age,
        "price": _obs_brief(price_obs),
        "price_source_id": price_obs.get("source_id") if price_obs else None,
        "price_trail": price_trail,
        "cost": _obs_brief(cost_latest),
        "cost_meta": cost_meta,
        "recent_stock_mean": None,
        "recent_stock_basis": [],
        "mean_comparison": None,
        "price_vs_cost": None,
        "thresholds": {
            "stock_recent_mean_prior_observations": ccfg["stock_recent_mean_prior_observations"],
            "stock_recent_mean_min_prior_observations": ccfg[
                "stock_recent_mean_min_prior_observations"
            ],
            "stock_mean_deadband_pct": ccfg["stock_mean_deadband_pct"],
            "valid_days_stock": fresh_age,
            "valid_days_price": _limit_for(rules, "local_hog_price"),
            "valid_days_cost": _limit_for(rules, "local_cost"),
        },
    }
    if missing:
        result["tone"] = rules["pig_decision"]["signal_tone"]["C"].get(
            result["state"], "yellow"
        )
        return result

    assert stock_latest is not None and price_obs is not None and cost_latest is not None
    # The mean is a historical baseline. Freshness is checked for the *latest*
    # state observations above; old observations are used only as history, never
    # presented as today's value.
    usable_history = []
    for item in stock_items:
        age = age_days(as_of, item.get("as_of_date"))
        if age is None or age < 0 or age > history_limit:
            continue
        usable_history.append(item)
    prior = usable_history[:-1]
    n_prior = int(ccfg["stock_recent_mean_prior_observations"])
    min_prior = int(ccfg["stock_recent_mean_min_prior_observations"])
    basis = prior[-n_prior:] if n_prior > 0 else []
    if len(basis) < min_prior:
        result["why"] = f"近期均值历史不足：需要至少 {min_prior} 个此前存栏观测，实际 {len(basis)} 个"
        result["rule_id"] = "C-UNAVAILABLE"
        result["missing_detail"] = "近期存栏均值历史"
        result["source_tags"] = stock_source_tags + price_source_tags + cost_source_tags
        result["tone"] = rules["pig_decision"]["signal_tone"]["C"].get(
            result["state"], "yellow"
        )
        return result
    mean_val = round(mean(float(x["value"]) for x in basis), 2)
    current_stock = float(stock_latest["value"])
    deadband = float(ccfg["stock_mean_deadband_pct"])
    high_cut = mean_val * (1 + deadband / 100.0)
    low_cut = mean_val * (1 - deadband / 100.0)
    above_mean = current_stock > high_cut
    below_mean = current_stock < low_cut
    cost_low = float(cost_latest.get("low", cost_latest["value"]))
    cost_high = float(cost_latest.get("high", cost_latest["value"]))
    price_val = float(price_obs["value"])
    below_cost = price_val < cost_low
    above_cost = price_val > cost_high
    inside_cost_band = not below_cost and not above_cost

    result["recent_stock_mean"] = mean_val
    result["recent_stock_basis"] = [_obs_brief(x) for x in basis]
    result["mean_comparison"] = {
        "current": current_stock,
        "mean": mean_val,
        "deadband_pct": deadband,
        "above_mean": above_mean,
        "below_mean": below_mean,
        "difference": round(current_stock - mean_val, 2),
        "difference_pct": round((current_stock / mean_val - 1) * 100, 2) if mean_val else None,
    }
    result["price_vs_cost"] = {
        "price": price_val,
        "cost_low": cost_low,
        "cost_high": cost_high,
        "below_cost": below_cost,
        "above_cost": above_cost,
        "inside_cost_band": inside_cost_band,
        "gap_to_low": round(price_val - cost_low, 2),
        "gap_to_high": round(price_val - cost_high, 2),
    }
    result["evaluable"] = True
    result["source_tags"] = stock_source_tags + price_source_tags + cost_source_tags
    result["age_days"] = {
        "stock": stock_age,
        "price": age_days(as_of, price_obs.get("as_of_date")),
        "cost": cost_meta.get("age_days"),
    }
    if above_mean and below_cost:
        result.update(
            {
                "state_key": "pressure",
                "state": ccfg["states"]["pressure"],
                "rule_id": "C-PRESSURE",
                "why": (
                    f"存栏 {current_stock:g} 万头高于近期均值 {mean_val:g} 万头，"
                    f"且出栏价 {price_val:g} 低于综合成本区间下沿 {cost_low:g} 元/公斤"
                ),
            }
        )
    elif below_mean and above_cost:
        result.update(
            {
                "state_key": "improving",
                "state": ccfg["states"]["improving"],
                "rule_id": "C-IMPROVING",
                "why": (
                    f"存栏 {current_stock:g} 万头低于近期均值 {mean_val:g} 万头，"
                    f"且出栏价 {price_val:g} 高于综合成本区间上沿 {cost_high:g} 元/公斤"
                ),
            }
        )
    else:
        bits: list[str] = []
        if above_mean:
            bits.append("存栏高于近期均值")
        elif below_mean:
            bits.append("存栏低于近期均值")
        else:
            bits.append("存栏处于近期均值附近")
        if below_cost:
            bits.append("价格低于成本")
        elif above_cost:
            bits.append("价格高于成本")
        else:
            bits.append("价格落在成本区间内")
        result.update(
            {
                "state_key": "none",
                "state": ccfg["states"]["none"],
                "rule_id": "C-NONE",
                "why": "、".join(bits) + "，未形成出栏压力大或出栏窗口改善的组合",
            }
        )
    result["tone"] = rules["pig_decision"]["signal_tone"]["C"].get(result["state"], "yellow")
    return result


# ---------------------------------------------------------------------------
# Bull side — manual field first, price only auxiliary
# ---------------------------------------------------------------------------


def _manual_entries(manual: dict[str, Any], rules: dict[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
    entries: dict[str, dict[str, Any]] = {}
    for entry in manual.get("history") or []:
        month = entry.get("month")
        code = _manual_code(entry.get("value"), rules)
        if not month or code is None:
            continue
        if not re.match(r"^\d{4}-\d{2}$", str(month)):
            continue
        rec = dict(entry)
        rec["value"] = code
        rec["label"] = rules["cow"]["allowed_values"][code]
        entries[month] = rec  # history is stored chronologically; last wins
    # Backward/forward compatible direct top-level value.
    top_code = _manual_code(manual.get("value"), rules)
    top_month = manual.get("effective_month")
    if top_code and top_month and re.match(r"^\d{4}-\d{2}$", str(top_month)):
        entries.setdefault(
            str(top_month),
            {
                "month": top_month,
                "value": top_code,
                "label": rules["cow"]["allowed_values"][top_code],
                "recorded_at": manual.get("updated_at"),
                "recorded_by": manual.get("updated_by"),
            },
        )
    return [entries[m] for m in sorted(entries)], None


def _cow_price_state(ctx: dict[str, Any], as_of: str) -> dict[str, Any]:
    rules, sources, local = ctx["rules"], ctx["sources"], ctx["local"]
    cow = rules["cow"]
    local_limit = _limit_for(rules, "local_beef_price")
    province_limit = _limit_for(rules, "province_cattle")
    # If a future manual/local single-point series is ever supplied, it is used
    # first when fresh. The current site has no local single-point series.
    local_rows = _chrono(_available(local.get("beef_price", []), as_of))
    if local_rows:
        lr = local_rows[-1]
        lf, lage = _is_fresh(as_of, lr.get("as_of_date"), local_limit)
        if lf:
            return {
                "kind": "local",
                "evaluable": True,
                "value": float(lr["value"]),
                "yoy_pct": lr.get("yoy_pct"),
                "wow_pct": lr.get("wow_pct"),
                "date": lr.get("as_of_date"),
                "published_at": lr.get("published_at"),
                "age_days": lage,
                "source_id": lr.get("source_id", "LOCAL_BEEF"),
                "source_tag": source_tag(lr.get("source_id", "SD_XM_ZHUCHENG_ANALYSIS"), lr.get("published_at") or lr.get("as_of_date"), sources),
                "is_province_proxy": False,
                "single_point_missing": False,
                "sustained_low": False,
            }
    weeks = _chrono(_available(ctx["province"].get("weeks", []), as_of))
    if not weeks or weeks[-1].get("live_cattle_price") is None:
        return {
            "kind": "province_proxy",
            "evaluable": False,
            "value": None,
            "date": None,
            "published_at": None,
            "source_id": "SD_CATTLE_WEEKLY",
            "source_tag": missing_tag(),
            "is_province_proxy": True,
            "single_point_missing": True,
            "why": "没有可用的山东省级活牛周报价格",
            "sustained_low": False,
        }
    latest = weeks[-1]
    fresh, age = _is_fresh(
        as_of, latest.get("published_at"), province_limit
    )
    if not fresh:
        return {
            "kind": "province_proxy",
            "evaluable": False,
            "value": float(latest["live_cattle_price"]),
            "date": latest.get("published_at"),
            "published_at": latest.get("published_at"),
            "yoy_pct": latest.get("live_cattle_yoy_pct"),
            "wow_pct": latest.get("live_cattle_wow_pct"),
            "age_days": age,
            "source_id": "SD_CATTLE_WEEKLY",
            "source_tag": source_tag("SD_CATTLE_WEEKLY", latest.get("published_at"), sources),
            "is_province_proxy": True,
            "single_point_missing": True,
            "why": f"省级活牛价已过期（{age} 天 > {province_limit} 天）",
            "sustained_low": False,
        }
    price = float(latest["live_cattle_price"])
    yoy = latest.get("live_cattle_yoy_pct")
    wow = latest.get("live_cattle_wow_pct")
    cattle_series = [w for w in weeks if w.get("live_cattle_price") is not None]
    # "持续 N 周" is evaluated only over adjacent weekly reports.
    low_weeks = int(cow["low_price_sustained_weeks"])
    tail = cattle_series[-low_weeks:]
    consecutive = True
    if len(tail) < low_weeks:
        consecutive = False
    else:
        for prev, curr in zip(tail, tail[1:]):
            gap = (
                parse_date(curr["published_at"]) - parse_date(prev["published_at"])
            ).days
            if gap > int(rules["freshness_days"]["weekly_report_max_gap_days"]):
                consecutive = False
                break
    sustained_low = (
        consecutive and len(tail) == low_weeks and all(float(x["live_cattle_price"]) < float(cow["low_price_yuan_kg"]) for x in tail)
    )
    high = price > float(cow["high_price_yuan_kg"])
    if cow.get("high_requires_positive_yoy", True):
        high = high and yoy is not None and float(yoy) > 0
    if sustained_low:
        code = "low"
        rule_id = cow["rule_ids"]["price_low"]
        text = cow["outputs"]["price_low"]
    elif high:
        code = "high"
        rule_id = cow["rule_ids"]["price_high"]
        text = cow["outputs"]["price_high"]
    else:
        code = "mid"
        rule_id = "BOV-PRICE-CALIBRATION"
        text = cow["outputs"]["price_mid"]
    return {
        "kind": "province_proxy",
        "evaluable": True,
        "value": price,
        "yoy_pct": yoy,
        "wow_pct": wow,
        "date": latest.get("published_at"),
        "published_at": latest.get("published_at"),
        "age_days": age,
        "source_id": "SD_CATTLE_WEEKLY",
        "source_tag": source_tag("SD_CATTLE_WEEKLY", latest.get("published_at"), sources),
        "is_province_proxy": True,
        "single_point_missing": True,
        "calibration_code": code,
        "calibration_text": text,
        "calibration_rule_id": rule_id,
        "low_threshold": float(cow["low_price_yuan_kg"]),
        "high_threshold": float(cow["high_price_yuan_kg"]),
        "sustained_low": sustained_low,
        "high_condition": high,
        "low_weeks_checked": low_weeks,
        "recent_series": [
            {
                "published_at": w.get("published_at"),
                "value": float(w["live_cattle_price"]),
                "yoy_pct": w.get("live_cattle_yoy_pct"),
                "wow_pct": w.get("live_cattle_wow_pct"),
            }
            for w in cattle_series[-12:]
        ],
        "why": (
            f"活牛价 {price:g} 元/公斤，同比 {yoy:g}% "
            if yoy is not None
            else f"活牛价 {price:g} 元/公斤 "
        )
        + (f"处于盈利区（>{cow['high_price_yuan_kg']:g} 且同比为正）" if high else "")
        + (f"连续 {low_weeks} 周低于 {cow['low_price_yuan_kg']:g}" if sustained_low else "")
        + ("" if high or sustained_low else "未确认处于持续亏损或盈利区"),
    }


def evaluate_cow(ctx: dict[str, Any], as_of: str) -> dict[str, Any]:
    rules, sources, local = ctx["rules"], ctx["sources"], ctx["local"]
    cow = rules["cow"]
    manual = local.get("zhu_mother_ratio_manual") or {}
    entries, _ = _manual_entries(manual, rules)
    latest_manual = entries[-1] if entries else None
    manual_value = latest_manual["value"] if latest_manual else None
    manual_month = latest_manual["month"] if latest_manual else None
    manual_month_valid = bool(
        manual_month
        and is_valid_manual_month(manual_month, as_of, cow["valid_month_policy"])
    )
    streak = 0
    if latest_manual and manual_value == "high":
        by_month = {e["month"]: e for e in entries}
        m = manual_month
        # Guard against malformed months before walking backwards.
        while m and re.match(r"^\d{4}-\d{2}$", m) and by_month.get(m, {}).get("value") == "high":
            streak += 1
            m = previous_month(m)
            if streak > 120:
                break
    manual_state: str
    if not latest_manual or not manual_month_valid:
        manual_state = "missing"
    elif manual_value in {"low", "normal"}:
        manual_state = "low_normal"
    elif manual_value == "high" and streak < int(cow["high_min_consecutive_months"]):
        manual_state = "high_unconfirmed"
    else:
        manual_state = "high_confirmed"
    price = _cow_price_state(ctx, as_of)
    calibration_code = price.get("calibration_code", "unavailable")
    calibration_text = price.get("calibration_text") or (
        "山东省级活牛价数据缺失或过期，仅保留价格辅助位，不改变母牛字段优先。"
    )
    if manual_state == "missing":
        output = cow["outputs"]["missing"]
        rule_id = cow["rule_ids"]["missing"]
        tone = cow["tone"]["missing"]
    elif manual_state == "low_normal":
        output = cow["outputs"]["low_normal"]
        rule_id = cow["rule_ids"]["low_normal"]
        tone = cow["tone"]["low_normal"]
    elif manual_state == "high_unconfirmed":
        output = cow["outputs"]["high_unconfirmed"]
        rule_id = cow["rule_ids"]["high_unconfirmed"]
        tone = cow["tone"]["high_unconfirmed"]
    else:
        output = cow["outputs"]["high_confirmed_base"] + "；" + calibration_text
        rule_id = cow["rule_ids"]["high_confirmed"]
        tone = (
            cow["tone"]["high_confirmed_profit"]
            if calibration_code == "high"
            else cow["tone"]["high_confirmed_watch"]
        )
    age = age_days(as_of, manual_month + "-01") if manual_month else None
    return {
        "key": "cow",
        "label": "牛端综合建议",
        "evaluable": manual_state != "missing",
        "manual_state": manual_state,
        "output": output,
        "rule_id": rule_id,
        "tone": tone,
        "core_signal_note": cow["core_signal_note"],
        "price_proxy_note": cow["price_proxy_note"],
        "province_proxy_note": cow["province_proxy_note"],
        "manual": {
            "field": cow["manual_field"],
            "valid": bool(latest_manual and manual_month_valid),
            "value": manual_value,
            "label": latest_manual["label"] if latest_manual else None,
            "effective_month": manual_month,
            "updated_at": latest_manual.get("recorded_at") if latest_manual else None,
            "updated_by": latest_manual.get("recorded_by") if latest_manual else None,
            "streak_months": streak,
            "required_months": int(cow["high_min_consecutive_months"]),
            "month_valid": manual_month_valid,
            "history": entries[-12:],
            "why": (
                "zhu_mother_ratio_manual 未录入"
                if not latest_manual
                else (
                    f"最新手动记录为 {manual_month}，已超过“当月或上月”有效期"
                    if not manual_month_valid
                    else f"最新手动记录 {manual_month}：{latest_manual['label']}，偏高连续 {streak} 个月"
                )
            ),
        },
        "price": price,
        "calibration_text": calibration_text,
        "calibration_code": calibration_code,
        "calibration_rule_id": price.get("calibration_rule_id"),
        "low_threshold": float(cow["low_price_yuan_kg"]),
        "high_threshold": float(cow["high_price_yuan_kg"]),
    }


# ---------------------------------------------------------------------------
# Gate and final pig decision
# ---------------------------------------------------------------------------


def _condition_met(cond: dict[str, Any], signals: dict[str, Any], ratio: dict[str, Any]) -> bool:
    if cond["kind"] == "signal":
        sig = signals[cond["signal"]]
        return bool(sig.get("evaluable") and sig.get("state") == cond["equals"])
    if cond["kind"] == "pig_grain_recovery":
        return bool(ratio.get("evaluable") and ratio.get("recovered") == cond["equals"])
    return False


def evaluate_pig(ctx: dict[str, Any], as_of: str) -> dict[str, Any]:
    rules = ctx["rules"]
    a = evaluate_signal_a(ctx, as_of)
    b = evaluate_signal_b(ctx, as_of)
    ratio = evaluate_pig_grain(ctx, as_of)
    c = evaluate_signal_c(ctx, as_of)
    signals = {"A": a, "B": b, "C": c}
    decision = rules["pig_decision"]
    gate_fields = {
        "A": a.get("evaluable", False),
        "B": b.get("evaluable", False),
        "C": c.get("evaluable", False),
        "pig_grain_recovery": ratio.get("evaluable", False),
    }
    gate_pass = all(gate_fields.values()) if decision.get("require_all_signals_evaluable", True) else True
    gate_missing: list[str] = []
    if not gate_fields["A"]:
        gate_missing.append("A · 能繁母猪产能方向")
    if not gate_fields["B"]:
        gate_missing.append("B · 补栏意愿")
    if not gate_fields["C"]:
        gate_missing.append("C · 出栏压力")
    if not gate_fields["pig_grain_recovery"]:
        gate_missing.append("猪粮比回升确认")

    rule_table: list[dict[str, Any]] = []
    potential: list[dict[str, Any]] = []
    for rule in decision["rules"]:
        conditions = []
        for cond in rule["when"]:
            met = _condition_met(cond, signals, ratio)
            if cond["kind"] == "signal":
                label = f"{cond['signal']}={cond['equals']}"
            else:
                label = "猪粮比从深度亏损区回升"
            conditions.append({"label": label, "met": met})
        matched = all(x["met"] for x in conditions)
        row = {
            "id": rule["id"],
            "output": rule["output"],
            "tone": rule["tone"],
            "one_liner": rule["one_liner"],
            "condition_text": rule["condition_text"],
            "conditions": conditions,
            "matched": matched,
        }
        rule_table.append(row)
        if matched:
            potential.append(rule)

    selected: dict[str, Any] | None = None
    conflict_ids: list[str] = []
    pause_trigger: str | None = None
    if not gate_pass:
        pause_trigger = "missing"
        pause_reason = "评估闸门未通过：存在无法评估的信号，按规则暂停操作，不给出方向。"
    elif len(potential) > 1:
        pause_trigger = "conflict"
        conflict_ids = [r["id"] for r in potential]
        pause_reason = "同时命中多条方向规则，视为信号冲突，按规则暂停操作。"
    elif len(potential) == 1:
        selected = potential[0]
        pause_reason = ""
    else:
        pause_trigger = "no_match"
        pause_reason = "A/B/C 及猪粮比均已评估，但没有规则条件同时满足，按规则暂停操作。"

    if selected:
        output = selected["output"]
        tone = selected["tone"]
        rule_id = selected["id"]
        one_liner = selected["one_liner"]
        condition_text = selected["condition_text"]
        rule_reason = condition_text
    else:
        output = decision["pause_output"]
        tone = decision["pause_tone"]
        rule_id = "P-PAUSE"
        one_liner = decision["pause_one_liner"]
        condition_text = "A/B/C 或猪粮比缺失、信号冲突、或没有规则同时满足"
        rule_reason = pause_reason

    # A compact list of missing or unusable inputs for the UI / summary.
    missing_items: list[str] = list(gate_missing)
    if not a.get("evaluable"):
        missing_items.append("能繁母猪环比方向")
    if not b.get("evaluable"):
        missing_items.append("补栏意愿")
    if not c.get("evaluable"):
        missing_items.append("出栏压力")
    if not ratio.get("evaluable"):
        missing_items.append("猪粮比回升确认")
    # Preserve order and uniqueness.
    missing_items = list(dict.fromkeys(missing_items))

    return {
        "signals": signals,
        "ratio": ratio,
        "gate_pass": gate_pass,
        "gate_fields": gate_fields,
        "gate_missing": gate_missing,
        "rule_table": rule_table,
        "potential_rule_ids": [r["id"] for r in potential],
        "conflict_rule_ids": conflict_ids,
        "pause_trigger": pause_trigger,
        "pause_reason": pause_reason if pause_trigger else "",
        "selected_rule": selected,
        "output": output,
        "tone": tone,
        "rule_id": rule_id,
        "one_liner": one_liner,
        "condition_text": condition_text,
        "rule_reason": rule_reason,
        "missing_items": missing_items,
    }
