/** DTO/HTTP contract. Unexpected calls fail instead of returning success. */
import { expect, vi } from 'vitest'
import { onboarding } from './contract-helpers'

export type Config = { transport: 'stdio'; command: string; args?: string[]; cwd?: string } |
  { transport: 'streamable-http'; url: string; headers?: Record<string, string | { stored: true }> }
export type Server = {
  id: string; type: 'mcp'; name: string; description: string; enabled: boolean
  capabilities: never[]; credential_ref: null; version: number
  status: 'unconfigured' | 'stopped' | 'ready' | 'failed'
  created_at: string; updated_at: string; config: Config; tested: boolean
  last_test_at: string | null; last_error: { code: string; message: string } | null
  tools: Array<{ name: string; gateway_name: string; description: string; input_schema: object;
    output_schema: object | null; selected: boolean }>
}
export const root = '/backend/api/v1/mcp/servers'
const timestamp = '2026-10-26T12:00:00+00:00'
export function dto(overrides: Partial<Server> = {}): Server {
  return { id: '2e4ad9f5-64a0-40df-88b5-6d6927f80201', type: 'mcp', name: 'Standalone HTTP server',
    description: '', enabled: false, capabilities: [], credential_ref: null, version: 1,
    status: 'unconfigured', created_at: timestamp, updated_at: timestamp,
    config: { transport: 'streamable-http', url: 'http://127.0.0.1:9876/mcp' },
    tested: false, last_test_at: null, last_error: null, tools: [], ...overrides }
}
export function discovery() {
  return [{ name: 'echo', gateway_name: 'fixture_echo', description: 'Echo test tool',
    input_schema: { type: 'object', properties: { message: { type: 'string' } }, required: ['message'] },
    output_schema: { type: 'object' }, selected: false }]
}
export function reply(body: unknown, status = 200): Response {
  return { ok: status >= 200 && status < 300, status,
    headers: new Headers({ 'X-Request-ID': '27acaefd-d350-40c5-9539-260b4ac08eda' }),
    json: async () => structuredClone(body), text: async () => JSON.stringify(body) } as Response
}
export function failure(status: number, code: string, message: string) {
  return reply({ error: { code, message, request_id: '27acaefd-d350-40c5-9539-260b4ac08eda' } }, status)
}
export type Recorded = { method: string; path: string; body: Record<string, unknown> | null }
let contractViolations: unknown[] = []
export function expectNoContractViolations() {
  expect(contractViolations, 'The UI must only send contract requests').toEqual([])
}
function validConfig(config: Record<string, unknown>) {
  if (config.transport === 'stdio') {
    expect(Object.keys(config).every((key) => ['transport', 'command', 'args', 'cwd', 'env'].includes(key))).toBe(true)  // adds env
    expect(typeof config.command).toBe('string')
    expect((config.command as string).trim().length).toBeGreaterThan(0)
    if ('args' in config) {
      expect(Array.isArray(config.args)).toBe(true)
      expect((config.args as unknown[]).every((value) => typeof value === 'string')).toBe(true)
    }
  } else {
    expect(config.transport).toBe('streamable-http')
    expect(Object.keys(config).filter((key) => key !== 'headers').sort()).toEqual(['transport', 'url'])  // adds headers
    expect(typeof config.url).toBe('string')
  }
}
// The backend keeps {secret} values in the Keychain and answers {stored: true}
const keep = (config: Record<string, unknown>) => Object.fromEntries(Object.entries(config).map(([key, value]) => [key, key === 'env' || key === 'headers' ?
  Object.fromEntries(Object.entries(value as Record<string, unknown>).map(([name, item]) => [name, typeof item === 'object' && item !== null && 'secret' in item ? { stored: true } : item])) : value])) as Config
export function mockMcp(initial: Server[] = []) {
  contractViolations = []
  const state = {
    items: structuredClone(initial), calls: [] as Recorded[],
    listFailure: false, offline: false, saveFailure: false, testFailure: false,
    enableFailure: false, conflict: false, testGate: null as Promise<void> | null,
  }
  function save(next: Server) {
    state.items = state.items.map((item) => item.id === next.id ? next : item)
    return reply(next)
  }
  const handle: typeof fetch = async (input, init) => {
    const request = typeof input === 'object' && 'url' in input ? input : undefined
    const url = new URL(request?.url ?? String(input), window.location.href)
    expect(url.origin).toBe(window.location.origin)
    const method = (init?.method ?? request?.method ?? 'GET').toUpperCase()
    const rawBody = init?.body ?? (request ? await request.clone().text() : null)
    const body = rawBody ? JSON.parse(String(rawBody)) as Record<string, unknown> : null
    const path = url.pathname
    if (path === '/backend/api/v1/icons') return new Response(null, { status: 404 })  // resource icons come from the image cache
    if (path === '/backend/api/v1/resource-order') return new Response(JSON.stringify({ lists: {} }), { status: 200, headers: { 'Content-Type': 'application/json' } })  // the page's display order
    state.calls.push({ method, path, body })
    if (path === '/backend/health' && method === 'GET') {
      if (state.offline) throw new TypeError('Controlled offline fixture')
      return reply({ status: 'ok', instance_id: 'p2a-independent-ui' })
    }
    if (state.offline) throw new TypeError('Controlled offline fixture')
    // The API and Skills groups, the settings credential list, the memory list and the client list are real read-only lists; they stay empty here.
    if (method === 'GET' && ['/backend/api/v1/tools', '/backend/api/v1/api/connections', '/backend/api/v1/credentials', '/backend/api/v1/skills', '/backend/api/v1/memory/entries', '/backend/api/v1/clients'].includes(path)) return reply({ items: [] })
    if (path === '/backend/api/v1/onboarding' && method === 'GET') return reply(onboarding())
    if (path === root && method === 'GET') {
      return state.listFailure ? failure(503, 'not_ready', 'Backend not ready') : reply({ items: state.items })
    }
    if (path === root && method === 'POST') {
      expect(Object.keys(body ?? {}).sort()).toEqual(expect.arrayContaining(['config', 'name']))
      expect(Object.keys(body ?? {}).every((key) => ['name', 'description', 'config'].includes(key))).toBe(true)
      validConfig(body!.config as Record<string, unknown>)
      if (state.saveFailure) return failure(422, 'validation_error', 'Invalid server')
      const item = dto({ id: `2e4ad9f5-64a0-40df-88b5-${String(state.items.length + 1).padStart(12, '0')}`,
        name: body!.name as string, description: body!.description as string ?? '', config: keep(body!.config as Record<string, unknown>) })
      state.items.push(item)
      return reply(item, 201)
    }
    if (path === '/backend/api/v1/mcp/import' && method === 'POST') {
      expect(Object.keys(body ?? {})).toEqual(['document'])
      const document = body!.document as { mcpServers: Record<string, Record<string, unknown>> }
      if (Object.values(document.mcpServers).some((config) => 'env' in config || 'headers' in config)) {
        return failure(422, 'validation_error', 'Unsupported field in the import')
      }
      const installer = (config: Record<string, unknown>) => ['npx', 'uvx'].includes(config.command as string)
      const skipped = Object.entries(document.mcpServers).filter(([, config]) => installer(config)).map(([name]) => ({ name, code: 'installer_not_supported', message: 'x' }))
      const items = Object.entries(document.mcpServers).filter(([, config]) => !installer(config)).map(([name, config], index) => dto({
        id: `2e4ad9f5-64a0-40df-88b5-${String(state.items.length + index + 1).padStart(12, '0')}`, name,
        config: 'command' in config ? { transport: 'stdio', command: config.command as string, args: config.args as string[] ?? [] } :
          { transport: 'streamable-http', url: config.url as string } }))
      state.items.push(...items)
      return reply({ items, skipped }, 201)
    }
    const match = path.match(/^\/backend\/api\/v1\/mcp\/servers\/([^/]+)(?:\/(test|tools|enabled))?$/)
    if (!match) throw new Error(`Unexpected contract request ${method} ${path}`)
    const item = state.items.find((candidate) => candidate.id === match[1])
    if (!item) return failure(404, 'not_found', 'Server not found')
    if (method === 'GET' && !match[2]) return reply(item)
    const expected = method === 'DELETE' ? Number(url.searchParams.get('expected_version')) : body?.expected_version
    expect(typeof expected).toBe('number')
    expect(Number.isInteger(expected)).toBe(true)
    if (state.conflict) {
      state.conflict = false
      save({ ...item, version: item.version + 1 })
      return failure(409, 'version_conflict', 'Resource was modified')
    }
    if (expected !== item.version) return failure(409, 'version_conflict', 'Resource was modified')
    if (method === 'POST' && match[2] === 'test') {
      expect(Object.keys(body!)).toEqual(['expected_version'])
      if (state.testGate) await state.testGate
      if (state.testFailure) {
        save({ ...item, tested: false, status: 'failed', version: item.version + 1,
          last_error: { code: 'upstream_error', message: 'Connection failed' } })
        return failure(502, 'upstream_error', 'Connection failed')
      }
      return save({ ...item, version: item.version + 1, tested: true, status: 'stopped',
        last_test_at: timestamp, last_error: null, tools: discovery() })
    }
    if (method === 'PUT' && match[2] === 'tools') {
      expect(Object.keys(body!).sort()).toEqual(['expected_version', 'selected_tools'])
      const selected = body!.selected_tools as string[]
      expect(selected.every((name) => item.tools.some((tool) => tool.name === name))).toBe(true)
      return save({ ...item, version: item.version + 1, enabled: selected.length ? item.enabled : false,
        tools: item.tools.map((tool) => ({ ...tool, selected: selected.includes(tool.name) })) })
    }
    if (method === 'PUT' && match[2] === 'enabled') {
      expect(Object.keys(body!).sort()).toEqual(['enabled', 'expected_version'])
      expect(typeof body!.enabled).toBe('boolean')
      if (state.enableFailure) return failure(503, 'not_ready', 'Backend not ready')
      if (body!.enabled && (!item.tested || !item.tools.some((tool) => tool.selected))) {
        return failure(409, 'invalid_state', 'Test and select tools first')
      }
      return save({ ...item, version: item.version + 1, enabled: body!.enabled as boolean,
        status: body!.enabled ? 'ready' : 'stopped' })
    }
    if (method === 'PATCH' && !match[2]) {
      expect(Object.keys(body!).every((key) => ['expected_version', 'name', 'description', 'config', 'keep_secrets'].includes(key))).toBe(true)
      const configChanged = body!.config !== undefined
      if (configChanged) validConfig(body!.config as Record<string, unknown>)
      return save({ ...item, name: body!.name as string ?? item.name,
        description: body!.description as string ?? item.description,
        config: body!.config ? keep(body!.config as Record<string, unknown>) : item.config, version: item.version + 1,
        ...(configChanged ? { tested: false, status: 'unconfigured', last_error: null } : {}) })  // switch and selection stay
    }
    if (method === 'DELETE' && !match[2]) {
      state.items = state.items.filter((candidate) => candidate.id !== item.id)
      return reply(null, 204)
    }
    throw new Error(`Unexpected contract method ${method} ${path}`)
  }
  const fetchMock = vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
    try {
      return await handle(input, init)
    } catch (error) {
      if (!(error instanceof TypeError && error.message === 'Controlled offline fixture')) {
        contractViolations.push(error)
      }
      throw error
    }
  })
  vi.stubGlobal('fetch', fetchMock)
  return { state, fetchMock, mutations: () => state.calls.filter((call) => call.method !== 'GET') }
}
