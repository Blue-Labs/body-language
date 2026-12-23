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

function formatCalories(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "0";
  return Math.round(number).toLocaleString();
}

function formatMacro(value, digits = 0) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "0";
  return digits > 0 ? number.toFixed(digits).replace(/\.0+$/, "") : String(Math.round(number));
}

function mealItemNames(meal) {
  return (meal.items || [])
    .filter((item) => item.included !== false && item.name)
    .map((item) => item.name);
}

function shortMealValues(meal) {
  const parts = [];
  const names = mealItemNames(meal);
  if (names.length) parts.push(names.slice(0, 2).join(", ") + (names.length > 2 ? "…" : ""));
  parts.push(`${formatMacro(meal.calories)} kcal`);
  parts.push(`${formatMacro(meal.carbs_g, 1)}g carbs`);
  if (meal.glycemic_load != null) {
    const band = meal.glycemic_load_band ? ` ${meal.glycemic_load_band}` : "";
    parts.push(`GL ${formatMacro(meal.glycemic_load, 1)}${band}`);
  }
  return parts.join(" · ");
}

function formatDuration(hours) {
  const value = Number(hours);
  if (!Number.isFinite(value) || value <= 0) return "less than an hour";
  if (value < 1) {
    const minutes = Math.max(1, Math.round(value * 60));
    return minutes === 1 ? "about 1 minute" : `about ${minutes} minutes`;
  }
  const rounded = Math.round(value * 10) / 10;
  return rounded === 1 ? "about 1 hour" : `about ${rounded} hours`;
}

function mealPhotoMarkup(meal, className) {
  if (meal.has_image && meal.image_url) {
    return `<img class="${className}" src="${escapeXml(meal.image_url)}" alt="">`;
  }
  return `<span class="${className} meal-photo-fallback" aria-hidden="true"></span>`;
}

export class GlucoseChart {
  constructor(selector, activity = null, dataId = "glucose-chart-data", options = {}) {
    this.root = document.querySelector(selector);
    this.activity = activity;
    this.dataEl = document.getElementById(dataId);
    this.interactiveMeals = !!options.interactiveMeals;
    this.lastChart = null;
    this.lastWidth = 0;
    this.painting = false;
    this.requestSeq = 0;
    this.reloadTimer = 0;
    this.hoverEl = null;
    this.drawerEl = null;
    this.drawerScrim = null;
    this.openMealId = null;
    if (!this.root) return;
    if (this.interactiveMeals) this.ensureMealChrome();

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
    this.hideMealHover();
    if (this.interactiveMeals) this.bindMealWindows(chart);
    this.painting = false;
  }

  ariaLabel(chart) {
    const today = formatPercent(chart.tir_today_pct);
    const rolling = formatPercent(chart.tir_24h_pct);
    const calories = formatCalories(chart.calories_today);
    return `${chart.status_label} glucose chart. ${chart.bands?.[0]?.label || ""}. ${
      chart.bands?.[1]?.label || ""
    }. Time in range today ${today}. Rolling 24 hours ${rolling}. Calories today ${calories}.`;
  }

  updateReadouts(chart) {
    const today = document.querySelector('[data-telemetry-id="glucose-tir-today"]');
    const rolling = document.querySelector('[data-telemetry-id="glucose-tir-24h"]');
    const calories = document.querySelector('[data-telemetry-id="glucose-calories-today"]');
    const note = document.querySelector('[data-telemetry-id="glucose-range-note"]');
    const legend =
      document.querySelector('[data-telemetry-id="glucose-legend"]') ||
      document.querySelector('[data-telemetry-id="explore-legend"]');
    if (today) today.textContent = formatPercent(chart.tir_today_pct);
    if (rolling) rolling.textContent = formatPercent(chart.tir_24h_pct);
    if (calories) calories.textContent = formatCalories(chart.calories_today);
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
    if ((chart.calorie_balloons || []).length) {
      legend.append(this.dotKey("calories-day", "Calories"));
    }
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
    const balloons = chart.calorie_balloons || [];
    const top = balloons.length ? 40 : 14;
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
    const meals = (chart.meals && chart.meals.length)
      ? chart.meals
      : (chart.meal_times || []).map((recordedAt) => ({ recorded_at: recordedAt }));
    for (const meal of meals) {
      const recordedAt = meal.recorded_at;
      const x1 = Math.max(left, Math.min(left + plotW, xFor(recordedAt)));
      const mealEnd = new Date(new Date(recordedAt).getTime() + windowMs).toISOString();
      const x2 = Math.max(left, Math.min(left + plotW, xFor(mealEnd)));
      if (x2 <= x1) continue;
      const mealId = meal.meal_id ? ` data-meal-id="${escapeXml(meal.meal_id)}"` : "";
      const interactive =
        this.interactiveMeals && meal.meal_id
          ? ` class="postprandial-window" data-meal-window="true"`
          : "";
      const title = meal.meal_id ? shortMealValues(meal) : "Postprandial window";
      parts.push(
        `<rect${interactive}${mealId} x="${x1.toFixed(1)}" y="${top}" width="${(x2 - x1).toFixed(1)}" height="${plotH}" fill="var(--accent-primary)" opacity="0.1"><title>${escapeXml(title)}</title></rect>`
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

    this.drawCalorieBalloons(parts, balloons, xFor, left, plotW);
    parts.push("</svg>");
    return parts.join("");
  }

  drawCalorieBalloons(parts, balloons, xFor, left, plotW) {
    const placed = [];
    const ordered = [...balloons].sort(
      (a, b) => new Date(b.recorded_at).getTime() - new Date(a.recorded_at).getTime()
    );
    const visible = [];
    for (const balloon of ordered) {
      const pinX = xFor(balloon.recorded_at);
      if (pinX < left - 1 || pinX > left + plotW + 1) continue;
      const label = formatCalories(balloon.calories);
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
      const stroke = "oklch(0.84 0.16 75)";
      const fill = "var(--surface-bg)";
      parts.push(
        `<g class="calorie-day-balloon">` +
          `<rect x="${item.boxX.toFixed(1)}" y="${boxY}" width="${item.width.toFixed(1)}" height="${height}" rx="8" ry="8" fill="${fill}" stroke="${stroke}" stroke-width="2"/>` +
          `<path d="M${(caretX - 6).toFixed(1)},${boxY + height} L${caretX.toFixed(1)},${(boxY + height + caret).toFixed(1)} L${(caretX + 6).toFixed(1)},${boxY + height} Z" fill="${fill}" stroke="${stroke}" stroke-width="2" stroke-linejoin="round"/>` +
          `<line x1="${(caretX - 5).toFixed(1)}" y1="${boxY + height}" x2="${(caretX + 5).toFixed(1)}" y2="${boxY + height}" stroke="${fill}" stroke-width="3"/>` +
          `<text x="${(item.boxX + item.width / 2).toFixed(1)}" y="${boxY + 15.5}" text-anchor="middle" fill="var(--text-primary)" font-size="12" font-weight="650" font-family="system-ui, sans-serif">${escapeXml(
            item.label
          )}</text>` +
          `<title>${escapeXml(`${item.label} kcal`)}</title>` +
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

  mealById(chart, mealId) {
    return (chart?.meals || []).find((meal) => String(meal.meal_id) === String(mealId)) || null;
  }

  ensureMealChrome() {
    if (!this.hoverEl) {
      this.hoverEl = document.createElement("div");
      this.hoverEl.className = "meal-window-hover";
      this.hoverEl.hidden = true;
      this.hoverEl.setAttribute("role", "tooltip");
      document.body.append(this.hoverEl);
    }
    if (!this.drawerEl) {
      this.drawerScrim = document.createElement("div");
      this.drawerScrim.className = "meal-window-drawer-scrim";
      this.drawerScrim.hidden = true;
      this.drawerEl = document.createElement("aside");
      this.drawerEl.className = "meal-window-drawer";
      this.drawerEl.hidden = true;
      this.drawerEl.setAttribute("aria-hidden", "true");
      this.drawerEl.innerHTML = `
        <div class="meal-window-drawer-header">
          <h3>Meal</h3>
          <button type="button" class="kebab-trigger" data-close-meal-drawer aria-label="Close meal details">×</button>
        </div>
        <div class="meal-window-drawer-body"></div>
      `;
      document.body.append(this.drawerScrim, this.drawerEl);
      this.drawerScrim.addEventListener("click", () => this.closeMealDrawer());
      this.drawerEl.querySelector("[data-close-meal-drawer]")?.addEventListener("click", () => {
        this.closeMealDrawer();
      });
      document.addEventListener("keydown", (event) => {
        if (event.key === "Escape") this.closeMealDrawer();
      });
    }
  }

  bindMealWindows(chart) {
    this.root.querySelectorAll(".meal-window-hit").forEach((hit) => hit.remove());
    const rootBox = this.root.getBoundingClientRect();
    this.root.querySelectorAll("[data-meal-id]").forEach((windowEl) => {
      const meal = this.mealById(chart, windowEl.getAttribute("data-meal-id"));
      if (!meal) return;
      const box = windowEl.getBoundingClientRect();
      const minHit = 44;
      const width = Math.max(box.width, minHit);
      const left = Math.min(
        Math.max(0, box.left - rootBox.left - (width - box.width) / 2),
        Math.max(0, rootBox.width - width)
      );
      const hit = document.createElement("button");
      hit.type = "button";
      hit.className = "meal-window-hit";
      hit.dataset.mealId = String(meal.meal_id);
      hit.setAttribute("aria-label", `Meal ${shortMealValues(meal)}`);
      hit.style.left = `${left}px`;
      hit.style.top = `${box.top - rootBox.top}px`;
      hit.style.width = `${width}px`;
      hit.style.height = `${box.height}px`;
      hit.addEventListener("pointerenter", (event) => this.showMealHover(meal, event));
      hit.addEventListener("pointermove", (event) => this.moveMealHover(event));
      hit.addEventListener("pointerleave", () => this.hideMealHover());
      hit.addEventListener("mouseenter", (event) => this.showMealHover(meal, event));
      hit.addEventListener("mousemove", (event) => this.moveMealHover(event));
      hit.addEventListener("mouseleave", () => this.hideMealHover());
      hit.addEventListener("click", (event) => {
        event.preventDefault();
        event.stopPropagation();
        this.openMealDrawer(meal, chart);
      });
      this.root.append(hit);
    });
  }

  showMealHover(meal, event) {
    if (!this.hoverEl || this.openMealId) return;
    this.hoverEl.innerHTML = `
      ${mealPhotoMarkup(meal, "meal-window-hover-photo")}
      <div>
        <strong>Postprandial window</strong>
        <p>${escapeXml(shortMealValues(meal))}</p>
      </div>
    `;
    this.hoverEl.hidden = false;
    this.moveMealHover(event);
  }

  moveMealHover(event) {
    if (!this.hoverEl || this.hoverEl.hidden) return;
    const pad = 14;
    const width = this.hoverEl.offsetWidth || 240;
    const height = this.hoverEl.offsetHeight || 72;
    let left = event.clientX + pad;
    let top = event.clientY + pad;
    if (left + width > window.innerWidth - 8) left = event.clientX - width - pad;
    if (top + height > window.innerHeight - 8) top = event.clientY - height - pad;
    this.hoverEl.style.left = `${Math.max(8, left)}px`;
    this.hoverEl.style.top = `${Math.max(8, top)}px`;
  }

  hideMealHover() {
    if (!this.hoverEl) return;
    this.hoverEl.hidden = true;
  }

  openMealDrawer(meal, chart) {
    this.ensureMealChrome();
    this.hideMealHover();
    this.openMealId = meal.meal_id;
    const body = this.drawerEl.querySelector(".meal-window-drawer-body");
    const when = this.timeFormat(chart.timezone, "time").format(new Date(meal.recorded_at));
    const dateWhen = new Intl.DateTimeFormat(undefined, {
      weekday: "short",
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
      timeZone: chart.timezone,
    }).format(new Date(meal.recorded_at));
    const ratioPct = Math.round(Number(meal.consumed_ratio || 1) * 100);
    const items = (meal.items || []).filter((item) => item.included !== false);
    const itemMarkup = items.length
      ? `<ul class="meal-item-list">${items
          .map((item) => {
            return `<li><strong>${escapeXml(item.name)}</strong> · ${formatMacro(item.estimated_grams, 0)} g · ${formatMacro(item.calories)} kcal · Carbs ${formatMacro(item.carbs_g, 1)}g · Protein ${formatMacro(item.protein_g, 1)}g · Fat ${formatMacro(item.fat_g, 1)}g</li>`;
          })
          .join("")}</ul>`
      : "<p>No item breakdown was saved for this meal.</p>";
    const load = meal.glycemic_load;
    const hours = meal.elevated_glucose_hours;
    const order = meal.ingest_order || [];
    const summary = meal.glycemic_summary || "";
    const glycemicBits = [];
    if (load != null) {
      const band = meal.glycemic_load_band ? ` (${escapeXml(meal.glycemic_load_band)})` : "";
      glycemicBits.push(`<p>Glycemic load is ${escapeXml(formatMacro(load, 1))}${band}.</p>`);
    }
    if (hours != null) {
      glycemicBits.push(
        `<p>Elevated sugar is expected to last ${escapeXml(formatDuration(hours))}.</p>`
      );
    }
    if (order.length) {
      glycemicBits.push(
        `<p>Eat in this order to moderate the sugar spike:</p><ol class="meal-ingest-order">${order
          .map((step) => `<li>${escapeXml(step)}</li>`)
          .join("")}</ol>`
      );
    }
    if (summary) glycemicBits.push(`<p>${escapeXml(summary)}</p>`);
    const notes = meal.notes ? `<p>${escapeXml(meal.notes)}</p>` : "";
    if (body) {
      body.innerHTML = `
        ${mealPhotoMarkup(meal, "meal-window-drawer-photo")}
        <p class="meal-window-drawer-when">${escapeXml(dateWhen || when)}</p>
        <p class="meal-totals">${formatMacro(meal.calories)} kcal · Carbs ${formatMacro(meal.carbs_g, 1)}g · Protein ${formatMacro(meal.protein_g, 1)}g · Fat ${formatMacro(meal.fat_g, 1)}g</p>
        <p>Consumed portion: ${ratioPct}% of the logged plate.</p>
        <h4>Items</h4>
        ${itemMarkup}
        ${
          glycemicBits.length
            ? `<section class="meal-glycemic"><h4>Glycemic estimate</h4>${glycemicBits.join("")}<p class="pat-help">These figures are estimates from the plate photo, not a lab measurement.</p></section>`
            : ""
        }
        ${notes}
      `;
    }
    this.drawerEl.hidden = false;
    this.drawerEl.setAttribute("aria-hidden", "false");
    this.drawerEl.classList.add("is-open");
    if (this.drawerScrim) this.drawerScrim.hidden = false;
    this.drawerEl.querySelector("[data-close-meal-drawer]")?.focus();
  }

  closeMealDrawer() {
    if (!this.drawerEl) return;
    this.openMealId = null;
    this.drawerEl.classList.remove("is-open");
    this.drawerEl.hidden = true;
    this.drawerEl.setAttribute("aria-hidden", "true");
    if (this.drawerScrim) this.drawerScrim.hidden = true;
  }
}
