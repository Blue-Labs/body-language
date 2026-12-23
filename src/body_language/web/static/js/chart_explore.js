// Drill-down chart page: period, subject, filter, and sort stay in the shareable URL.

import { GlucoseChart } from "/static/js/glucose_chart.js";
import { RangeChart } from "/static/js/range_chart.js";

function formatWhen(iso, timeZone) {
  const options = {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  };
  try {
    return new Intl.DateTimeFormat(undefined, { ...options, timeZone }).format(new Date(iso));
  } catch {
    return new Intl.DateTimeFormat(undefined, options).format(new Date(iso));
  }
}

export class ChartExplore {
  constructor(activity = null) {
    this.activity = activity;
    this.root = document.querySelector("[data-chart-explore]");
    this.dataEl = document.getElementById("chart-explore-data");
    this.form = document.getElementById("chart-explore-form");
    this.requestSeq = 0;
    this.reloadTimer = 0;
    this.explore = this.readEmbedded();
    this.glucoseChart = null;
    this.rangeChart = null;
    if (!this.root || !this.explore) return;

    if (this.explore.kind === "glucose") {
      this.glucoseChart = new GlucoseChart("#explore-chart", activity, "explore-chart-data", {
        interactiveMeals: true,
      });
    } else {
      this.rangeChart = new RangeChart({
        root: "#explore-chart",
        dataId: "explore-chart-data",
        legend: '[data-telemetry-id="explore-legend"]',
        today: '[data-telemetry-id="explore-today"]',
        todayWrap: '[data-telemetry-id="explore-today-wrap"]',
        window: '[data-telemetry-id="explore-window"]',
        windowLabel: '[data-telemetry-id="explore-chart-window-label"]',
        note: '[data-telemetry-id="explore-note"]',
      });
    }

    this.bindControls();
    this.canonicalizeUrl();
    this.renderTable(this.explore);
  }

  readEmbedded() {
    if (!this.dataEl?.textContent) return null;
    try {
      return JSON.parse(this.dataEl.textContent);
    } catch {
      return null;
    }
  }

  currentQuery() {
    const params = new URLSearchParams(window.location.search);
    return {
      subject: params.get("subject") || this.explore.query.subject,
      period: params.get("period") || this.explore.query.period,
      range: params.get("range") || this.explore.query.range_filter,
      context: params.get("context") || this.explore.query.context,
      sort: params.get("sort") || this.explore.query.sort,
    };
  }

  sharePath(query) {
    const params = new URLSearchParams({
      subject: query.subject,
      period: query.period,
      range: query.range,
      context: query.context,
      sort: query.sort,
    });
    return `/charts/${this.explore.chart_id}?${params.toString()}`;
  }

  canonicalizeUrl() {
    const path = this.sharePath(this.currentQuery());
    if (`${window.location.pathname}${window.location.search}` !== path) {
      window.history.replaceState({}, "", path);
    }
  }

  bindControls() {
    this.form?.addEventListener("change", () => {
      this.applyFromForm();
    });
    this.root.querySelectorAll("[data-period]").forEach((button) => {
      button.addEventListener("click", () => {
        this.applyQuery({ ...this.currentQuery(), period: button.dataset.period });
      });
    });
  }

  applyFromForm() {
    const data = new FormData(this.form);
    this.applyQuery({
      subject: String(data.get("subject") || this.explore.query.subject),
      period: this.currentQuery().period,
      range: String(data.get("range") || "all"),
      context: String(data.get("context") || "all"),
      sort: String(data.get("sort") || "time_desc"),
    });
  }

  applyQuery(query) {
    const path = this.sharePath(query);
    window.history.replaceState({}, "", path);
    this.reload(query);
  }

  onTelemetryPacket(packet) {
    if (!this.root || !packet) return;
    const key = packet.extra?.key || "";
    const tunable =
      packet.event_type === "tunable_updated" &&
      (key.startsWith("glucose.") ||
        key.startsWith("heart_rate.") ||
        key.startsWith("spo2.") ||
        key.startsWith("body_fat.") ||
        key.startsWith("bp.") ||
        key.startsWith("vitals.") ||
        key === "profile.timezone");
    const reading = [
      "glucose",
      "heart_rate",
      "spo2",
      "blood_pressure",
      "scale",
      "scale_bf",
      "profile",
      "context",
      "steps",
    ].includes(packet.domain);
    const meal = packet.event_type === "meal_adjusted";
    if (tunable || reading || meal) this.scheduleReload();
  }

  scheduleReload() {
    window.clearTimeout(this.reloadTimer);
    this.reloadTimer = window.setTimeout(() => this.reload(this.currentQuery()), 200);
  }

  async reload(query) {
    if (!this.root) return;
    const seq = ++this.requestSeq;
    this.activity?.beginActivity();
    try {
      const path = this.sharePath(query).replace("/charts/", "/api/v1/charts/");
      const response = await fetch(path, { headers: { Accept: "application/json" } });
      if (!response.ok) return;
      const explore = await response.json();
      if (seq !== this.requestSeq) return;
      this.explore = explore;
      this.render(explore);
    } catch {
      // Keep the last rendered chart when the refresh fails.
    } finally {
      this.activity?.endActivity();
    }
  }

  render(explore) {
    const chart = explore.kind === "glucose" ? explore.glucose_chart : explore.range_chart;
    const dataEl = document.getElementById("explore-chart-data");
    if (dataEl) dataEl.textContent = JSON.stringify(chart);
    if (this.glucoseChart && chart) this.glucoseChart.render(chart);
    if (this.rangeChart && chart) this.rangeChart.render(chart);
    this.syncControls(explore);
    this.renderTable(explore);
    const title = document.getElementById("chart-explore-title");
    if (title) title.textContent = `${explore.title} // ${explore.subject.display_name}`;
    const share = document.querySelector('[data-telemetry-id="chart-share-path"]');
    if (share) {
      share.setAttribute("href", explore.share_path);
      share.textContent = explore.share_path;
    }
    const windowLabel = document.querySelector('[data-telemetry-id="explore-window-label"]');
    if (windowLabel) windowLabel.textContent = explore.window_label || "";
    const count = document.querySelector('[data-telemetry-id="explore-reading-count"]');
    if (count) count.textContent = String(explore.reading_count ?? 0);
    const note = document.querySelector('[data-telemetry-id="explore-note"]');
    if (note && chart?.range_note) note.textContent = chart.range_note;
  }

  syncControls(explore) {
    const subject = document.getElementById("chart-subject");
    const range = document.getElementById("chart-range");
    const context = document.getElementById("chart-context");
    const sort = document.getElementById("chart-sort");
    if (subject) subject.value = explore.query.subject;
    if (range) range.value = explore.query.range_filter;
    if (context) context.value = explore.query.context;
    if (sort) sort.value = explore.query.sort;
    this.root.querySelectorAll("[data-period]").forEach((button) => {
      const active = button.dataset.period === explore.query.period;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });
  }

  renderTable(explore) {
    const body = document.querySelector('[data-telemetry-id="chart-readings-body"]');
    if (!body) return;
    const chart = explore.kind === "glucose" ? explore.glucose_chart : explore.range_chart;
    const timeZone = chart?.timezone;
    body.replaceChildren();
    if (!explore.rows?.length) {
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 4;
      cell.textContent = "No readings match this view.";
      row.append(cell);
      body.append(row);
      return;
    }
    for (const item of explore.rows) {
      const row = document.createElement("tr");
      const when = document.createElement("td");
      const value = document.createElement("td");
      const marker = document.createElement("td");
      const context = document.createElement("td");
      when.textContent = formatWhen(item.recorded_at, timeZone);
      value.textContent = item.label;
      marker.textContent = item.marker;
      context.textContent = item.context || "—";
      row.append(when, value, marker, context);
      body.append(row);
    }
  }
}
