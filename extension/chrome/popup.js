// PerWindow popup: renders state from the service worker and forwards
// user actions. All core interaction lives in background.js.
//
// Response contract: background handlers wrap their result as
// {success:true, data}; when the inner result itself carries a success flag
// (service-level failure), send() unwraps it so callers see one shape.

import { PERWINDOW } from "./config.js";

const els = {
  errorBar: document.getElementById("error-bar"),
  errorText: document.getElementById("error-text"),
  errorClose: document.getElementById("error-close"),
  serviceDot: document.getElementById("service-dot"),
  switch: document.getElementById("switch"),
  status: document.getElementById("status"),
  node: document.getElementById("node"),
  port: document.getElementById("port"),
  latency: document.getElementById("latency"),
  test: document.getElementById("test"),
  modeShared: document.getElementById("mode-shared"),
  modeIndependent: document.getElementById("mode-independent"),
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
let latestNodes = []; // last rendered node ids, used to chunk the speed test

function showError(message) {
  showBar(message, false);
}

function showBar(message, ok) {
  els.errorText.textContent = message || "";
  els.errorBar.hidden = !message;
  els.errorBar.classList.toggle("success", !!ok);
}

function setBusy(b, label) {
  busy = b;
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
  const browser = state.browsers[PERWINDOW.browserId];
  const { settings, nodes } = state;

  els.serviceDot.className = "dot on";

  enabled = !!browser.enabled;
  els.switch.classList.toggle("on", enabled);
  els.switch.setAttribute("aria-pressed", String(enabled));
  if (!busy) els.status.textContent = enabled ? "已连接" : "未连接";
  els.port.textContent = `本地端口 ${browser.local_port}`;
  els.test.hidden = !enabled;

  const byId = new Map(nodes.map((n) => [n.id, n]));
  const effectiveId = settings.mode === "shared"
    ? settings.shared_node_id
    : browser.node_id || settings.shared_node_id;
  const effective = byId.get(effectiveId);
  els.node.textContent = effective ? effective.name : "未选择节点";

  // segmented controls
  els.modeShared.classList.toggle("active", settings.mode === "shared");
  els.modeIndependent.classList.toggle("active", settings.mode !== "shared");
  els.routeSmart.classList.toggle("active", settings.route_mode === "smart");
  els.routeGlobal.classList.toggle("active", settings.route_mode !== "smart");

  // node list (sorted by last speed test when available)
  const selectedId = settings.mode === "shared"
    ? settings.shared_node_id
    : browser.node_id;
  els.nodeList.innerHTML = "";
  for (const node of sortNodes(nodes)) {
    const li = document.createElement("li");
    li.className = node.id === selectedId ? "node-item selected" : "node-item";
    li.dataset.id = node.id;

    const radio = document.createElement("span");
    radio.className = "radio";

    const info = document.createElement("span");
    info.className = "node-info";
    const title = document.createElement("span");
    title.className = "node-title";
    escapeText(title, node.name);
    const badge = document.createElement("span");
    badge.className = "badge";
    escapeText(badge, node.protocol);
    title.appendChild(badge);
    const sub = document.createElement("span");
    sub.className = "node-sub";
    escapeText(sub, `${node.server}:${node.port}`);
    info.append(title, sub);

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

async function refresh() {
  const response = await send("ui-state");
  if (!response.success) {
    els.serviceDot.className = "dot off";
    els.status.textContent = "服务未运行";
    els.switch.classList.remove("on");
    showError(
      (response.message || "无法连接本地服务")
        + "。首次使用请双击便携包里的 分窗代理-启动.cmd；本机已装好后点击任意按钮会自动拉起服务。",
    );
    return;
  }
  const { state, enabled: enabledFlag, lastError } = response.data;
  enabled = !!enabledFlag;
  render(state);
  if (lastError) showError(lastError);
}

async function withBusy(label, action) {
  if (busy) return;
  setBusy(true, label);
  const response = await action();
  setBusy(false);
  if (!response.success) {
    showError(response.message || "操作失败");
    if (els.latency) els.latency.hidden = true;
  }
  await refresh();
}

// -- events ------------------------------------------------------------------

els.switch.addEventListener("click", () => {
  withBusy(enabled ? "断开中…" : "连接中…", () => send(enabled ? "disconnect" : "connect"));
});

els.switch.addEventListener("keydown", (event) => {
  if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    els.switch.click();
  }
});

els.modeShared.addEventListener("click", () => {
  withBusy(null, () => send("setMode", { mode: "shared" }));
});

els.modeIndependent.addEventListener("click", () => {
  withBusy(null, () => send("setMode", { mode: "independent" }));
});

els.routeSmart.addEventListener("click", () => {
  withBusy(null, () => send("setRouteMode", { routeMode: "smart" }));
});

els.routeGlobal.addEventListener("click", () => {
  withBusy(null, () => send("setRouteMode", { routeMode: "global" }));
});

els.nodeList.addEventListener("click", async (event) => {
  const del = event.target.closest(".del");
  const item = event.target.closest(".node-item");
  if (!item) return;
  const nodeId = item.dataset.id;
  if (del) {
    withBusy(null, () => send("deleteNode", { nodeId }));
  } else {
    withBusy(null, () => send("selectNode", { nodeId }));
  }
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
      showError("");
    } else {
      showError(response.message || "测试失败");
    }
    refresh();
  });
});

// Test in small batches so each node's latency appears (and re-sorts) live.
const SPEEDTEST_BATCH = 10;

async function runSpeedTest() {
  if (busy || !latestNodes.length) return;
  // Freeze the id order once: re-rendering between batches re-sorts the list,
  // and slicing a moving list would skip or re-test nodes.
  const ids = [...latestNodes];
  const total = ids.length;
  const tested = [];
  setBusy(true, "一键测速中…");
  try {
    for (let start = 0; start < total; start += SPEEDTEST_BATCH) {
      const chunk = ids.slice(start, start + SPEEDTEST_BATCH);
      const done = Math.min(start + SPEEDTEST_BATCH, total);
      setBusy(true, `一键测速中 ${done}/${total}…`);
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
      await refresh();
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
  await refresh();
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
  await refresh();
});

async function importNode() {
  const uris = extractUris(els.importUri.value);
  if (!uris.length) {
    showError("未识别到节点：请粘贴 vless://、vmess:// 链接或 Base64 订阅内容");
    return;
  }
  setBusy(true, uris.length > 1 ? `导入 ${uris.length} 条中…` : "导入中…");
  const response = await send("importNodes", { uris });
  setBusy(false);
  if (!response.success) {
    showError(response.message || "导入失败，请检查内容格式");
    return;
  }
  const { added, skipped, failed } = response.data;
  els.importUri.value = "";
  if (!added && !failed) {
    showBar(`没有新节点：${skipped} 个重复已跳过`, true);
  } else {
    const parts = [`已导入 ${added} 个节点`];
    if (skipped) parts.push(`跳过重复 ${skipped} 个`);
    if (failed) parts.push(`失败 ${failed} 个`);
    showBar(parts.join("，"), true);
  }
  await refresh();
}

// Accept a single link, multiple lines, or a whole base64 subscription blob.
function extractUris(text) {
  let content = (text || "").trim();
  if (!content) return [];
  if (!content.includes("://")) {
    try {
      const binary = atob(content.replace(/\s+/g, ""));
      content = new TextDecoder().decode(Uint8Array.from(binary, (ch) => ch.charCodeAt(0)));
    } catch (_err) {
      return [];
    }
  }
  return content
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => /^(vless|vmess):\/\//i.test(line));
}

els.importBtn.addEventListener("click", importNode);
els.importUri.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    importNode();
  }
});

els.errorClose.addEventListener("click", () => showBar("", false));

chrome.storage.local.get({ speedResults: {} }, (stored) => {
  speedResults = stored.speedResults || {};
  refresh();
});
