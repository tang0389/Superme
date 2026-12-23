/** Credential and API connection contract. Unexpected calls fail. */
import { expect, vi } from 'vitest'
import { onboarding } from './contract-helpers'
import { failure, reply, type Recorded } from './mcp-fixture'

export type Credential = { id: string; name: string; created_at: string; updated_at: string }
export type Auth = { type: 'none' } | { type: 'bearer'; credential_id: string } | { type: 'header'; name: string; credential_id: string }
export type Endpoint = { name: string; gateway_name: string; method: string; path: string; description: string
  capability: string | null; input_schema: object | null; sample: object | null; enabled: boolean }
export type Connection = {
  id: string; type: 'api'; name: string; description: string; enabled: boolean
  capabilities: never[]; credential_ref: null; version: number
  status: 'unconfigured' | 'stopped' | 'ready' | 'failed'
  created_at: string; updated_at: string; base_url: string; auth: Auth; headers: Record<string, string>
  endpoints: Endpoint[]; tested: boolean; last_test_at: string | null; last_error: { code: string; message: string } | null
}
export const credentialsRoot = '/backend/api/v1/credentials'
export const connectionsRoot = '/backend/api/v1/api/connections'
export const credentialId = '5c0f2d7e-8a31-4b6c-9d2e-1f4a7b8c9d01'
const timestamp = '2026-10-27T12:00:00+00:00'
const token = /^[!#$%&'*+.^_`|~0-9A-Za-z-]+$/
const reserved = ['authorization', 'proxy-authorization', 'cookie', 'host', 'content-length', 'transfer-encoding']
const methods = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE']
const capabilities = [null, 'generate', 'decide', 'embed', 'rerank', 'search', 'other']
const isObject = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value)
const slug = (value: string, max: number) => value.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '').slice(0, max) || 'x'
export function credential(overrides: Partial<Credential> = {}): Credential {
  return { id: credentialId, name: 'Embedding key', created_at: timestamp, updated_at: timestamp, ...overrides }
}
export function endpoint(overrides: Partial<Endpoint> = {}): Endpoint {
  return { name: 'embed', gateway_name: 'embedding_embed', method: 'POST', path: '/embeddings', description: 'Text vectors',
    capability: 'embed', input_schema: null, sample: { input: 'hello' }, enabled: true, ...overrides }
}
export function dto(overrides: Partial<Connection> = {}): Connection {
  return { id: '9a7b6c5d-4e3f-4a2b-8c1d-0e9f8a7b6c02', type: 'api', name: 'Embedding service', description: '', enabled: false,
    capabilities: [], credential_ref: null, version: 1, status: 'unconfigured', created_at: timestamp, updated_at: timestamp,
    base_url: 'https://api.example.test/v1', auth: { type: 'bearer', credential_id: credentialId }, headers: {},
    endpoints: [endpoint()], tested: false, last_test_at: null, last_error: null, ...overrides }
}
let contractViolations: unknown[] = []
export function expectNoContractViolations() {
  expect(contractViolations, 'The UI must only send contract requests').toEqual([])
}
function validAuth(auth: unknown, credentials: Credential[]) {
  expect(isObject(auth)).toBe(true)
  const value = auth as Record<string, unknown>
  if (value.type === 'none') { expect(Object.keys(value)).toEqual(['type']); return }
  expect(Object.keys(value).sort()).toEqual(value.type === 'bearer' ? ['credential_id', 'type'] : ['credential_id', 'name', 'type'])
  expect(['bearer', 'header']).toContain(value.type)
  expect(credentials.some((item) => item.id === value.credential_id)).toBe(true)
  if (value.type === 'header') { expect(value.name).toMatch(token); expect(reserved).not.toContain(String(value.name).toLowerCase()) }
}
function validHeaders(headers: unknown) {
  expect(isObject(headers)).toBe(true)
  for (const [name, value] of Object.entries(headers as object)) {
    expect(name).toMatch(token); expect(reserved).not.toContain(name.toLowerCase()); expect(typeof value).toBe('string')
  }
}
function validEndpoints(connectionName: string, endpoints: unknown): Endpoint[] {
  expect(Array.isArray(endpoints)).toBe(true)
  const names = new Set<string>()
  return (endpoints as Record<string, unknown>[]).map((item) => {
    expect(Object.keys(item).sort()).toEqual(['capability', 'description', 'enabled', 'input_schema', 'method', 'name', 'path', 'sample'])
    expect(typeof item.name).toBe('string'); expect((item.name as string).trim()).not.toBe(''); expect(names.has(item.name as string)).toBe(false)
    names.add(item.name as string)
    expect(methods).toContain(item.method); expect(item.path).toMatch(/^\/[^\s?#]*$/); expect(typeof item.description).toBe('string')
    expect(capabilities).toContain(item.capability); expect(item.input_schema === null || isObject(item.input_schema)).toBe(true)
    expect(item.sample === null || isObject(item.sample)).toBe(true); expect(typeof item.enabled).toBe('boolean')
    return { ...(item as unknown as Omit<Endpoint, 'gateway_name'>), gateway_name: `${slug(connectionName, 24)}_${slug(item.name as string, 30)}` }
  })
}
export function mockApi(initial: { connections?: Connection[]; credentials?: Credential[] } = {}) {
  contractViolations = []
  const state = {
    connections: structuredClone(initial.connections ?? []), credentials: structuredClone(initial.credentials ?? []),
    calls: [] as Recorded[], listFailure: false, saveFailure: false, credentialFailure: false, testFailure: false, conflict: false,
  }
  let counter = 0
  const nextId = () => `d3a1c2f0-0000-4000-8000-${String(++counter).padStart(12, '0')}`
  function save(next: Connection) {
    state.connections = state.connections.map((item) => item.id === next.id ? next : item)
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
    if (path === '/backend/health' && method === 'GET') return reply({ status: 'ok', instance_id: 'p3-independent-ui' })
    if (method === 'GET' && ['/backend/api/v1/tools', '/backend/api/v1/mcp/servers', '/backend/api/v1/skills', '/backend/api/v1/memory/entries', '/backend/api/v1/clients'].includes(path)) return reply({ items: [] })
    if (path === '/backend/api/v1/onboarding' && method === 'GET') return reply(onboarding())
    if (path === credentialsRoot && method === 'GET') return reply({ items: state.credentials })
    if (path === credentialsRoot && method === 'POST') {
      expect(Object.keys(body ?? {}).sort()).toEqual(['name', 'secret'])
      expect(typeof body!.name).toBe('string'); expect((body!.name as string).trim().length).toBeGreaterThan(0); expect((body!.name as string).length).toBeLessThanOrEqual(80)
      expect(typeof body!.secret).toBe('string'); expect((body!.secret as string).length).toBeGreaterThan(0); expect(body!.secret).not.toContain('\0')
      if (state.credentialFailure) return failure(500, 'credential_store_unavailable', 'Credential store unavailable')
      const item = credential({ id: nextId(), name: body!.name as string })
      state.credentials.push(item)
      return reply(item, 201)
    }
    const credentialMatch = path.match(/^\/backend\/api\/v1\/credentials\/([^/]+)$/)
    if (credentialMatch) {
      const item = state.credentials.find((candidate) => candidate.id === credentialMatch[1])
      if (!item) return failure(404, 'not_found', 'Credential not found')
      if (method === 'DELETE') {
        expect(body).toBeNull()
        if (state.connections.some((connection) => connection.auth.type !== 'none' && connection.auth.credential_id === item.id)) return failure(409, 'credential_in_use', 'Credential in use')
        state.credentials = state.credentials.filter((candidate) => candidate.id !== item.id)
        return reply(null, 204)
      }
      throw new Error(`Unexpected contract method ${method} ${path}`)
    }
    if (path === connectionsRoot && method === 'GET') {
      return state.listFailure ? failure(503, 'not_ready', 'Backend not ready') : reply({ items: state.connections })
    }
    if (path === connectionsRoot && method === 'POST') {
      expect(Object.keys(body ?? {}).every((key) => ['name', 'description', 'base_url', 'auth', 'headers', 'endpoints'].includes(key))).toBe(true)
      expect(typeof body!.name).toBe('string'); expect((body!.name as string).trim()).not.toBe(''); expect(body!.base_url).toMatch(/^https?:\/\/\S+$/)
      validAuth(body!.auth, state.credentials)
      if ('headers' in body!) validHeaders(body!.headers)
      const endpoints = 'endpoints' in body! ? validEndpoints(body!.name as string, body!.endpoints) : []
      if (state.saveFailure) return failure(422, 'validation_error', 'Invalid connection')
      const item = dto({ id: nextId(), name: body!.name as string, description: body!.description as string ?? '', base_url: body!.base_url as string,
        auth: body!.auth as Auth, headers: body!.headers as Record<string, string> ?? {}, endpoints })
      state.connections.push(item)
      return reply(item, 201)
    }
    const match = path.match(/^\/backend\/api\/v1\/api\/connections\/([^/]+)(?:\/(test|enabled))?$/)
    if (!match) throw new Error(`Unexpected contract request ${method} ${path}`)
    const item = state.connections.find((candidate) => candidate.id === match[1])
    if (!item) return failure(404, 'not_found', 'Connection not found')
    if (method === 'GET' && !match[2]) return reply(item)
    const expected = method === 'DELETE' ? Number(url.searchParams.get('expected_version')) : body?.expected_version
    expect(Number.isInteger(expected)).toBe(true)
    if (state.conflict) {
      state.conflict = false
      save({ ...item, version: item.version + 1 })
      return failure(409, 'version_conflict', 'Resource was modified')
    }
    if (expected !== item.version) return failure(409, 'version_conflict', 'Resource was modified')
    if (method === 'POST' && match[2] === 'test') {
      expect(Object.keys(body!).sort()).toEqual(['endpoint', 'expected_version'])
      const target = item.endpoints.find((candidate) => candidate.name === body!.endpoint)
      expect(target).toBeDefined()
      if (!target!.sample) return failure(422, 'validation_error', 'The endpoint has no sample')
      if (state.testFailure) {
        const message = 'upstream returned HTTP 401 for request trace-9f8e7d6c'
        save({ ...item, version: item.version + 1, last_error: { code: 'upstream_status', message }, status: item.tested ? item.status : 'failed' })
        return failure(502, 'upstream_status', message)
      }
      return save({ ...item, version: item.version + 1, tested: true, status: item.enabled ? 'ready' : 'stopped', last_test_at: timestamp, last_error: null })
    }
    if (method === 'PUT' && match[2] === 'enabled') {
      expect(Object.keys(body!).sort()).toEqual(['enabled', 'expected_version'])
      expect(typeof body!.enabled).toBe('boolean')
      if (body!.enabled && (!item.tested || !item.endpoints.some((candidate) => candidate.enabled))) return failure(409, 'api_not_tested', 'Test an endpoint first')
      return save({ ...item, version: item.version + 1, enabled: body!.enabled as boolean, status: body!.enabled ? 'ready' : 'stopped' })
    }
    if (method === 'PATCH' && !match[2]) {
      expect(Object.keys(body!).every((key) => ['expected_version', 'name', 'description', 'base_url', 'auth', 'headers', 'endpoints', 'keep_secrets'].includes(key))).toBe(true)
      expect(Object.keys(body!).length).toBeGreaterThan(1)
      if ('auth' in body!) validAuth(body!.auth, state.credentials)
      if ('headers' in body!) validHeaders(body!.headers)
      const endpoints = 'endpoints' in body! ? validEndpoints(body!.name as string ?? item.name, body!.endpoints) : item.endpoints
      const reset = ['base_url', 'auth', 'headers'].some((key) => key in body!)
      return save({ ...item, name: body!.name as string ?? item.name, description: body!.description as string ?? item.description,
        base_url: body!.base_url as string ?? item.base_url, auth: body!.auth as Auth ?? item.auth, headers: body!.headers as Record<string, string> ?? item.headers,
        endpoints, version: item.version + 1, enabled: item.enabled && !reset && endpoints.some((candidate) => candidate.enabled),
        ...(reset ? { tested: false, status: 'unconfigured' as const, last_error: null } : {}) })
    }
    if (method === 'DELETE' && !match[2]) {
      state.connections = state.connections.filter((candidate) => candidate.id !== item.id)
      return reply(null, 204)
    }
    throw new Error(`Unexpected contract method ${method} ${path}`)
  }
  const fetchMock = vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
    try {
      return await handle(input, init)
    } catch (error) {
      contractViolations.push(error)
      throw error
    }
  })
  vi.stubGlobal('fetch', fetchMock)
  return { state, fetchMock, mutations: () => state.calls.filter((call) => call.method !== 'GET') }
}
