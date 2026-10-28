// P8b contract §4: the macOS window (or the user, once) opens the UI at /#token=<value>; the page keeps the value in
// localStorage and sends it as a Bearer header with every /backend/api/v1 request. /health needs no token.
const key = 'subergar.token'
export const tokenRequired = 'Access token required: open this page from the Subergar window menu (Open in Browser), or append #token=<contents of <data dir>/config/token> to the address.'
let fallback = ''
function read(): string {
  try { return localStorage.getItem(key) ?? fallback } catch { return fallback }
}
function capture() {
  if (!location.hash.startsWith('#token=')) return
  fallback = location.hash.slice('#token='.length)
  try { localStorage.setItem(key, fallback) } catch { /* storage blocked: the token lives for this page load only */ }
  history.replaceState(history.state, '', location.pathname + location.search)
}
capture()
export const hasToken = () => read() !== ''
export const authHeaders = (): Record<string, string> => read() ? { Authorization: `Bearer ${read()}` } : {}
