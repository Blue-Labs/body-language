// Offline Write-Safety Queue using localStorage + background replay on reconnect
export class OfflineWriteQueue {
  static STORAGE_KEY = "bluelabs_offline_write_queue_v1";

  constructor(activityIndicator) {
    this.activity = activityIndicator;
    window.addEventListener("online", () => this.flushQueue());
  }

  readQueue() {
    try {
      const raw = localStorage.getItem(OfflineWriteQueue.STORAGE_KEY);
      return raw ? JSON.parse(raw) : [];
    } catch {
      return [];
    }
  }

  writeQueue(entries) {
    localStorage.setItem(OfflineWriteQueue.STORAGE_KEY, JSON.stringify(entries));
    const counterEl = document.querySelector('[data-telemetry-id="offline-queue-count"]');
    if (counterEl) {
      counterEl.textContent = String(entries.length);
    }
  }

  enqueue(endpoint, method, payload) {
    const queue = this.readQueue();
    queue.push({
      id: crypto.randomUUID(),
      queued_at_utc: new Date().toISOString(),
      endpoint,
      method,
      payload,
    });
    this.writeQueue(queue);
  }

  async safeSend(endpoint, method = "POST", payload = {}) {
    if (!navigator.onLine) {
      this.enqueue(endpoint, method, payload);
      return { queued_offline: true };
    }

    return await this.activity.wrap(async () => {
      try {
        const res = await fetch(endpoint, {
          method,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return await res.json();
      } catch (err) {
        this.enqueue(endpoint, method, payload);
        return { queued_offline: true, error: String(err) };
      }
    });
  }

  async flushQueue() {
    const queue = this.readQueue();
    if (queue.length === 0 || !navigator.onLine) return;

    const remaining = [];
    for (const item of queue) {
      try {
        const res = await fetch(item.endpoint, {
          method: item.method,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(item.payload),
        });
        if (!res.ok) remaining.push(item);
      } catch {
        remaining.push(item);
      }
    }
    this.writeQueue(remaining);
  }
}
