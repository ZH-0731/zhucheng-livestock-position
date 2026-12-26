from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any

import requests

from .paths import CONFIG_DIR, load_json
from .storage import load_data, save_data, upsert_by_key
from .timeutil import now_iso


FIELD_RANGES: dict[str, tuple[float, float]] = {
    "stock_total_wan": (0.0, 1000.0),
    "sow_wan": (0.0, 150.0),
    "sow_mom_pct": (-100.0, 100.0),
    "hog_price_yuan_kg": (0.0, 100.0),
    "cost_low_yuan_kg": (0.0, 50.0),
    "cost_high_yuan_kg": (0.0, 50.0),
}


def _prompt(article: dict[str, Any], config: dict[str, Any]) -> tuple[str, str]:
    system = (
        "你是公告字段抽取器，不是分析师。只能逐字抽取文章明确写出的数值或原句；"
        "不得估算、推断、补全、预测、评价、给建议或判断信号。"
        "没有明确写出的字段设为 null。不得输出“补栏窗口”“去化加速”等结论。"
        "只返回一个 JSON 对象，不要 Markdown 代码块。"
    )
    fields = "、".join(config.get("schema_fields", []))
    user = (
        "从下面这篇诸城市生猪专项分析中抽取已公布字段。只抽字段：" + fields + "。\n"
        "字段说明：\n"
        "- stock_total_wan: 生猪存栏总量，万头，数值\n"
        "- sow_wan: 能繁母猪存栏，万头，数值\n"
        "- sow_mom_pct: 文章明确给出的能繁母猪存栏官方环比，百分数数值（下降为负）\n"
        "- hog_price_yuan_kg: 文章明确给出的商品肥猪/生猪出栏均价，元/公斤，数值\n"
        "- cost_low_yuan_kg / cost_high_yuan_kg: 文章明确给出的养殖综合成本区间下/上沿；单点成本两个填相同数值\n"
        "- weak_restock_quote: 只有原文出现“补栏意愿低迷/弱/不足”等明确表述时，逐字抄录相关短句；否则 null\n"
        "- profit_status: 原文明确给出的盈亏状态短句；否则 null\n"
        "- explicit_as_of: 原文对应数据的时点短句（如“截至10月末”）；否则 null\n"
        "每项没有明确原文就返回 null，不得用同比、出栏量或上一期数据推算。\n\n"
        f"标题：{article.get('title', '')}\n发布日期：{article.get('published_at', '')}\n正文：\n"
        + (article.get("body_text") or "")[: int(config.get("max_input_chars", 8000))]
    )
    return system, user


def _parse_json_content(text: str) -> dict[str, Any]:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, flags=re.S)
        if not m:
            raise
        data = json.loads(m.group(0))
    if not isinstance(data, dict):
        raise ValueError("LLM output is not a JSON object")
    return data


def validate_extracted_fields(extracted: dict[str, Any], body_text: str) -> dict[str, Any]:
    """Validate types/ranges and verbatim quotes. Does not judge any direction."""
    errors: list[str] = []
    clean: dict[str, Any] = {}
    for key, (lo, hi) in FIELD_RANGES.items():
        value = extracted.get(key)
        if value is None or value == "":
            clean[key] = None
            continue
        if isinstance(value, bool):
            errors.append(f"{key} 不是数值")
            clean[key] = None
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            errors.append(f"{key} 不是数值：{value!r}")
            clean[key] = None
            continue
        if not (lo <= number <= hi):
            errors.append(f"{key}={number} 超出合理范围 {lo}–{hi}")
            clean[key] = None
            continue
        clean[key] = number
    low, high = clean.get("cost_low_yuan_kg"), clean.get("cost_high_yuan_kg")
    if low is not None and high is not None and low > high:
        errors.append("成本区间下沿大于上沿")
    if low is not None and high is None:
        clean["cost_high_yuan_kg"] = low
    if high is not None and low is None:
        clean["cost_low_yuan_kg"] = high
    if clean.get("cost_low_yuan_kg") is None:
        clean["cost_high_yuan_kg"] = None
    for key in ("weak_restock_quote", "profit_status", "explicit_as_of"):
        value = extracted.get(key)
        if value is None or value == "":
            clean[key] = None
        elif not isinstance(value, str):
            errors.append(f"{key} 不是字符串")
            clean[key] = None
        else:
            clean[key] = value.strip()[:500]
    quote = clean.get("weak_restock_quote")
    if quote:
        norm_body = " ".join((body_text or "").split())
        norm_quote = " ".join(quote.split())
        if norm_quote not in norm_body:
            errors.append("weak_restock_quote 不是正文逐字摘录")
            clean["weak_restock_quote"] = None
    return {"fields": clean, "errors": errors, "valid": len(errors) == 0}


def call_deepseek_extract(article: dict[str, Any], config: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("DEEPSEEK_API_KEY 未设置")
    system, user = _prompt(article, config)
    payload = {
        "model": config.get("model", "deepseek-chat"),
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": config.get("temperature", 0),
        "max_tokens": int(config.get("max_output_tokens", 1600)),
        "response_format": {"type": "json_object"},
        "stream": False,
    }
    resp = requests.post(
        str(config.get("base_url", "https://api.deepseek.com")).rstrip("/") + "/chat/completions",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=60,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"DeepSeek HTTP {resp.status_code}: {resp.text[:300]}")
    result = resp.json()
    content = result["choices"][0]["message"]["content"]
    return _parse_json_content(content), {"usage": result.get("usage", {}), "model": result.get("model")}


def default_queue() -> dict[str, Any]:
    return load_data("review_queue.json")


def queue_extraction_candidates_for_new_articles(
    local_data: dict[str, Any], new_list_items: list[dict[str, Any]]
) -> list[str]:
    """Call DeepSeek for newly collected official analyses; always queue for review."""
    rules = load_json(CONFIG_DIR / "rules.json")
    config = rules.get("ai_extraction", {})
    queue = default_queue()
    existing = {item.get("id") for item in queue.get("items", [])}
    new_urls = {it.get("url") for it in new_list_items}
    messages: list[str] = []
    for article in local_data.get("local_articles", []):
        if article.get("url") not in new_urls:
            continue
        ident = hashlib.sha1(
            f"{article.get('url')}|{config.get('model')}|v1".encode("utf-8")
        ).hexdigest()[:16]
        if ident in existing:
            continue
        try:
            extracted, meta = call_deepseek_extract(article, config)
            validation = validate_extracted_fields(extracted, article.get("body_text") or "")
        except Exception as exc:
            # A failed LLM call is not an error in the public-data pipeline. It
            # simply leaves the deterministic data as the only usable input.
            messages.append(f"DeepSeek 提取失败（未进入信号）：{article.get('title')}: {exc}")
            continue
        queue.setdefault("items", []).append(
            {
                "id": ident,
                "status": "pending",
                "need_review": True,
                "queued_at": now_iso(),
                "article": {
                    "title": article.get("title"),
                    "url": article.get("url"),
                    "published_at": article.get("published_at"),
                },
                "extraction": validation["fields"],
                "validation": validation,
                "model": config.get("model"),
                "usage": meta.get("usage", {}),
                "instruction": "人工核对原文后运行 review approve；批准前绝不进入信号计算。",
            }
        )
        messages.append(
            f"已排队待复核：{article.get('title')}（need_review=true；错误 {len(validation['errors'])}）"
        )
    save_data("review_queue.json", queue)
    return messages


def approve_queue_item(item_id: str, reviewer: str, *, force: bool = False) -> dict[str, Any]:
    """Merge a human-reviewed LLM extraction into the official local series."""
    queue = default_queue()
    item = next((x for x in queue.get("items", []) if x.get("id") == item_id), None)
    if not item:
        raise KeyError(f"review item not found: {item_id}")
    if item.get("status") == "approved":
        raise ValueError("该条目已复核通过；不要重复写入")
    if item.get("status") == "rejected":
        raise ValueError("该条目已拒绝，不能再次批准")
    validation = item.get("validation") or {}
    if validation.get("errors") and not force:
        raise ValueError("该条目验证错误未解决；修复或使用 --force（强烈不建议）")
    if not reviewer.strip():
        raise ValueError("reviewer 不能为空")
    fields = item.get("extraction") or {}
    art = item.get("article") or {}
    local = load_data("zhucheng_local.json")
    pub = art.get("published_at")
    url = art.get("url")
    title = art.get("title")
    now = now_iso()
    review_meta = {
        "reviewed_by": reviewer.strip()[:120],
        "reviewed_at": now,
        "extraction_method": "llm_reviewed",
        "need_review": False,
        "review_source": "manual_review",
        "llm_model": item.get("model"),
    }
    series = local.setdefault("official_series", {})
    added = []

    def _add(kind: str, value: float, extra: dict[str, Any] | None = None) -> None:
        obs = {
            "kind": kind,
            "value": value,
            "as_of_date": pub,
            "published_at": pub,
            "source_id": "SD_XM_ZHUCHENG_ANALYSIS",
            "url": url,
            "title": title,
            "quote": "人工复核后的 LLM 字段抽取",
            "extraction_method": "llm_reviewed",
            **review_meta,
        }
        if extra:
            obs.update(extra)
        upsert_by_key(series.setdefault(kind, []), obs, ("source_id", "url", "as_of_date", "kind"))
        series[kind] = sorted(series[kind], key=lambda x: (x.get("published_at") or "", x.get("as_of_date") or "", x.get("url") or ""))
        added.append(kind)

    if fields.get("stock_total_wan") is not None:
        _add("stock", float(fields["stock_total_wan"]), {"unit": "万头"})
    if fields.get("sow_wan") is not None:
        _add(
            "sow",
            float(fields["sow_wan"]),
            {"unit": "万头", "mom_pct": fields.get("sow_mom_pct")},
        )
    if fields.get("hog_price_yuan_kg") is not None:
        _add("hog_price", float(fields["hog_price_yuan_kg"]), {"unit": "元/公斤"})
    if fields.get("cost_low_yuan_kg") is not None:
        lo = float(fields["cost_low_yuan_kg"])
        hi = float(fields.get("cost_high_yuan_kg") or lo)
        _add("cost", lo, {"unit": "元/公斤", "low": lo, "high": hi})
    save_data("zhucheng_local.json", local)
    item["status"] = "approved"
    item["need_review"] = False
    item["reviewed_by"] = reviewer.strip()[:120]
    item["reviewed_at"] = now
    save_data("review_queue.json", queue)
    return {"id": item_id, "status": "approved", "added_series": sorted(set(added))}


def reject_queue_item(item_id: str, reviewer: str, reason: str = "") -> dict[str, Any]:
    queue = default_queue()
    item = next((x for x in queue.get("items", []) if x.get("id") == item_id), None)
    if not item:
        raise KeyError(f"review item not found: {item_id}")
    item["status"] = "rejected"
    item["need_review"] = True
    item["reviewed_by"] = reviewer.strip()[:120]
    item["reviewed_at"] = now_iso()
    item["review_note"] = reason[:500]
    save_data("review_queue.json", queue)
    return {"id": item_id, "status": "rejected"}
