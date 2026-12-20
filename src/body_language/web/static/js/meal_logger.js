// Conversational photo meal logger: snap a plate, answer a couple of easy questions, save.

export class MealLogger {
  constructor(activityIndicator) {
    this.activity = activityIndicator;
    this.mealId = null;
    this.photoInput = document.getElementById("meal-photo-input");
    this.libraryInput = document.getElementById("meal-photo-library");
    this.preview = document.getElementById("meal-photo-preview");
    this.chat = document.getElementById("meal-chat");
    this.choiceRow = document.getElementById("meal-choice-row");
    this.replyForm = document.getElementById("meal-reply-form");
    this.replyInput = document.getElementById("meal-reply-input");
    this.totals = document.querySelector('[data-telemetry-id="meal-effective-macros"]');
    this.itemList = document.getElementById("meal-item-list");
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
    try {
      const response = await fetch("/api/v1/meals/ready", { headers: { Accept: "application/json" } });
      if (!response.ok) return;
      const payload = await response.json();
      if (this.setupHint) this.setupHint.hidden = !!payload.gemini_configured;
    } catch (err) {
      if (this.setupHint) this.setupHint.hidden = false;
    }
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
    if (this.saveBtn) this.saveBtn.hidden = true;
    if (this.resetBtn) this.resetBtn.hidden = true;
    if (this.itemList) this.itemList.innerHTML = "";
    if (this.totals) this.totals.textContent = "Take a photo of the plate to start.";
    this.setStatus("");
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
    } catch (err) {
      this.setStatus(String(err.message || err));
    }
  }

  renderConversation(payload) {
    this.mealId = payload.meal_id;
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
    if (this.replyForm) this.replyForm.hidden = !!payload.saved;
    if (this.saveBtn) this.saveBtn.hidden = !!payload.saved;
    const macros = payload.effective_macros || {};
    if (this.totals) {
      this.totals.textContent = `${macros.effective_calories || 0} kcal · Carbs ${macros.effective_carbs_g || 0}g · Protein ${macros.effective_protein_g || 0}g · Fat ${macros.effective_fat_g || 0}g`;
    }
    if (this.itemList) {
      this.itemList.innerHTML = (payload.items || []).map((item) => {
        return `<li><strong>${this.escape(item.name)}</strong> · ${item.calories} kcal</li>`;
      }).join("");
    }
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
