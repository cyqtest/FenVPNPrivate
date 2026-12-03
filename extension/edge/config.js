// Per-browser build configuration. The Chrome build differs in these three
// values only; keep everything else identical between chrome/ and edge/.
export const FANVPN = {
  nativeHostName: "com.fanvpnprivate.edge",
  browserId: "edge",
  socksPort: 10818,
  requestTimeoutMs: 90000,
  proxyHost: "127.0.0.1",
};
