// Surgical DOM, UTC-to-Local Edge Formatter, Tunables Sync & Graceful Version Reload Event Bus
const DEVICE_ICON_DESKTOP =
  '<svg viewBox="0 0 16 16" aria-hidden="true"><rect x="1.4" y="2.1" width="13.2" height="8.6" rx="1.1" fill="currentColor"/><rect x="6.1" y="11" width="3.8" height="1.15" fill="currentColor"/><rect x="4.3" y="12.25" width="7.4" height="1.2" rx="0.4" fill="currentColor"/></svg>';
const DEVICE_ICON_HANDHELD =
  '<svg viewBox="0 0 16 16" aria-hidden="true"><rect x="4.15" y="1.15" width="7.7" height="13.7" rx="1.55" fill="currentColor"/><rect x="6.55" y="12.55" width="2.9" height="0.85" rx="0.4" fill="oklch(0.16 0.03 240)"/></svg>';

export function detectPresenceDevice() {
  const ua = navigator.userAgent || "";
  const mobileHint = navigator.userAgentData?.mobile;
  const coarsePointer = window.matchMedia("(pointer: coarse)").matches;
  const shortSide = Math.min(window.screen.width || 0, window.screen.height || 0);
  const iPadOs = navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1;
  const handheldUa = /Android|iPhone|iPad|iPod|Mobile|Tablet|Silk|Kindle/i.test(ua);
  if (mobileHint === true || iPadOs || handheldUa || (coarsePointer && shortSide > 0 && shortSide <= 900)) {
    return "handheld";
  }
  return "desktop";
}

function deviceCountPhrase(kind, count) {
  const noun = kind === "handheld" ? "phone or tablet" : "desktop";
  if (count === 1) return `1 ${noun}`;
  return `${count} ${noun}s`;
}

function presenceTitle(member) {
  const desktop = Number(member.devices?.desktop || 0);
  const handheld = Number(member.devices?.handheld || 0);
  const parts = [];
  if (desktop) parts.push(deviceCountPhrase("desktop", desktop));
  if (handheld) parts.push(deviceCountPhrase("handheld", handheld));
  const deviceText = parts.length ? ` — ${parts.join(", ")}` : "";
  return `${member.display_name} (${member.role})${deviceText}`;
}

function buildDeviceChip(kind, count) {
  const chip = document.createElement("span");
  chip.className = "presence-device-chip";
  chip.dataset.device = kind;
  chip.innerHTML = kind === "handheld" ? DEVICE_ICON_HANDHELD : DEVICE_ICON_DESKTOP;
  if (count > 1) {
    const tally = document.createElement("span");
    tally.className = "presence-device-count";
    tally.textContent = `x${count}`;
    chip.append(tally);
  }
  return chip;
}

function paintDeviceRow(avatar, devices) {
  avatar.querySelector(".presence-device-row")?.remove();
  const desktop = Number(devices?.desktop || 0);
  const handheld = Number(devices?.handheld || 0);
  if (!desktop && !handheld) return;
  const row = document.createElement("span");
  row.className = "presence-device-row";
  row.setAttribute("aria-hidden", "true");
  if (desktop) row.append(buildDeviceChip("desktop", desktop));
  if (handheld) row.append(buildDeviceChip("handheld", handheld));
  avatar.append(row);
}

function buildPresenceAvatar(member) {
  const badge = document.createElement("span");
  badge.className = "presence-avatar";
  badge.title = presenceTitle(member);
  if (member.avatar_url) {
    const photo = document.createElement("img");
    photo.src = member.avatar_url;
    photo.alt = "";
    photo.referrerPolicy = "no-referrer";
    badge.append(photo);
  } else {
    badge.textContent = String(member.display_name || "?").slice(0, 2).toUpperCase();
  }
  paintDeviceRow(badge, member.devices);
  return badge;
}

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
      const roster = Array.isArray(packet.value) ? packet.value : [];
      const selfId = document.body?.dataset?.userId || "";
      const selfMember = roster.find((member) => String(member.user_id) === selfId) || null;
      const others = roster.filter((member) => String(member.user_id) !== selfId);
      if (strip) {
        strip.replaceChildren(...others.map((member) => buildPresenceAvatar(member)));
      }
      const selfAvatar = document.querySelector(".profile-avatar-wrapper .presence-avatar");
      if (selfAvatar) {
        if (selfMember) {
          selfAvatar.title = presenceTitle(selfMember);
          paintDeviceRow(selfAvatar, selfMember.devices);
        } else {
          paintDeviceRow(selfAvatar, null);
        }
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
