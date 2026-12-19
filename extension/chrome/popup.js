// PerWindow popup: renders state from the service worker and forwards
// user actions. All core interaction lives in background.js.
//
// Response contract: background handlers wrap their result as
// {success:true, data}; when the inner result itself carries a success flag
// (service-level failure), send() unwraps it so callers see one shape.
// Mutating handlers also return the fresh UI state (see applyUi), so a
// successful action renders from its own response instead of refreshing.

import { PERWINDOW } from "./config.js";

const els = {
  errorBar: document.getElementById("error-bar"),
  errorText: document.getElementById("error-text"),
  errorClose: document.getElementById("error-close"),
  serviceDot: document.getElementById("service-dot"),
  switch: document.getElementById("switch"),
  toggleBtn: document.getElementById("toggle-btn"),
  status: document.getElementById("status"),
  node: document.getElementById("node"),
  progress: document.getElementById("progress"),
  port: document.getElementById("port"),
  latency: document.getElementById("latency"),
  test: document.getElementById("test"),
  nodeList: document.getElementById("node-list"),
  nodesEmpty: document.getElementById("nodes-empty"),
  nodeCount: document.getElementById("node-count"),
  speedtest: document.getElementById("speedtest"),
  deleteFailed: document.getElementById("delete-failed"),
  clearNodes: document.getElementById("clear-nodes"),
  importUri: document.getElementById("import-uri"),
  importBtn: document.getElementById("import-btn"),
  routeSmart: document.getElementById("route-smart"),
  routeGlobal: document.getElementById("route-global"),
};

let enabled = false;
let busy = false;
let speedResults = {}; // node_id -> {ok, latency_ms}; persisted in chrome.storage.local
let collapsedGroups = {}; // subscription source -> true; persisted in chrome.storage.local
let latestNodes = []; // last rendered node ids (speed test, bulk deletes)
let lastState = null; // last rendered state (group toggles re-render without a round trip)
let latencyNodeId = null; // node the switch-foot latency was measured on

// A cold Core Service start (Native Host spawns it on the first request) takes
// about 1.4 s and up to 20 s. Show "starting" only when the response is really
// slow, so a warm service never flashes the label.
const PENDING_DELAY_MS = 150;
let pendingTimer = null;

function showError(message) {
  showBar(message, false);
}

function showBar(message, ok) {
  els.errorText.textContent = message || "";
  els.errorBar.hidden = !message;
  els.errorBar.classList.toggle("success", !!ok);
}

function beginPending() {
  if (pendingTimer !== null) return;
  pendingTimer = setTimeout(() => {
    pendingTimer = null;
    if (busy) return; // an action already shows its own label
    document.body.classList.add("pending");
    els.serviceDot.className = "dot starting";
    els.status.textContent = "正在启用中…";
    els.progress.hidden = false;
    els.port.hidden = true;
  }, PENDING_DELAY_MS);
}

function endPending() {
  if (pendingTimer !== null) {
    clearTimeout(pendingTimer);
    pendingTimer = null;
  }
  document.body.classList.remove("pending");
  els.progress.hidden = true;
  els.port.hidden = false;
}

function setBusy(b, label) {
  busy = b;
  if (b) endPending(); // the action's own label wins over the generic one
  document.body.classList.toggle("busy", b);
  if (b && label) els.status.textContent = label;
}

function send(type, extra = {}) {
  return new Promise((resolve) => {
    chrome.runtime.sendMessage({ type, ...extra }, (response) => {
      if (!response) {
        resolve({ success: false, message: "后台未响应" });
        return;
      }
      const inner = response.data;
      if (response.success && inner && typeof inner.success === "boolean") {
        resolve(inner);
      } else {
        resolve(response);
      }
    });
  });
}

function escapeText(target, text) {
  target.textContent = text;
  return target;
}

function sortNodes(nodes) {
  // Fastest first; timed-out nodes next; untested keep list order at the end.
  const rankOf = (id) => {
    const result = speedResults[id];
    if (!result) return 2;
    return result.ok ? 0 : 1;
  };
  return [...nodes].sort((a, b) => {
    const ra = rankOf(a.id);
    const rb = rankOf(b.id);
    if (ra !== rb) return ra - rb;
    if (ra === 0) return speedResults[a.id].latency_ms - speedResults[b.id].latency_ms;
    return 0;
  });
}

function toggleGroup(source) {
  if (collapsedGroups[source]) delete collapsedGroups[source];
  else collapsedGroups[source] = true;
  chrome.storage.local.set({ collapsedGroups });
  if (lastState) render(lastState); // pure local view change, no service round trip
}

function latencyBadge(nodeId) {
  const result = speedResults[nodeId];
  if (!result) return null;
  const badge = document.createElement("span");
  if (result.ok) {
    badge.className =
      "latency-badge " + (result.latency_ms < 400 ? "good" : result.latency_ms < 900 ? "mid" : "slow");
    badge.textContent = `${result.latency_ms}ms`;
  } else {
    badge.className = "latency-badge dead";
    badge.textContent = "超时";
  }
  return badge;
}

function render(state) {
  lastState = state;
  const browser = state.browsers[PERWINDOW.browserId];
  const { settings, nodes } = state;

  els.serviceDot.className = "dot on";

  enabled = !!browser.enabled;
  els.switch.classList.toggle("on", enabled);
  els.toggleBtn.setAttribute("aria-pressed", String(enabled));
  if (!busy) els.status.textContent = enabled ? "已连接" : "未连接";
  els.port.textContent = `本地端口 ${browser.local_port}`;
  els.test.hidden = !enabled;

  const byId = new Map(nodes.map((n) => [n.id, n]));
  const effectiveId = settings.mode === "shared"
    ? settings.shared_node_id
    : browser.node_id || settings.shared_node_id;
  const effective = byId.get(effectiveId);
  els.node.textContent = effective ? effective.name : "未选择节点";
  // The latency in the switch foot belongs to the node it was measured on:
  // hide it once that node is no longer effective or the browser is off.
  els.latency.hidden = !enabled || latencyNodeId !== effectiveId;

  // segmented controls
  els.routeSmart.classList.toggle("active", settings.route_mode === "smart");
  els.routeGlobal.classList.toggle("active", settings.route_mode !== "smart");

  // node list, grouped by subscription source; groups keep import order,
  // nodes inside a group sort by last speed test when available
  const selectedId = settings.mode === "shared"
    ? settings.shared_node_id
    : browser.node_id;
  const groups = new Map(); // source -> nodes
  for (const node of nodes) {
    const key = node.source || "manual";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(node);
  }
  els.nodeList.innerHTML = "";
  const subSources = new Set(state.subscription_sources || []);
  for (const [key, group] of groups) {
    const collapsed = !!collapsedGroups[key];
    const header = document.createElement("li");
    header.className = collapsed ? "node-group collapsed" : "node-group";
    header.dataset.source = key;
    header.tabIndex = 0;
    header.setAttribute("role", "button");
    header.setAttribute("aria-expanded", String(!collapsed));

    const chevron = document.createElement("span");
    chevron.className = "chevron";
    chevron.textContent = "▸";
    chevron.setAttribute("aria-hidden", "true");
    const label = document.createElement("span");
    label.className = "node-group-label";
    escapeText(label, `${key === "manual" ? "手动导入" : key} · ${group.length}`);
    header.append(chevron, label);
    // Saved subscriptions get a refresh button; every group can be dropped
    // wholesale. Both reuse the per-node .del look, scoped via group-* classes.
    if (subSources.has(key)) {
      const upd = document.createElement("button");
      upd.className = "del group-update";
      upd.type = "button";
      upd.title = "更新订阅";
      upd.textContent = "↻";
      header.append(upd);
    }
    const groupDel = document.createElement("button");
    groupDel.className = "del group-del";
    groupDel.type = "button";
    groupDel.title = "删除整组";
    groupDel.textContent = "×";
    header.append(groupDel);
    els.nodeList.appendChild(header);
    if (collapsed) continue;
    for (const node of sortNodes(group)) {
      const selected = node.id === selectedId;
      const li = document.createElement("li");
      li.className = selected ? "node-item selected" : "node-item";
      li.dataset.id = node.id;
      li.tabIndex = 0;
      li.setAttribute("role", "radio");
      li.setAttribute("aria-checked", String(selected));

      const radio = document.createElement("span");
      radio.className = "radio";

      const info = document.createElement("span");
      info.className = "node-info";
      const head = document.createElement("span");
      head.className = "node-head";
      const title = document.createElement("span");
      title.className = "node-title";
      escapeText(title, node.name);
      const badge = document.createElement("span");
      badge.className = "badge";
      escapeText(badge, node.protocol);
      head.append(title, badge);
      const sub = document.createElement("span");
      sub.className = "node-sub";
      escapeText(sub, `${node.server}:${node.port}`);
      info.append(head, sub);

      const del = document.createElement("button");
      del.className = "del";
      del.type = "button";
      del.title = "删除节点";
      del.textContent = "×";

      const latency = latencyBadge(node.id);
      if (latency) li.append(radio, info, latency, del);
      else li.append(radio, info, del);
      els.nodeList.appendChild(li);
    }
  }
  els.nodeCount.textContent = nodes.length ? `${nodes.length} 个` : "";
  els.speedtest.hidden = nodes.length === 0;
  els.clearNodes.hidden = nodes.length === 0;
  // "delete failed" only exists after a speed test produced timeouts.
  const failedCount = nodes.filter(
    (node) => speedResults[node.id] && speedResults[node.id].ok === false
  ).length;
  els.deleteFailed.hidden = failedCount === 0;
  els.deleteFailed.textContent = `删除无效 (${failedCount})`;
  els.nodesEmpty.hidden = nodes.length > 0;
  latestNodes = nodes.map((node) => node.id);
}

// Shared by the popup-open refresh and by action responses: both carry
// {state, enabled, lastError} in the same shape.
function applyUi(data) {
  enabled = !!data.enabled;
  render(data.state);
  if (data.lastError) showError(data.lastError);
}

// An action response carries the UI state, except from a service worker that
// still runs older code after an in-place upgrade: re-sync in that case.
async function applyOrSync(data) {
  if (data && data.state) applyUi(data);
  else await refresh();
}

async function refresh() {
  // First request after an idle exit spawns the Core Service (Native Host
  // waits up to 20 s). Keep a "starting" state on screen until it answers.
  beginPending();
  let response;
  try {
    response = await send("ui-state");
  } finally {
    endPending();
  }
  if (!response.success) {
    els.serviceDot.className = "dot off";
    els.status.textContent = "服务未运行";
    els.switch.classList.remove("on");
    // The switch is drawn as off, so the next click must mean "connect"
    // rather than replay a stale disconnect.
    enabled = false;
    showError(
      (response.message || "无法连接本地服务")
        + "。首次使用请双击便携包里的 分窗代理-启动.cmd；本机已装好后点击任意按钮会自动拉起服务。",
    );
    return;
  }
  applyUi(response.data);
}

async function withBusy(label, action) {
  if (busy) return;
  setBusy(true, label);
  // Release before rendering: render() only rewrites the status line when
  // not busy, so the progress label has to go first. Nothing awaits between
  // the release and the render on the success path, so no re-click window.
  const response = await action();
  setBusy(false);
  if (response.success) {
    await applyOrSync(response.data);
  } else {
    showError(response.message || "操作失败");
    latencyNodeId = null; // stays hidden through the re-render below
    if (els.latency) els.latency.hidden = true;
    await refresh();
  }
}

// -- events ------------------------------------------------------------------

els.toggleBtn.addEventListener("click", () => {
  withBusy(enabled ? "断开中…" : "正在启用中…", () => send(enabled ? "disconnect" : "connect"));
});

els.routeSmart.addEventListener("click", () => {
  withBusy(null, () => send("setRouteMode", { routeMode: "smart" }));
});

els.routeGlobal.addEventListener("click", () => {
  withBusy(null, () => send("setRouteMode", { routeMode: "global" }));
});

els.nodeList.addEventListener("click", async (event) => {
  const group = event.target.closest(".node-group");
  if (group) {
    const source = group.dataset.source;
    if (event.target.closest(".group-update")) {
      await handleUpdateSubscription(source);
      return;
    }
    if (event.target.closest(".group-del")) {
      await handleDeleteGroup(source);
      return;
    }
    toggleGroup(source);
    return;
  }
  const del = event.target.closest(".del");
  const item = event.target.closest(".node-item");
  if (!item) return;
  const nodeId = item.dataset.id;
  if (del) {
    // Drop the speed result only once the node is really gone: an in-use
    // node is refused by the service and keeps its badge.
    withBusy(null, async () => {
      const response = await send("deleteNode", { nodeId });
      if (response.success) {
        delete speedResults[nodeId];
        chrome.storage.local.set({ speedResults });
      }
      return response;
    });
  } else {
    withBusy(null, () => send("selectNode", { nodeId }));
  }
});

els.nodeList.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" && event.key !== " ") return;
  if (event.target.closest(".del")) return; // the delete buttons keep their own action
  const group = event.target.closest(".node-group");
  if (group) {
    event.preventDefault();
    toggleGroup(group.dataset.source);
    return;
  }
  const item = event.target.closest(".node-item");
  if (!item) return;
  event.preventDefault();
  withBusy(null, () => send("selectNode", { nodeId: item.dataset.id }));
});

els.test.addEventListener("click", (event) => {
  event.stopPropagation();
  if (busy) return;
  setBusy(true, "测速中…");
  send("test").then((response) => {
    setBusy(false);
    els.latency.hidden = !response.success;
    if (response.success) {
      els.latency.textContent = `${response.data.latency_ms} ms`;
      latencyNodeId = response.data.node_id;
      showError("");
    } else {
      latencyNodeId = null;
      showError(response.message || "测试失败");
    }
    refresh();
  });
});

// One request covers the whole list: the service probes a batch in parallel
// and caps it at 200 nodes. Smaller batches each waited for their own slowest
// node and restarted Xray; results now show once, when the request returns.
const SPEEDTEST_BATCH = 200;

async function runSpeedTest() {
  if (busy || !latestNodes.length) return;
  // Snapshot the ids once; the list is only re-rendered after the request.
  const ids = [...latestNodes];
  const total = ids.length;
  const tested = [];
  setBusy(true, "一键测速中…");
  try {
    for (let start = 0; start < total; start += SPEEDTEST_BATCH) {
      const chunk = ids.slice(start, start + SPEEDTEST_BATCH);
      const response = await send("testNodes", { nodeIds: chunk });
      if (!response.success) {
        showError(response.message || "一键测速失败");
        return;
      }
      for (const item of response.data.results || []) {
        speedResults[item.node_id] = { ok: item.ok, latency_ms: item.latency_ms };
        tested.push(item);
      }
      chrome.storage.local.set({ speedResults });
    }
    const okCount = tested.filter((item) => item.ok).length;
    showBar(`测速完成：可用 ${okCount} 个，超时 ${tested.length - okCount} 个`, true);
  } finally {
    setBusy(false);
    await refresh();
  }
}

els.speedtest.addEventListener("click", runSpeedTest);

els.clearNodes.addEventListener("click", async () => {
  if (busy || !latestNodes.length) return;
  if (!window.confirm(`确定删除全部 ${latestNodes.length} 个节点？此操作不可恢复。`)) return;
  setBusy(true, "删除中…");
  const response = await send("deleteAllNodes");
  setBusy(false);
  if (!response.success) {
    showError(response.message || "删除失败");
    return;
  }
  speedResults = {};
  chrome.storage.local.set({ speedResults });
  showBar(`已删除 ${response.data.deleted} 个节点`, true);
  await applyOrSync(response.data);
});

els.deleteFailed.addEventListener("click", async () => {
  if (busy || !latestNodes.length) return;
  const ids = latestNodes.filter((id) => speedResults[id] && speedResults[id].ok === false);
  if (!ids.length) return;
  if (!window.confirm(`确定删除 ${ids.length} 个测速超时的节点？此操作不可恢复。`)) return;
  setBusy(true, "删除中…");
  const response = await send("deleteNodes", { ids });
  setBusy(false);
  if (!response.success) {
    showError(response.message || "删除失败");
    return;
  }
  const deleted = response.data.deleted || [];
  const skippedCount = (response.data.skipped || []).filter(
    (item) => item.reason === "in_use"
  ).length;
  for (const id of deleted) delete speedResults[id];
  chrome.storage.local.set({ speedResults });
  const parts = [`已删除 ${deleted.length} 个`];
  if (skippedCount) parts.push(`跳过 ${skippedCount} 个正在使用`);
  showBar(parts.join("，"), true);
  await applyOrSync(response.data);
});

async function nodesOfSource(source) {
  return (lastState ? lastState.nodes : []).filter(
    (node) => (node.source || "manual") === source
  );
}

async function handleDeleteGroup(source) {
  const nodes = await nodesOfSource(source);
  if (busy || !nodes.length) return;
  if (
    !window.confirm(
      `确定删除整组 ${nodes.length} 个节点？正在使用的节点将被释放并删除，此操作不可恢复。`
    )
  ) {
    return;
  }
  setBusy(true, "删除中…");
  const response = await send("deleteNodesBySource", { source });
  setBusy(false);
  if (!response.success) {
    showError(response.message || "删除失败");
    return;
  }
  const deleted = response.data.deleted || [];
  for (const id of deleted) delete speedResults[id];
  chrome.storage.local.set({ speedResults });
  showBar(`已删除 ${deleted.length} 个节点`, true);
  await applyOrSync(response.data);
}

async function handleUpdateSubscription(source) {
  if (busy) return;
  setBusy(true, "更新订阅中…");
  const response = await send("updateSubscription", { source });
  setBusy(false);
  if (!response.success) {
    showError(response.message || "更新失败");
    return;
  }
  // Replacement update: every previous node of the group is gone, so its
  // speed results are stale either way.
  for (const node of await nodesOfSource(source)) delete speedResults[node.id];
  chrome.storage.local.set({ speedResults });
  const { added, removed, failed } = response.data;
  const parts = [`已更新：新增 ${added} 个`];
  if (removed) parts.push(`移除 ${removed} 个`);
  if (failed) parts.push(`无效 ${failed} 个`);
  showBar(parts.join("，"), true);
  await applyOrSync(response.data);
}

async function importNode() {
  if (busy) return;
  const text = els.importUri.value.trim();
  if (!text) {
    showError("请先粘贴节点链接、订阅内容或订阅 URL");
    return;
  }
  setBusy(true, "导入中…");
  const response = await send("importSubscription", { text });
  setBusy(false);
  if (!response.success) {
    showError(importErrorMessage(response));
    return;
  }
  const { added, skipped, failed, source } = response.data;
  els.importUri.value = "";
  const prefix = source === "url" ? "已从订阅下载" : "已导入";
  if (!added && !failed) {
    showBar(`没有新节点：${skipped} 个重复已跳过`, true);
  } else {
    const parts = [`${prefix} ${added} 个节点`];
    if (skipped) parts.push(`跳过重复 ${skipped} 个`);
    if (failed) parts.push(`失败 ${failed} 个`);
    showBar(parts.join("，"), true);
  }
  await applyOrSync(response.data);
}

function importErrorMessage(response) {
  if (response.code === "SERVICE_UNAVAILABLE") {
    return `订阅下载失败：${response.message || "请检查链接或网络"}`;
  }
  if (response.code === "NODE_INVALID") {
    return "未识别到节点：支持 vless/vmess 链接、Base64、Clash/Mihomo YAML 或订阅 URL";
  }
  return response.message || "导入失败，请检查内容格式";
}

els.importBtn.addEventListener("click", importNode);
els.importUri.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    importNode();
  }
});

els.errorClose.addEventListener("click", () => showBar("", false));

chrome.storage.local.get({ speedResults: {}, collapsedGroups: {} }, (stored) => {
  speedResults = stored.speedResults || {};
  collapsedGroups = stored.collapsedGroups || {};
  refresh();
});
