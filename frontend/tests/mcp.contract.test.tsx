import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import App from '../src/App'
import { entry, expectPageSources, formScope, navigate, serveEmptyLibrary } from './contract-helpers'
import { discovery, dto, expectNoContractViolations, mockMcp, root } from './mcp-fixture'

beforeEach(() => window.history.replaceState({}, '', '/'))
afterEach(expectNoContractViolations)
function mcp() { return within(screen.getByRole('region', { name: 'MCP' })) }
async function openServer(user: ReturnType<typeof userEvent.setup>, name: string) {
  const actions = ['button', 'link'].flatMap((role) => screen.queryAllByRole(role, { name }))
  expect(actions).toHaveLength(1)
  await user.click(actions[0])
}
async function addHttp(user: ReturnType<typeof userEvent.setup>, name = 'My HTTP MCP', key?: string) {
  await user.click(screen.getByRole('button', { name: 'Add MCP' }))
  await user.type(screen.getByRole('textbox', { name: 'Server name' }), name)
  await user.selectOptions(screen.getByRole('combobox', { name: 'Transport' }), 'streamable-http')
  await user.type(screen.getByRole('textbox', { name: 'Server address' }), 'http://127.0.0.1:9876/mcp')
  if (key) {  // Authorization takes just the key, as a secret
    await user.click(screen.getByRole('button', { name: 'Add header' }))
    await user.type(screen.getByRole('textbox', { name: 'Header 1 name' }), 'Authorization')
    await user.type(screen.getByLabelText('Header 1 value'), key)
  }
  await user.click(screen.getByRole('button', { name: 'Save server' }))
  await waitFor(() => expect(mcp().getByRole('switch', { name: `Enable ${name}` })).toBeVisible())
}

describe('real MCP user flow with strict HTTP/DTO fixtures', () => {
  it('loads a real empty MCP group and adds, tests, selects, enables, disables and reloads persisted service', async () => {
    const api = mockMcp()
    const user = userEvent.setup()
    const view = render(<App />)
    await waitFor(() => expect(api.state.calls.some((call) => call.path === root)).toBe(true))
    expect(mcp().queryAllByRole('switch')).toHaveLength(0)
    for (const name of ['Resources', 'Library', 'Memory', 'Clients', 'Settings'] as const) expect(entry(name)).toBeVisible()
    await addHttp(user, undefined, 'ctx7-key')
    expect(api.mutations().map((call) => call.path)).toEqual([root])
    expect((api.mutations()[0].body as { config: { headers: unknown } }).config.headers).toEqual({ Authorization: { secret: 'Bearer ctx7-key' } })
    expect(api.state.items[0].tested).toBe(false)
    expect(mcp().getByRole('switch', { name: 'Enable My HTTP MCP' })).toBeDisabled()
    await openServer(user, 'My HTTP MCP')
    expect(formScope().getByText('Connects on demand')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Test connection' }))
    const checkbox = await screen.findByRole('checkbox', { name: 'Expose echo' })
    expect(checkbox).not.toBeChecked()
    await user.click(checkbox)
    expect(api.state.items[0].tools[0].selected).toBe(false)
    await user.click(screen.getByRole('button', { name: 'Save tool selection' }))
    await waitFor(() => expect(api.state.items[0].tools[0].selected).toBe(true))
    if (screen.queryByRole('dialog')) await user.keyboard('{Escape}')
    await user.click(mcp().getByRole('switch', { name: 'Enable My HTTP MCP' }))
    await waitFor(() => expect(mcp().getByRole('switch', { name: 'Enable My HTTP MCP' })).toHaveAttribute('aria-checked', 'true'))
    expect(mcp().getByText('Enabled', { exact: true })).toBeVisible()
    await user.click(mcp().getByRole('switch', { name: 'Enable My HTTP MCP' }))
    await waitFor(() => expect(api.state.items[0].enabled).toBe(false))
    view.unmount()
    render(<App />)
    expect(await mcp().findByRole('switch', { name: 'Enable My HTTP MCP' })).toHaveAttribute('aria-checked', 'false')
    expect(api.state.items[0].tools[0].selected).toBe(true)
    expect(api.mutations().map((call) => call.method)).toEqual(['POST', 'POST', 'PUT', 'PUT', 'PUT'])
    expect(api.state.calls.every((call) => !call.path.endsWith('/mcp'))).toBe(true)
  })

  it('keeps save errors and user input visible and does not claim a successful connection', async () => {
    const api = mockMcp()
    api.state.saveFailure = true
    const user = userEvent.setup()
    render(<App />)
    await user.click(screen.getByRole('button', { name: 'Add resource' }))
    await user.type(screen.getByRole('textbox', { name: 'Server name' }), 'Kept input')
    await user.type(screen.getByRole('textbox', { name: 'Launch command' }), 'python')
    await user.type(screen.getByRole('textbox', { name: 'Arguments (one per line)' }), '/project/fixture.py\n--offline')
    // Env rows; a secret row is sent once as {secret} (kept in the Keychain); ${credential:NAME} must name a stored credential
    await user.click(screen.getByRole('button', { name: 'Add variable' }))
    await user.type(screen.getByRole('textbox', { name: 'Variable 1 name' }), 'API_KEY')
    const secret = screen.getByRole('checkbox', { name: 'Secret' })
    expect(secret).toBeChecked()
    await user.click(secret)
    const value = screen.getByLabelText('Variable 1 value')
    await user.type(value, '${{credential:missing}')
    await user.click(screen.getByRole('button', { name: 'Save server' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('No stored credential is named missing.')
    expect(api.mutations()).toHaveLength(0)
    await user.click(secret)
    await user.clear(value)
    await user.type(value, 'sk-typed')
    await user.click(screen.getByRole('button', { name: 'Add variable' }))
    await user.type(screen.getByRole('textbox', { name: 'Variable 2 name' }), 'ZOTERO_LOCAL')
    await user.type(screen.getByRole('textbox', { name: 'Variable 2 value' }), 'true')
    await user.click(screen.getByRole('button', { name: 'Save server' }))
    await waitFor(() => expect(api.mutations()).toHaveLength(1))
    expect((api.mutations()[0].body as { config: { env: unknown } }).config.env).toEqual({ API_KEY: { secret: 'sk-typed' }, ZOTERO_LOCAL: 'true' })
    expect(await screen.findByRole('alert')).toHaveTextContent(/invalid|failed|validation/)
    expect(screen.getByRole('textbox', { name: 'Server name' })).toHaveValue('Kept input')
    expect(screen.getByRole('textbox', { name: 'Launch command' })).toHaveValue('python')
    expect(api.mutations()).toHaveLength(1)
    expect(api.state.items).toHaveLength(0)
  })

  it('distinguishes list failure from a successful empty list and retries on request', async () => {
    const api = mockMcp()
    api.state.listFailure = true
    const user = userEvent.setup()
    render(<App />)
    expect(await mcp().findByRole('alert')).toHaveTextContent(/failed|unavailable|not ready/)
    expect(mcp().queryAllByRole('switch')).toHaveLength(0)
    api.state.listFailure = false
    await user.click(mcp().getByRole('button', { name: /Retry/ }))
    await waitFor(() => expect(mcp().queryByRole('alert')).not.toBeInTheDocument())
    expect(api.mutations()).toHaveLength(0)
  })

  it('handles offline without hiding example Library/Memory or invoking MCP', async () => {
    const api = mockMcp()
    api.state.offline = true
    const user = userEvent.setup()
    render(<App />)
    expect(await mcp().findByRole('alert')).toBeVisible()
    await navigate(user, 'Library')
    await user.click(screen.getByRole('button', { name: 'Add folder' }))
    expect(screen.getByRole('textbox', { name: 'Folder path' })).toBeEnabled()
    await user.keyboard('{Escape}')
    await navigate(user, 'Memory')
    expectPageSources('Memory')
    expect(api.mutations()).toHaveLength(0)
  })

  it('disables duplicate test while pending, then discovers tools and permits other page navigation', async () => {
    const api = mockMcp([dto()])
    serveEmptyLibrary(api)
    let release!: () => void
    api.state.testGate = new Promise<void>((resolve) => { release = resolve })
    const user = userEvent.setup()
    render(<App />)
    await mcp().findByRole('switch', { name: 'Enable Standalone HTTP server' })
    await openServer(user, 'Standalone HTTP server')
    await user.click(screen.getByRole('button', { name: 'Test connection' }))
    expect(screen.getByRole('button', { name: /Test/ })).toBeDisabled()
    expect(api.mutations().filter((call) => call.path.endsWith('/test'))).toHaveLength(1)
    await act(async () => { release() })
    expect(await screen.findByRole('checkbox', { name: 'Expose echo' })).not.toBeChecked()
    if (screen.queryByRole('dialog')) await user.keyboard('{Escape}')
    await navigate(user, 'Library')
    expect(screen.getByRole('button', { name: 'Add folder' })).toBeEnabled()
  })

  it('rereads the incremented version after recorded test failure before retrying', async () => {
    const api = mockMcp([dto()])
    api.state.testFailure = true
    const user = userEvent.setup()
    render(<App />)
    await mcp().findByRole('switch', { name: 'Enable Standalone HTTP server' })
    await openServer(user, 'Standalone HTTP server')
    await user.click(screen.getByRole('button', { name: 'Test connection' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/failed/)
    await waitFor(() => expect(api.state.calls.filter((call) => call.method === 'GET' && (call.path === root || call.path.includes(dto().id))).length).toBeGreaterThan(1))
    api.state.testFailure = false
    await user.click(screen.getByRole('button', { name: 'Test connection' }))
    expect(await screen.findByRole('checkbox', { name: 'Expose echo' })).toBeVisible()
    expect(api.mutations().filter((call) => call.path.endsWith('/test')).map((call) => call.body!.expected_version)).toEqual([1, 2])
  })

  it('restores a failed switch using backend truth and shows a CAS conflict before rereading', async () => {
    const ready = dto({ tested: true, status: 'stopped', last_test_at: '2026-10-26T12:00:00Z',
      tools: discovery().map((tool) => ({ ...tool, selected: true })) })
    const api = mockMcp([ready])
    api.state.enableFailure = true
    const user = userEvent.setup()
    render(<App />)
    const toggle = await mcp().findByRole('switch', { name: 'Enable Standalone HTTP server' })
    await user.click(toggle)
    expect(await screen.findByRole('alert')).toHaveTextContent(/unavailable|failed|did not confirm/)
    expect(toggle).toHaveAttribute('aria-checked', 'false')
    api.state.enableFailure = false
    const reconcile = screen.queryByRole('button', { name: 'Refresh server state' })
    if (reconcile) await user.click(reconcile)
    await waitFor(() => expect(toggle).toBeEnabled())
    api.state.conflict = true
    await user.click(toggle)
    expect(await screen.findByText('Configuration has changed. Refresh and retry.', { exact: true })).toBeVisible()
    await waitFor(() => expect(api.state.calls.filter((call) => call.method === 'GET' && (call.path === root || call.path.includes(ready.id))).length).toBeGreaterThan(1))
    expect(api.state.items[0].enabled).toBe(false)
  })

  it('imports multiple disabled services and rejects an invalid batch without partial additions', async () => {
    const api = mockMcp()
    const user = userEvent.setup()
    render(<App />)
    await user.click(screen.getByRole('button', { name: 'Import configuration' }))
    const field = screen.getByRole('textbox', { name: 'MCP configuration' })
    await user.click(field)
    await user.paste(JSON.stringify({ mcpServers: { good: { command: 'python' }, bad: { command: 'python', env: {} } } }))
    await user.click(screen.getByRole('button', { name: 'Import servers' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/not supported|failed|invalid|validation/)
    expect(api.state.items).toHaveLength(0)
    await user.clear(field)
    await user.click(field)
    await user.paste(JSON.stringify({ mcpServers: { first: { command: 'python', args: ['fixture.py'] }, second: { type: 'http', url: 'http://127.0.0.1:9876/mcp' } } }))
    await user.click(screen.getByRole('button', { name: 'Import servers' }))
    await waitFor(() => expect(api.state.items).toHaveLength(2))
    expect(api.state.items.every((item) => !item.enabled && !item.tested)).toBe(true)
    expect(api.mutations().every((call) => call.path === '/backend/api/v1/mcp/import')).toBe(true)
  })

  it('edits config to require retest and deletes only on confirmation', async () => {
    const ready = dto({ tested: true, enabled: true, status: 'ready', tools: discovery().map((tool) => ({ ...tool, selected: true })) })
    const api = mockMcp([ready])
    const user = userEvent.setup()
    render(<App />)
    await mcp().findByRole('switch', { name: 'Enable Standalone HTTP server' })  // the sample reset is gone with the samples
    await openServer(user, 'Standalone HTTP server')
    await user.click(screen.getByRole('button', { name: 'Edit configuration' }))
    const address = screen.getByRole('textbox', { name: 'Server address' })
    await user.clear(address)
    await user.type(address, 'http://127.0.0.1:9877/mcp')
    await user.click(screen.getByRole('button', { name: 'Save server' }))
    await waitFor(() => expect(api.state.items[0].tested).toBe(false))
    expect(screen.getByText(/test it again/)).toBeVisible()
    expect(api.state.items[0].enabled).toBe(true)  // the switch stays; the server waits for a new test
    if (screen.queryByRole('dialog')) await user.keyboard('{Escape}')
    await openServer(user, 'Standalone HTTP server')
    await user.click(screen.getByRole('button', { name: 'Delete server' }))
    expect(api.mutations().filter((call) => call.method === 'DELETE')).toHaveLength(0)
    await user.click(formScope().getByRole('button', { name: 'Confirm delete' }))
    await waitFor(() => expect(mcp().queryByRole('switch', { name: 'Enable Standalone HTTP server' })).not.toBeInTheDocument())
    expect(api.mutations().map((call) => call.method)).toEqual(['PATCH', 'DELETE'])
  })

  it('returns focus to the add control when Escape closes the scrollable dialog', async () => {
    mockMcp()
    const user = userEvent.setup()
    render(<App />)
    const trigger = screen.getByRole('button', { name: 'Add MCP' })
    await user.click(trigger)
    expect(screen.getByRole('dialog')).toBeVisible()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
  })
})
