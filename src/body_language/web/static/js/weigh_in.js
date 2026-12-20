// Manual bathroom-scale weigh-in for profiles without a smart scale.

export class WeighInPanel {
  constructor() {
    this.form = document.getElementById("weigh-in-form");
    this.weightInput = document.getElementById("weigh-weight-input");
    this.unitInput = document.getElementById("weigh-unit-input");
    this.statusEl = document.getElementById("weigh-in-status");
  }

  bind() {
    if (!this.form) return;
    this.form.addEventListener("submit", (event) => {
      event.preventDefault();
      this.save();
    });
  }

  setStatus(message) {
    if (!this.statusEl) return;
    this.statusEl.hidden = !message;
    this.statusEl.textContent = message || "";
  }

  async save() {
    const weight = this.weightInput ? Number(this.weightInput.value) : NaN;
    const unit = this.unitInput ? this.unitInput.value : "lbs";
    if (!Number.isFinite(weight) || weight <= 0) {
      this.setStatus("Enter the weight from the scale.");
      return;
    }
    this.setStatus("Saving…");
    try {
      const response = await fetch("/api/v1/scale/weigh-in", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ weight, unit }),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
      const readout = document.querySelector('[data-telemetry-id="scale-weight-current"]');
      if (readout) readout.textContent = `${body.weight_lbs} lbs`;
      const heightEl = document.querySelector('[data-telemetry-id="scale-height-current"]');
      if (heightEl && typeof body.height_cm === "number") {
        const height = body.height_cm;
        const label =
          Math.abs(height - Math.round(height)) < 0.05
            ? String(Math.round(height))
            : height.toFixed(1);
        heightEl.textContent = `${label} cm`;
      }
      const bmiEl = document.querySelector('[data-telemetry-id="scale-bmi-current"]');
      if (bmiEl) bmiEl.textContent = typeof body.bmi === "number" ? body.bmi.toFixed(1) : "—";
      this.setStatus(`Saved ${body.display}.`);
      if (this.weightInput) this.weightInput.value = "";
    } catch (err) {
      this.setStatus(String(err.message || err));
    }
  }
}
