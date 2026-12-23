// Range charts for heart rate, SpO2, and body fat.

function escapeXml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function formatPercent(value) {
  return value === null || value === undefined ? "—" : `${value}%`;
}

function formatTick(value, decimals) {
  const number = Number(value);
  if (!decimals) return String(Math.round(number));
  return number.toFixed(decimals);
}

const DOT_FILL = {
  in_range: "var(--accent-primary)",
  caution: "var(--status-warn)",
  out_of_range: "var(--status-danger)",
};

const SERIES_FILL = {
  systolic: "var(--accent-primary)",
  diastolic: "var(--status-ok)",
};

const DOT_LABEL = {
  in_range: "in range",
  caution: "borderline",
  out_of_range: "out of range",
};

let gradientIdSeq = 0;

function stepRateColor(stepsPerMin, maxRate = 100) {
  const ratio = Math.min(
    1,
    Math.max(0, Number(stepsPerMin || 0) / Math.max(1, Number(maxRate || 100)))
  );
  const l = (0.42 + ratio * (0.88 - 0.42)).toFixed(3);
  const c = (0.11 + ratio * (0.25 - 0.11)).toFixed(3);
  const h = (148 + ratio * (145 - 148)).toFixed(1);
  return `oklch(${l} ${c} ${h})`;
}

export class RangeChart {
  constructor(options) {
    this.root = document.querySelector(options.root);
    this.dataEl = document.getElementById(options.dataId);
    this.legend = document.querySelector(options.legend);
    this.todayEl = document.querySelector(options.today);
    this.todayWrap = document.querySelector(options.todayWrap);
    this.windowEl = document.querySelector(options.window);
    this.windowLabel = document.querySelector(options.windowLabel);
    this.note = document.querySelector(options.note);
    this.lastChart = null;
    this.lastWidth = 0;
    this.painting = false;
    if (!this.root) return;
    const embedded = this.readEmbedded();
    if (embedded) this.render(embedded);
    this.resizeObserver = new ResizeObserver(() => {
      if (!this.lastChart || this.painting) return;
      const width = Math.round(this.root.clientWidth);
      if (!width || width === this.lastWidth) return;
      this.render(this.lastChart);
    });
    this.resizeObserver.observe(this.root);
  }

  readEmbedded() {
    if (!this.dataEl?.textContent) return null;
    try {
      return JSON.parse(this.dataEl.textContent);
    } catch {
      return null;
    }
  }

  render(chart) {
    if (!this.root || !chart) return;
    this.lastChart = chart;
    const measuredWidth = Math.round(this.root.clientWidth || 0);
    const width = measuredWidth > 0 ? measuredWidth : 640;
    const height = Math.max(160, Math.round(this.root.clientHeight || 200));
    this.painting = true;
    this.lastWidth = width;
    this.root.innerHTML = this.markup(chart, width, height);
    this.root.setAttribute("aria-label", chart.range_note || "Range chart");
    this.updateReadouts(chart);
    this.painting = false;
  }

  updateReadouts(chart) {
    if (this.todayEl) this.todayEl.textContent = formatPercent(chart.today_pct);
    if (this.windowEl) this.windowEl.textContent = formatPercent(chart.window_pct);
    if (this.windowLabel) this.windowLabel.textContent = chart.window_label || "";
    if (this.note) this.note.textContent = chart.range_note || "";
    if (this.todayWrap) this.todayWrap.hidden = chart.show_today === false;
    if (!this.legend) return;
    this.legend.replaceChildren();
    for (const series of chart.series || []) {
      const item = document.createElement("span");
      const swatch = document.createElement("span");
      swatch.className = `glucose-swatch series-${series.key}`;
      item.append(swatch, document.createTextNode(series.label));
      this.legend.append(item);
    }
    for (const band of chart.bands || []) {
      const item = document.createElement("span");
      const swatch = document.createElement("span");
      swatch.className = `glucose-swatch ${band.tone}`;
      item.append(swatch, document.createTextNode(band.label));
      this.legend.append(item);
    }
    const seenSpans = new Set();
    for (const span of chart.spans || []) {
      if (!span.label || seenSpans.has(span.label)) continue;
      seenSpans.add(span.label);
      const item = document.createElement("span");
      const swatch = document.createElement("span");
      swatch.className = "glucose-swatch active";
      item.append(swatch, document.createTextNode(span.label));
      this.legend.append(item);
    }
    if ((chart.series || []).length) {
      return;
    }
    if ((chart.step_rate_points || []).length) {
      this.legend.append(this.dotKey("steps-cadence", "Steps/min (idle → fast)"));
    }
    if ((chart.step_day_balloons || []).length) {
      this.legend.append(this.dotKey("steps-day", "Daily steps"));
    }
    const keys = [this.dotKey("dot-in", "In range")];
    if ((chart.bands || []).some((band) => band.tone === "caution")) {
      keys.push(this.dotKey("dot-caution", "Borderline"));
    }
    keys.push(this.dotKey("dot-out", "Out of range"));
    this.legend.append(...keys);
  }

  dotKey(kind, label) {
    const item = document.createElement("span");
    const swatch = document.createElement("span");
    swatch.className = `glucose-swatch ${kind}`;
    item.append(swatch, document.createTextNode(label));
    return item;
  }

  markup(chart, width, height) {
    const left = 48;
    const right = 12;
    const balloons = chart.step_day_balloons || [];
    const top = balloons.length ? 40 : 14;
    const bottom = 28;
    const plotW = Math.max(1, width - left - right);
    const plotH = Math.max(1, height - top - bottom);
    const floor = Number(chart.floor);
    const ceiling = Number(chart.ceiling);
    const span = Math.max(0.1, ceiling - floor);
    const start = new Date(chart.window_start).getTime();
    const end = new Date(chart.window_end).getTime();
    const timeSpan = Math.max(1, end - start);
    const decimals = Number(chart.decimals || 0);
    const yFor = (value) => {
      const clamped = Math.min(ceiling, Math.max(floor, Number(value)));
      return top + ((ceiling - clamped) / span) * plotH;
    };
    const xFor = (iso) => left + ((new Date(iso).getTime() - start) / timeSpan) * plotW;
    const fmt = this.timeFormat(chart.timezone, chart.axis);
    const parts = [
      `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" role="img">`,
    ];
    for (const span of chart.spans || []) {
      const x1 = Math.max(left, Math.min(left + plotW, xFor(span.start)));
      const x2 = Math.max(left, Math.min(left + plotW, xFor(span.end)));
      if (x2 <= x1) continue;
      const yHigh = yFor(span.high);
      const yLow = yFor(span.low);
      const y = Math.min(yHigh, yLow);
      const bandH = Math.max(1, Math.abs(yLow - yHigh));
      parts.push(
        `<rect x="${x1.toFixed(1)}" y="${y.toFixed(1)}" width="${(x2 - x1).toFixed(1)}" height="${bandH.toFixed(1)}" fill="var(--accent-primary)" opacity="0.22"><title>${escapeXml(span.label)}</title></rect>`
      );
    }
    for (const band of chart.bands || []) {
      const yHigh = yFor(band.high);
      const yLow = yFor(band.low);
      const y = Math.min(yHigh, yLow);
      const bandH = Math.max(1, Math.abs(yLow - yHigh));
      const fill = band.tone === "caution" ? "var(--status-warn)" : "var(--status-ok)";
      const opacity = band.tone === "caution" ? "0.2" : "0.28";
      parts.push(
        `<rect x="${left}" y="${y.toFixed(1)}" width="${plotW}" height="${bandH.toFixed(1)}" fill="${fill}" opacity="${opacity}"><title>${escapeXml(band.label)}</title></rect>`
      );
    }
    parts.push(
      `<line x1="${left}" y1="${top + plotH}" x2="${left + plotW}" y2="${top + plotH}" stroke="var(--surface-border)" stroke-width="1"/>`
    );
    const ticks = [ceiling, floor];
    for (const guide of chart.guides || []) ticks.push(guide.value);
    for (const band of chart.bands || []) ticks.push(band.low, band.high);
    for (const span of chart.spans || []) ticks.push(span.high);
    const used = [];
    for (const value of ticks) {
      const y = yFor(value);
      if (used.some((prior) => Math.abs(prior - y) < 12)) continue;
      used.push(y);
      parts.push(
        `<text x="${left - 6}" y="${(y + 3).toFixed(1)}" text-anchor="end" fill="var(--text-muted)" font-size="11" font-family="system-ui, sans-serif">${escapeXml(formatTick(value, decimals))}</text>`
      );
    }
    const tickCount = chart.axis === "time" ? 5 : 4;
    for (let index = 0; index < tickCount; index += 1) {
      const ratio = index / (tickCount - 1);
      const when = new Date(start + timeSpan * ratio);
      const x = left + plotW * ratio;
      const anchor = index === 0 ? "start" : index === tickCount - 1 ? "end" : "middle";
      parts.push(
        `<text x="${x.toFixed(1)}" y="${height - 8}" text-anchor="${anchor}" fill="var(--text-muted)" font-size="11" font-family="system-ui, sans-serif">${escapeXml(fmt.format(when))}</text>`
      );
    }
    const dots = chart.dots || [];
    const stepPoints = chart.step_rate_points || [];
    for (const guide of chart.guides || []) {
      const y = yFor(guide.value);
      parts.push(
        `<line x1="${left}" y1="${y.toFixed(1)}" x2="${left + plotW}" y2="${y.toFixed(1)}" stroke="var(--text-muted)" stroke-width="1" stroke-dasharray="4 4" opacity="0.7"><title>${escapeXml(guide.label)}</title></line>`
      );
    }
    if (stepPoints.length > 0) {
      const maxStepRate = Math.max(40, Number(chart.step_rate_max || 100));
      const stepScaleCeiling = Math.max(160, ceiling);
      const yForStepRate = (rate) => {
        const clamped = Math.min(stepScaleCeiling, Math.max(0, Number(rate || 0)));
        return top + 2 + ((stepScaleCeiling - clamped) / stepScaleCeiling) * Math.max(1, plotH - 4);
      };
      const gradId = `step-rate-grad-${++gradientIdSeq}`;
      const yIdle = yForStepRate(0).toFixed(1);
      const yFast = yForStepRate(maxStepRate).toFixed(1);
      parts.push(
        `<defs><linearGradient id="${gradId}" gradientUnits="userSpaceOnUse" x1="${left}" y1="${yIdle}" x2="${left}" y2="${yFast}">` +
          `<stop offset="0%" stop-color="${stepRateColor(0, maxStepRate)}"/>` +
          `<stop offset="50%" stop-color="${stepRateColor(maxStepRate * 0.5, maxStepRate)}"/>` +
          `<stop offset="100%" stop-color="${stepRateColor(maxStepRate, maxStepRate)}"/>` +
          `</linearGradient></defs>`
      );
      if (stepPoints.length >= 2) {
        const pathData = stepPoints
          .map(
            (pt, idx) =>
              `${idx === 0 ? "M" : "L"}${xFor(pt.recorded_at).toFixed(1)},${yForStepRate(pt.steps_per_min).toFixed(1)}`
          )
          .join(" ");
        parts.push(
          `<path class="step-rate-line-shadow" d="${pathData}" fill="none" stroke="oklch(0 0 0 / 0.52)" stroke-width="3.2" stroke-linejoin="round" stroke-linecap="round"/>`,
          `<path class="step-rate-line" d="${pathData}" fill="none" stroke="url(#${gradId})" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"/>`
        );
      }
      for (const pt of stepPoints) {
        const cx = xFor(pt.recorded_at).toFixed(1);
        const cy = yForStepRate(pt.steps_per_min).toFixed(1);
        const fill = stepRateColor(pt.steps_per_min, maxStepRate);
        const when = fmt.format(new Date(pt.recorded_at));
        parts.push(
          `<circle class="step-rate-halo" cx="${cx}" cy="${cy}" r="3.2" fill="oklch(0 0 0 / 0.65)"/>`,
          `<circle class="step-rate-dot" cx="${cx}" cy="${cy}" r="2.0" fill="${fill}"><title>${escapeXml(
            `${formatTick(pt.steps_per_min, 1)} steps/min · ${when}`
          )}</title></circle>`
        );
      }
    }
    if (dots.length === 0 && stepPoints.length === 0 && balloons.length === 0) {
      const labelY = (chart.guides || []).length ? top + 28 : top + plotH / 2;
      parts.push(
        `<text x="${left + plotW / 2}" y="${labelY}" text-anchor="middle" fill="var(--text-muted)" font-size="13" font-family="system-ui, sans-serif">No readings in this window</text>`
      );
    }
    const intervalFmt = dots.some((dot) => dot.oxygen_interval)
      ? new Intl.DateTimeFormat(undefined, {
          timeZone: chart.timezone, month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
        })
      : null;
    for (const dot of dots) {
      const marker = DOT_FILL[dot.marker] ? dot.marker : dot.in_range ? "in_range" : "out_of_range";
      const when = fmt.format(new Date(dot.recorded_at));
      const activity = dot.context && dot.context !== "rest" ? ` · ${dot.context}` : "";
      const fill = SERIES_FILL[dot.series] || DOT_FILL[marker];
      const stroke = dot.series && marker !== "in_range" ? DOT_FILL[marker] : "none";
      const bounds = dot.oxygen_interval;
      if (bounds && intervalFmt) {
        const x = Math.max(left, Math.min(left + plotW, xFor(dot.recorded_at))).toFixed(1);
        const y = yFor(dot.value).toFixed(1);
        const x1 = Math.max(left, xFor(bounds.start)).toFixed(1);
        const x2 = Math.min(left + plotW, xFor(bounds.end)).toFixed(1);
        const from = intervalFmt.format(new Date(bounds.start));
        const to = intervalFmt.format(new Date(bounds.end));
        const intervalValue = formatTick(dot.value, decimals);
        const low = formatTick(bounds.minimum, decimals);
        const high = formatTick(bounds.maximum, decimals);
        parts.push(
          `<g><title>${escapeXml(`Samsung sleep oxygen · ${intervalValue}% interval SpO₂ · ${low}–${high}% min–max · ${from} to ${to}`)}</title>` +
            `<path d="M${x1},${y} H${x2} M${x},${yFor(bounds.maximum).toFixed(1)} V${yFor(bounds.minimum).toFixed(1)}" fill="none" stroke="${fill}" stroke-opacity="0.62"/>` +
            `<circle cx="${x}" cy="${y}" r="2.0" fill="${fill}"/></g>`
        );
        continue;
      }
      parts.push(
        `<circle cx="${xFor(dot.recorded_at).toFixed(1)}" cy="${yFor(dot.value).toFixed(1)}" r="2.0" fill="${fill}" stroke="${stroke}" stroke-width="1.5"><title>${escapeXml(
          `${formatTick(dot.value, decimals)} ${chart.unit} · ${DOT_LABEL[marker]}${activity} · ${when}`
        )}</title></circle>`
      );
    }
    this.drawStepBalloons(parts, balloons, xFor, left, plotW);
    parts.push("</svg>");
    return parts.join("");
  }

  drawStepBalloons(parts, balloons, xFor, left, plotW) {
    const placed = [];
    const ordered = [...balloons].sort(
      (a, b) => new Date(b.recorded_at).getTime() - new Date(a.recorded_at).getTime()
    );
    const visible = [];
    for (const balloon of ordered) {
      const pinX = xFor(balloon.recorded_at);
      if (pinX < left - 1 || pinX > left + plotW + 1) continue;
      const label = Math.round(Number(balloon.steps) || 0).toLocaleString();
      const width = Math.max(46, label.length * 8 + 18);
      let boxX = pinX - width / 2;
      boxX = Math.max(left, Math.min(left + plotW - width, boxX));
      const overlaps = (x) =>
        placed.some((box) => x < box.right + 6 && x + width > box.left - 6);
      if (overlaps(boxX)) {
        const blocker = placed.find(
          (box) => boxX < box.right + 6 && boxX + width > box.left - 6
        );
        if (blocker) boxX = blocker.left - 6 - width;
      }
      if (boxX < left || overlaps(boxX)) continue;
      placed.push({ left: boxX, right: boxX + width });
      visible.push({ balloon, pinX, label, width, boxX });
    }
    visible.reverse();
    for (const item of visible) {
      const height = 22;
      const boxY = 5;
      const caret = 7;
      const caretX = Math.max(item.boxX + 9, Math.min(item.boxX + item.width - 9, item.pinX));
      const stroke = "oklch(0.86 0.23 145)";
      const fill = "var(--surface-bg)";
      parts.push(
        `<g class="step-day-balloon">` +
          `<rect x="${item.boxX.toFixed(1)}" y="${boxY}" width="${item.width.toFixed(1)}" height="${height}" rx="8" ry="8" fill="${fill}" stroke="${stroke}" stroke-width="2"/>` +
          `<path d="M${(caretX - 6).toFixed(1)},${boxY + height} L${caretX.toFixed(1)},${(boxY + height + caret).toFixed(1)} L${(caretX + 6).toFixed(1)},${boxY + height} Z" fill="${fill}" stroke="${stroke}" stroke-width="2" stroke-linejoin="round"/>` +
          `<line x1="${(caretX - 5).toFixed(1)}" y1="${boxY + height}" x2="${(caretX + 5).toFixed(1)}" y2="${boxY + height}" stroke="${fill}" stroke-width="3"/>` +
          `<text x="${(item.boxX + item.width / 2).toFixed(1)}" y="${boxY + 15.5}" text-anchor="middle" fill="var(--text-primary)" font-size="12" font-weight="650" font-family="system-ui, sans-serif">${escapeXml(
            item.label
          )}</text>` +
          `<title>${escapeXml(`${item.label} steps`)}</title>` +
          `</g>`
      );
    }
  }

  timeFormat(timeZone, axis) {
    const options =
      axis === "date"
        ? { month: "short", day: "numeric" }
        : { hour: "numeric", minute: "2-digit" };
    try {
      return new Intl.DateTimeFormat(undefined, { ...options, timeZone });
    } catch {
      return new Intl.DateTimeFormat(undefined, options);
    }
  }
}

export class VitalRangeCharts {
  constructor(activity = null) {
    this.activity = activity;
    this.requestSeq = 0;
    this.reloadTimer = 0;
    this.charts = [
      new RangeChart({
        root: "#heart-rate-chart",
        dataId: "heart-rate-chart-data",
        legend: '[data-telemetry-id="heart-rate-legend"]',
        today: '[data-telemetry-id="heart-rate-today"]',
        todayWrap: '[data-telemetry-id="heart-rate-today-wrap"]',
        window: '[data-telemetry-id="heart-rate-window"]',
        windowLabel: '[data-telemetry-id="heart-rate-window-label"]',
        note: '[data-telemetry-id="heart-rate-note"]',
      }),
      new RangeChart({
        root: "#spo2-chart",
        dataId: "spo2-chart-data",
        legend: '[data-telemetry-id="spo2-legend"]',
        today: '[data-telemetry-id="spo2-today"]',
        todayWrap: '[data-telemetry-id="spo2-today-wrap"]',
        window: '[data-telemetry-id="spo2-window"]',
        windowLabel: '[data-telemetry-id="spo2-window-label"]',
        note: '[data-telemetry-id="spo2-note"]',
      }),
      new RangeChart({
        root: "#blood-pressure-chart",
        dataId: "blood-pressure-chart-data",
        legend: '[data-telemetry-id="blood-pressure-legend"]',
        today: '[data-telemetry-id="blood-pressure-today"]',
        todayWrap: '[data-telemetry-id="blood-pressure-today-wrap"]',
        window: '[data-telemetry-id="blood-pressure-window"]',
        windowLabel: '[data-telemetry-id="blood-pressure-window-label"]',
        note: '[data-telemetry-id="blood-pressure-note"]',
      }),
      new RangeChart({
        root: "#body-fat-chart",
        dataId: "body-fat-chart-data",
        legend: '[data-telemetry-id="body-fat-legend"]',
        today: '[data-telemetry-id="body-fat-today"]',
        todayWrap: '[data-telemetry-id="body-fat-today-wrap"]',
        window: '[data-telemetry-id="body-fat-window"]',
        windowLabel: '[data-telemetry-id="body-fat-window-label"]',
        note: '[data-telemetry-id="body-fat-note"]',
      }),
    ].filter((chart) => chart.root);
  }

  onTelemetryPacket(packet) {
    if (!this.charts.length || !packet) return;
    const key = packet.extra?.key || "";
    const tunable =
      packet.event_type === "tunable_updated" &&
      (key.startsWith("heart_rate.") ||
        key.startsWith("spo2.") ||
        key.startsWith("body_fat.") ||
        key.startsWith("bp.") ||
        key.startsWith("vitals.") ||
        key === "profile.timezone");
    const reading = ["heart_rate", "spo2", "blood_pressure", "scale", "scale_bf", "profile", "context", "steps"].includes(
      packet.domain
    );
    if (tunable || reading) this.scheduleReload();
  }

  scheduleReload() {
    window.clearTimeout(this.reloadTimer);
    this.reloadTimer = window.setTimeout(() => this.reload(), 200);
  }

  async reload() {
    if (!this.charts.length) return;
    const seq = ++this.requestSeq;
    this.activity?.beginActivity();
    try {
      const response = await fetch("/api/v1/vitals/charts", { headers: { Accept: "application/json" } });
      if (!response.ok) return;
      const payload = await response.json();
      if (seq !== this.requestSeq) return;
      this.charts.forEach((chart) => {
        const id = chart.root.id;
        const next =
          id === "heart-rate-chart"
            ? payload.heart_rate
            :           id === "spo2-chart"
            ? payload.spo2
            : id === "blood-pressure-chart"
              ? payload.blood_pressure
              : payload.body_fat;
        if (next) chart.render(next);
      });
    } catch {
      // Keep the last charts when the refresh fails.
    } finally {
      this.activity?.endActivity();
    }
  }
}
