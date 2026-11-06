import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import { onboarding } from './contract-helpers'
import { failure, reply } from './p2a-mcp-fixture'

// P10 contract §5: the Resources Tools group is real (GET / POST /api/v1/tools, test, switch); the sample data and the
// "Tools are sample" label are gone. Every other page read answers an empty list; any other write is a contract violation.
const root = '/backend/api/v1/tools'
const stamp = '2026-11-05T12:00:00+00:00'
const FILE = '/Users/p10/tools/format.py'
const INTERPRETER = '/Users/p10/project/.venv/bin/python'
type Tool = Record<string, unknown> & { id: string; name: string; version: number; enabled: boolean; tested: boolean }
function tool(overrides: Partial<Tool> = {}): Tool {
  return { id: '7c1e3a52-1d0b-4f4e-9a55-000000000001', type: 'tool', name: 'Ruff format', description: 'Formats Python with ruff.',
    enabled: false, capabilities: [], credential_ref: null, icon: null, version: 1, status: 'unconfigured', created_at: stamp, updated_at: stamp,
    config: { file: FILE, function: 'ruff_format', interpreter: '', cwd: '', env: {} }, tested: false, last_test_at: null, last_error: null,
    tool: null, ...overrides }
}
const schema = { type: 'object', properties: { code: { type: 'string' }, filename: { type: 'string', default: 'snippet.py' } }, required: ['code'] }

function mockBackend(initial: Tool[]) {
  const state = { items: structuredClone(initial), writes: [] as Array<{ method: string; path: string; body: unknown }>, violations: [] as string[] }
  vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
    const request = typeof input === 'object' && 'url' in input ? input : undefined
    const url = new URL(request?.url ?? String(input), window.location.href)
    const method = (init?.method ?? request?.method ?? 'GET').toUpperCase()
    const body = init?.body ? JSON.parse(String(init.body)) as Record<string, unknown> : null
    if (url.pathname === '/backend/health') return reply({ status: 'ok', instance_id: 'p10-independent-ui' })
    if (url.pathname === '/backend/api/v1/onboarding') return reply(onboarding())
    if (method === 'GET' && url.pathname === root) return reply({ items: state.items })
    if (method === 'GET' && !url.pathname.startsWith(root)) return reply({ items: [] })
    // User 2026-11-05: the form lists the file's functions (read without running it) to pick from.
    if (method === 'POST' && url.pathname === `${root}/functions`) return reply({ functions: body?.file === FILE ? [{ name: 'ruff_format', doc: 'Formats Python with ruff.' }, { name: 'prettier_format', doc: '' }] : [] })
    state.writes.push({ method, path: url.pathname, body })
    if (method === 'POST' && url.pathname === root) {
      const created = tool({ id: `7c1e3a52-1d0b-4f4e-9a55-00000000000${state.items.length + 1}`, name: String(body!.name),
        description: String(body!.description ?? ''), config: body!.config as Record<string, unknown> })
      state.items.push(created)
      return reply(created, 201)
    }
    const match = url.pathname.match(/^\/backend\/api\/v1\/tools\/([^/]+)\/(test|enabled)$/)
    const item = state.items.find((candidate) => candidate.id === match?.[1])
    if (!match || !item || body?.expected_version !== item.version) { state.violations.push(`${method} ${url.pathname}`); return failure(409, 'version_conflict', 'Resource was modified') }
    const next = match[2] === 'test'
      ? { ...item, version: item.version + 1, tested: true, enabled: true, status: 'ready', last_test_at: stamp,
          tool: { gateway_name: 'ruff_format', description: 'Formats Python with ruff.', input_schema: schema, interpreter: { path: INTERPRETER, version: '3.12.8' } } }
      : { ...item, version: item.version + 1, enabled: Boolean(body!.enabled) }
    state.items = state.items.map((candidate) => candidate.id === item.id ? next : candidate)
    return reply(next)
  }))
  return state
}
function tools() { return within(screen.getByRole('region', { name: 'Tools' })) }
beforeEach(() => { window.history.replaceState({}, '', '/'); localStorage.clear() })
afterEach(() => localStorage.clear())

describe('P10 Tools in Resources with a strict /api/v1/tools fixture', () => {
  it('lists the real Tools from GET /api/v1/tools and shows no sample entries or "Tools are sample" label', async () => {
    const state = mockBackend([tool({ tested: true, enabled: true, version: 3, tool: { gateway_name: 'ruff_format', description: 'Formats Python with ruff.',
      input_schema: schema, interpreter: { path: INTERPRETER, version: '3.12.8' } } })])
    render(<App />)
    expect(await tools().findByRole('switch', { name: 'Enable Ruff format' })).toHaveAttribute('aria-checked', 'true')
    expect(document.body.textContent).not.toMatch(/Tools are sample/i)
    expect(tools().queryByText('Sample', { exact: true })).not.toBeInTheDocument()
    for (const sample of ['Markdown Formatter', 'Citation Helper']) expect(screen.queryByText(sample)).not.toBeInTheDocument()
    expect(tools().getByRole('button', { name: /^Add Tool$/i })).toBeEnabled()
    expect(state.writes).toEqual([])
  })

  it('adds a Tool picked from its file through POST /api/v1/tools with a Keychain secret; saving tests it, switches it on and shows the interpreter and version', async () => {
    const state = mockBackend([])
    const user = userEvent.setup()
    render(<App />)
    await user.click(await tools().findByRole('button', { name: /^Add Tool$/i }))
    await user.type(screen.getByRole('textbox', { name: /^(Tool )?name$/i }), 'Ruff format')
    await user.type(screen.getByRole('textbox', { name: /^(Python )?file/i }), FILE)
    await user.tab()  // leaving the File box lists the file's functions
    await user.selectOptions(await screen.findByRole('combobox', { name: /^function/i }), 'ruff_format')
    await user.type(screen.getByRole('textbox', { name: /^interpreter/i }), INTERPRETER)
    await user.click(screen.getByRole('button', { name: 'Add variable' }))
    await user.type(screen.getByRole('textbox', { name: 'Variable 1 name' }), 'RUFF_TOKEN')
    expect(screen.getByRole('checkbox', { name: 'Secret' })).toBeChecked()
    await user.type(screen.getByLabelText('Variable 1 value'), 'sk-p10')
    await user.click(screen.getByRole('button', { name: /^(Save|Add) Tool$/i }))
    await waitFor(() => expect(state.writes.map((write) => `${write.method} ${write.path}`)).toEqual([`POST ${root}`, `POST ${root}/${state.items[0].id}/test`]))
    const posted = state.writes[0].body as { name: string; config: Record<string, unknown> }
    expect(posted.name).toBe('Ruff format')
    expect(posted.config).toMatchObject({ file: FILE, function: 'ruff_format', interpreter: INTERPRETER, env: { RUFF_TOKEN: { secret: 'sk-p10' } } })
    const toggle = await tools().findByRole('switch', { name: 'Enable Ruff format' })
    await waitFor(() => expect(toggle).toHaveAttribute('aria-checked', 'true'))  // created off and untested (§2); the passed test switched it on
    await user.click(tools().getByRole('button', { name: 'Ruff format' }))
    expect(await screen.findByText(new RegExp(INTERPRETER.replace(/[./]/g, '\\$&')))).toBeVisible()  // §5: Test shows the interpreter and version
    expect(screen.getByText(/3\.12\.8/)).toBeVisible()
    expect(state.items[0].enabled).toBe(true)
    expect(state.violations).toEqual([])
  })
})
