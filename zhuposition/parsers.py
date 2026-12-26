from __future__ import annotations

import calendar
import re
from datetime import date
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from .timeutil import parse_date


def norm_ws(value: str) -> str:
    return " ".join((value or "").replace("\u3000", " ").split())


def parse_shandong_article(html_text: str, url: str | None = None) -> dict[str, Any]:
    """Parse a 山东省畜牧兽医局 article page.

    The site exposes title/date in meta tags and puts the editorial body in #zoom.
    """
    soup = BeautifulSoup(html_text, "lxml")
    meta: dict[str, str] = {}
    for node in soup.find_all("meta"):
        key = node.get("name") or node.get("property")
        if key:
            meta[str(key).strip().lower()] = node.get("content", "")
    title = norm_ws(meta.get("articletitle", ""))
    if not title:
        raw_title = soup.title.get_text(" ", strip=True) if soup.title else ""
        parts = raw_title.split()
        title = parts[-1] if parts else raw_title
    pub_raw = meta.get("pubdate") or meta.get("publishdate") or ""
    published_at = parse_date(pub_raw)
    if published_at is None:
        m = re.search(r"20\d{2}[-/]\d{1,2}[-/]\d{1,2}", html_text)
        published_at = parse_date(m.group(0)) if m else None
    body = ""
    body_node = soup.select_one("#zoom")
    if body_node is not None:
        raw_lines = body_node.get_text("\n", strip=True).splitlines()
        body = "\n".join(line for line in (norm_ws(x) for x in raw_lines) if line)
    return {
        "title": title,
        "url": url,
        "published_at": published_at.isoformat() if published_at else None,
        "body_text": body,
        "meta": meta,
    }


def parse_article_list(html_text: str, base_url: str) -> list[dict[str, Any]]:
    """Parse the <li><a><b>date</b> lists returned by the Shandong search endpoint."""
    soup = BeautifulSoup(html_text, "lxml")
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for li in soup.find_all("li"):
        anchor = li.find("a", href=True)
        if anchor is None or "/art/" not in anchor["href"]:
            continue
        url = urljoin(base_url, anchor["href"]).split("?")[0]
        if url in seen:
            continue
        seen.add(url)
        text = norm_ws(li.get_text(" ", strip=True))
        m = re.search(r"20\d{2}-\d{1,2}-\d{1,2}", text)
        pub = parse_date(m.group(0)) if m else None
        title = norm_ws(anchor.get("title") or anchor.get_text(" ", strip=True))
        items.append(
            {
                "title": title,
                "url": url,
                "published_at": pub.isoformat() if pub else None,
            }
        )
    return items


_DATE_HINT_RE = re.compile(r"(?:(20\d{2})年)?(\d{1,2})月(初|上旬|中旬|下旬|底|末)?")


def _day_from_suffix(suffix: str | None, year: int, month: int) -> int:
    if suffix == "初":
        return 1
    if suffix == "上旬":
        return 10
    if suffix == "中旬":
        return 20
    return calendar.monthrange(year, month)[1]


def infer_as_of(text_before: str, published_at: str | date | None) -> str | None:
    """Infer the data period date from phrases such as “截至10月末” / “11月底”.

    This deliberately only looks at text immediately before a matched number. If no
    period is stated, the publication date is used as the as-of date (conservative:
    the source published the number on that day).
    """
    pub = parse_date(published_at)
    if pub is None:
        return None
    # A date in an earlier paragraph must not leak into a later metric. Keep the
    # current Chinese sentence (full stop / newline are sentence boundaries);
    # semicolons are intentionally kept because “截至9月初，…；能繁母猪存栏…” shares
    # the date across both clauses.
    window = norm_ws(text_before)[-160:]
    parts = re.split(r"[。\n]+", window)
    window = parts[-1] if parts else window
    date_matches = list(_DATE_HINT_RE.finditer(window))
    if date_matches:
        m = date_matches[-1]
        month = int(m.group(2))
        if 1 <= month <= 12:
            year = pub.year
            if month > pub.month:
                year -= 1
            # Explicit 4-digit years are allowed, but normally unknown and inferred.
            if m.group(1):
                year = int(m.group(1))
            day = _day_from_suffix(m.group(3), year, month)
            return date(year, month, day).isoformat()
    return pub.isoformat()


_STOCK_RE = re.compile(
    r"生猪(?:总)?存栏(?:总量|量)?\s*(?:为|达到)?\s*[：:]?\s*(\d+(?:\.\d+)?)\s*万头"
)
_SOW_RE = re.compile(r"能繁母猪存栏(?:量)?\s*(?:为)?\s*[：:]?\s*(\d+(?:\.\d+)?)\s*万头")
_HOG_PRICE_RE = re.compile(
    r"(?:商品肥猪|肥猪|生猪)出栏均价\s*(?:为)?\s*(\d+(?:\.\d+)?)\s*元/公斤"
)
_COST_RE = re.compile(
    r"(?:养殖)?(?:综合)?成本[^。；\n]{0,30}?(\d+(?:\.\d+)?)\s*"
    r"(?:(?:[-—–~～至到])\s*(\d+(?:\.\d+)?))?\s*元/公斤"
)
_MOM_RE = re.compile(
    r"环比\s*(?:小幅|略有|有所|继续|进一步|明显|大幅|小幅波动)?\s*"
    r"(上升|增长|上涨|增加|提高|回升|下降|减少|回落|降低|下滑|持平|转正|转负)"
    r"\s*(?:约)?\s*([0-9]+(?:\.[0-9]+)?)?\s*%?"
)


_FORECAST_HEADER_RE = re.compile(
    r"^[ \t]*(?:[一二三四五六]、)?[ \t]*(?:后市|后期|后期市场)[^\n]{0,24}(?:预测|研判|展望|走势)",
    re.MULTILINE,
)
_PROFIT_WORDS = ("亏损", "盈利", "赢利", "盈亏", "微利")


def extract_profit_status_quotes(body_text: str, *, max_quotes: int = 4) -> list[str]:
    """Extract explicit current-period profit/loss sentences and drop forecast sections.

    A sentence is only recorded when it is in the article before the forecast
    heading and literally contains a profit/loss term. Nothing is inferred.
    """
    body = body_text or ""
    m = _FORECAST_HEADER_RE.search(body)
    current = body[: m.start()] if m else body
    # Keep paragraph breaks meaningful but normalise within a paragraph.
    sentences: list[str] = []
    for raw in re.split(r"(?<=[。！？])|\n+", current):
        s = norm_ws(raw).strip()
        if not s or not any(word in s for word in _PROFIT_WORDS):
            continue
        if s not in sentences:
            sentences.append(s[:240])
        if len(sentences) >= max_quotes:
            break
    return sentences


def _signed_change(direction: str, magnitude: str | None) -> float | None:
    if direction == "持平":
        return 0.0
    if magnitude is None:
        return None
    value = float(magnitude)
    if direction in {"下降", "减少", "回落", "降低", "下滑", "转负"}:
        return -abs(value)
    if direction in {"上升", "升高", "增长", "上涨", "增加", "提高", "回升", "转正"}:
        return abs(value)
    return None


def parse_mom_after(flat_text: str, start: int, window: int = 62) -> float | None:
    segment = flat_text[start : start + window]
    m = _MOM_RE.search(segment)
    if not m:
        return None
    return _signed_change(m.group(1), m.group(2))


def _make_obs(
    kind: str,
    value: float,
    *,
    article: dict[str, Any],
    as_of: str | None,
    quote: str,
    source_id: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    obs: dict[str, Any] = {
        "kind": kind,
        "value": value,
        "as_of_date": as_of,
        "published_at": article.get("published_at"),
        "source_id": source_id,
        "url": article.get("url"),
        "title": article.get("title"),
        "quote": quote,
        "extraction_method": "rule",
    }
    if extra:
        obs.update(extra)
    return obs


def extract_local_analysis(article: dict[str, Any], source_id: str) -> dict[str, Any]:
    """Extract the deterministic, explicitly stated local observations from an article.

    Only facts present in the source are extracted. Forecast paragraphs are ignored.
    """
    body = article.get("body_text", "")
    flat = norm_ws(body)
    pub = article.get("published_at")
    observations: dict[str, list[dict[str, Any]]] = {
        "stock": [],
        "sow": [],
        "hog_price": [],
        "cost": [],
    }

    stock_m = _STOCK_RE.search(flat)
    if stock_m:
        as_of = infer_as_of(flat[: stock_m.start()], pub)
        observations["stock"].append(
            _make_obs(
                "stock",
                float(stock_m.group(1)),
                article=article,
                as_of=as_of,
                quote=norm_ws(flat[stock_m.start() : stock_m.end()]),
                source_id=source_id,
                extra={"unit": "万头"},
            )
        )

    sow_m = _SOW_RE.search(flat)
    if sow_m:
        as_of = infer_as_of(flat[: sow_m.start()], pub)
        mom = parse_mom_after(flat, sow_m.end())
        quote = norm_ws(flat[sow_m.start() : min(len(flat), sow_m.end() + 32)])
        observations["sow"].append(
            _make_obs(
                "sow",
                float(sow_m.group(1)),
                article=article,
                as_of=as_of,
                quote=quote,
                source_id=source_id,
                extra={"unit": "万头", "mom_pct": mom},
            )
        )

    price_m = _HOG_PRICE_RE.search(flat)
    if price_m:
        as_of = infer_as_of(flat[: price_m.start()], pub)
        observations["hog_price"].append(
            _make_obs(
                "hog_price",
                float(price_m.group(1)),
                article=article,
                as_of=as_of,
                quote=norm_ws(flat[price_m.start() : price_m.end()]),
                source_id=source_id,
                extra={"unit": "元/公斤"},
            )
        )

    cost_m = _COST_RE.search(flat)
    if cost_m:
        low = float(cost_m.group(1))
        high = float(cost_m.group(2)) if cost_m.group(2) else low
        if low > high:
            low, high = high, low
        if 1 <= low <= high <= 50:
            as_of = infer_as_of(flat[: cost_m.start()], pub)
            observations["cost"].append(
                _make_obs(
                    "cost",
                    low,
                    article=article,
                    as_of=as_of,
                    quote=norm_ws(flat[cost_m.start() : cost_m.end()]),
                    source_id=source_id,
                    extra={
                        "unit": "元/公斤",
                        "low": low,
                        "high": high,
                    },
                )
            )

    return {
        "observations": observations,
        "extracted_fields": [k for k, v in observations.items() if v],
    }


def parse_rate_pair(segment: str) -> tuple[float | None, float | None]:
    """Return (yoy_pct, wow_pct) from an article segment after a price value."""
    result: list[float | None] = [None, None]
    for index, phrase in enumerate(("同比", "环比")):
        m = re.search(
            phrase
            + r"\s*(?:为|约)?\s*(升高|增长|上涨|上升|增加|提高|回升|降低|下降|回落|减少|下滑|持平)"
            + r"\s*(?:约)?\s*([0-9]+(?:\.[0-9]+)?)?\s*%",
            segment,
        )
        if m:
            result[index] = _signed_change(m.group(1), m.group(2))
    return result[0], result[1]


def _rate_after(flat: str, end: int) -> tuple[float | None, float | None]:
    segment = flat[end : end + 95]
    # Some issues put the rate more than 95 characters away; widen gracefully.
    yoy = re.search(r"同比\s*(升高|增长|上涨|上升|增加|提高|回升|降低|下降|回落|减少|下滑|持平)\s*([0-9]+(?:\.[0-9]+)?)?\s*%", segment)
    wow = re.search(r"环比\s*(升高|增长|上涨|上升|增加|提高|回升|降低|下降|回落|减少|下滑|持平)\s*([0-9]+(?:\.[0-9]+)?)?\s*%", segment)
    return (
        _signed_change(yoy.group(1), yoy.group(2)) if yoy else None,
        _signed_change(wow.group(1), wow.group(2)) if wow else None,
    )


_BREAKEVEN_RANGE_RE = re.compile(
    r"按(?:肉牛养殖)?\s*(\d+(?:\.\d+)?)\s*(?:[-—–~～至到]\s*(\d+(?:\.\d+)?)\s*)?元/公斤的盈亏平衡区间"
)


def parse_weekly_report(article: dict[str, Any], source_id: str | None = None) -> dict[str, Any]:
    """Extract the handful of numerical fields used by the position rules."""
    flat = norm_ws(article.get("body_text", ""))
    title = article.get("title", "")
    week_m = re.search(r"第\s*(\d+)\s*周", title)
    rec: dict[str, Any] = {
        "week": int(week_m.group(1)) if week_m else None,
        "title": title,
        "url": article.get("url"),
        "published_at": article.get("published_at"),
        "source_id": source_id,
        "hog_price": None,
        "hog_yoy_pct": None,
        "hog_wow_pct": None,
        "piglet_price": None,
        "piglet_yoy_pct": None,
        "piglet_wow_pct": None,
        "pig_grain_ratio": None,
        "live_cattle_price": None,
        "live_cattle_yoy_pct": None,
        "live_cattle_wow_pct": None,
        "live_cattle_breakeven_low": None,
        "live_cattle_breakeven_high": None,
        "hog_profit_loss_note": None,
    }

    m = re.search(r"全省肥猪出栏均价\s*(?:为)?\s*(\d+(?:\.\d+)?)\s*元/公斤", flat)
    if m:
        rec["hog_price"] = float(m.group(1))
        rec["hog_yoy_pct"], rec["hog_wow_pct"] = _rate_after(flat, m.end())

    m = re.search(r"仔猪(?:销售)?均价\s*(?:为)?\s*(\d+(?:\.\d+)?)\s*元/公斤", flat)
    if m:
        rec["piglet_price"] = float(m.group(1))
        rec["piglet_yoy_pct"], rec["piglet_wow_pct"] = _rate_after(flat, m.end())

    m = re.search(r"猪粮比价\s*(?:为)?\s*(\d+(?:\.\d+)?)\s*:\s*1", flat)
    if m:
        rec["pig_grain_ratio"] = float(m.group(1))

    m = re.search(r"全省活牛出栏均价\s*(?:为)?\s*(\d+(?:\.\d+)?)\s*元/公斤", flat)
    if m:
        rec["live_cattle_price"] = float(m.group(1))
        rec["live_cattle_yoy_pct"], rec["live_cattle_wow_pct"] = _rate_after(flat, m.end())

    m = _BREAKEVEN_RANGE_RE.search(flat)
    if m:
        low = float(m.group(1))
        high = float(m.group(2)) if m.group(2) else low
        rec["live_cattle_breakeven_low"] = min(low, high)
        rec["live_cattle_breakeven_high"] = max(low, high)

    m = re.search(r"按出栏体重[^。]{0,24}测算[^。]{0,180}", flat)
    if m:
        rec["hog_profit_loss_note"] = norm_ws(m.group(0))[:260]

    return rec


def _float_or_none(value: str) -> float | None:
    value = (value or "").strip().replace("%", "")
    if not value or value in {"—", "-", "–"}:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _published_from_moa_xlsx(soup: BeautifulSoup, html_text: str) -> date | None:
    """Infer a release date from MOA's attachment timestamp (e.g. P020261029...)."""
    for anchor in soup.find_all("a", href=True):
        href = anchor["href"]
        if ".xlsx" not in href.lower():
            continue
        # MOA attachment names look like P020261029586... = P0 + 20261029 + seq.
        m = re.search(r"P0?(\d{4})(\d{2})(\d{2})", href)
        if m:
            try:
                return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                continue
    m = re.search(r"P0?(\d{4})(\d{2})(\d{2})", html_text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def parse_moa_sow_page(html_text: str, url: str, period_end: date | None = None) -> dict[str, Any] | None:
    """Parse the official MOA pig-topic table for a quarter-end sow herd figure."""
    soup = BeautifulSoup(html_text, "lxml")
    text = norm_ws(soup.get_text(" ", strip=True))
    m = re.search(
        r"(\d{4})年\s*([1-4])\s*季度末能繁母猪存栏（万头）\s*(\d+(?:\.\d+)?)"
        r"(?:\s*（[^）]*）)?\s*(-?\d+(?:\.\d+)?%|—)\s*(-?\d+(?:\.\d+)?%|—)",
        text,
    )
    if not m:
        # A fallback tolerates whitespace inserted around parentheses by page markup.
        m2 = re.search(r"(\d{4})年\s*([1-4])\s*季度末能繁母猪存栏.*?(\d{3,4})", text)
        if not m2:
            return None
        year, quarter, value = int(m2.group(1)), int(m2.group(2)), float(m2.group(3))
        mom = yoy = None
    else:
        year, quarter, value = int(m.group(1)), int(m.group(2)), float(m.group(3))
        mom = _float_or_none(m.group(4))
        yoy = _float_or_none(m.group(5))
    q_end_month = quarter * 3
    quarter_end = period_end or date(year, q_end_month, calendar.monthrange(year, q_end_month)[1])
    published = _published_from_moa_xlsx(soup, html_text)
    return {
        "quarter": f"{year}Q{quarter}",
        "period_end": quarter_end.isoformat(),
        "value": value,
        "mom_pct": mom,
        "yoy_pct": yoy,
        "published_at": published.isoformat() if published else None,
        "url": url,
        "title": f"{year}年{quarter}季度末能繁母猪存栏（万头）",
        "source_id": "MOA_SOW",
        "unit": "万头",
        "quote": m.group(0) if m else None,
        "extraction_method": "rule",
    }


def parse_zhuwang_panel(html_text: str) -> dict[str, Any]:
    """Read all publicly displayed 诸城 daily price values from the ZhuWang page."""
    soup = BeautifulSoup(html_text, "lxml")
    panels: dict[str, float] = {}
    for panel in soup.select(".nine-box .panel-box, .center-box .panel-box"):
        desc_node = panel.select_one(".describe-box")
        value_node = panel.select_one(".value-box")
        if not desc_node or not value_node:
            continue
        desc = norm_ws(desc_node.get_text(" ", strip=True))
        try:
            value = float(norm_ws(value_node.get_text(" ", strip=True)).replace(",", ""))
        except ValueError:
            continue
        panels[desc] = value

    def pick(*needles: str) -> float | None:
        for label, value in panels.items():
            if all(n in label for n in needles):
                return value
        return None

    date_nodes = soup.select(".date-box")
    page_date = None
    for node in date_nodes:
        m = re.search(r"(20\d{2})年(\d{1,2})月(\d{1,2})日", node.get_text(" ", strip=True))
        if m:
            page_date = date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
            break
    ratio_node = soup.select_one(".ratio-box")
    ratio_text = norm_ws(ratio_node.get_text(" ", strip=True)) if ratio_node else ""
    ratio_m = re.search(r"(\d+(?:\.\d+)?)\s*:\s*1", ratio_text)

    return {
        "date": page_date,
        "outer": pick("生猪(外三元)") or pick("生猪（外三元）"),
        "inner": pick("生猪(内三元)") or pick("生猪（内三元）"),
        "local_breed": pick("生猪(土杂猪)") or pick("生猪（土杂猪）"),
        "corn": pick("玉米"),
        "soybean_meal": pick("豆粕"),
        "pig_grain_ratio": float(ratio_m.group(1)) if ratio_m else None,
        "title": soup.title.get_text(" ", strip=True) if soup.title else "",
        "panels": panels,
    }


def parse_soozhu_shandong_table(html_text: str) -> list[dict[str, Any]]:
    """Return county rows from a 搜猪网 山东 table. Missing rows simply yield []."""
    soup = BeautifulSoup(html_text, "lxml")
    rows: list[dict[str, Any]] = []
    for tr in soup.find_all("tr"):
        cells = [norm_ws(c.get_text(" ", strip=True)) for c in tr.find_all(["td", "th"])]
        if len(cells) < 5:
            continue
        if cells[0] != "山东省":
            continue
        try:
            value = float(cells[3])
        except ValueError:
            continue
        rows.append(
            {
                "province": cells[0],
                "city": cells[1],
                "county": cells[2],
                "value": value,
                "unit": cells[4],
            }
        )
    return rows
