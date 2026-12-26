from __future__ import annotations

import calendar
import hashlib
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from .http import FetchError, fetch_json, get_text, post_text
from .parsers import (
    extract_local_analysis,
    extract_profit_status_quotes,
    infer_as_of,
    norm_ws,
    parse_article_list,
    parse_moa_sow_page,
    parse_shandong_article,
    parse_soozhu_shandong_table,
    parse_weekly_report,
    parse_zhuwang_panel,
)
from .paths import CONFIG_DIR, load_json, source_by_id
from .storage import (
    load_data,
    save_data,
    upsert_by_key,
)
from .timeutil import add_days, now_iso, parse_date

SD_BASE = "http://xm.shandong.gov.cn"
SD_REF_WEEKLY = "http://xm.shandong.gov.cn/col/col101456/index.html?number=SD0510"
SD_REF_ANALYSIS = "http://xm.shandong.gov.cn/col/col101455/index.html?number=SD0512"


def _result(source_id: str, records: int, message: str, warnings: list[str] | None = None) -> dict[str, Any]:
    return {
        "source_id": source_id,
        "records": records,
        "message": message,
        "warnings": warnings or [],
    }


def shandong_search(
    infotype_id: str,
    vc_title: str,
    *,
    max_pages: int = 1,
    vc_all: str = "",
) -> list[dict[str, Any]]:
    """Search the public government-information list endpoint.

    The site's list is loaded by JS, but it is a normal public POST form. The page
    number has to be placed in the query string *and* the POST body to match the
    site's own loader behaviour.
    """
    referer = SD_REF_ANALYSIS if infotype_id == "SD0512" else SD_REF_WEEKLY
    url = f"{SD_BASE}/module/xxgk/search.jsp"
    all_items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for page in range(1, max_pages + 1):
        query = {
            "standardXxgk": "1",
            "infotypeId": infotype_id,
            "divid": "div4",
            "jdid": "145",
            "area": "",
            "currpage": str(page),
        }
        form = {
            "vc_title": vc_title,
            "vc_number": "",
            "vc_all": vc_all,
            "currpage": str(page),
            "sortfield": "",
            "standardXxgk": "1",
        }
        html = post_text(
            url,
            data=form,
            params=query,  # requests encodes this in the query string
            encoding="utf-8",
            referer=referer,
            headers={"X-Requested-With": "XMLHttpRequest", "Origin": SD_BASE},
        )
        page_items = parse_article_list(html, SD_BASE)
        if not page_items:
            break
        new_items = 0
        for item in page_items:
            if item["url"] in seen:
                continue
            seen.add(item["url"])
            all_items.append(item)
            new_items += 1
        if new_items == 0 or len(page_items) < 15:
            break
    return all_items


def _sort_observations(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        items,
        key=lambda x: (
            x.get("published_at") or "",
            x.get("as_of_date") or "",
            x.get("url") or "",
        ),
    )


def _is_pig_analysis_title(title: str) -> bool:
    if "诸城" not in title:
        return False
    if any(word in title for word in ("肉鸡", "家禽", "奶牛", "肉鸭", "肉牛", "肉羊", "蛋鸡")):
        return False
    return "生猪" in title or "畜牧业生产" in title


def collect_zhucheng_analysis(as_of: str | None = None) -> dict[str, Any]:
    """Fetch the first-priority local special analyses and extract their facts.

    The collector adds only what is explicitly written. If an article does not
    quote a cost, no cost is inferred from prices or other years.
    """
    data = load_data("zhucheng_local.json")
    existing = {a.get("url") for a in data.get("local_articles", [])}
    cutoff = add_days(as_of or now_iso()[:10], -430).isoformat()
    items = shandong_search("SD0512", "诸城", max_pages=2)
    candidates = [
        item
        for item in items
        if _is_pig_analysis_title(item.get("title", ""))
        and item.get("published_at")
        and item["published_at"] >= cutoff
    ]
    new_items = [item for item in candidates if item["url"] not in existing]
    new_obs_counts = {"stock": 0, "sow": 0, "hog_price": 0, "cost": 0}
    warnings: list[str] = []
    for item in new_items:
        try:
            html = get_text(item["url"], encoding="utf-8", referer=SD_REF_ANALYSIS)
            article = parse_shandong_article(html, item["url"])
        except Exception as exc:  # keep going; a single article failure must not break all
            warnings.append(f"{item.get('title')}: {exc}")
            continue
        # The list date is a fallback only; the article meta pubdate is authoritative.
        if not article.get("published_at"):
            article["published_at"] = item.get("published_at")
        parsed = extract_local_analysis(article, "SD_XM_ZHUCHENG_ANALYSIS")
        if not parsed["extracted_fields"] and not article.get("body_text"):
            warnings.append(f"{item.get('title')}: 正文为空，跳过")
            continue
        article_record = {
            "id": hashlib.sha1(article["url"].encode("utf-8")).hexdigest()[:12],
            "title": article["title"] or item.get("title"),
            "url": article["url"],
            "published_at": article.get("published_at"),
            "body_text": article.get("body_text", ""),
            "extracted_fields": parsed["extracted_fields"],
            "profit_status_quotes": extract_profit_status_quotes(
                article.get("body_text", "")
            ),
            "extraction_method": "rule",
        }
        upsert_by_key(data["local_articles"], article_record, ("url",))
        for kind, observations in parsed["observations"].items():
            for obs in observations:
                # identity: same article, kind, period date. Newest publication wins.
                upsert_by_key(
                    data["official_series"][kind],
                    obs,
                    ("source_id", "url", "as_of_date", "kind"),
                )
                new_obs_counts[kind] += 1
        existing.add(article["url"])

    for kind in data["official_series"]:
        data["official_series"][kind] = _sort_observations(data["official_series"][kind])
    data["local_articles"] = sorted(
        data["local_articles"], key=lambda x: x.get("published_at") or ""
    )
    save_data("zhucheng_local.json", data)

    # AI is extraction-only and always lands in the review queue. Import lazily so a
    # missing API key can never stop deterministic data collection.
    if new_items and os.getenv("DEEPSEEK_API_KEY"):
        try:
            from .llm import queue_extraction_candidates_for_new_articles

            warnings.extend(queue_extraction_candidates_for_new_articles(data, new_items))
        except Exception as exc:  # optional path; never break the pipeline
            warnings.append(f"DeepSeek 提取排队失败：{exc}")

    return _result(
        "SD_XM_ZHUCHENG_ANALYSIS",
        len(new_items),
        f"检索到 {len(candidates)} 篇诸城生猪类分析，新增 {len(new_items)} 篇；新增事实 {new_obs_counts}",
        warnings,
    )


def _week_item_ok(item: dict[str, Any]) -> bool:
    title = item.get("title", "")
    return bool(re.search(r"第\s*\d+\s*周山东省畜产品市场行情分析", title))


def _fetch_and_parse_week(item: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    try:
        html = get_text(item["url"], encoding="utf-8", referer=SD_REF_WEEKLY)
        article = parse_shandong_article(html, item["url"])
        if not article.get("published_at"):
            article["published_at"] = item.get("published_at")
        rec = parse_weekly_report(article, "SD_XM_WEEKLY")
        return rec, None
    except Exception as exc:
        return None, f"{item.get('title')}: {exc}"


def collect_shandong_weekly(as_of: str | None = None, full: bool = False) -> dict[str, Any]:
    """Fetch new issues of the Shandong weekly analysis and merge them by URL."""
    data = load_data("province_weekly.json")
    existing_urls = {w.get("url") for w in data.get("weeks", [])}
    # On the first run (or explicit backfill) read all 2026 pages so the piglet
    # “52-week no-new-low” condition has a real history. Subsequent runs only read
    # page 1; the government list is newest-first.
    pages = 3 if (full or not existing_urls) else 1
    items = shandong_search("SD0510", "", max_pages=pages)
    as_of_date = parse_date(as_of or now_iso()[:10])
    cutoff = add_days(as_of_date, -450).isoformat()
    candidates = [
        it
        for it in items
        if _week_item_ok(it)
        and (not it.get("published_at") or it["published_at"] >= cutoff)
        and (not it.get("published_at") or it["published_at"] <= (as_of_date.isoformat()))
    ]
    # Deduplicate URLs and drop reports that are already in the store.
    to_fetch: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in candidates:
        if item["url"] in existing_urls or item["url"] in seen:
            continue
        seen.add(item["url"])
        to_fetch.append(item)

    warnings: list[str] = []
    added = 0
    if to_fetch:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = {pool.submit(_fetch_and_parse_week, it): it for it in to_fetch}
            for future in as_completed(futures):
                rec, error = future.result()
                if error:
                    warnings.append(error)
                if rec:
                    upsert_by_key(data["weeks"], rec, ("url",))
                    added += 1
    data["weeks"] = sorted(
        data["weeks"],
        key=lambda w: (w.get("published_at") or "", w.get("week") or 0),
    )
    save_data("province_weekly.json", data)
    return _result(
        "SD_XM_WEEKLY",
        added,
        f"每周行评：列表 {len(items)} 条，新增/更新 {added} 期（已有 {len(existing_urls)} 期）",
        warnings,
    )


def collect_zhuwang(as_of: str | None = None) -> dict[str, Any]:
    """Read current ZhuWang page and its public history endpoint for 诸城 370782."""
    as_of_date = parse_date(as_of or now_iso()[:10])
    pages = {
        "outer": "https://zhujia.zhuwang.com.cn/pigprice-370782.shtml",
        "inner": "https://zhujia.zhuwang.com.cn/pigin-370782.shtml",
        "local_breed": "https://zhujia.zhuwang.com.cn/piglocal-370782.shtml",
        "corn": "https://zhujia.zhuwang.com.cn/maizeprice-370782.shtml",
        "soybean_meal": "https://zhujia.zhuwang.com.cn/beanprice-370782.shtml",
    }
    # The task names the pigin page as the entry point. It publicly exposes all
    # categories, so parse it first and keep that as the canonical current snapshot.
    entry_html = get_text(pages["inner"], encoding="utf-8")
    panel = parse_zhuwang_panel(entry_html)
    if "诸城" not in panel.get("title", ""):
        raise FetchError("中国养猪网页面地区校验失败：未出现诸城市")

    warnings: list[str] = []
    # Cross-check what the three category pages publicly show. If one is slow or
    # changed, the entry page still provides the current row.
    for key in ("outer", "inner", "local_breed"):
        try:
            p = parse_zhuwang_panel(get_text(pages[key], encoding="utf-8"))
            if p.get(key) is not None and panel.get(key) is not None:
                if abs(p[key] - panel[key]) > 0.011:
                    warnings.append(f"中国养猪网{key}页面间报价不一致：{p[key]} vs {panel[key]}")
        except Exception as exc:
            warnings.append(f"页面 {key} 读取失败（不阻断）：{exc}")

    source = load_json(CONFIG_DIR / "sources.json")
    entry_source = source_by_id(source, "ZHUWANG_ZHUCENG")
    api = entry_source["history_api"]
    api_url = api["url"]
    series: dict[str, dict[str, float]] = {}
    api_errors: list[str] = []
    with ThreadPoolExecutor(max_workers=5) as pool:
        def _fetch_ptype(key: str, ptype: str) -> tuple[str, list[dict[str, Any]] | None, str | None]:
            try:
                js = fetch_json(
                    "POST",
                    api_url,
                    data={"ptype": ptype, "areano": "370782", "datetype": "0"},
                    headers={"Referer": pages[key], "X-Requested-With": "XMLHttpRequest"},
                    timeout=30,
                    retries=1,
                )
                if js.get("code") != 200:
                    return key, None, f"API code={js.get('code')}: {js.get('msg')}"
                return key, js.get("data") or [], None
            except Exception as exc:
                return key, None, str(exc)

        future_map = {
            pool.submit(_fetch_ptype, key, ptype): key for key, ptype in api["ptypes"].items()
        }
        for fut in as_completed(future_map):
            key, rows, err = fut.result()
            if err:
                api_errors.append(f"{key}: {err}")
                continue
            field_name = {
                "outer": "pigprice",
                "inner": "pig_in",
                "local_breed": "pig_local",
                "corn": "maizeprice",
                "soybean_meal": "bean",
            }[key]
            day_values: dict[str, float] = {}
            for row in rows or []:
                day = parse_date(row.get("pricedate"))
                if day is None or day > as_of_date:
                    continue
                try:
                    day_values[day.isoformat()] = float(row[field_name])
                except (KeyError, TypeError, ValueError):
                    continue
            series[key] = day_values

    if api_errors:
        warnings.extend(f"历史接口 {e}" for e in api_errors)
    # Merge series into daily rows.
    daily: dict[str, dict[str, Any]] = {}
    for key in ("outer", "inner", "local_breed", "corn", "soybean_meal"):
        for day, value in series.get(key, {}).items():
            daily.setdefault(day, {"date": day})[key] = value
    if panel.get("date") and panel["date"] <= as_of_date.isoformat():
        row = daily.setdefault(panel["date"], {"date": panel["date"]})
        for key in ("outer", "inner", "local_breed", "corn", "soybean_meal"):
            if panel.get(key) is not None:
                # The visible page wins for the current date; warn only on a real gap.
                if key in row and abs(row[key] - panel[key]) > 0.011:
                    warnings.append(
                        f"{panel['date']} {key} 页面值 {panel[key]} 与历史接口 {row[key]} 不一致，采用页面值"
                    )
                row[key] = panel[key]
        if panel.get("pig_grain_ratio") is not None:
            row["pig_grain_ratio"] = panel["pig_grain_ratio"]

    for day, row in list(daily.items()):
        outer, corn = row.get("outer"), row.get("corn")
        if row.get("pig_grain_ratio") is None and outer and corn:
            row["pig_grain_ratio"] = round(outer / (corn / 1000.0), 2)
        if day == panel.get("date") and panel.get("pig_grain_ratio") is not None:
            computed = round(outer / (corn / 1000.0), 2) if outer and corn else None
            if computed is not None and abs(computed - panel["pig_grain_ratio"]) > 0.02:
                warnings.append(
                    f"猪粮比页面值 {panel['pig_grain_ratio']} 与 外三元/玉米 计算值 {computed} 不一致，页面值优先"
                )
        if outer and corn:
            computed = round(outer / (corn / 1000.0), 2)
            if row.get("pig_grain_ratio") is None:
                row["pig_grain_ratio"] = computed
        row["source_id"] = "ZHUWANG_ZHUCENG"
        row["source_url"] = pages["outer"]
    cutoff = add_days(as_of_date, -400).isoformat()
    rows = [daily[d] for d in sorted(daily) if d >= cutoff and d <= as_of_date.isoformat()]

    data = load_data("zhucheng_local.json")
    data["zhuwang_daily"] = rows
    save_data("zhucheng_local.json", data)
    return _result(
        "ZHUWANG_ZHUCENG",
        len(rows),
        f"中国养猪网诸城日报：{len(rows)} 天，最新 {rows[-1]['date'] if rows else '无'}，"
        f"外三元 {panel.get('outer')} 元/公斤、猪粮比 {panel.get('pig_grain_ratio')}",
        warnings,
    )


def _parse_zhue_rows(payload: list[dict[str, Any]], as_of_date: date) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in payload:
        frag = item.get("pro-inner") or item.get("pro_inner") or ""
        if not frag:
            continue
        soup = BeautifulSoup(frag, "lxml")
        lis = soup.find_all("li")
        if len(lis) < 5:
            continue
        date_txt = norm_ws(lis[0].get_text(" ", strip=True))
        city = norm_ws(lis[1].get_text(" ", strip=True))
        product = norm_ws(lis[2].get_text(" ", strip=True))
        breed = norm_ws(lis[3].get_text(" ", strip=True))
        price_txt = norm_ws(lis[4].get_text(" ", strip=True))
        if city != "诸城市" or product != "生猪" or breed != "外三元":
            continue
        m = re.match(r"(\d{1,2})-(\d{1,2})$", date_txt)
        if not m:
            continue
        month, day = int(m.group(1)), int(m.group(2))
        year = as_of_date.year - (1 if month > as_of_date.month else 0)
        try:
            d = date(year, month, day)
            price = float(price_txt)
        except ValueError:
            continue
        if d > as_of_date:
            continue
        link = lis[0].find("a", href=True)
        href = urljoin("https://bj.zhue.com.cn/mobi/", link["href"]) if link else None
        rows.append(
            {
                "date": d.isoformat(),
                "value": price,
                "unit": "元/公斤",
                "region": city,
                "breed": breed,
                "url": href,
            }
        )
    rows.sort(key=lambda x: x["date"], reverse=True)
    return rows


def collect_zhue(as_of: str | None = None) -> dict[str, Any]:
    as_of_date = parse_date(as_of or now_iso()[:10])
    discovery = "https://bj.zhue.com.cn/mobi/list-c-0-cou-3639-s-0-sort-2.html"
    page = get_text(discovery, encoding="gb18030")
    m = re.search(r"address\s*:\s*['\"]([^'\"]*asynclist[^'\"]*)['\"]", page)
    api_url = urljoin(discovery, m.group(1)) if m else (
        "https://bj.zhue.com.cn/mobi/list.php?act=asynclist&mid=&sort=2&s_id=0&cou_id=3639&c_id=9&city_id=906"
    )
    body = get_text(api_url, encoding="gb18030", referer=discovery)
    payload = json.loads(body)
    if not isinstance(payload, list):
        raise FetchError("猪易网报价接口返回格式异常")
    rows = _parse_zhue_rows(payload, as_of_date)
    if not rows:
        raise FetchError("猪易网：未找到标注‘诸城市’的生猪外三元报价")
    data = load_data("cross_validation.json")
    data["zhue"] = {
        "source_id": "ZHUE_ZHUCENG",
        "fetched_at": now_iso(),
        "discovery_url": discovery,
        "api_url": api_url,
        "rows": rows[:40],
        "latest": rows[0],
        "region_rule": "仅采信地区明确为诸城市的条目",
    }
    save_data("cross_validation.json", data)
    return _result(
        "ZHUE_ZHUCENG",
        len(rows),
        f"猪易网诸城报价：{len(rows)} 条，最新 {rows[0]['date']} {rows[0]['value']} 元/公斤",
    )


_SOOZHU_TITLE_RE = re.compile(r"(\d{4})[.\-](\d{1,2})[.\-](\d{1,2})")


def _soozhu_candidates(max_pages: int = 4) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for page_no in range(1, max_pages + 1):
        # /c/7/ redirects to this canonical category and would drop a query string
        # during the redirect, so use the canonical URL directly.
        url = "https://www.soozhu.com/c/zhujia/sanyuanshengzhu/"
        if page_no > 1:
            url += f"?PageNo={page_no}"
        try:
            html = get_text(url, encoding="utf-8")
        except Exception:
            break
        soup = BeautifulSoup(html, "lxml")
        found = 0
        for a in soup.find_all("a", href=True):
            text = norm_ws(a.get_text(" ", strip=True))
            if "山东省瘦肉型肉猪" not in text:
                continue
            href = urljoin("https://www.soozhu.com", a["href"])
            if href in seen:
                continue
            seen.add(href)
            m = _SOOZHU_TITLE_RE.search(text)
            pub = None
            if m:
                try:
                    pub = date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
                except ValueError:
                    pub = None
            out.append({"title": text, "url": href, "published_at": pub})
            found += 1
        if found == 0:
            break
    out.sort(key=lambda x: x.get("published_at") or "", reverse=True)
    return out


def collect_soozhu(as_of: str | None = None) -> dict[str, Any]:
    """Scan the latest Shandong county tables for a 潍坊市—诸城市 row.

    The public site only publishes a partial selection of counties each day, so a
    missing 诸城 row is normal and is recorded as `latest_zhucheng = null`, never
    back-filled with another county.
    """
    as_of_date = parse_date(as_of or now_iso()[:10])
    candidates = _soozhu_candidates(4)
    warnings: list[str] = []
    checked = 0
    latest_zhucheng: dict[str, Any] | None = None
    latest_table: dict[str, Any] | None = None
    max_age = add_days(as_of_date, -45).isoformat()
    for cand in candidates:
        if cand.get("published_at") and cand["published_at"] > as_of_date.isoformat():
            continue
        if latest_table is None:
            latest_table = dict(cand)
        if cand.get("published_at") and cand["published_at"] < max_age and latest_zhucheng:
            break
        if checked >= 24:
            break
        checked += 1
        try:
            html = get_text(cand["url"], encoding="utf-8")
            rows = parse_soozhu_shandong_table(html)
        except Exception as exc:
            warnings.append(f"{cand['title']}: {exc}")
            continue
        match = next(
            (r for r in rows if r["city"] == "潍坊市" and r["county"] == "诸城市"),
            None,
        )
        if match and cand.get("published_at"):
            if latest_table is None:
                latest_table = dict(cand)
            latest_zhucheng = {
                **match,
                "date": cand["published_at"],
                "title": cand["title"],
                "url": cand["url"],
            }
            break
    data = load_data("cross_validation.json")
    data["soozhu"] = {
        "source_id": "SOOZHU_SHANDONG_COUNTY",
        "fetched_at": now_iso(),
        "candidates_scanned": checked,
        "latest_table": latest_table,
        "latest_zhucheng": latest_zhucheng,
        "note": (
            "搜猪网每日仅公开山东省部分县域价格；未出现‘潍坊市—诸城市’行时不取其他县行。"
            "该行只作交叉验证与本地价格第 4 顺位。"
        ),
    }
    save_data("cross_validation.json", data)
    latest_text = (
        f"{latest_zhucheng['date']} {latest_zhucheng['value']} 元/公斤"
        if latest_zhucheng
        else "最近所扫表中无诸城市行"
    )
    return _result(
        "SOOZHU_SHANDONG_COUNTY",
        checked,
        f"搜猪网：扫描 {checked} 篇山东分县表；{latest_text}",
        warnings,
    )


def _quarter_end_months(as_of_date: date) -> list[tuple[int, int]]:
    """Recent quarter-end months, newest first (quarter data lives in that month)."""
    out: list[tuple[int, int]] = []
    year, month = as_of_date.year, as_of_date.month
    # Start with the latest quarter-end month not after as_of.
    end = ((month - 1) // 3) * 3
    if end == 0:
        year -= 1
        end = 12
    for _ in range(8):
        out.append((year, end))
        end -= 3
        if end <= 0:
            year -= 1
            end = 12
    return out


def collect_moa_sow(as_of: str | None = None) -> dict[str, Any]:
    as_of_date = parse_date(as_of or now_iso()[:10])
    data = load_data("national_sow.json")
    warnings: list[str] = []
    found: list[dict[str, Any]] = []
    needs_backfill = any(not row.get("published_at") for row in data.get("series", []))
    for year, month in _quarter_end_months(as_of_date):
        url = f"https://www.moa.gov.cn/ztzl/szcpxx/jdsj/{year}/{year}{month:02d}/"
        try:
            html = get_text(url, encoding="utf-8", timeout=30, retries=1)
        except FetchError as exc:
            if "HTTP 404" in str(exc):
                continue
            warnings.append(f"{year}-{month:02d}: {exc}")
            continue
        rec = parse_moa_sow_page(html, url)
        if rec:
            found.append(rec)
        # Don't fetch all 8 if we already have a healthy stored history and have
        # found at least the newest published quarter.
        if found and data.get("series") and not needs_backfill:
            break
    if not found and not data.get("series"):
        raise FetchError("农业农村部生猪专题：未解析到能繁母猪存栏官方数据")
    for rec in found:
        upsert_by_key(data["series"], rec, ("quarter",))
    data["series"] = sorted(data["series"], key=lambda r: r.get("period_end") or "")
    # keep a reasonable history (8 quarters)
    data["series"] = data["series"][-8:]
    save_data("national_sow.json", data)
    newest = data["series"][-1] if data["series"] else {}
    return _result(
        "MOA_SOW",
        len(found),
        f"农业农村部能繁母猪：新解析 {len(found)} 个季度；库内最新 {newest.get('quarter')} "
        f"{newest.get('value')} 万头，环比 {newest.get('mom_pct')}%",
        warnings,
    )


def _is_regional_beef_title(title: str) -> bool:
    return (
        "肉牛" in title
        and ("安丘" in title or "昌邑" in title)
        and "分析" in title
    )


def collect_regional_beef(as_of: str | None = None) -> dict[str, Any]:
    """Keep a small list of recent Weifang-area beef analyses — reference only."""
    as_of_date = parse_date(as_of or now_iso()[:10])
    data = load_data("regional_beef.json")
    tried = 0
    warnings: list[str] = []
    for pages in (1, 3, 6):
        try:
            items = shandong_search("SD0512", "", max_pages=pages)
        except Exception as exc:
            warnings.append(f"区域肉牛检索失败：{exc}")
            break
        for item in items:
            if not _is_regional_beef_title(item.get("title", "")):
                continue
            if item.get("published_at") and item["published_at"] > as_of_date.isoformat():
                continue
            if any(r.get("url") == item["url"] for r in data["references"]):
                continue
            tried += 1
            if tried > 6:
                break
            try:
                html = get_text(item["url"], encoding="utf-8", referer=SD_REF_ANALYSIS)
                article = parse_shandong_article(html, item["url"])
            except Exception as exc:
                warnings.append(f"{item.get('title')}: {exc}")
                continue
            body = article.get("body_text", "")
            # Store only the source facts and a short verbatim opening excerpt, never
            # a score or a local signal.
            excerpt = " ".join(body.split("\n")[:2])[:280]
            rec = {
                "id": hashlib.sha1(item["url"].encode("utf-8")).hexdigest()[:12],
                "title": article.get("title") or item.get("title"),
                "url": item["url"],
                "published_at": article.get("published_at") or item.get("published_at"),
                "excerpt": excerpt,
                "scope": "区域参照，非诸城本地信号",
                "is_signal_input": False,
            }
            upsert_by_key(data["references"], rec, ("url",))
        if any(r for r in data["references"]):
            break
    data["references"] = sorted(
        data["references"], key=lambda x: x.get("published_at") or "", reverse=True
    )[:6]
    save_data("regional_beef.json", data)
    return _result(
        "SD_XM_REGIONAL_BEEF",
        len(data["references"]),
        f"区域肉牛参照：库内 {len(data['references'])} 篇（仅参照，不进规则）",
        warnings,
    )
