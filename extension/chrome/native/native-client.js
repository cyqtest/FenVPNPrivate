// Minimal Native Messaging client: request IDs, per-request timeouts and
// auto-reconnect on port loss. Requires "type": "module" background worker.

export class NativeClient {
  constructor(hostName, timeoutMs = 90000) {
    this.hostName = hostName;
    this.timeoutMs = timeoutMs;
    this.port = null;
    this.pending = new Map();
    this.seq = 0;
  }

  _ensurePort() {
    if (this.port) return;
    const port = chrome.runtime.connectNative(this.hostName);
    port.onMessage.addListener((message) => this._onMessage(message));
    port.onDisconnect.addListener(() => {
      const pending = this.pending;
      this.pending = new Map();
      this.port = null;
      for (const entry of pending.values()) {
        clearTimeout(entry.timer);
        entry.reject(new Error("native host disconnected"));
      }
    });
    this.port = port;
  }

  _onMessage(message) {
    if (!message || typeof message.requestId !== "string") return;
    const entry = this.pending.get(message.requestId);
    if (!entry) return;
    this.pending.delete(message.requestId);
    clearTimeout(entry.timer);
    entry.resolve(message);
  }

  call(action, payload = {}) {
    this._ensurePort();
    const requestId = `req-${++this.seq}-${Date.now()}`;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(requestId);
        reject(new Error(`request timeout: ${action}`));
      }, this.timeoutMs);
      this.pending.set(requestId, { resolve, reject, timer });
      try {
        this.port.postMessage({ action, payload, requestId });
      } catch (error) {
        this.pending.delete(requestId);
        clearTimeout(timer);
        this.port = null; // stale pipe: force reconnect on next call
        reject(error);
      }
    });
  }
}
