import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import { reply } from './mcp-fixture'
import { clientsRoot, dto, idOf, expectNoContractViolations, mockClients } from './clients-fixture'

// (Forget renamed Delete: Delete and Activity live in the row-end "More actions for <name>" menu; Activity reads GET /api/v1/clients/{id}/activity
// ({items: [{time, tool, status, duration_ms}]}, newest first). Every other request goes to the strict fixture.
type Call = { time: string; tool: string; status: 'ok' | 'error' | 'refused'; duration_ms: number }
const spaced = 'Claude Desktop/beta 2'
beforeEach(() => window.history.replaceState({}, '', '/connections'))
afterEach(expectNoContractViolations)
const clients = () => within(screen.getByRole('region', { name: 'Connected clients' }))
const follows = (first: Node, second: Node) => Boolean(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING)
async function choose(user: ReturnType<typeof userEvent.setup>, client: string, action: 'Delete' | 'Activity') {
  await user.click(await clients().findByRole('button', { name: `More actions for ${client}` }))
  await user.click(await screen.findByRole('menuitem', { name: action }))
}
function serveActivity(fixture: ReturnType<typeof mockClients>, items: Record<string, Call[]>) {
  const requested: string[] = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(typeof input === 'object' && 'url' in input ? input.url : String(input), window.location.href)
    const match = url.pathname.match(/^\/backend\/api\/v1\/clients\/([^/]+)\/activity$/)
    if (!match) return fixture.fetchMock(input, init)
    expect([init?.method ?? 'GET', url.search]).toEqual(['GET', ''])
    const name = fixture.state.clients.find(client => client.id === match[1])!.name
    requested.push(name)
    return reply({ items: items[name] ?? [] })
  })
  return requested
}

describe('Clients rows: the More actions menu with Delete and Activity', () => {
  it('keeps the switch right after the online status, puts Delete only in the row-end menu, and deletes only after the confirmation', async () => {
    const fixture = mockClients({ clients: [dto({ name: spaced })] })
    const user = userEvent.setup()
    render(<App />)
    const more = await clients().findByRole('button', { name: `More actions for ${spaced}` })
    expect(clients().getByText('New clients need your approval.')).toBeVisible()
    const toggle = clients().getByRole('switch', { name: `Enable ${spaced}` })
    expect(follows(clients().getByText('Online', { exact: true }), toggle) && follows(toggle, more)).toBe(true)
    expect(screen.queryByRole('menuitem', { name: 'Delete' })).toBeNull()
    await choose(user, spaced, 'Delete')
    expect(screen.getByText(/loses access/)).toHaveTextContent(/set it up again, or allow it again if another client uses the same setup/)
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(fixture.mutations()).toHaveLength(0)
    await choose(user, spaced, 'Delete')
    await user.click(screen.getByRole('button', { name: `Confirm delete ${spaced}` }))
    expect(await clients().findByText('No client has connected yet.', { exact: true })).toBeVisible()
    expect(fixture.mutations()).toEqual([{ method: 'DELETE', path: `${clientsRoot}/${idOf(spaced)}`, body: null }])
  })

  it('asks about each waiting client when the window reports one, and Allow or Don\'t allow answers it', async () => {
    const fixture = mockClients({ clients: [dto({ name: 'Codex', enabled: false, pending: true }), dto({ name: 'Cursor', enabled: false, pending: true, last_seen: '2026-10-28T08:00:00+00:00' }), dto({ enabled: false })] })
    const user = userEvent.setup()
    window.history.replaceState({}, '', '/settings')
    render(<App />)
    expect(screen.queryByRole('dialog')).toBeNull()
    act(() => { window.dispatchEvent(new Event('superme-clients')) })
    const dialog = await screen.findByRole('dialog', { name: 'New client needs your approval' })
    expect(dialog).toHaveTextContent('“Codex” would like to access Superme.')
    expect(dialog).toHaveFocus()  // a key typed as the window comes up answers nothing
    await user.click(within(dialog).getByRole('button', { name: 'Allow Codex' }))
    await user.click(await screen.findByRole('button', { name: "Don't allow Cursor" }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())  // Claude Code is off, not waiting
    expect(fixture.mutations().map(({ path, body }) => [path, body])).toEqual([[`${clientsRoot}/${idOf('Codex')}/enabled`, { enabled: true }], [`${clientsRoot}/${idOf('Cursor')}/enabled`, { enabled: false }]])
  })

  it('keeps asking about the same client while others keep calling, and then asks about the one that waited longest', async () => {
    const pending = (name: string, first: string, last: string) => dto({ name, export: 'generic', enabled: false, pending: true, first_seen: `2026-10-28T0${first}:00:00+00:00`, last_seen: `2026-10-28T1${last}:00:00+00:00` })
    const fixture = mockClients({ clients: [pending('Second', '2', '1'), pending('First', '1', '0'), pending('Third', '3', '2')] })
    const user = userEvent.setup()
    window.history.replaceState({}, '', '/settings')
    render(<App />)
    act(() => { window.dispatchEvent(new Event('superme-clients')) })
    expect(await screen.findByText('“First” would like to access Superme.')).toBeVisible()
    expect(screen.getByText(/Set up with: connection details/)).toBeVisible()
    // A busy or an earlier-registered client moves in the list just before the user clicks.
    fixture.state.clients = [pending('Third', '3', '9'), pending('Earlier', '0', '8'), ...fixture.state.clients.filter(client => client.name !== 'Third')]
    act(() => { window.dispatchEvent(new Event('superme-clients')) })
    await waitFor(() => expect(fixture.state.calls.filter(call => call.path === clientsRoot).length).toBeGreaterThan(1))
    expect(screen.getByText('“First” would like to access Superme.')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Allow First' }))
    expect(await screen.findByText('“Earlier” would like to access Superme.')).toBeVisible()
    expect(fixture.mutations().map(call => call.path)).toEqual([`${clientsRoot}/${idOf('First')}/enabled`])
  })

  it('opens Activity from the menu as one row per call in the order served, and says when no call is recorded', async () => {
    const calls: Call[] = [{ time: '2026-11-06T10:00:03+00:00', tool: 'memory_recall', status: 'ok', duration_ms: 12 },
      { time: '2026-11-06T10:00:02+00:00', tool: 'memory_update', status: 'error', duration_ms: 7 },
      { time: '2026-11-06T10:00:01+00:00', tool: 'skill_list', status: 'refused', duration_ms: 0 }]
    const fixture = mockClients({ clients: [dto({ name: spaced }), dto({ name: 'Codex', last_seen: '2026-10-28T10:00:00+00:00', online: false })] })
    const requested = serveActivity(fixture, { [spaced]: calls })
    const user = userEvent.setup()
    render(<App />)
    await choose(user, spaced, 'Activity')
    //Activity is a dialog holding a framed table, one row per call
    const dialog = await screen.findByRole('dialog', { name: 'Activity' })
    await within(dialog).findByText('memory_recall', { exact: false })
    const rows = within(dialog).getAllByRole('row').slice(1)
    expect(rows).toHaveLength(3)
    rows.forEach((row, index) => {
      for (const text of [calls[index].tool, ['Succeeded', 'Failed', 'Refused'][index], new Date(calls[index].time).toLocaleString()]) expect(row).toHaveTextContent(text)
      expect(row).toHaveTextContent(new RegExp(`(?<!\\d)${calls[index].duration_ms}\\s?ms\\b`))
    })
    expect(within(dialog).queryByText('No calls recorded yet.', { exact: true })).not.toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Close Activity' }))
    await choose(user, 'Codex', 'Activity')
    expect(await within(await screen.findByRole('dialog', { name: 'Activity' })).findByText('No calls recorded yet.', { exact: true })).toBeVisible()
    await waitFor(() => expect(requested).toEqual([spaced, 'Codex']))
    expect(fixture.mutations()).toEqual([])
  })
})
