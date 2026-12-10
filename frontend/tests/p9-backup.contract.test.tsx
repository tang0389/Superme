import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import { navigate, onboarding } from './contract-helpers'
import { reply } from './p2a-mcp-fixture'

// P9 contract §4 / §6: Settings "Back up" fetches GET /api/v1/backup with the token and saves it under the server's file name;
// the Clients page copies one install item per client spelled from the current MCP address and this data_dir's token.
const TOKEN = 'a'.repeat(64)
const URL_NOW = 'http://127.0.0.1:9123/mcp'
const FILENAME = 'superme-backup-20261029-101500.zip'
Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: vi.fn(() => 'blob:superme/backup') })
Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: vi.fn() })
const saved: string[] = []
document.addEventListener('click', (event) => {
  if (event.target instanceof HTMLAnchorElement && event.target.hasAttribute('download')) { saved.push(`${event.target.getAttribute('download')} ${event.target.getAttribute('href')}`); event.preventDefault() }
})
beforeEach(() => { localStorage.clear(); localStorage.setItem('superme.token', TOKEN); saved.length = 0 })
afterEach(() => localStorage.clear())

function guide() {
  const frozen = onboarding()
  const header = `Authorization: Bearer ${TOKEN}`
  return { ...frozen, mcp_url: URL_NOW, snippets: { ...frozen.snippets,
    codex_toml: `[mcp_servers.superme]\nurl = "${URL_NOW}"\nhttp_headers = { Authorization = "Bearer ${TOKEN}" }`,
    codex_command: `codex mcp add superme --url ${URL_NOW}`,
    claude_code_command: `claude mcp add --transport http --scope user superme ${URL_NOW} --header "${header}"`,
    claude_code_mcp_json: `{"mcpServers":{"superme":{"type":"http","url":"${URL_NOW}","headers":{"Authorization":"Bearer ${TOKEN}"}}}}`,
    generic_http: `URL: ${URL_NOW}\nTransport: Streamable HTTP\nHeader: ${header}` } }
}

/** Every request is recorded with its Authorization header; reads of the other pages answer empty lists; no write is expected. */
function mockBackend() {
  const calls: Array<{ method: string; path: string; authorization: string | null }> = []
  const fetchMock = vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
    const request = typeof input === 'object' && 'url' in input ? input : undefined
    const url = new URL(request?.url ?? String(input), window.location.href)
    const method = (init?.method ?? request?.method ?? 'GET').toUpperCase()
    calls.push({ method, path: url.pathname, authorization: new Headers(init?.headers ?? request?.headers).get('authorization') })
    if (method !== 'GET') throw new Error(`Unexpected write ${method} ${url.pathname}`)
    if (url.pathname === '/backend/health') return reply({ status: 'ok', instance_id: 'p9-independent-ui' })
    if (url.pathname === '/backend/api/v1/onboarding') return reply(guide())
    if (url.pathname === '/backend/api/v1/backup/modules') return reply({ modules: [{ key: 'memory', count: 3 }, { key: 'wiki', count: 1 }] })  // P26 (supervisor)
    if (url.pathname === '/backend/api/v1/backup') {
      return { ok: true, status: 200, headers: new Headers({ 'Content-Type': 'application/zip', 'Content-Disposition': `attachment; filename="${FILENAME}"` }),
        blob: async () => new Blob(['PK backup'], { type: 'application/zip' }) } as unknown as Response
    }
    return reply({ items: [] })
  })
  vi.stubGlobal('fetch', fetchMock)
  return calls
}

describe('P9 backup and install commands in the Web UI', () => {
  it('Settings "Back up" downloads GET /api/v1/backup with the Authorization header under the server file name', async () => {
    window.history.replaceState({}, '', '/')
    const calls = mockBackend()
    const user = userEvent.setup()
    render(<App />)
    await navigate(user, 'Settings')
    const region = within(await screen.findByRole('region', { name: 'Data' }))
    expect(region.getByText(/Keychain values stay out/)).toBeVisible()  // P26 (supervisor): Back up opens a dialog to choose modules
    expect(region.queryByText(/--restore/)).toBeNull()  // P18c replaced the copyable restore command with a Restore button
    expect(saved).toEqual([])
    await user.click(region.getByRole('button', { name: /^Back up(…|\.\.\.)$/ }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Download' }))
    await waitFor(() => expect(saved).toEqual([`${FILENAME} blob:superme/backup`]))
    const backups = calls.filter((call) => call.path === '/backend/api/v1/backup')
    expect(backups).toEqual([{ method: 'GET', path: '/backend/api/v1/backup', authorization: `Bearer ${TOKEN}` }])
  })

  it('Clients "Copy install command" copies text with the current MCP address and the token for Claude Code, Codex and any MCP client', async () => {
    window.history.replaceState({}, '', '/connections')
    mockBackend()
    const user = userEvent.setup()
    render(<App />)
    const exports = within(await screen.findByRole('region', { name: 'Client exports' }))
    await exports.findByText(URL_NOW, { exact: true })
    const write = vi.spyOn(navigator.clipboard, 'writeText')
    await user.click(exports.getByRole('button', { name: 'Copy install command for Claude Code' }))
    const claude = String(write.mock.lastCall?.[0])
    expect(claude).toMatch(/^claude mcp add --transport http /)
    expect(claude).toContain(URL_NOW)
    expect(claude).toContain(TOKEN)
    await user.click(exports.getByRole('button', { name: /^Copy (install command|config snippet) for Codex$/ }))
    const codex = String(write.mock.lastCall?.[0])
    expect(codex).toMatch(/codex mcp add|\[mcp_servers\.superme\]/)
    expect(codex).toContain(URL_NOW)
    expect(codex).toContain(TOKEN)
    await user.click(exports.getByRole('button', { name: 'Copy connection details for Any MCP client' }))  // user 2026-11-01
    expect(write).toHaveBeenLastCalledWith(`URL: ${URL_NOW}\nTransport: Streamable HTTP\nHeader: Authorization: Bearer ${TOKEN}`)
  })
})
