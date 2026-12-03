// FanVPN Private popup: renders state from the service worker and forwards
// user actions. All core interaction lives in background.js.

import { FANVPN } from "./config.js";

const els = {
  mode: document.getElementById("mode"),
  status: document.getElementById("status"),
  node: document.getElementById("node"),
  port: document.getElementById("port"),
  nodes: document.getElementById("nodes"),
  connect: document.getElementById("connect"),
  disconnect: document.getElementById("disconnect"),
  test: document.getElementById("test"),
  testResult: document.getElementById("test-result"),
  error: document.getElementById("error"),
};

function showError(message) {
  els.error.textContent = message || "";
  els.error.hidden = !message;
}

function send(type, extra = {}) {
  return new Promise((resolve) => {
    chrome.runtime.sendMessage({ type, ...extra }, (response) => {
      resolve(response || { success: false, message: "后台未响应" });
    });
  });
}

function render(state, enabled, lastError) {
  const browser = state.browsers[FANVPN.browserId];
  const modeText = state.settings.mode === "shared" ? "共享节点" : "浏览器独立节点";
  els.mode.textContent = modeText;
  els.port.textContent = String(browser.local_port);
  els.status.textContent = enabled ? "已连接" : "未连接";
  els.status.className = `status ${enabled ? "on" : "off"}`;
  els.node.textContent = browser.node_name || "-";

  els.connect.disabled = enabled;
  els.disconnect.disabled = !enabled;

  els.nodes.innerHTML = "";
  for (const node of state.nodes) {
    const option = document.createElement("option");
    option.value = node.id;
    option.textContent = `${node.name}（${node.protocol}）`;
    els.nodes.appendChild(option);
  }
  const selected = state.settings.mode === "shared"
    ? state.settings.shared_node_id
    : browser.node_id;
  if (selected) els.nodes.value = selected;
  showError(lastError);
}

async function refresh() {
  const response = await send("ui-state");
  if (!response.success) {
    showError(response.message || "无法连接本地服务，请确认 FanVPN Core Service 正在运行");
    return;
  }
  const { state, enabled, lastError } = response.data;
  render(state, enabled, lastError);
}

els.connect.addEventListener("click", async () => {
  els.connect.disabled = true;
  const response = await send("connect");
  if (!response.success) showError(response.message);
  await refresh();
});

els.disconnect.addEventListener("click", async () => {
  els.disconnect.disabled = true;
  const response = await send("disconnect");
  if (!response.success) showError(response.message);
  await refresh();
});

els.test.addEventListener("click", async () => {
  els.test.disabled = true;
  els.testResult.hidden = true;
  const response = await send("test");
  els.test.disabled = false;
  els.testResult.hidden = false;
  if (response.success) {
    const data = response.data;
    els.testResult.textContent = `连通：${data.status_line}（${data.latency_ms}ms）`;
    showError("");
  } else {
    els.testResult.textContent = "测试失败";
    showError(response.message);
  }
});

els.nodes.addEventListener("change", async () => {
  const response = await send("selectNode", { nodeId: els.nodes.value });
  if (!response.success) showError(response.message);
  await refresh();
});

refresh();
