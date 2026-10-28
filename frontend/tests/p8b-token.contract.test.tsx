import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import { tokenRequired } from '../src/api/token'
import { navigate, storageSnapshot } from './contract-helpers'
import { dto, expectNoContractViolations, expectNoServerText, mockClients, onboardingRoot } from './p7-clients-fixture'

// jsdom has no object URLs and would try to navigate on the temporary anchor; the stubs record what the page handed the browser.
Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: vi.fn(() => 'blob:subergar/archive') })
Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: vi.fn() })
const saved: string[] = []
document.addEventListener('click', (event) => {
  if (event.target instanceof HTMLAnchorElement && event.target.hasAttribute('download')) { saved.push(`${event.target.getAttribute('download')} ${event.target.getAttribute('href')}`); event.preventDefault() }
})
beforeEach(() => { localStorage.clear(); saved.length = 0; window.history.replaceState({}, '', '/connections') })
afterEach(() => { expectNoContractViolations(); localStorage.clear() })
const clients = () => within(screen.getByRole('region', { name: 'Connected clients' }))
const exports = () => within(screen.getByRole('region', { name: 'Client exports' }))
const requested = (fixture: ReturnType<typeof mockClients>) => fixture.fetchMock.mock.calls.map(([input, init]) => [new URL(String(input), window.location.href).pathname, new Headers(init?.headers).get('authorization')] as const)

describe('P8b local access token in the Web UI', () => {
  it('keeps #token=abc from the address, clears the hash, and sends Authorization: Bearer abc with every API request including a download', async () => {
    window.history.replaceState({}, '', '/connections#token=abc')
    vi.resetModules()
    const { default: FreshApp } = await import('../src/App')
    const fixture = mockClients({ clients: [dto()] })
    const user = userEvent.setup()
    render(<FreshApp />)
    expect(await clients().findByRole('switch', { name: 'Enable Claude Code' })).toBeVisible()
    expect(storageSnapshot(localStorage)).toEqual({ 'subergar.token': 'abc' })
    expect(window.location.hash).toBe('')
    expect(screen.queryByText(tokenRequired)).not.toBeInTheDocument()
    await user.click(exports().getByRole('button', { name: 'Download Skills (zip)' }))
    await waitFor(() => expect(saved).toEqual(['subergar-skills.zip blob:subergar/archive']))
    expect(URL.createObjectURL).toHaveBeenLastCalledWith(expect.any(Blob))
    expect(fixture.exports()).toEqual([{ method: 'GET', path: `${onboardingRoot}/skills.zip`, body: null }])
    await navigate(user, 'Resources')
    await navigate(user, 'Memory')
    const calls = requested(fixture)
    expect(calls.map(([path]) => path)).toEqual(expect.arrayContaining(['/backend/health', '/backend/api/v1/clients', '/backend/api/v1/onboarding', `${onboardingRoot}/skills.zip`, '/backend/api/v1/mcp/servers', '/backend/api/v1/api/connections', '/backend/api/v1/skills', '/backend/api/v1/memory/entries']))
    for (const [path, authorization] of calls) expect(authorization, path).toBe(path.startsWith('/backend/api/v1/') ? 'Bearer abc' : null)
  })

  it('renders the fixed token text for a 401 from the clients list and from a download, never the backend message', async () => {
    localStorage.setItem('subergar.token', 'stale')
    const fixture = mockClients({ clients: [dto()] })
    fixture.state.unauthorized = true
    const user = userEvent.setup()
    render(<App />)
    expect(await clients().findByRole('alert')).toHaveTextContent(tokenRequired)
    await user.click(await exports().findByRole('button', { name: 'Download Claude Desktop extension (.mcpb)' }))
    expect(await exports().findByRole('alert')).toHaveTextContent(tokenRequired)
    expect(saved).toEqual([])
    expect(screen.getAllByText(tokenRequired, { exact: true })).toHaveLength(2)
    expectNoServerText()
    expect(fixture.exports()).toEqual([{ method: 'GET', path: `${onboardingRoot}/claude-desktop.mcpb`, body: null }])
  })

  it('shows the banner with the same text when no token is stored, and stores nothing by itself', async () => {
    mockClients()
    render(<App />)
    const banner = screen.getByText(tokenRequired, { exact: true })
    expect(banner).toHaveAttribute('role', 'status')
    expect(banner).toBeVisible()
    expect(await clients().findByText('No client has connected yet.', { exact: true })).toBeVisible()
    expect(storageSnapshot(localStorage)).toEqual({})
  })
})
