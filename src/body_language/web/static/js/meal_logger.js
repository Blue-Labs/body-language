// Conversational photo meal logger with 1-tap usual meals and direct per-item editing.

export class MealLogger {
  constructor(activityIndicator) {
    this.activity = activityIndicator;
    this.mealId = null;
    this.memory = { meal_memory_days: 14, nutrition_standard: "auto", usual_meals: [], staples: [], swap_groups: {} };
    this.photoInput = document.getElementById("meal-photo-input");
    this.libraryInput = document.getElementById("meal-photo-library");
    this.preview = document.getElementById("meal-photo-preview");
    this.usualSection = document.getElementById("meal-usual-section");
    this.usualRow = document.getElementById("meal-usual-row");
    this.chat = document.getElementById("meal-chat");
    this.choiceRow = document.getElementById("meal-choice-row");
    this.replyForm = document.getElementById("meal-reply-form");
    this.replyInput = document.getElementById("meal-reply-input");
    this.totals = document.querySelector('[data-telemetry-id="meal-effective-macros"]');
    this.itemList = document.getElementById("meal-item-list");
    this.stapleRow = document.getElementById("meal-staple-row");
    this.stapleSelect = document.getElementById("meal-staple-select");
    this.stapleAddBtn = document.getElementById("meal-staple-add-btn");
    this.glycemic = document.getElementById("meal-glycemic");
    this.glycemicLoad = document.querySelector('[data-telemetry-id="meal-glycemic-load"]');
    this.glycemicDuration = document.querySelector('[data-telemetry-id="meal-glycemic-duration"]');
    this.ingestOrder = document.getElementById("meal-ingest-order");
    this.glycemicSummary = document.getElementById("meal-glycemic-summary");
    this.saveBtn = document.getElementById("meal-save-btn");
    this.resetBtn = document.getElementById("meal-photo-reset");
    this.statusEl = document.getElementById("meal-status");
    this.setupHint = document.getElementById("meal-setup-hint");
    this.photoBusy = false;
  }

  bind() {
    if (this.photoInput) {
      this.photoInput.addEventListener("change", () => this.onPhotoChosen(this.photoInput));
    }
    if (this.libraryInput) {
      this.libraryInput.addEventListener("change", () => this.onPhotoChosen(this.libraryInput));
    }
    if (this.resetBtn) {
      this.resetBtn.addEventListener("click", () => this.reset());
    }
    if (this.replyForm) {
      this.replyForm.addEventListener("submit", (event) => {
        event.preventDefault();
        const text = this.replyInput ? this.replyInput.value.trim() : "";
        if (text) this.sendReply(text);
      });
    }
    if (this.stapleAddBtn) {
      this.stapleAddBtn.addEventListener("click", () => this.addSelectedStaple());
    }
    if (this.saveBtn) {
      this.saveBtn.addEventListener("click", () => this.saveMeal());
    }
    document.querySelectorAll('[data-overlay-target="modal-meal-logger"]').forEach((btn) => {
      btn.addEventListener("click", () => this.refreshReady());
    });
    window.addEventListener("pageshow", () => this.resumePendingPhoto());
    if (window.location.hash === "#meal-overlay") this.refreshReady();
  }

  resumePendingPhoto() {
    if (this.photoInput && this.photoInput.files && this.photoInput.files[0]) {
      this.onPhotoChosen(this.photoInput);
      return;
    }
    if (this.libraryInput && this.libraryInput.files && this.libraryInput.files[0]) {
      this.onPhotoChosen(this.libraryInput);
    }
  }

  setStatus(message) {
    if (!this.statusEl) return;
    this.statusEl.hidden = !message;
    this.statusEl.textContent = message || "";
  }

  async refreshReady() {
    await Promise.all([this.checkGeminiReady(), this.refreshMemory()]);
  }

  async checkGeminiReady() {
    try {
      const response = await fetch("/api/v1/meals/ready", { headers: { Accept: "application/json" } });
      if (!response.ok) return;
      const payload = await response.json();
      if (this.setupHint) this.setupHint.hidden = !!payload.gemini_configured;
    } catch (err) {
      if (this.setupHint) this.setupHint.hidden = false;
    }
  }

  async refreshMemory() {
    try {
      const response = await fetch("/api/v1/meals/memory", { headers: { Accept: "application/json" } });
      if (!response.ok) return;
      this.memory = await response.json();
      this.renderUsualMeals();
      this.populateStaplePicker();
    } catch (err) {
      // Memory is optional; keep logger usable even if offline.
    }
  }

  renderUsualMeals() {
    if (!this.usualSection || !this.usualRow) return;
    const usuals = this.memory.usual_meals || [];
    const show = !this.mealId && usuals.length > 0;
    this.usualSection.hidden = !show;
    if (!show) {
      this.usualRow.innerHTML = "";
      return;
    }
    this.usualRow.innerHTML = usuals.map((meal) => {
      const badge = meal.count > 1 ? ` (${meal.count}×)` : "";
      return `<button type="button" class="kebab-trigger meal-choice meal-usual-btn" data-clone-id="${this.escape(meal.source_meal_id)}">${this.escape(meal.label)} · ${meal.calories} kcal${badge}</button>`;
    }).join("");
    this.usualRow.querySelectorAll("[data-clone-id]").forEach((button) => {
      button.addEventListener("click", () => this.cloneUsualMeal(button.dataset.cloneId));
    });
  }

  populateStaplePicker() {
    if (!this.stapleSelect) return;
    const staples = this.memory.staples || [];
    const groups = this.memory.swap_groups || {};
    const parts = ['<option value="">Add a usual food or quick item…</option>'];
    if (staples.length > 0) {
      parts.push('<optgroup label="Your recent staples">');
      staples.forEach((staple) => {
        const unit = staple.unit || "serving";
        parts.push(
          `<option value="staple:${this.escape(staple.key)}">${this.escape(staple.name)} (1 ${this.escape(unit)} · ${staple.per_unit_calories} kcal)</option>`
        );
      });
      parts.push("</optgroup>");
    }
    const quickGroups = ["cooking_fat", "cheese", "egg", "bread", "milk"];
    quickGroups.forEach((groupId) => {
      const group = groups[groupId];
      if (!group || !group.options || !group.options.length) return;
      parts.push(`<optgroup label="${this.escape(group.label)}">`);
      group.options.forEach((opt) => {
        if (opt.id === "fat_none") return;
        parts.push(
          `<option value="preset:${this.escape(opt.id)}">${this.escape(opt.label)} · ${opt.calories} kcal</option>`
        );
      });
      parts.push("</optgroup>");
    });
    this.stapleSelect.innerHTML = parts.join("");
  }

  reset() {
    this.mealId = null;
    if (this.photoInput) this.photoInput.value = "";
    if (this.libraryInput) this.libraryInput.value = "";
    if (this.preview) {
      this.preview.hidden = true;
      this.preview.removeAttribute("src");
    }
    if (this.chat) {
      this.chat.hidden = true;
      this.chat.innerHTML = "";
    }
    if (this.choiceRow) {
      this.choiceRow.hidden = true;
      this.choiceRow.innerHTML = "";
    }
    if (this.replyForm) this.replyForm.hidden = true;
    if (this.stapleRow) this.stapleRow.hidden = true;
    if (this.saveBtn) this.saveBtn.hidden = true;
    if (this.resetBtn) this.resetBtn.hidden = true;
    if (this.itemList) this.itemList.innerHTML = "";
    this.renderGlycemic({});
    this.renderUsualMeals();
    if (this.totals) this.totals.textContent = "Take a photo of the plate or tap a usual meal to start.";
    this.setStatus("");
  }

  async cloneUsualMeal(sourceMealId) {
    if (!sourceMealId || this.photoBusy) return;
    this.photoBusy = true;
    this.setStatus("Loading usual meal…");
    try {
      const payload = await this.activity.wrap(async () => {
        const response = await fetch(`/api/v1/meals/clone/${encodeURIComponent(sourceMealId)}`, {
          method: "POST",
          headers: { Accept: "application/json" },
        });
        const body = await response.json();
        if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
        return body;
      });
      if (this.preview) {
        this.preview.hidden = true;
        this.preview.removeAttribute("src");
      }
      if (this.resetBtn) this.resetBtn.hidden = false;
      this.renderConversation(payload);
      this.setStatus("");
    } catch (err) {
      this.setStatus(String(err.message || err));
    } finally {
      this.photoBusy = false;
    }
  }

  async onPhotoChosen(inputEl) {
    const file = inputEl && inputEl.files ? inputEl.files[0] : null;
    if (!file || this.photoBusy) return;
    this.photoBusy = true;
    this.setStatus("Reading the plate…");
    try {
      const imageB64 = await this.compressPhoto(file);
      if (this.preview) {
        this.preview.src = imageB64;
        this.preview.hidden = false;
      }
      if (this.resetBtn) this.resetBtn.hidden = false;
      const payload = await this.activity.wrap(async () => {
        const response = await fetch("/api/v1/meals/start", {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({ image_b64: imageB64 }),
        });
        const body = await response.json();
        if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
        return body;
      });
      this.renderConversation(payload);
      this.setStatus("");
    } catch (err) {
      this.setStatus(String(err.message || err));
    } finally {
      this.photoBusy = false;
      if (inputEl) inputEl.value = "";
    }
  }

  async sendReply(text) {
    if (!this.mealId) return;
    this.setStatus("Updating the meal…");
    try {
      const payload = await this.activity.wrap(async () => {
        const response = await fetch(`/api/v1/meals/${this.mealId}/reply`, {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({ text }),
        });
        const body = await response.json();
        if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
        return body;
      });
      if (this.replyInput) this.replyInput.value = "";
      this.renderConversation(payload);
      this.setStatus("");
    } catch (err) {
      this.setStatus(String(err.message || err));
    }
  }

  async editItem(patchPayload) {
    if (!this.mealId) return;
    this.setStatus("Updating item…");
    try {
      const response = await fetch(`/api/v1/meals/${this.mealId}/items`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify(patchPayload),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
      this.renderConversation(body);
      this.setStatus("");
    } catch (err) {
      this.setStatus(String(err.message || err));
    }
  }

  async addSelectedStaple() {
    if (!this.stapleSelect || !this.stapleSelect.value) return;
    const raw = this.stapleSelect.value;
    this.stapleSelect.value = "";
    if (raw.startsWith("staple:")) {
      await this.editItem({ add_staple_key: raw.slice("staple:".length) });
    } else if (raw.startsWith("preset:")) {
      await this.editItem({ add_preset: raw.slice("preset:".length) });
    }
  }

  async saveMeal() {
    if (!this.mealId) return;
    this.setStatus("Saving…");
    try {
      const response = await fetch(`/api/v1/meals/${this.mealId}/save`, {
        method: "POST",
        headers: { Accept: "application/json" },
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
      this.renderConversation(body);
      this.setStatus("Meal saved.");
      if (this.saveBtn) this.saveBtn.hidden = true;
      await this.refreshMemory();
    } catch (err) {
      this.setStatus(String(err.message || err));
    }
  }

  renderConversation(payload) {
    this.mealId = payload.meal_id;
    this.renderUsualMeals();
    if (this.chat) {
      this.chat.hidden = false;
      this.chat.innerHTML = (payload.turns || []).map((turn) => {
        const role = turn.role === "user" ? "user" : "assistant";
        return `<div class="meal-bubble meal-bubble-${role}">${this.escape(turn.text)}</div>`;
      }).join("");
      this.chat.scrollTop = this.chat.scrollHeight;
    }
    if (this.choiceRow) {
      const choices = payload.choices || [];
      this.choiceRow.hidden = choices.length === 0 || payload.saved;
      this.choiceRow.innerHTML = choices.map((choice) => {
        return `<button type="button" class="kebab-trigger meal-choice" data-choice="${this.escape(choice)}">${this.escape(choice)}</button>`;
      }).join("");
      this.choiceRow.querySelectorAll("[data-choice]").forEach((button) => {
        button.addEventListener("click", () => this.sendReply(button.dataset.choice));
      });
    }
    const allowChatReply = !payload.saved && payload.has_photo !== false;
    if (this.replyForm) this.replyForm.hidden = !allowChatReply;
    if (this.stapleRow) this.stapleRow.hidden = !!payload.saved;
    if (this.saveBtn) this.saveBtn.hidden = !!payload.saved;
    const macros = payload.effective_macros || {};
    if (this.totals) {
      this.totals.textContent = `${macros.effective_calories || 0} kcal · Carbs ${macros.effective_carbs_g || 0}g · Protein ${macros.effective_protein_g || 0}g · Fat ${macros.effective_fat_g || 0}g`;
    }
    this.renderItems(payload.items || [], !!payload.saved);
    this.renderGlycemic(payload);
  }

  renderItems(items, saved) {
    if (!this.itemList) return;
    if (saved) {
      this.itemList.innerHTML = items
        .filter((item) => item.included !== false)
        .map((item) => {
          const qtyLabel = this.formatQty(item);
          return `<li class="meal-item-saved"><strong>${this.escape(item.name)}</strong>${qtyLabel ? ` (${this.escape(qtyLabel)})` : ""} · ${item.calories} kcal</li>`;
        })
        .join("");
      return;
    }
    const groups = this.memory.swap_groups || {};
    this.itemList.innerHTML = items.map((item, idx) => {
      const index = item.index != null ? item.index : idx;
      const included = item.included !== false;
      const qty = Number(item.quantity || 1);
      const group = item.swap_group && groups[item.swap_group] ? groups[item.swap_group] : null;
      const step = group && group.step ? Number(group.step) : 0.5;
      const unitLabel = item.unit ? ` ${this.escape(item.unit)}` : "";
      const swapMarkup = group
        ? `<select class="meal-swap-select" data-swap-index="${index}" aria-label="${this.escape(group.label)}">
            <option value="">${this.escape(group.label)}…</option>
            ${group.options.map((opt) => `<option value="${this.escape(opt.id)}" ${item.variant === opt.id ? "selected" : ""}>${this.escape(opt.label)}</option>`).join("")}
          </select>`
        : "";
      return `
        <li class="meal-item-row ${included ? "" : "meal-item-excluded"}">
          <div class="meal-item-head">
            <label class="meal-item-toggle">
              <input type="checkbox" data-toggle-index="${index}" ${included ? "checked" : ""}>
              <strong>${this.escape(item.name)}</strong>
            </label>
            <span class="meal-item-macros">${item.calories} kcal · P ${item.protein_g}g · C ${item.carbs_g}g · F ${item.fat_g}g</span>
          </div>
          <div class="meal-item-controls">
            <div class="meal-qty-stepper">
              <button type="button" class="kebab-trigger meal-qty-btn" data-qty-index="${index}" data-qty-next="${Math.max(0, Math.round((qty - step) * 100) / 100)}" aria-label="Decrease quantity">−</button>
              <span class="meal-qty-value">${this.formatNumber(qty)}${unitLabel}</span>
              <button type="button" class="kebab-trigger meal-qty-btn" data-qty-index="${index}" data-qty-next="${Math.round((qty + step) * 100) / 100}" aria-label="Increase quantity">+</button>
            </div>
            ${swapMarkup}
            <button type="button" class="kebab-trigger meal-remove-btn" data-remove-index="${index}" aria-label="Remove item">×</button>
          </div>
        </li>
      `;
    }).join("");

    this.itemList.querySelectorAll("[data-toggle-index]").forEach((box) => {
      box.addEventListener("change", () => {
        this.editItem({ index: Number(box.dataset.toggleIndex), included: box.checked });
      });
    });
    this.itemList.querySelectorAll("[data-qty-index]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this.editItem({
          index: Number(btn.dataset.qtyIndex),
          quantity: Number(btn.dataset.qtyNext),
        });
      });
    });
    this.itemList.querySelectorAll("[data-swap-index]").forEach((sel) => {
      sel.addEventListener("change", () => {
        if (!sel.value) return;
        this.editItem({ index: Number(sel.dataset.swapIndex), swap_preset: sel.value });
      });
    });
    this.itemList.querySelectorAll("[data-remove-index]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this.editItem({ index: Number(btn.dataset.removeIndex), remove: true });
      });
    });
  }

  formatNumber(value) {
    const num = Number(value);
    if (!Number.isFinite(num)) return "1";
    return Number.isInteger(num) ? String(num) : String(Math.round(num * 10) / 10);
  }

  formatQty(item) {
    const qty = Number(item.quantity || 1);
    const unit = item.unit || "";
    if (!unit && qty === 1) return "";
    return `${this.formatNumber(qty)}${unit ? ` ${unit}` : "×"}`;
  }

  renderGlycemic(payload) {
    const load = payload.glycemic_load;
    const hours = payload.elevated_glucose_hours;
    const order = payload.ingest_order || [];
    const summary = payload.glycemic_summary || "";
    const hasEstimate = load != null || hours != null || order.length > 0 || !!summary;
    if (this.glycemic) this.glycemic.hidden = !hasEstimate;
    if (!hasEstimate) {
      if (this.glycemicLoad) this.glycemicLoad.textContent = "";
      if (this.glycemicDuration) this.glycemicDuration.textContent = "";
      if (this.ingestOrder) this.ingestOrder.innerHTML = "";
      if (this.glycemicSummary) this.glycemicSummary.textContent = "";
      return;
    }
    if (this.glycemicLoad) {
      if (load == null) {
        this.glycemicLoad.textContent = "";
      } else {
        const band = payload.glycemic_load_band ? ` (${payload.glycemic_load_band})` : "";
        this.glycemicLoad.textContent = `Glycemic load: ${load}${band}`;
      }
    }
    if (this.glycemicDuration) {
      this.glycemicDuration.textContent = hours == null
        ? ""
        : `Elevated sugar expected to last ${this.formatDuration(hours)}.`;
    }
    if (this.ingestOrder) {
      this.ingestOrder.innerHTML = order.map((step) => `<li>${this.escape(step)}</li>`).join("");
    }
    const orderLabel = this.glycemic ? this.glycemic.querySelector(".meal-glycemic-order-label") : null;
    if (orderLabel) orderLabel.hidden = order.length === 0;
    if (this.glycemicSummary) this.glycemicSummary.textContent = summary;
  }

  formatDuration(hours) {
    const value = Number(hours);
    if (!Number.isFinite(value) || value <= 0) return "less than an hour";
    if (value < 1) {
      const minutes = Math.max(1, Math.round(value * 60));
      return minutes === 1 ? "about 1 minute" : `about ${minutes} minutes`;
    }
    const rounded = Math.round(value * 10) / 10;
    return rounded === 1 ? "about 1 hour" : `about ${rounded} hours`;
  }

  async compressPhoto(file) {
    if (typeof createImageBitmap === "function") {
      try {
        const bitmap = await createImageBitmap(file);
        try {
          return this.canvasFromSource(bitmap, bitmap.width, bitmap.height);
        } finally {
          bitmap.close();
        }
      } catch (err) {
        // Fall through to the Image decoder for browsers that reject this file type.
      }
    }
    return this.compressPhotoWithImageElement(file);
  }

  compressPhotoWithImageElement(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = () => reject(new Error("Could not read that photo."));
      reader.onload = () => {
        const image = new Image();
        image.onload = () => {
          try {
            resolve(this.canvasFromSource(image, image.width, image.height));
          } catch (err) {
            reject(err);
          }
        };
        image.onerror = () => reject(new Error("Could not open that photo. Try a JPEG or PNG."));
        image.src = String(reader.result);
      };
      reader.readAsDataURL(file);
    });
  }

  canvasFromSource(source, width, height) {
    const maxEdge = 1280;
    const scale = Math.min(1, maxEdge / Math.max(width, height, 1));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(width * scale));
    canvas.height = Math.max(1, Math.round(height * scale));
    const context = canvas.getContext("2d");
    if (!context) throw new Error("Could not open that photo.");
    context.drawImage(source, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL("image/jpeg", 0.86);
  }

  escape(value) {
    return String(value)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }
}
