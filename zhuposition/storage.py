from __future__ import annotations

from copy import deepcopy
from typing import Any

from .paths import data_path, load_json, write_json
from .timeutil import now_iso


def _manual_object() -> dict[str, Any]:
    return {
        "field": "zhu_mother_ratio_manual",
        "value": None,
        "label": None,
        "effective_month": None,
        "updated_at": None,
        "updated_by": None,
        "history": [],
    }


def empty_local() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "region": "山东省潍坊市诸城市",
        "updated_at": None,
        "zhu_mother_ratio_manual": _manual_object(),
        "local_articles": [],
        "official_series": {
            "stock": [],
            "sow": [],
            "hog_price": [],
            "cost": [],
        },
        "zhuwang_daily": [],
        "beef_price": [],
    }


def empty_province() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "updated_at": None,
        "source_id": "SD_XM_WEEKLY",
        "weeks": [],
    }


def empty_national() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "updated_at": None,
        "source_id": "MOA_SOW",
        "series": [],
    }


def empty_cross() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "updated_at": None,
        "zhue": None,
        "soozhu": None,
    }


def empty_regional() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "updated_at": None,
        "references": [],
    }


def empty_queue() -> dict[str, Any]:
    return {"schema_version": 1, "items": []}


def empty_health() -> dict[str, Any]:
    return {"last_run": None, "collectors": {}, "runs": []}


_LOADERS = {
    "zhucheng_local.json": empty_local,
    "province_weekly.json": empty_province,
    "national_sow.json": empty_national,
    "cross_validation.json": empty_cross,
    "regional_beef.json": empty_regional,
    "review_queue.json": empty_queue,
    "source_health.json": empty_health,
}


def load_data(name: str) -> dict[str, Any]:
    default = _LOADERS[name]()
    data = load_json(data_path(name), default)
    # Forward-compatible defaults for files created by an older version.
    for key, value in default.items():
        data.setdefault(key, deepcopy(value))
    if name == "zhucheng_local.json":
        manual = data.setdefault("zhu_mother_ratio_manual", _manual_object())
        for key, value in _manual_object().items():
            manual.setdefault(key, deepcopy(value))
        for key in ("stock", "sow", "hog_price", "cost"):
            data.setdefault("official_series", {}).setdefault(key, [])
    return data


def save_data(name: str, data: dict[str, Any], *, touch: bool = True) -> None:
    if touch:
        data["updated_at"] = now_iso()
    write_json(data_path(name), data)


def upsert_by_key(items: list[dict[str, Any]], new_item: dict[str, Any], key_fields: tuple[str, ...]) -> str:
    """Replace an item with the same identity, otherwise append. Returns action."""
    new_key = tuple(new_item.get(k) for k in key_fields)
    for index, existing in enumerate(items):
        if tuple(existing.get(k) for k in key_fields) == new_key:
            items[index] = new_item
            return "updated"
    items.append(new_item)
    return "added"
