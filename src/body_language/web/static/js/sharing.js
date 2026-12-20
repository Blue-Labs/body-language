// Sharing panel for inviting people and listing profiles shared with the signed-in user.

export class ProfileSharePanel {
  constructor() {
    this.outgoingEl = document.getElementById("share-outgoing-list");
    this.incomingEl = document.getElementById("share-incoming-list");
    this.emailEl = document.getElementById("share-email-input");
    this.nameEl = document.getElementById("share-name-input");
    this.createBtn = document.getElementById("share-create-btn");
    this.statusEl = document.getElementById("share-status");
    if (this.createBtn) {
      this.createBtn.addEventListener("click", () => this.createShare());
    }
    if (this.outgoingEl) {
      this.outgoingEl.addEventListener("click", (event) => {
        const button = event.target.closest("[data-share-revoke]");
        if (button) this.revokeShare(button.dataset.shareRevoke);
      });
    }
  }

  setStatus(message) {
    if (!this.statusEl) return;
    this.statusEl.hidden = !message;
    this.statusEl.textContent = message || "";
  }

  async refresh() {
    this.setStatus("");
    try {
      const response = await fetch("/api/v1/profile/shares", { headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const payload = await response.json();
      this.renderOutgoing(payload.outgoing || []);
      this.renderIncoming(payload.incoming || []);
    } catch (err) {
      this.setStatus("Could not load sharing.");
    }
  }

  renderOutgoing(shares) {
    if (!this.outgoingEl) return;
    if (shares.length === 0) {
      this.outgoingEl.innerHTML = "<li class=\"pat-empty\">You are not sharing with anyone yet.</li>";
      return;
    }
    this.outgoingEl.innerHTML = shares.map((share) => {
      const pending = share.signed_in ? "" : " · waiting for first sign-in";
      return `<li>
        <span><strong>${this.escape(share.display_name || share.email)}</strong> · ${this.escape(share.email)}${pending}</span>
        <button type="button" class="kebab-trigger" data-share-revoke="${this.escape(share.id)}">Stop sharing</button>
      </li>`;
    }).join("");
  }

  renderIncoming(shares) {
    if (!this.incomingEl) return;
    if (shares.length === 0) {
      this.incomingEl.innerHTML = "<li class=\"pat-empty\">Nobody has shared a profile with you.</li>";
      return;
    }
    this.incomingEl.innerHTML = shares.map((share) => {
      return `<li><span><strong>${this.escape(share.display_name || share.email)}</strong> · ${this.escape(share.email)}</span></li>`;
    }).join("");
  }

  async createShare() {
    const email = this.emailEl ? this.emailEl.value.trim() : "";
    const displayName = this.nameEl ? this.nameEl.value.trim() : "";
    if (!email) {
      this.setStatus("Enter an email address.");
      return;
    }
    this.setStatus("");
    try {
      const response = await fetch("/api/v1/profile/shares", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ email, display_name: displayName || null }),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      if (this.emailEl) this.emailEl.value = "";
      if (this.nameEl) this.nameEl.value = "";
      await this.refresh();
    } catch (err) {
      this.setStatus("Could not share with that person.");
    }
  }

  async revokeShare(shareId) {
    if (!shareId) return;
    this.setStatus("");
    try {
      const response = await fetch(`/api/v1/profile/shares/${shareId}/revoke`, {
        method: "POST",
        headers: { Accept: "application/json" },
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      await this.refresh();
    } catch (err) {
      this.setStatus("Could not stop sharing.");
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
