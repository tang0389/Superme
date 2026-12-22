/** Frozen P7 client / onboarding contract (docs/P7_TASK_CONTRACT.md §2, §3). Unexpected calls fail. */
import { expect, vi } from 'vitest'
import { onboarding } from './contract-helpers'
import { failure, reply, type Recorded } from './p2a-mcp-fixture'

export type Client = { name: string; version: string | null; first_seen: string; last_seen: string; calls: number; enabled: boolean; online: boolean; pending: boolean }
export const clientsRoot = '/backend/api/v1/clients'
export const onboardingRoot = '/backend/api/v1/onboarding'
const SENTINEL = 'trace-7a8b9c0d'
const unauthorized = () => failure(401, 'unauthorized', `Access token is required. ${SENTINEL}`)
export function dto(overrides: Partial<Client> = {}): Client {
  return { name: 'Claude Code', version: '2.1.0', first_seen: '2026-10-28T08:00:00+00:00', last_seen: '2026-10-28T09:30:00+00:00', calls: 12, enabled: true, online: true, pending: false, ...overrides }
}
let contractViolations: unknown[] = []
export function expectNoContractViolations() {
  expect(contractViolations, 'The UI must only send frozen contract requests').toEqual([])
}
export function expectNoServerText() {
  expect(document.body.textContent, 'backend refusal messages are never rendered').not.toContain(SENTINEL)
}
export function mockClients(initial: { clients?: Client[]; skills?: string[] } = {}) {
  contractViolations = []
  const state = { clients: structuredClone(initial.clients ?? []), skills: initial.skills ?? [], calls: [] as Recorded[], listFailure: false, writeFailure: false, unauthorized: false }
  const handle: typeof fetch = async (input, init) => {
    const request = typeof input === 'object' && 'url' in input ? input : undefined
    const url = new URL(request?.url ?? String(input), window.location.href)
    expect(url.origin).toBe(window.location.origin)
    const method = (init?.method ?? request?.method ?? 'GET').toUpperCase()
    const rawBody = init?.body ?? (request ? await request.clone().text() : null)
    const body = rawBody ? JSON.parse(String(rawBody)) as Record<string, unknown> : null
    const path = url.pathname
    if (path === '/backend/api/v1/icons') return new Response(null, { status: 404 })  // v0.30.1: resource icons come from the image cache
    if (path === '/backend/api/v1/resource-order') return new Response(JSON.stringify({ lists: {} }), { status: 200, headers: { 'Content-Type': 'application/json' } })  // v0.30.2: the page's display order
    state.calls.push({ method, path, body })
    if (path === '/backend/health' && method === 'GET') return reply({ status: 'ok', instance_id: 'p7-independent-ui' })
    // The MCP, API, credential, Skills and memory lists are real read-only lists elsewhere; they stay empty here.
    if (method === 'GET' && ['/backend/api/v1/tools', '/backend/api/v1/mcp/servers', '/backend/api/v1/api/connections', '/backend/api/v1/credentials', '/backend/api/v1/skills', '/backend/api/v1/memory/entries'].includes(path)) return reply({ items: [] })
    // P8b §4: the three archives are fetched with the token and saved as a Blob (401 like the list); the onboarding document stays readable so the buttons render.
    if (path.startsWith(`${onboardingRoot}/`)) {
      if (method !== 'GET' || !['claude-desktop.mcpb', 'chatgpt-plugin.zip', 'skills.zip'].includes(path.slice(onboardingRoot.length + 1))) throw new Error(`Unexpected export request ${method} ${path}`)
      return state.unauthorized ? unauthorized() : { ok: true, status: 200, blob: async () => new Blob(['archive']) } as Response
    }
    if (path === onboardingRoot && method === 'GET') return reply(onboarding(state.skills))
    if (path === clientsRoot && method === 'GET') {
      expect(url.search).toBe('')
      return state.unauthorized ? unauthorized() : state.listFailure ? failure(503, 'not_ready', `后台暂不可用 ${SENTINEL}`) : reply({ items: [...state.clients].sort((a, b) => b.last_seen.localeCompare(a.last_seen)) })
    }
    const match = path.match(/^\/backend\/api\/v1\/clients\/([^/]+)(\/enabled)?$/)
    if (!match) throw new Error(`Unexpected contract request ${method} ${path}`)
    // §2: the self-reported name travels URL-encoded in the path, spelled exactly as encodeURIComponent would.
    const name = decodeURIComponent(match[1])
    expect(encodeURIComponent(name)).toBe(match[1])
    const item = state.clients.find((candidate) => candidate.name === name)
    if (!item) return failure(404, 'not_found', `客户端不存在 ${SENTINEL}`)
    if (method === 'PUT' && match[2]) {
      expect(Object.keys(body ?? {})).toEqual(['enabled'])
      expect(typeof body!.enabled).toBe('boolean')
      if (state.writeFailure) { state.writeFailure = false; return failure(500, 'internal_error', `内部错误 ${SENTINEL}`) }
      const next = { ...item, enabled: body!.enabled as boolean, pending: false }
      state.clients = state.clients.map((candidate) => candidate.name === name ? next : candidate)
      return reply(next)
    }
    if (method === 'DELETE' && !match[2]) {
      expect(body).toBeNull()
      expect(url.search).toBe('')
      state.clients = state.clients.filter((candidate) => candidate.name !== name)
      return reply(null, 204)
    }
    throw new Error(`Unexpected contract method ${method} ${path}`)
  }
  const fetchMock = vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
    try { return await handle(input, init) } catch (error) { contractViolations.push(error); throw error }
  })
  vi.stubGlobal('fetch', fetchMock)
  return { state, fetchMock, mutations: () => state.calls.filter((call) => call.method !== 'GET'), exports: () => state.calls.filter((call) => call.path.startsWith(`${onboardingRoot}/`)) }
}
