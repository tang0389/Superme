/** P22 contract §7-§8, jsdom protocol simulation: P2a's strict MCP fixture plus the frozen OAuth routes (start, cancel, sign out). */
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import { formScope } from './contract-helpers'
import { discovery, dto, expectNoContractViolations, mockMcp, reply, root, type Config, type Recorded, type Server } from './p2a-mcp-fixture'

type OAuth = { signed_in: boolean; pending: boolean; client: 'registered' | 'provided' | null }
type OAuthServer = Server & { oauth: OAuth | null }
const AUTH_URL = 'https://auth.p22.invalid/tenant/authorize?client_id=p22-registered&state=p22-state'
const URL_ = 'https://mcp.example.com/mcp'
let violations: unknown[] = []

function acme(oauth: OAuth, overrides: Partial<OAuthServer> = {}): OAuthServer {
  return { ...dto({ name: 'Acme', config: { transport: 'streamable-http', url: URL_, auth: { type: 'oauth' } } as unknown as Config }), oauth, ...overrides }
}
/** mockMcp serves every other request strictly; this layer adds §1's OAuth routes and OAuth configs on create. */
function mockOAuth(initial: OAuthServer[]) {
  const api = mockMcp(initial)
  const inner = api.fetchMock
  const calls: Recorded[] = []
  violations = []
  const handle: typeof fetch = async (input, init) => {
    const url = new URL(String(input), window.location.href)
    const method = (init?.method ?? 'GET').toUpperCase()
    const body = init?.body ? JSON.parse(String(init.body)) as Record<string, unknown> : null
    const route = url.pathname.match(/^\/backend\/api\/v1\/mcp\/servers\/([^/]+)\/oauth(\/start|\/pending)?$/)
    const items = api.state.items as OAuthServer[]  // read per request: P2a's save replaces the array
    if (route) {
      calls.push({ method, path: url.pathname, body })
      const item = items.find(candidate => candidate.id === route[1])!
      const save = (oauth: Partial<OAuth>) => { item.oauth = { ...item.oauth!, ...oauth } }
      if (method === 'POST' && route[2] === '/start') {
        expect(body).toEqual({ expected_version: item.version })
        save({ pending: true })
        return reply({ authorization_url: AUTH_URL })
      }
      if (method === 'DELETE' && route[2] === '/pending') { save({ pending: false }); return reply(null, 204) }
      if (method === 'DELETE' && !route[2]) {
        expect(Number(url.searchParams.get('expected_version'))).toBe(item.version)
        save({ signed_in: false, client: null })
        return reply(null, 204)
      }
      throw new Error(`Unexpected OAuth request ${method} ${url.pathname}`)
    }
    const auth = (body?.config as { auth?: { client_id?: string; client_secret?: unknown } } | undefined)?.auth
    if (url.pathname === root && method === 'POST' && auth) {
      calls.push({ method, path: url.pathname, body })
      const config = { ...(body!.config as object), auth: { ...auth, ...(auth.client_secret ? { client_secret: { stored: true } } : {}) } } as unknown as Config
      const item = { ...dto({ id: `2e4ad9f5-64a0-40df-88b5-${String(items.length + 1).padStart(12, '0')}`, name: body!.name as string, config }),
        oauth: { signed_in: false, pending: false, client: auth.client_id ? 'provided' as const : null } }
      items.push(item)
      return reply(item, 201)
    }
    return inner(input, init)
  }
  vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
    try { return await handle(input, init) } catch (error) { violations.push(error); throw error }
  }))
  return { get items() { return api.state.items as OAuthServer[] }, calls }
}
async function open(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole('button', { name: 'Acme' }))
  return formScope()
}

beforeEach(() => { window.history.replaceState({}, '', '/'); delete window.supermeWindow })
afterEach(() => { expectNoContractViolations(); expect(violations).toEqual([]); vi.restoreAllMocks() })

describe('P22 OAuth sign-in in the MCP detail and form', () => {
  it('Sign in opens the sign-in page in a new tab, waits while pending, cancels, and shows Signed in once the backend finishes', async () => {
    const api = mockOAuth([acme({ signed_in: false, pending: false, client: null })])
    const tab = { opener: {} as unknown, location: { href: '' }, close: vi.fn() }
    const opened = vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window)
    const user = userEvent.setup()
    render(<App />)
    const page = await open(user)
    expect(page.getByText('Not signed in', { exact: true })).toBeVisible()  // v1 review: the state sits in the Status line
    await user.click(page.getByRole('button', { name: 'Sign in' }))
    expect(opened).toHaveBeenCalledWith('', '_blank')  // opened in the click, before the address arrives
    await waitFor(() => expect(tab.location.href).toBe(AUTH_URL))
    expect(tab.opener).toBeNull()
    expect(await page.findByText('Waiting for sign-in…', { exact: true })).toBeVisible()
    await user.click(page.getByRole('button', { name: 'Cancel sign-in' }))
    expect(await page.findByRole('button', { name: 'Sign in' })).toBeEnabled()
    expect(page.queryByText(/Waiting for sign-in…/)).not.toBeInTheDocument()
    await user.click(page.getByRole('button', { name: 'Sign in' }))
    expect(await page.findByText('Waiting for sign-in…', { exact: true })).toBeVisible()
    Object.assign(api.items[0], { version: 3, tested: true, enabled: true, status: 'ready', last_test_at: '2026-11-20T12:00:00Z',
      tools: discovery().map(tool => ({ ...tool, selected: true })), oauth: { signed_in: true, pending: false, client: 'registered' } })  // the callback and its test
    expect(await page.findByText('Signed in', { exact: true }, { timeout: 5000 })).toBeVisible()
    expect(page.getByRole('button', { name: 'Sign out' })).toBeEnabled()
    expect(page.getByRole('button', { name: 'Sign out' })).toBeEnabled()
    expect(api.calls.map(call => `${call.method} ${call.path.split('/').slice(-2).join('/')}`)).toEqual(['POST oauth/start', 'DELETE oauth/pending', 'POST oauth/start'])
  }, 15000)

  it('shows the sign-in state and last_error message, and Sign out sends the version and returns to Not signed in', async () => {
    const failed = { code: 'oauth_denied', message: 'Sign-in failed: access_denied' }
    const api = mockOAuth([acme({ signed_in: true, pending: false, client: 'registered' }, { version: 4, tested: true, status: 'failed', last_error: failed })])
    const user = userEvent.setup()
    render(<App />)
    const page = await open(user)
    expect(page.getByText('Signed in', { exact: true })).toBeVisible()
    await user.click(page.getByRole('button', { name: 'Sign out' }))
    expect(await page.findByText('Not signed in', { exact: true })).toBeVisible()
    expect(page.getByRole('button', { name: 'Sign in' })).toBeEnabled()
    expect(page.queryByRole('button', { name: 'Sign out' })).not.toBeInTheDocument()
    expect(api.calls).toEqual([{ method: 'DELETE', path: `${root}/${api.items[0].id}/oauth`, body: null }])
    expect(page.getByText(failed.message, { exact: false })).toBeVisible()  // §7: a failure shows last_error's message
  })

  it('saves OAuth chosen under Authentication, with a client ID and secret only when filled under Advanced', async () => {
    const api = mockOAuth([])
    const user = userEvent.setup()
    render(<App />)
    for (const [name, client] of [['Acme', null], ['Globex', ['p22-client', 'p22-secret']]] as const) {
      await user.click(screen.getByRole('button', { name: 'Add MCP' }))
      await user.type(screen.getByRole('textbox', { name: 'Server name' }), name)
      await user.selectOptions(screen.getByRole('combobox', { name: 'Transport' }), 'streamable-http')
      await user.type(screen.getByRole('textbox', { name: 'Server address' }), URL_)
      expect(within(screen.getByRole('combobox', { name: 'Authentication' })).getAllByRole('option').map(option => option.textContent)).toEqual(['None', 'Headers', 'OAuth'])
      await user.selectOptions(screen.getByRole('combobox', { name: 'Authentication' }), 'oauth')
      if (client) {
        await user.click(screen.getByText('Advanced', { exact: true }))
        await user.type(screen.getByRole('textbox', { name: /Client ID/ }), client[0])
        await user.type(screen.getByLabelText(/Client secret/), client[1])
      }
      await user.click(screen.getByRole('button', { name: 'Save server' }))
      await waitFor(() => expect(screen.getByRole('switch', { name: `Enable ${name}` })).toBeVisible())
    }
    expect(api.calls.map(call => (call.body as { config: unknown }).config)).toEqual([
      { transport: 'streamable-http', url: URL_, auth: { type: 'oauth' } },
      { transport: 'streamable-http', url: URL_, auth: { type: 'oauth', client_id: 'p22-client', client_secret: { secret: 'p22-secret' } } }])
  })
})
