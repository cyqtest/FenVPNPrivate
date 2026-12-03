// Per-browser build configuration. The Edge build differs in these three
// values only; keep everything else identical between chrome/ and edge/.
export const FANVPN = {
  nativeHostName: "com.fanvpnprivate.chrome",
  browserId: "chrome",
  socksPort: 10808,
  requestTimeoutMs: 90000,
  proxyHost: "127.0.0.1",
};
