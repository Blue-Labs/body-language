// Personal Dexcom, watch, scale, and phone ingest settings.

export class DeviceSettingsPanel {
  constructor(patPanel = null) {
    this.patPanel = patPanel;
    this.form = document.getElementById("device-settings-form");
    this.statusEl = document.getElementById("device-settings-status");
    this.dexcomStatus = document.getElementById("device-dexcom-status");
    this.tokenBtn = document.getElementById("device-ingest-token-btn");
    this.secretBox = document.getElementById("device-ingest-secret-box");
    this.secretValue = document.getElementById("device-ingest-secret-value");
    if (this.form) {
      this.form.addEventListener("submit", (event) => {
        event.preventDefault();
        this.save();
      });
    }
    if (this.tokenBtn) {
      this.tokenBtn.addEventListener("click", () => this.createIngestToken());
    }
  }

  setStatus(message) {
    if (!this.statusEl) return;
    this.statusEl.hidden = !message;
    this.statusEl.textContent = message || "";
  }

  async refresh({ keepStatus = false } = {}) {
    if (!this.form) return;
    if (!keepStatus) this.setStatus("");
    try {
      const response = await fetch("/api/v1/profile/devices", { headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const payload = await response.json();
      document.getElementById("device-timezone").value = payload.timezone || "America/New_York";
      document.getElementById("device-dexcom-enabled").checked = payload.dexcom_enabled !== false;
      document.getElementById("device-dexcom-region").value = payload.dexcom_region || "us";
      document.getElementById("device-watch-mac").value = payload.watch_mac || "";
      document.getElementById("device-scale-mac").value = payload.scale_mac || "";
      document.getElementById("device-dexcom-username").value = "";
      document.getElementById("device-dexcom-password").value = "";
      if (this.dexcomStatus) {
        const user = payload.dexcom_username_set ? "username saved" : "username not set";
        const pass = payload.dexcom_password_set ? "password saved" : "password not set";
        const poll = payload.dexcom_status?.status ? ` · poll ${payload.dexcom_status.status}` : "";
        this.dexcomStatus.textContent = `Dexcom credentials: ${user}, ${pass}${poll}`;
      }
    } catch {
      this.setStatus("Could not load your device settings.");
    }
  }

  async save() {
    this.setStatus("");
    const body = {
      timezone: document.getElementById("device-timezone").value.trim() || "America/New_York",
      dexcom_enabled: document.getElementById("device-dexcom-enabled").checked,
      dexcom_region: document.getElementById("device-dexcom-region").value,
      watch_mac: document.getElementById("device-watch-mac").value.trim(),
      scale_mac: document.getElementById("device-scale-mac").value.trim(),
      dexcom_username: document.getElementById("device-dexcom-username").value.trim() || null,
      dexcom_password: document.getElementById("device-dexcom-password").value.trim() || null,
    };
    try {
      const response = await fetch("/api/v1/profile/devices", {
        method: "PUT",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify(body),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      this.setStatus("Saved your device settings.");
      await this.refresh({ keepStatus: true });
    } catch {
      this.setStatus("Could not save your device settings.");
    }
  }

  async createIngestToken() {
    this.setStatus("");
    try {
      const response = await fetch("/api/v1/profile/tokens", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ label: "Phone ingest", scopes: ["ingest:write"] }),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const payload = await response.json();
      if (this.secretBox && this.secretValue) {
        this.secretValue.textContent = payload.token;
        this.secretBox.hidden = false;
      }
      if (this.patPanel) await this.patPanel.refresh();
    } catch {
      this.setStatus("Could not generate a phone ingest token.");
    }
  }
}
