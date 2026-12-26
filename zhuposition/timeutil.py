from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")


def now_dt() -> datetime:
    return datetime.now(TZ)


def now_iso() -> str:
    return now_dt().isoformat(timespec="seconds")


def today_iso() -> str:
    return now_dt().date().isoformat()


def parse_date(value: str | date | None) -> date | None:
    if value is None or isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    value = str(value).strip()
    if not value:
        return None
    # The upstream pages use both "-" and "/" as separators.
    m = re.match(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", value)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def age_days(as_of: str | date, observed: str | date | None) -> int | None:
    observed_date = parse_date(observed)
    if observed_date is None:
        return None
    return (parse_date(as_of) - observed_date).days  # type: ignore[operator]


def add_days(value: str | date, days: int) -> date:
    return parse_date(value) + timedelta(days=days)  # type: ignore[operator]


def month_key(value: str | date) -> str:
    d = parse_date(value)
    return f"{d.year:04d}-{d.month:02d}" if d else ""  # type: ignore[union-attr]


def previous_month(month: str) -> str:
    year, mon = map(int, month.split("-"))
    if mon == 1:
        return f"{year - 1:04d}-12"
    return f"{year:04d}-{mon - 1:02d}"


def next_month(month: str) -> str:
    year, mon = map(int, month.split("-"))
    if mon == 12:
        return f"{year + 1:04d}-01"
    return f"{year:04d}-{mon + 1:02d}"


def _month_serial(month: str) -> int:
    year, mon = map(int, month.split("-"))
    return year * 12 + mon - 1


def months_between(earlier: str, later: str) -> int:
    return _month_serial(later) - _month_serial(earlier)


def month_end(month: str) -> date:
    year, mon = map(int, month.split("-"))
    return date(year, mon, calendar.monthrange(year, mon)[1])


def is_valid_manual_month(month: str, as_of: str | date, policy: str) -> bool:
    as_of_d = parse_date(as_of)
    if as_of_d is None or not month:
        return False
    current = f"{as_of_d.year:04d}-{as_of_d.month:02d}"
    if policy == "current_calendar_month":
        return month == current
    if policy == "current_or_previous_calendar_month":
        return month in {current, previous_month(current)}
    return month == current


def display_cn_date(value: str | date | None) -> str:
    d = parse_date(value)
    if d is None:
        return "待补"
    return f"{d.year:04d}.{d.month:02d}.{d.day:02d}"


def weekday_cn(value: str | date) -> str:
    d = parse_date(value)
    assert d is not None
    return "一二三四五六日"[d.weekday()]

