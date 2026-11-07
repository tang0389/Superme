import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import { mcpUrl, navigate, onboarding } from './contract-helpers'
import { clientsRoot, dto, expectNoContractViolations, expectNoServerText, mockClients } from './p7-clients-fixture'

beforeEach(() => window.history.replaceState({}, '', '/connections'))
afterEach(expectNoContractViolations)
const clients = () => within(screen.getByRole('region', { name: 'Connected clients' }))
const exports = () => within(screen.getByRole('region', { name: 'Client exports' }))
const control = () => clients().getByRole('switch', { name: 'Enable Claude Code' })
const spaced = 'Claude Desktop/beta 2'

describe('P7 frozen connections page with strict HTTP/DTO fixtures', () => {
  it('lists clients newest first with version, last connection and calls, and the switch sends PUT enabled false then true', async () => {
    const fixture = mockClients({ clients: [dto(), dto({ name: 'Codex', version: null, calls: 0, last_seen: '2026-10-28T10:00:00+00:00', enabled: false, online: false })] })
    const user = userEvent.setup()
    render(<App />)
    expect(await clients().findByRole('switch', { name: 'Enable Claude Code' })).toHaveAttribute('aria-checked', 'true')
    expect(clients().getAllByRole('heading', { level: 3 }).map((heading) => heading.textContent)).toEqual(['Codex', 'Claude Code'])
    expect(clients().getByText(`2.1.0 · Last connected ${new Date(dto().last_seen).toLocaleString()} · Calls: 12`)).toBeVisible()
    expect(clients().getByText(/^Unknown version · Last connected .+ · Calls: 0$/)).toBeVisible()
    expect(clients().getByRole('switch', { name: 'Enable Codex' })).toHaveAttribute('aria-checked', 'false')
    expect(clients().getByText('Online', { exact: true })).toBeVisible()  // P9: presence; Claude Code is online, Codex offline
    expect(clients().getByText('Offline', { exact: true })).toBeVisible()
    expect(clients().getByText(/New clients start disabled; turn one on to let it see and call tools/)).toBeVisible()  // P13 wording
    await user.click(control())
    await waitFor(() => { expect(control()).toHaveAttribute('aria-checked', 'false'); expect(control()).toBeEnabled() })
    await user.click(control())
    await waitFor(() => { expect(control()).toHaveAttribute('aria-checked', 'true'); expect(control()).toBeEnabled() })
    expect(fixture.mutations()).toEqual([{ method: 'PUT', path: `${clientsRoot}/Claude%20Code/enabled`, body: { enabled: false } }, { method: 'PUT', path: `${clientsRoot}/Claude%20Code/enabled`, body: { enabled: true } }])
    expect(fixture.state.clients.map((client) => client.enabled)).toEqual([true, false])
  })

  it('forgets a client only after the inline confirmation and sends DELETE with the URL-encoded name', async () => {
    const fixture = mockClients({ clients: [dto({ name: spaced })] })
    const user = userEvent.setup()
    render(<App />)
    // P13: Forget lives in the row's More menu
    await user.click(await clients().findByRole('button', { name: `More actions for ${spaced}` }))
    await user.click(clients().getByRole('menuitem', { name: 'Forget' }))
    expect(clients().getByText(/when the client connects again it starts disabled/)).toBeVisible()
    await user.click(clients().getByRole('button', { name: 'Cancel' }))
    expect(fixture.mutations()).toHaveLength(0)
    expect(clients().getByRole('switch', { name: `Enable ${spaced}` })).toBeVisible()
    await user.click(clients().getByRole('button', { name: `More actions for ${spaced}` }))
    await user.click(clients().getByRole('menuitem', { name: 'Forget' }))
    await user.click(clients().getByRole('button', { name: `Confirm forget ${spaced}` }))
    expect(await clients().findByText('No client has connected yet.', { exact: true })).toBeVisible()
    expect(fixture.mutations()).toEqual([{ method: 'DELETE', path: `${clientsRoot}/Claude%20Desktop%2Fbeta%202`, body: null }])
    expect(fixture.state.clients).toHaveLength(0)
  })

  it('shows the MCP address, the enabled skill count, three download buttons and two copyable snippets without fetching any archive', async () => {
    const fixture = mockClients({ skills: ['pdf-tools', 'notes'], clients: [dto({ name: 'codex-mcp-client' })] })
    const user = userEvent.setup()
    render(<App />)
    expect(await exports().findByText(mcpUrl, { exact: true })).toBeVisible()
    // P9: a connected client's cards say "Connected" (ChatGPT and Codex share one name); their buttons move into "How to install".
    expect(await exports().findAllByText('Connected', { exact: true })).toHaveLength(2)
    expect(exports().getByText('Enabled skills: 2', { exact: true })).toBeVisible()
    expect(exports().getByText(/Superme never writes to any client configuration\. It only provides downloads and steps/)).toBeVisible()
    // P8b: the archives are fetched with the token on click, so the exports are buttons and nothing is fetched until one is pressed.
    for (const name of ['Download Claude Desktop extension (.mcpb)', 'Download ChatGPT local plugin (zip)', 'Download Skills (zip)']) expect(exports().getByRole('button', { name })).toBeEnabled()
    for (const step of [/Double-click the \.mcpb/, /Node 18\+ \(bundled with Claude Desktop\)/, /Unzip into your home directory ~ \(this creates \.agents\/plugins\/marketplace\.json and \.codex\/plugins\/superme\/; if marketplace\.json already exists, merge the plugins entries\)/, /local marketplace/, /~\/\.claude\/skills\/ or ~\/\.codex\/skills\//, /~\/\.codex\/config\.toml/, /\.mcp\.json at the project root/]) expect(exports().getByText(step)).toBeInTheDocument()  // P9: steps sit behind each card's "How to install"
    const guide = onboarding()
    const write = vi.spyOn(navigator.clipboard, 'writeText')
    const codex = exports().getByRole('button', { name: 'Copy config snippet for Codex' })  // P9: one install item per client
    await user.click(codex.closest('details')!.querySelector('summary')!)  // connected: the button sits under "How to install"
    await user.click(codex)
    expect(write).toHaveBeenLastCalledWith(guide.snippets.codex_toml)
    expect(await exports().findByText('Copied', { exact: true })).toBeVisible()
    await user.click(exports().getByRole('button', { name: 'Copy install command for Claude Code' }))
    expect(write).toHaveBeenLastCalledWith(guide.snippets.claude_code_command)
    expect(fixture.exports()).toEqual([])
    expect(fixture.mutations()).toEqual([])
  })

  it('distinguishes a list failure from an empty list, retries, keeps the export region independent, and lists Clients as real', async () => {
    const fixture = mockClients()
    fixture.state.listFailure = true
    const user = userEvent.setup()
    render(<App />)
    expect(await clients().findByRole('alert')).toHaveTextContent(/failed|unavailable|not ready/)
    expect(clients().queryByText(/No .+ yet/)).not.toBeInTheDocument()
    expectNoServerText()
    expect(await exports().findByText(mcpUrl, { exact: true })).toBeVisible()
    expect(exports().getByText('Enabled skills: 0', { exact: true })).toBeVisible()
    fixture.state.listFailure = false
    await user.click(clients().getByRole('button', { name: /Retry/ }))
    await waitFor(() => expect(clients().queryByRole('alert')).not.toBeInTheDocument())
    expect(clients().getByText('No client has connected yet.', { exact: true })).toBeVisible()
    expect(screen.queryByText('Pending verification', { exact: true })).not.toBeInTheDocument()
    expect(screen.queryByText(/sample/i)).not.toBeInTheDocument()  // P10: the topbar sample badge is gone
    await navigate(user, 'Settings')
    expect(screen.queryByText(/sample/i)).not.toBeInTheDocument()  // P10: the sample reset section is gone
    expect(fixture.mutations()).toEqual([])
  })

  it('selects the snippet when the clipboard is unavailable, and an unconfirmed switch write shows the fixed text until the list is refreshed', async () => {
    const fixture = mockClients({ clients: [dto()] })
    const user = userEvent.setup()
    render(<App />)
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: undefined })
    await user.click(await exports().findByRole('button', { name: 'Copy install command for Claude Code' }))
    expect(await exports().findByRole('status')).toHaveTextContent(/the text is selected/)
    expect(window.getSelection()?.toString()).toContain(mcpUrl)
    fixture.state.writeFailure = true
    await user.click(await clients().findByRole('switch', { name: 'Enable Claude Code' }))
    expect(await clients().findByRole('alert')).toHaveTextContent('The backend did not confirm the outcome. Refresh the list to check before retrying.')
    expectNoServerText()
    expect(control()).toBeDisabled()
    await user.click(clients().getByRole('button', { name: 'Refresh client list' }))
    await waitFor(() => expect(control()).toBeEnabled())
    expect(control()).toHaveAttribute('aria-checked', 'true')
    expect(fixture.mutations()).toEqual([{ method: 'PUT', path: `${clientsRoot}/Claude%20Code/enabled`, body: { enabled: false } }])
  })
})
