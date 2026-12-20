// Profile settings panel for issuing and revoking personal access tokens.

export class PersonalAccessTokenPanel {
  constructor() {
    this.listEl = document.getElementById("pat-list");
    this.labelEl = document.getElementById("pat-label-input");
    this.createBtn = document.getElementById("pat-create-btn");
    this.secretBox = document.getElementById("pat-secret-box");
    this.secretValue = document.getElementById("pat-secret-value");
    this.copyBtn = document.getElementById("pat-copy-btn");
    this.statusEl = document.getElementById("pat-status");
    if (this.createBtn) {
      this.createBtn.addEventListener("click", () => this.createToken());
    }
    if (this.copyBtn) {
      this.copyBtn.addEventListener("click", () => this.copySecret());
    }
    if (this.listEl) {
      this.listEl.addEventListener("click", (event) => {
        const button = event.target.closest("[data-pat-revoke]");
        if (button) {
          this.revokeToken(button.dataset.patRevoke);
        }
      });
    }
  }

  setStatus(message) {
    if (!this.statusEl) return;
    this.statusEl.hidden = !message;
    this.statusEl.textContent = message || "";
  }

  async refresh() {
    if (!this.listEl) return;
    this.setStatus("");
    try {
      const response = await fetch("/api/v1/profile/tokens", { headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const payload = await response.json();
      this.render(payload.tokens || []);
    } catch (err) {
      this.setStatus("Could not load personal access tokens.");
    }
  }

  render(tokens) {
    if (!this.listEl) return;
    if (tokens.length === 0) {
      this.listEl.innerHTML = "<li class=\"pat-empty\">No active tokens.</li>";
      return;
    }
    this.listEl.innerHTML = tokens.map((token) => {
      const used = token.last_used_at ? ` · last used ${token.last_used_at}` : "";
      return `<li>
        <span><strong>${this.escape(token.label)}</strong> · ${this.escape(token.token_prefix)}…${used}</span>
        <button type="button" class="kebab-trigger" data-pat-revoke="${this.escape(token.id)}">Revoke</button>
      </li>`;
    }).join("");
  }

  async createToken() {
    const label = (this.labelEl && this.labelEl.value.trim()) || "Plasma taskbar";
    this.setStatus("");
    try {
      const response = await fetch("/api/v1/profile/tokens", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ label, scopes: ["glucose:read"] }),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const payload = await response.json();
      if (this.secretBox && this.secretValue) {
        this.secretValue.textContent = payload.token;
        this.secretBox.hidden = false;
      }
      await this.refresh();
    } catch (err) {
      this.setStatus("Could not generate a personal access token.");
    }
  }

  async revokeToken(tokenId) {
    if (!tokenId) return;
    this.setStatus("");
    try {
      const response = await fetch(`/api/v1/profile/tokens/${tokenId}/revoke`, {
        method: "POST",
        headers: { Accept: "application/json" },
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      if (this.secretBox) this.secretBox.hidden = true;
      await this.refresh();
    } catch (err) {
      this.setStatus("Could not revoke that token.");
    }
  }

  async copySecret() {
    const value = this.secretValue ? this.secretValue.textContent : "";
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
      this.setStatus("Token copied.");
    } catch (err) {
      this.setStatus("Copy failed. Select the token and copy it manually.");
    }
  }

  escape(value) {
    return String(value)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }
}
