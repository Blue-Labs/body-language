// Surgical DOM, UTC-to-Local Edge Formatter, Tunables Sync & Graceful Version Reload Event Bus
export class TelemetryEventBus {
  static PENDING_UI_STATE_KEY = "bluelabs_pending_ui_state_v1";

  constructor(wsUrl, activityIndicator, threeController = null, offlineQueue = null, glucoseChart = null, vitalCharts = null, chartExplore = null) {
    this.wsUrl = wsUrl;
    this.activity = activityIndicator;
    this.threeController = threeController;
    this.offlineQueue = offlineQueue;
    this.glucoseChart = glucoseChart;
    this.vitalCharts = vitalCharts;
    this.chartExplore = chartExplore;
    this.currentAppVersion = TelemetryEventBus.normalizeVersion(
      document.body?.dataset?.appVersion || ""
    );
    this.reloadScheduled = false;
    this.lastUserInputAt = 0;
    this.formatter = new Intl.DateTimeFormat(undefined, {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });

    this.trackUserInputActivity();
    this.restorePendingInputState();
    this.connect();
  }

  static normalizeVersion(versionStr) {
    return String(versionStr || "").trim().replace(/^v/i, "");
  }

  trackUserInputActivity() {
    const markInput = () => {
      this.lastUserInputAt = Date.now();
    };
    document.addEventListener("input", markInput, { passive: true });
    document.addEventListener("keydown", markInput, { passive: true });
  }

  connect() {
    this.activity.beginActivity();
    this.socket = new WebSocket(this.wsUrl);

    this.socket.onopen = () => {
      this.activity.endActivity();
      const statusEl = document.querySelector('[data-telemetry-id="ws-connection-state"]');
      if (statusEl) statusEl.textContent = "LIVE";
      try {
        this.socket.send(JSON.stringify({ action: "ping" }));
      } catch {
        // Ignore send errors during early handshake
      }
    };

    this.socket.onmessage = (event) => {
      const packet = JSON.parse(event.data);
      requestAnimationFrame(() => this.dispatch(packet));
    };

    this.socket.onclose = () => {
      const statusEl = document.querySelector('[data-telemetry-id="ws-connection-state"]');
      if (statusEl) statusEl.textContent = "RECONNECTING";
      setTimeout(() => this.connect(), 2500);
    };
  }

  preservePendingInputState() {
    try {
      const fields = [];
      document.querySelectorAll("input, textarea, select").forEach((el, index) => {
        const key = el.id
          ? `#${el.id}`
          : el.name
            ? `${el.tagName.toLowerCase()}[name="${el.name}"]`
            : `${el.tagName.toLowerCase()}:nth-of-type(${index + 1})`;
        const entry = {
          key,
          id: el.id || null,
          name: el.name || null,
          type: el.type || el.tagName.toLowerCase(),
          value: el.value,
          checked: "checked" in el ? Boolean(el.checked) : null,
        };
        if (document.activeElement === el) {
          entry.focused = true;
          if (typeof el.selectionStart === "number" && typeof el.selectionEnd === "number") {
            entry.selectionStart = el.selectionStart;
            entry.selectionEnd = el.selectionEnd;
          }
        }
        fields.push(entry);
      });

      const openDialogs = Array.from(document.querySelectorAll("dialog[open][id]")).map(
        (d) => d.id
      );

      const snapshot = {
        saved_at_utc: new Date().toISOString(),
        theme: document.documentElement.dataset.theme || null,
        colorMode: document.documentElement.dataset.colorMode || null,
        openDialogs,
        fields,
      };
      sessionStorage.setItem(
        TelemetryEventBus.PENDING_UI_STATE_KEY,
        JSON.stringify(snapshot)
      );
    } catch {
      // Ignore storage quota / security errors
    }
  }

  restorePendingInputState() {
    try {
      const raw = sessionStorage.getItem(TelemetryEventBus.PENDING_UI_STATE_KEY);
      if (!raw) return;
      sessionStorage.removeItem(TelemetryEventBus.PENDING_UI_STATE_KEY);

      const snapshot = JSON.parse(raw);
      if (snapshot.theme) {
        document.documentElement.dataset.theme = snapshot.theme;
      }
      if (snapshot.colorMode) {
        document.documentElement.dataset.colorMode = snapshot.colorMode;
      }

      if (Array.isArray(snapshot.openDialogs)) {
        snapshot.openDialogs.forEach((dialogId) => {
          const dlg = document.getElementById(dialogId);
          if (dlg && typeof dlg.showModal === "function" && !dlg.open) {
            dlg.showModal();
          }
        });
      }

      if (Array.isArray(snapshot.fields)) {
        snapshot.fields.forEach((f) => {
          const el =
            (f.id && document.getElementById(f.id)) ||
            (f.key && document.querySelector(f.key));
          if (!el) return;
          if (f.type === "checkbox" || f.type === "radio") {
            if (typeof f.checked === "boolean") el.checked = f.checked;
          } else if (f.value !== undefined && f.value !== null) {
            el.value = f.value;
          }
          el.dispatchEvent(new Event("input", { bubbles: true }));
          if (f.focused && typeof el.focus === "function") {
            el.focus();
            if (
              typeof f.selectionStart === "number" &&
              typeof f.selectionEnd === "number" &&
              typeof el.setSelectionRange === "function"
            ) {
              try {
                el.setSelectionRange(f.selectionStart, f.selectionEnd);
              } catch {
                // Ignore elements that do not support selection ranges
              }
            }
          }
        });
      }
    } catch {
      // Ignore malformed session state
    }
  }

  async scheduleGracefulVersionReload(newVersionRaw) {
    const nextVersion = TelemetryEventBus.normalizeVersion(newVersionRaw);
    if (!nextVersion) return;
    if (this.currentAppVersion && nextVersion === this.currentAppVersion) return;
    if (!this.currentAppVersion) {
      this.currentAppVersion = nextVersion;
      return;
    }
    if (this.reloadScheduled) return;
    this.reloadScheduled = true;

    const verEl = document.querySelector('[data-telemetry-id="app-version"]');
    if (verEl) verEl.textContent = `v${nextVersion}`;
    const footerVerEl = document.querySelector('[data-telemetry-id="footer-app-version"]');
    if (footerVerEl) footerVerEl.textContent = `v${nextVersion}`;

    // Wait briefly if the user is actively typing/dragging or if network activity is in flight
    const deadline = Date.now() + 2500;
    while (Date.now() < deadline) {
      const typingRecently = Date.now() - this.lastUserInputAt < 900;
      const busyNetwork = this.activity && this.activity.activeCount > 0;
      if (!typingRecently && !busyNetwork) break;
      await new Promise((resolve) => setTimeout(resolve, 150));
    }

    // Flush any pending offline queue items before reloading
    if (this.offlineQueue && typeof this.offlineQueue.flushQueue === "function") {
      try {
        await this.offlineQueue.flushQueue();
      } catch {
        // Items remain persisted in localStorage for replay after reload
      }
    }

    // Snapshot all current inputs, sliders, selects, and open dialogs into sessionStorage
    this.preservePendingInputState();
    window.location.reload();
  }

  dispatch(packet) {
    // 1. Surgical update of individual [data-telemetry-id] body
    if (packet.target_id && packet.event_type === "telemetry_scalar") {
      const el = document.querySelector(`[data-telemetry-id="${packet.target_id}"]`);
      if (el) {
        el.textContent = packet.unit ? `${packet.value} ${packet.unit}` : String(packet.value);
        if (packet.status_class) el.dataset.status = packet.status_class;
      }
      if (packet.recorded_at) {
        const tsEl = document.querySelector(`[data-telemetry-id="${packet.target_id}-ts"]`);
        if (tsEl) {
          tsEl.textContent = this.formatter.format(new Date(packet.recorded_at));
        }
      }
      if (packet.extra && packet.extra.app_version) {
        this.scheduleGracefulVersionReload(packet.extra.app_version);
      }
    }

    // 2. Live Runtime Tunable Updates (propagated from DB LISTEN/NOTIFY or API)
    if (packet.event_type === "tunable_updated") {
      if (packet.target_id) {
        const el = document.querySelector(`[data-telemetry-id="${packet.target_id}"]`);
        if (el) el.textContent = String(packet.value);
      }
      const key = packet.extra?.key || (packet.target_id || "").replace(/^tunable-/, "");
      if (key === "ui.default_theme" && packet.value) {
        document.documentElement.dataset.theme = String(packet.value);
      } else if (key === "app.version" && packet.value) {
        this.scheduleGracefulVersionReload(packet.value);
      }
    }

    // 3. Explicit Application Version Change Signal -> Preserve Inputs & Gracefully Reload
    if (packet.event_type === "app_version_changed") {
      this.scheduleGracefulVersionReload(packet.value || packet.extra?.new_version);
    }

    // 4. Google Docs-style Top-Right Presence Avatar Strip
    if (packet.event_type === "presence_roster") {
      const strip = document.querySelector('[data-telemetry-id="presence-avatar-strip"]');
      if (strip && Array.isArray(packet.value)) {
        const nodes = packet.value.map((member) => {
          const badge = document.createElement("span");
          badge.className = "presence-avatar";
          badge.title = `${member.display_name} (${member.role})`;
          if (member.avatar_url) {
            const photo = document.createElement("img");
            photo.src = member.avatar_url;
            photo.alt = "";
            photo.referrerPolicy = "no-referrer";
            badge.replaceChildren(photo);
          } else {
            badge.textContent = member.display_name.slice(0, 2).toUpperCase();
          }
          return badge;
        });
        strip.replaceChildren(...nodes);
      }
    }

    // 5. Key Expiry Notification Badge under Profile Avatar
    if (packet.event_type === "key_expiry_alert") {
      const badge = document.querySelector('[data-telemetry-id="avatar-key-badge"]');
      const list = document.querySelector('[data-telemetry-id="avatar-key-list"]');
      if (badge && Array.isArray(packet.value)) {
        badge.hidden = packet.value.length === 0;
        badge.textContent = String(packet.value.length);
        const hasExpired = packet.value.some((k) => k.state === "expired");
        badge.dataset.state = hasExpired ? "expired" : "expiring_soon";

        if (list) {
          list.replaceChildren(
            ...packet.value.map((k) => {
              const li = document.createElement("li");
              li.textContent = `${k.label} (${k.provider}) — ${
                k.days_left <= 0 ? "EXPIRED" : `${k.days_left}d remaining`
              }`;
              return li;
            })
          );
        }
      }
    }

    // 6. Forward to Three.js Holographic Twin if active
    if (this.threeController && packet.domain) {
      this.threeController.onTelemetryPacket(packet);
    }

    // 7. Glucose chart redraws when a reading, meal, profile, or glucose tunable changes
    if (this.glucoseChart && typeof this.glucoseChart.onTelemetryPacket === "function") {
      this.glucoseChart.onTelemetryPacket(packet);
    }
    if (this.vitalCharts && typeof this.vitalCharts.onTelemetryPacket === "function") {
      this.vitalCharts.onTelemetryPacket(packet);
    }
    if (this.chartExplore && typeof this.chartExplore.onTelemetryPacket === "function") {
      this.chartExplore.onTelemetryPacket(packet);
    }
  }
}
