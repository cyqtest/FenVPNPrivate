// PerWindow service worker (Chrome/Edge MV3).
//
// MV3 workers sleep: every state we rely on is persisted in
// chrome.storage.local and re-derived from the Core Service at startup.

import { PERWINDOW } from "./config.js";
import { NativeClient } from "./native/native-client.js";

const client = new NativeClient(PERWINDOW.nativeHostName, PERWINDOW.requestTimeoutMs);

async function getState() {
  const response = await client.call("get_state");
  if (!response || response.success !== true) {
    throw new Error(response ? response.message : "no response from core service");
  }
  return response.data;
}

async function persist(patch) {
  await chrome.storage.local.set(patch);
}

async function applyProxy() {
  const value = {
    mode: "fixed_servers",
    rules: {
      singleProxy: {
        scheme: "socks5",
        host: PERWINDOW.proxyHost,
        port: PERWINDOW.socksPort,
      },
      bypassList: ["127.0.0.1", "localhost", "<local>"],
    },
  };
  await chrome.proxy.settings.set({ value, scope: "regular" });

  // Verify the setting actually took effect before reporting success.
  // Note: only set() accepts "scope"; get() must be called with empty details.
  const current = await chrome.proxy.settings.get({});
  const single = current.value && current.value.rules && current.value.rules.singleProxy;
  const applied = !!(single && single.host === PERWINDOW.proxyHost && single.port === PERWINDOW.socksPort);
  await persist({ proxyApplied: applied });
  if (!applied) throw new Error("浏览器代理设置未生效（可能被策略或其他扩展控制）");
  return applied;
}

async function clearProxyIfOwned() {
  // get()/clear() reject "scope" in details; set() is the only caller that
  // declares the (regular) scope it writes.
  const current = await chrome.proxy.settings.get({});
  if (
    current.levelOfControl === "controlled_by_other_extensions" ||
    current.levelOfControl === "not_controllable"
  ) {
    await persist({ proxyApplied: false });
    return false;
  }
  // Only clear settings that still look like ours; never clobber settings the
  // user or another extension changed after we took control.
  const single = current.value && current.value.rules && current.value.rules.singleProxy;
  const ours = !!(single && single.host === PERWINDOW.proxyHost && single.port === PERWINDOW.socksPort);
  if (!ours) {
    await persist({ proxyApplied: false });
    return false;
  }
  await chrome.proxy.settings.clear({});
  await persist({ proxyApplied: false });
  return true;
}

async function refreshFromCore() {
  const state = await getState();
  const browser = state.browsers[PERWINDOW.browserId];
  const enabled = !!(browser && browser.enabled);
  await persist({ state, enabled, lastError: "" });
  if (enabled) {
    await applyProxy();
  } else {
    await clearProxyIfOwned();
  }
  return state;
}

async function connect() {
  const response = await client.call("connect_browser");
  if (!response || response.success !== true) {
    await persist({ lastError: response ? response.message : "no response from core service" });
    return response;
  }
  let proxyError = "";
  try {
    await applyProxy();
  } catch (error) {
    proxyError = String(error.message || error);
    await persist({ lastError: proxyError });
    await client.call("disconnect_browser");
    await refreshFromCore();
    return { success: false, message: proxyError };
  }
  return uiState();
}

async function disconnect() {
  const response = await client.call("disconnect_browser");
  if (!response || response.success !== true) {
    await persist({ lastError: response ? response.message : "no response from core service" });
    return response;
  }
  await clearProxyIfOwned();
  return uiState();
}

async function testBrowser() {
  const response = await client.call("test_browser");
  if (response && response.success !== true) {
    await persist({ lastError: response.message });
  }
  return response;
}

async function selectNode(nodeId) {
  // The mode comes from the cached state that refreshFromCore() keeps
  // current; only a worker without any cache pays for a live get_state.
  const { state } = await chrome.storage.local.get({ state: null });
  const mode =
    state && state.settings
      ? state.settings.mode
      : (await getState()).settings.mode;
  const action = mode === "shared" ? "set_shared_node" : "set_browser_node";
  const response = await client.call(action, { node_id: nodeId });
  return settle(response);
}

async function importSubscription(text) {
  const response = await client.call("import_subscription", { text });
  return settle(response, response.data);
}

async function deleteNode(nodeId) {
  return settle(await client.call("delete_node", { id: nodeId }));
}

async function testNodes(nodeIds) {
  const payload = Array.isArray(nodeIds) && nodeIds.length ? { node_ids: nodeIds } : {};
  return client.call("test_nodes", payload);
}

async function deleteAllNodes() {
  const response = await client.call("delete_all_nodes", {});
  return settle(response, response.data);
}

async function deleteNodes(ids) {
  const response = await client.call("delete_nodes", { ids });
  return settle(response, response.data);
}

async function deleteNodesBySource(source) {
  const response = await client.call("delete_source_nodes", { source });
  return settle(response, response.data);
}

async function updateSubscription(source) {
  const response = await client.call("update_subscription", { source });
  return settle(response, response.data);
}

async function setRouteMode(routeMode) {
  return settle(await client.call("set_route_mode", { route_mode: routeMode }));
}

async function uiState() {
  await refreshFromCore();
  const stored = await chrome.storage.local.get({
    state: null,
    enabled: false,
    lastError: "",
    proxyApplied: false,
  });
  return stored;
}

// Mutating handlers answer with the fresh UI state (plus the service's own
// result fields) so the popup renders straight from the response; only a
// failed action pays for a second ui-state round trip.
async function settle(response, extra = {}) {
  if (!response || response.success !== true) return response;
  return { ...(await uiState()), ...extra };
}

chrome.runtime.onInstalled.addListener(() => {
  refreshFromCore().catch(() => {});
});
chrome.runtime.onStartup.addListener(() => {
  // Re-derive proxy state after browser restart; the service worker may have
  // lost everything in memory.
  refreshFromCore().catch(() => {});
});

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  const handlers = {
    "ui-state": () => uiState(),
    connect: () => connect(),
    disconnect: () => disconnect(),
    test: () => testBrowser(),
    testNodes: () => testNodes(message.nodeIds),
    selectNode: () => selectNode(message.nodeId),
    importSubscription: () => importSubscription(message.text),
    deleteNode: () => deleteNode(message.nodeId),
    deleteAllNodes: () => deleteAllNodes(),
    deleteNodes: () => deleteNodes(message.ids),
    deleteNodesBySource: () => deleteNodesBySource(message.source),
    updateSubscription: () => updateSubscription(message.source),
    setRouteMode: () => setRouteMode(message.routeMode),
  };
  const handler = handlers[message && message.type];
  if (!handler) {
    sendResponse({ success: false, message: `unknown message: ${message && message.type}` });
    return false;
  }
  handler()
    .then((data) => sendResponse({ success: true, data }))
    .catch((error) => sendResponse({ success: false, message: String(error.message || error) }));
  return true; // keep the channel open for the async response
});
