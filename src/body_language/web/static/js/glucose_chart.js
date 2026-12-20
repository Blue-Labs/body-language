// Dexcom glucose scatter chart: one dot per sample interval, fasting band, postprandial markers.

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

export class GlucoseChart {
  constructor(selector, activity = null, dataId = "glucose-chart-data") {
    this.root = document.querySelector(selector);
    this.activity = activity;
    this.dataEl = document.getElementById(dataId);
    this.lastChart = null;
    this.lastWidth = 0;
    this.painting = false;
    this.requestSeq = 0;
    this.reloadTimer = 0;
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
    if (!this.dataEl || !this.dataEl.textContent) return null;
    try {
      return JSON.parse(this.dataEl.textContent);
    } catch {
      return null;
    }
  }

  onTelemetryPacket(packet) {
    if (!this.root || !packet) return;
    const key = packet.extra?.key || "";
    const glucoseTunable = packet.event_type === "tunable_updated" && key.startsWith("glucose.");
    const timezoneTunable = packet.event_type === "tunable_updated" && key === "profile.timezone";
    const glucoseReading = packet.domain === "glucose";
    const profile = packet.domain === "profile";
    const meal = packet.event_type === "meal_adjusted";
    if (glucoseTunable || timezoneTunable || glucoseReading || profile || meal) {
      this.scheduleReload();
    }
  }

  scheduleReload() {
    window.clearTimeout(this.reloadTimer);
    this.reloadTimer = window.setTimeout(() => {
      this.reload();
    }, 200);
  }

  async reload() {
    if (!this.root) return;
    const seq = ++this.requestSeq;
    this.activity?.beginActivity();
    try {
      const response = await fetch("/api/v1/glucose/chart", {
        headers: { Accept: "application/json" },
      });
      if (!response.ok) return;
      const chart = await response.json();
      if (seq !== this.requestSeq) return;
      this.render(chart);
    } catch {
      // Keep the last rendered chart when the refresh fails.
    } finally {
      this.activity?.endActivity();
    }
  }

  render(chart) {
    if (!this.root || !chart) return;
    this.lastChart = chart;
    const measuredWidth = Math.round(this.root.clientWidth || 0);
    const width = measuredWidth > 0 ? measuredWidth : 640;
    const height = Math.max(160, Math.round(this.root.clientHeight || 240));
    this.painting = true;
    this.lastWidth = width;
    this.root.innerHTML = this.markup(chart, width, height);
    this.root.setAttribute("aria-label", this.ariaLabel(chart));
    this.updateReadouts(chart);
    this.painting = false;
  }

  ariaLabel(chart) {
    const today = formatPercent(chart.tir_today_pct);
    const rolling = formatPercent(chart.tir_24h_pct);
    return `${chart.status_label} glucose chart. ${chart.bands?.[0]?.label || ""}. ${
      chart.bands?.[1]?.label || ""
    }. Time in range today ${today}. Rolling 24 hours ${rolling}.`;
  }

  updateReadouts(chart) {
    const today = document.querySelector('[data-telemetry-id="glucose-tir-today"]');
    const rolling = document.querySelector('[data-telemetry-id="glucose-tir-24h"]');
    const note = document.querySelector('[data-telemetry-id="glucose-range-note"]');
    const legend = document.querySelector('[data-telemetry-id="glucose-legend"]');
    if (today) today.textContent = formatPercent(chart.tir_today_pct);
    if (rolling) rolling.textContent = formatPercent(chart.tir_24h_pct);
    if (note) note.textContent = chart.range_note || "";
    if (!legend) return;

    legend.replaceChildren();
    const status = document.createElement("span");
    status.textContent = chart.status_label || "";
    legend.append(status);
    for (const band of chart.bands || []) {
      const item = document.createElement("span");
      const swatch = document.createElement("span");
      swatch.className = `glucose-swatch ${band.kind}`;
      item.append(swatch, document.createTextNode(band.label));
      legend.append(item);
    }
    const keys = [this.dotKey("dot-in", "In range")];
    if (chart.glycemic_status === "prediabetes" && chart.normal_fasting_low != null) {
      keys.push(
        this.dotKey(
          "dot-normal",
          `Normal ${chart.normal_fasting_low}\u2013${chart.normal_fasting_high}`
        )
      );
    }
    keys.push(this.dotKey("dot-out", "Out of range"));
    legend.append(...keys);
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
    const top = 14;
    const bottom = 28;
    const plotW = Math.max(1, width - left - right);
    const plotH = Math.max(1, height - top - bottom);
    const floor = Number(chart.floor_mg_dl);
    const ceiling = Number(chart.ceiling_mg_dl);
    const span = Math.max(1, ceiling - floor);
    const start = new Date(chart.window_start).getTime();
    const end = new Date(chart.window_end).getTime();
    const timeSpan = Math.max(1, end - start);
    const yFor = (value) => {
      const clamped = Math.min(ceiling, Math.max(floor, Number(value)));
      return top + ((ceiling - clamped) / span) * plotH;
    };
    const xFor = (iso) => left + ((new Date(iso).getTime() - start) / timeSpan) * plotW;
    const fmt = this.timeFormat(chart.timezone, chart.axis);
    const parts = [
      `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" role="img">`,
    ];

    const windowMs = Number(chart.postprandial_window_minutes || 0) * 60 * 1000;
    for (const meal of chart.meal_times || []) {
      const x1 = Math.max(left, Math.min(left + plotW, xFor(meal)));
      const mealEnd = new Date(new Date(meal).getTime() + windowMs).toISOString();
      const x2 = Math.max(left, Math.min(left + plotW, xFor(mealEnd)));
      if (x2 <= x1) continue;
      parts.push(
        `<rect x="${x1.toFixed(1)}" y="${top}" width="${(x2 - x1).toFixed(1)}" height="${plotH}" fill="var(--accent-primary)" opacity="0.1"><title>Postprandial window</title></rect>`
      );
    }

    for (const band of chart.bands || []) {
      const yHigh = yFor(band.high);
      const yLow = yFor(band.low);
      const y = Math.min(yHigh, yLow);
      const bandH = Math.max(1, Math.abs(yLow - yHigh));
      const fill = band.kind === "fasting" ? "var(--status-ok)" : "var(--status-warn)";
      const opacity = band.kind === "fasting" ? "0.28" : "0.16";
      parts.push(
        `<rect x="${left}" y="${y.toFixed(1)}" width="${plotW}" height="${bandH.toFixed(1)}" fill="${fill}" opacity="${opacity}"><title>${escapeXml(band.label)}</title></rect>`
      );
      if (band.kind === "postprandial") {
        parts.push(
          `<line x1="${left}" y1="${yHigh.toFixed(1)}" x2="${left + plotW}" y2="${yHigh.toFixed(1)}" stroke="var(--status-warn)" stroke-width="1.5" stroke-dasharray="4 3"/>`
        );
        if (!band.upper_only) {
          parts.push(
            `<line x1="${left}" y1="${yLow.toFixed(1)}" x2="${left + plotW}" y2="${yLow.toFixed(1)}" stroke="var(--status-warn)" stroke-width="1.5" stroke-dasharray="4 3"/>`
          );
        }
      }
    }

    parts.push(
      `<line x1="${left}" y1="${top + plotH}" x2="${left + plotW}" y2="${top + plotH}" stroke="var(--surface-border)" stroke-width="1"/>`
    );

    const ticks = [
      ceiling,
      floor,
      chart.fasting_low,
      chart.fasting_high,
      chart.postprandial_high,
    ];
    if (chart.postprandial_low) ticks.push(chart.postprandial_low);
    const used = [];
    for (const value of ticks) {
      const y = yFor(value);
      if (used.some((prior) => Math.abs(prior - y) < 12)) continue;
      used.push(y);
      parts.push(
        `<text x="${left - 6}" y="${(y + 3).toFixed(1)}" text-anchor="end" fill="var(--text-muted)" font-size="11" font-family="system-ui, sans-serif">${escapeXml(value)}</text>`
      );
    }

    for (let index = 0; index < 5; index += 1) {
      const ratio = index / 4;
      const when = new Date(start + timeSpan * ratio);
      const x = left + plotW * ratio;
      const anchor = index === 0 ? "start" : index === 4 ? "end" : "middle";
      parts.push(
        `<text x="${x.toFixed(1)}" y="${height - 8}" text-anchor="${anchor}" fill="var(--text-muted)" font-size="11" font-family="system-ui, sans-serif">${escapeXml(fmt.format(when))}</text>`
      );
    }

    const dots = chart.dots || [];
    if (dots.length === 0) {
      parts.push(
        `<text x="${left + plotW / 2}" y="${top + plotH / 2}" text-anchor="middle" fill="var(--text-muted)" font-size="13" font-family="system-ui, sans-serif">No readings in this window</text>`
      );
    }
    for (const dot of dots) {
      const cx = xFor(dot.recorded_at);
      const cy = yFor(dot.value_mg_dl);
      const marker = dot.marker || (dot.in_range ? "in_range" : "out_of_range");
      const fill =
        marker === "normal"
          ? "var(--glucose-normal)"
          : marker === "in_range"
            ? "var(--accent-primary)"
            : "var(--status-danger)";
      const context = dot.context === "postprandial" ? "Postprandial" : "Fasting";
      const state =
        marker === "normal" ? "normal range" : marker === "in_range" ? "in range" : "out of range";
      const when = fmt.format(new Date(dot.recorded_at));
      parts.push(
        `<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="2.0" fill="${fill}"><title>${escapeXml(
          `${dot.value_mg_dl} mg/dL · ${context} · ${state} · ${when}`
        )}</title></circle>`
      );
    }

    parts.push("</svg>");
    return parts.join("");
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
