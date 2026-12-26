/* 诸城牛猪价格趋势与前瞻 — renders the generated trend payload.
   One switchable SVG chart; all displayed claims come from assets/trend-data.js. */
(function () {
  "use strict";

  const D = window.__TREND__ || {};
  const $ = (id) => document.getElementById(id);
  const state = { seriesId: (D.chart && D.chart.default) || "hog", drawn: false };
  let chartState = null;

  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[ch]));
  }
  function safeUrl(value) {
    const text = String(value || "").trim();
    return /^https?:\/\//i.test(text) ? text : "";
  }
  function fmtNum(value, digits) {
    return Number.isFinite(Number(value)) ? Number(value).toFixed(digits == null ? 2 : digits) : "—";
  }
  function dayMs(text) {
    const m = String(text || "").match(/^(\d{4})-(\d{2})-(\d{2})/);
    return m ? Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])) : NaN;
  }
  function dateLabel(ms) {
    const d = new Date(ms);
    const yy = String(d.getUTCFullYear()).slice(-2);
    return yy + "." + String(d.getUTCMonth() + 1).padStart(2, "0");
  }

  function renderMeta() {
    const date = D.as_of_date || "—";
    $("tTopAsOf").textContent = date;
    $("tFooterAsOf").textContent = D.as_of_label || date;
    $("tHeroSummary").textContent = (D.hero && D.hero.summary) || "";
    $("tGeneratedAt").textContent = D.generated_label ? "数据生成于 " + D.generated_label : "";
    $("tDisclaimer").textContent = D.disclaimer || "";
    if (D.meta && D.meta.title) document.title = D.meta.title;
  }

  function renderHeroFacts() {
    const facts = (D.hero && D.hero.facts) || [];
    $("tHeroSnapshot").innerHTML = facts.map((fact) => {
      const tone = ["down", "up", "warn", "neutral"].includes(fact.tone) ? fact.tone : "neutral";
      return `<article class="t-snap t-snap--${tone}">
        <div class="t-snap-top"><span class="t-snap-label">${esc(fact.label)}</span><i class="t-snap-dot" aria-hidden="true"></i></div>
        <div class="t-snap-price"><strong>${esc(fact.value)}</strong><span>${esc(fact.unit || "")}</span></div>
        <p class="t-snap-note">${esc(fact.note)}</p>
        <span class="t-snap-tag">${esc(fact.tag)}</span>
      </article>`;
    }).join("");
  }

  function renderTabs() {
    const tabs = (D.chart && D.chart.tabs) || [];
    $("tChartTabs").innerHTML = tabs.map((tab) => {
      const active = tab.id === state.seriesId;
      return `<button type="button" class="t-tab" role="tab" id="tTab-${esc(tab.id)}"
        data-series="${esc(tab.id)}" aria-selected="${active}" aria-controls="tChart" tabindex="${active ? 0 : -1}">
        <strong>${esc(tab.label)}</strong><small>${esc(tab.caption)}</small>
      </button>`;
    }).join("");
  }

  function renderLegend(series) {
    const pieces = [];
    for (const line of series.lines) {
      const tone = line.tone === "gold" ? "gold" : "forest";
      const style = line.style === "dashed" ? "dashed" : "solid";
      const value = line.latest && line.latest.value != null ? fmtNum(line.latest.value) : "—";
      pieces.push(`<div class="t-legend-item">
        <i class="t-key tone-${tone} ${style}" aria-hidden="true"></i>
        <span>${esc(line.label)}</span>
        <span class="t-legend-val">${value} ${esc(series.unit)}</span>
        <span class="t-legend-src">${esc(line.source || "")}</span>
      </div>`);
    }
    if (series.band) {
      pieces.push(`<div class="t-legend-item"><i class="t-key band" aria-hidden="true"></i>
        <span>${esc(series.band.label)} ${fmtNum(series.band.low)}–${fmtNum(series.band.high)} ${esc(series.unit)}（${esc(series.band.date)}）</span></div>`);
    }
    for (const ref of series.reference_lines || []) {
      pieces.push(`<div class="t-legend-item"><i class="t-key ref" aria-hidden="true"></i>
        <span>${esc(ref.label)} ${fmtNum(ref.value)} ${esc(series.unit)}</span></div>`);
    }
    $("tChartLegend").innerHTML = pieces.join("");
  }

  function renderStats(series) {
    $("tChartStats").innerHTML = (series.stats || []).map((stat) => `<div class="t-stat">
      <span class="t-stat-label">${esc(stat.label)}</span>
      <div class="t-stat-value"><strong>${esc(stat.value)}</strong>${stat.unit ? `<small>${esc(stat.unit)}</small>` : ""}</div>
      <p class="t-stat-sub">${esc(stat.sub)}</p>
    </div>`).join("");
  }

  function renderNotes(series) {
    $("tChartNotes").innerHTML = (series.notes || []).map((note) => `<p>${esc(note)}</p>`).join("");
  }

  function niceScale(lo, hi) {
    const span = Math.abs(hi - lo) || 1;
    const rough = span / 4;
    const magnitude = Math.pow(10, Math.floor(Math.log10(rough)));
    const norm = rough / magnitude;
    let step = norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 2.5 ? 2.5 : norm <= 5 ? 5 : 10;
    step *= magnitude;
    const min = Math.floor(lo / step) * step;
    const max = Math.ceil(hi / step) * step;
    const ticks = [];
    for (let value = min; value <= max + step * 0.25; value += step) ticks.push(Number(value.toFixed(8)));
    return { min, max, step, ticks };
  }
  function formatTick(value, step) {
    const decimals = step >= 1 && Number.isInteger(step) ? 0 : step >= 0.1 ? 1 : 2;
    return Number(value).toFixed(decimals);
  }
  function linePath(points, xOf, yOf) {
    let path = "";
    for (let i = 0; i < points.length; i++) {
      const x = xOf(dayMs(points[i].date));
      const y = yOf(points[i].value);
      if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
      path += (path ? " L " : "M ") + x.toFixed(1) + " " + y.toFixed(1);
    }
    return path;
  }

  function drawChart() {
    const seriesId = state.seriesId;
    const series = D.chart && D.chart.series && D.chart.series[seriesId];
    const host = $("tChart");
    if (!series || !host) return;
    const width = Math.max(280, Math.round(host.clientWidth || 760));
    const height = width < 560 ? 310 : 420;
    const narrow = width < 560;
    const margin = { left: narrow ? 43 : 54, right: narrow ? 10 : 18, top: 17, bottom: 29 };
    const plotW = Math.max(1, width - margin.left - margin.right);
    const plotH = height - margin.top - margin.bottom;
    const xMin = Math.min(...series.lines.flatMap((line) => line.points.map((p) => dayMs(p.date))));
    const xMax = Math.max(...series.lines.flatMap((line) => line.points.map((p) => dayMs(p.date))));
    const values = [];
    for (const line of series.lines) for (const p of line.points) values.push(Number(p.value));
    if (series.band) values.push(series.band.low, series.band.high);
    for (const ref of series.reference_lines || []) values.push(Number(ref.value));
    const yScale = niceScale(Math.min(...values), Math.max(...values));
    const xOf = (ms) => margin.left + (ms - xMin) / Math.max(1, xMax - xMin) * plotW;
    const yOf = (value) => margin.top + (yScale.max - value) / Math.max(1e-9, yScale.max - yScale.min) * plotH;

    const pieces = [];
    pieces.push(`<defs><linearGradient id="tAreaGrad" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#2e775e" stop-opacity="0.22"></stop>
      <stop offset="1" stop-color="#2e775e" stop-opacity="0"></stop>
    </linearGradient></defs>`);
    pieces.push(`<rect x="${margin.left}" y="${margin.top}" width="${plotW}" height="${plotH}" fill="rgba(255,255,255,0.12)"></rect>`);

    if (series.band) {
      const bandTop = yOf(series.band.high);
      const bandBottom = yOf(series.band.low);
      pieces.push(`<rect x="${margin.left}" y="${bandTop.toFixed(1)}" width="${plotW}" height="${(bandBottom - bandTop).toFixed(1)}" fill="rgba(194,158,84,0.22)" stroke="rgba(173,138,70,0.5)" stroke-width="1"></rect>`);
      pieces.push(`<text class="t-band-text" x="${margin.left + 8}" y="${(bandTop - 5).toFixed(1)}">${esc(series.band.label)} ${fmtNum(series.band.low)}–${fmtNum(series.band.high)}</text>`);
    }

    for (const value of yScale.ticks) {
      const y = yOf(value);
      pieces.push(`<line class="t-grid" x1="${margin.left}" y1="${y.toFixed(1)}" x2="${margin.left + plotW}" y2="${y.toFixed(1)}"></line>`);
      pieces.push(`<text class="t-axis-label" x="${margin.left - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end">${formatTick(value, yScale.step)}</text>`);
    }

    const tickCount = narrow ? 4 : 5;
    for (let i = 0; i < tickCount; i++) {
      const ms = xMin + (xMax - xMin) * i / (tickCount - 1);
      const x = xOf(ms);
      const anchor = i === 0 ? "start" : i === tickCount - 1 ? "end" : "middle";
      pieces.push(`<text class="t-x-label" x="${x.toFixed(1)}" y="${height - 8}" text-anchor="${anchor}">${dateLabel(ms)}</text>`);
    }

    // Soft area under the primary (local / weekly provincial) series.
    const primary = series.lines[0];
    const primaryPath = linePath(primary.points, xOf, yOf);
    const areaPath = primaryPath + ` L ${xOf(xMax).toFixed(1)} ${(margin.top + plotH).toFixed(1)} L ${xOf(xMin).toFixed(1)} ${(margin.top + plotH).toFixed(1)} Z`;
    pieces.push(`<path d="${areaPath}" fill="url(#tAreaGrad)"></path>`);

    for (const ref of series.reference_lines || []) {
      const y = yOf(ref.value);
      pieces.push(`<line x1="${margin.left}" y1="${y.toFixed(1)}" x2="${margin.left + plotW}" y2="${y.toFixed(1)}" stroke="#a4533e" stroke-width="1.3" stroke-dasharray="4 4"></line>`);
      pieces.push(`<text class="t-ref-text" x="${margin.left + plotW - 2}" y="${(y - 5).toFixed(1)}" text-anchor="end">${esc(ref.label)}</text>`);
    }

    const colors = { forest: "#1f5d49", gold: "#b18a3d" };
    for (const line of series.lines) {
      const color = colors[line.tone] || colors.forest;
      const dashed = line.style === "dashed";
      const d = linePath(line.points, xOf, yOf);
      pieces.push(`<path class="t-line ${dashed ? "t-line-dashed" : "t-line-solid"}" d="${d}" stroke="${color}"></path>`);
      const last = line.points[line.points.length - 1];
      if (last) {
        pieces.push(`<circle class="t-dot" cx="${xOf(dayMs(last.date)).toFixed(1)}" cy="${yOf(last.value).toFixed(1)}" r="${narrow ? 3.1 : 3.8}" fill="${color}"></circle>`);
      }
    }
    pieces.push(`<line class="t-cross" id="tCrossLine" x1="0" y1="${margin.top}" x2="0" y2="${margin.top + plotH}" opacity="0"></line>`);
    pieces.push(`<circle id="tHoverDot" r="4.2" fill="none" stroke="#8b6a2f" stroke-width="1.6" opacity="0"></circle>`);

    host.innerHTML = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" role="presentation" focusable="false">${pieces.join("")}</svg>`;
    host.setAttribute("aria-label", `${series.title}价格趋势图。${series.reading}`);
    chartState = { series, xMin, xMax, xOf, yOf, plotW, plotH, margin, width, height, svg: host.querySelector("svg") };
    state.drawn = true;
    hideTooltip();
  }

  function showTooltip(point, line, series) {
    const tip = $("tTooltip");
    const wrap = tip.parentElement;
    const svg = chartState && chartState.svg;
    if (!tip || !wrap || !svg) return;
    const cross = svg.querySelector("#tCrossLine");
    const dot = svg.querySelector("#tHoverDot");
    const x = chartState.xOf(dayMs(point.date));
    const y = chartState.yOf(point.value);
    if (cross) {
      cross.setAttribute("x1", x.toFixed(1));
      cross.setAttribute("x2", x.toFixed(1));
      cross.setAttribute("opacity", "1");
    }
    if (dot) {
      dot.setAttribute("cx", x.toFixed(1));
      dot.setAttribute("cy", y.toFixed(1));
      dot.setAttribute("opacity", "1");
    }
    tip.innerHTML = `<div class="t-tt-date">${esc(point.date)}${point.label ? " · " + esc(point.label) : ""}</div>
      <strong>${esc(line.label)}</strong>
      <div class="t-tt-row"><span>${esc(series.unit)}</span><span>${fmtNum(point.value)}</span></div>`;
    tip.hidden = false;
    const bounds = svg.getBoundingClientRect();
    const pointerX = x * bounds.width / chartState.width;
    const left = Math.max(92, Math.min(wrap.clientWidth - 92, pointerX));
    tip.style.left = left + "px";
    tip.style.top = Math.max(62, y * bounds.height / chartState.height - 12) + "px";
    tip.style.transform = "translate(-50%, -100%)";
  }
  function hideTooltip() {
    const tip = $("tTooltip");
    if (tip) tip.hidden = true;
    if (!chartState || !chartState.svg) return;
    const cross = chartState.svg.querySelector("#tCrossLine");
    const dot = chartState.svg.querySelector("#tHoverDot");
    if (cross) cross.setAttribute("opacity", "0");
    if (dot) dot.setAttribute("opacity", "0");
  }
  function onChartMove(event) {
    if (!chartState) return;
    const bounds = chartState.svg.getBoundingClientRect();
    if (!bounds.width || !bounds.height) return;
    const pointerX = (event.clientX - bounds.left) * chartState.width / bounds.width;
    const pointerY = (event.clientY - bounds.top) * chartState.height / bounds.height;
    if (pointerX < chartState.margin.left - 4 || pointerX > chartState.margin.left + chartState.plotW + 4 ||
        pointerY < chartState.margin.top - 4 || pointerY > chartState.margin.top + chartState.plotH + 4) {
      hideTooltip();
      return;
    }
    let best = null;
    for (const line of chartState.series.lines) {
      for (const point of line.points) {
        const px = chartState.xOf(dayMs(point.date));
        const py = chartState.yOf(point.value);
        const distance = Math.hypot(px - pointerX, py - pointerY);
        if (!best || distance < best.distance) best = { point, line, distance };
      }
    }
    if (best) showTooltip(best.point, best.line, chartState.series);
  }

  function renderSeries() {
    const series = D.chart && D.chart.series && D.chart.series[state.seriesId];
    if (!series) return;
    $("tChartEyebrow").textContent = series.eyebrow || "";
    $("tChartTitle").textContent = series.title || "";
    $("tChartRange").textContent = series.range_label || "近一年";
    $("tChartReading").textContent = series.reading || "";
    renderLegend(series);
    renderStats(series);
    renderNotes(series);
    renderTabs();
    drawChart();
  }
  function selectSeries(id) {
    if (!D.chart || !D.chart.series || !D.chart.series[id]) return;
    state.seriesId = id;
    renderSeries();
    const selected = Array.from($("tChartTabs").querySelectorAll("button[data-series]"))
      .find((button) => button.getAttribute("data-series") === id);
    if (selected) selected.focus({ preventScroll: true });
  }

  function renderOutlook() {
    const outlook = D.outlook || {};
    $("tOutlookLead").textContent = outlook.lead || "";
    const figure = $("tOfficialQuote");
    const quote = outlook.quote;
    if (quote && quote.text) {
      figure.hidden = false;
      $("tQuoteLabel").textContent = quote.label || "官方原文";
      $("tQuoteText").textContent = quote.text;
      const link = $("tQuoteLink");
      const url = safeUrl(quote.url);
      link.textContent = (quote.source || "查看原文") + (url ? " ↗" : "");
      if (url) link.href = url; else link.removeAttribute("href");
    } else {
      figure.hidden = true;
    }
    $("tOutlookCards").innerHTML = (outlook.cards || []).map((card) => {
      const conditions = (card.conditions || []).map((condition) => {
        const kind = condition.kind === "up" ? "up" : "down";
        return `<div class="t-condition t-condition--${kind}"><strong>${esc(condition.label)}</strong>${esc(condition.text)}</div>`;
      }).join("");
      return `<article class="t-outlook-card" data-kind="${esc(card.id)}">
        <div class="t-outlook-top"><span class="t-outlook-tag">${esc(card.tag)}</span><span class="t-outlook-horizon">${esc(card.horizon)}</span></div>
        <h3>${esc(card.title)}</h3>
        <p class="t-outlook-card-lead">${esc(card.lead)}</p>
        <ul class="t-evidence">${(card.evidence || []).map((item) => `<li>${esc(item.text)}<small>${esc(item.source || "")}</small></li>`).join("")}</ul>
        ${card.medium ? `<p class="t-outlook-medium">${esc(card.medium)}</p>` : ""}
        <div class="t-conditions">${conditions}</div>
      </article>`;
    }).join("");
    $("tOutlookCaveat").textContent = outlook.caveat || "";
  }

  function renderAdvice() {
    $("tAdviceGrid").innerHTML = (D.advice || []).map((item, index) => `<article class="t-advice">
      <span class="t-advice-num" aria-hidden="true">${String(index + 1).padStart(2, "0")}</span>
      <div><p class="t-advice-audience">${esc(item.audience)}</p><h3>${esc(item.title)}</h3><p>${esc(item.text)}</p></div>
    </article>`).join("");
  }

  function renderSources() {
    $("tSourceList").innerHTML = (D.sources || []).map((source, index) => {
      const url = safeUrl(source.url);
      const title = esc(source.title);
      const titleHtml = url
        ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${title} ↗</a>`
        : title;
      return `<li class="t-source">
        <span class="t-source-num">${String(index + 1).padStart(2, "0")}</span>
        <div class="t-source-main">${titleHtml}<span class="t-source-meta">${esc(source.issuer)} · ${esc(source.date)}</span></div>
        <span class="t-source-used">${esc(source.used_for || "")}</span>
      </li>`;
    }).join("");
    $("tNotesList").innerHTML = (D.notes || []).map((note) => `<li>${esc(note)}</li>`).join("");
  }

  function bindEvents() {
    $("tChartTabs").addEventListener("click", (event) => {
      const button = event.target.closest("button[data-series]");
      if (button) selectSeries(button.getAttribute("data-series"));
    });
    $("tChartTabs").addEventListener("keydown", (event) => {
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      const tabs = Array.from($("tChartTabs").querySelectorAll("button[data-series]"));
      const index = tabs.indexOf(document.activeElement);
      if (index < 0) return;
      event.preventDefault();
      const next = tabs[(index + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length];
      if (next) selectSeries(next.getAttribute("data-series"));
    });
    const host = $("tChart");
    host.addEventListener("pointermove", onChartMove);
    host.addEventListener("pointerleave", hideTooltip);
    host.addEventListener("blur", hideTooltip);
    let resizeTimer = 0;
    window.addEventListener("resize", () => {
      window.clearTimeout(resizeTimer);
      resizeTimer = window.setTimeout(() => drawChart(), 120);
    });
  }

  function init() {
    renderMeta();
    renderHeroFacts();
    renderOutlook();
    renderAdvice();
    renderSources();
    bindEvents();
    renderSeries();
    window.__TREND_UI_STATE__ = () => ({
      ready: state.drawn,
      series: state.seriesId,
      chartDrawn: state.drawn,
      pending: false,
    });
  }

  try {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
    else init();
  } catch (error) {
    console.error(error);
    const summary = $("tHeroSummary");
    if (summary) summary.textContent = "趋势页面载入失败：" + (error && error.message ? error.message : String(error));
  }
})();
