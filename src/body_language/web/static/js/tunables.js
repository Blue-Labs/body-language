// Write-only runtime tunables, including the global Gemini meal-logger key.

export class TunablesPanel {
  constructor() {
    this.form = document.getElementById("gemini-tunable-form");
    this.input = document.getElementById("gemini-tunable-input");
    this.statusEl = document.getElementById("gemini-tunable-status");
  }

  bind() {
    if (!this.form) return;
    this.form.addEventListener("submit", (event) => {
      event.preventDefault();
      this.saveGeminiKey();
    });
  }

  setStatus(message) {
    if (!this.statusEl) return;
    this.statusEl.hidden = !message;
    this.statusEl.textContent = message || "";
  }

  async saveGeminiKey() {
    const apiKey = this.input ? this.input.value.trim() : "";
    if (!apiKey) return;
    this.setStatus("Saving…");
    try {
      const response = await fetch("/api/v1/tunables", {
        method: "PATCH",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ key: "ai.gemini_api_key", value: apiKey }),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
      if (this.input) this.input.value = "";
      this.setStatus("Gemini key saved.");
    } catch (err) {
      this.setStatus(String(err.message || err));
    }
  }
}
