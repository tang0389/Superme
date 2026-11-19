/** Frozen P5 memory contract (docs/P5_TASK_CONTRACT.md §2, §4). Unexpected calls fail. */
import { expect, vi } from 'vitest'
import { onboarding } from './contract-helpers'
import { failure, reply, type Recorded } from './p2a-mcp-fixture'

export type Entry = {
  id: string; title: string; approach: string; outcome: string; scope: string; verified: boolean; tags: string[]
  source_client: string | null; pinned: boolean; suppressed: boolean; content_hash: string; version: number
  created_at: string; updated_at: string
}
export type Call = Recorded & { query: Record<string, string> }
export const memoryRoot = '/backend/api/v1/memory/entries'
const SENTINEL = 'trace-5e6f7a8b'
const limits: Record<string, [number, number]> = { title: [1, 120], approach: [1, 4000], outcome: [0, 4000], scope: [1, 200] }
const fields = ['title', 'approach', 'outcome', 'scope', 'tags', 'verified']
let clock = 0
const tick = () => new Date(Date.UTC(2026, 9, 27, 12, 0, ++clock)).toISOString()
// A readable stand-in for sha256 over the §2 normalisation: lower-cased, whitespace-folded title|approach|outcome|scope.
const hash = (entry: Pick<Entry, 'title' | 'approach' | 'outcome' | 'scope'>) => `sha256:${[entry.title, entry.approach, entry.outcome, entry.scope].map((text) => text.toLowerCase().replace(/\s+/g, ' ').trim()).join('|')}`
export function dto(overrides: Partial<Entry> = {}): Entry {
  const base = { id: '3c2b1a09-8f7e-4d6c-b5a4-392817160501', title: '先写验收条件', approach: '开始新功能前先明确范围与验收条件，再动手实现。', outcome: '返工明显减少。',
    scope: 'Superme', verified: true, tags: ['流程'], source_client: 'user', pinned: false, suppressed: false, version: 1,
    created_at: '2026-10-27T11:00:00.000Z', updated_at: '2026-10-27T11:00:00.000Z', ...overrides }
  return { ...base, content_hash: overrides.content_hash ?? hash(base) }
}
let contractViolations: unknown[] = []
export function expectNoContractViolations() {
  expect(contractViolations, 'The UI must only send frozen contract requests').toEqual([])
}
export function expectNoServerText() {
  expect(document.body.textContent, 'backend refusal messages are never rendered').not.toContain(SENTINEL)
}
// §2 and §4: only the listed keys, text fields are NUL-free strings trimmed within the frozen lengths, tags ≤10 × 1–32 deduplicated in order. null means 422.
function normalise(body: Record<string, unknown>, keys: string[]): Partial<Entry> | null {
  if (!Object.keys(body).every((key) => keys.includes(key))) return null
  const out: Record<string, unknown> = {}
  for (const [key, [min, max]] of Object.entries(limits)) {
    if (!(key in body)) continue
    const value = body[key]
    if (typeof value !== 'string' || value.includes('\0') || value.trim().length < min || value.trim().length > max) return null
    out[key] = value.trim()
  }
  if ('tags' in body) {
    const tags = body.tags
    if (!Array.isArray(tags) || tags.length > 10 || !tags.every((tag) => typeof tag === 'string' && tag.trim().length >= 1 && tag.trim().length <= 32)) return null
    out.tags = [...new Set((tags as string[]).map((tag) => tag.trim()))]
  }
  for (const flag of ['verified', 'pinned', 'suppressed']) {
    if (flag in body) { if (typeof body[flag] !== 'boolean') return null; out[flag] = body[flag] }
  }
  return out as Partial<Entry>
}
export function mockMemory(initial: { entries?: Entry[] } = {}) {
  contractViolations = []
  clock = 0
  const state = { entries: structuredClone(initial.entries ?? []), calls: [] as Call[], listFailure: false, conflict: false, exists: false }
  let counter = 0
  const nextId = () => `5e4d3c2b-0000-4000-8000-${String(++counter).padStart(12, '0')}`
  // A refusal carries only its code; the message is a sentinel the UI must never render, and no field is echoed.
  const refuse = (status: number, code: string) => failure(status, code, `refused ${SENTINEL} ${code}`)
  const text = (entry: Entry) => [entry.title, entry.approach, entry.outcome, entry.scope, ...entry.tags].join(' ').toLowerCase()
  const collides = (candidate: Pick<Entry, 'title' | 'approach' | 'outcome' | 'scope'>, except?: string) => state.entries.some((entry) => entry.id !== except && entry.content_hash === hash(candidate))
  function save(next: Entry) {
    state.entries = state.entries.map((item) => item.id === next.id ? next : item)
    return reply(next)
  }
  const handle: typeof fetch = async (input, init) => {
    const request = typeof input === 'object' && 'url' in input ? input : undefined
    const url = new URL(request?.url ?? String(input), window.location.href)
    expect(url.origin).toBe(window.location.origin)
    const method = (init?.method ?? request?.method ?? 'GET').toUpperCase()
    const rawBody = init?.body ?? (request ? await request.clone().text() : null)
    const body = rawBody ? JSON.parse(String(rawBody)) as Record<string, unknown> : null
    const path = url.pathname, query = Object.fromEntries(url.searchParams)
    if (path === '/backend/api/v1/icons') return new Response(null, { status: 404 })  // v0.30.1: resource icons come from the image cache
    if (path === '/backend/api/v1/resource-order') return new Response(JSON.stringify({ lists: {} }), { status: 200, headers: { 'Content-Type': 'application/json' } })  // v0.30.2: the page's display order
    state.calls.push({ method, path, query, body })
    if (path === '/backend/health' && method === 'GET') return reply({ status: 'ok', instance_id: 'p5-independent-ui' })
    // The MCP, API, Skills, credential and client groups are real read-only lists elsewhere; they stay empty here.
    if (method === 'GET' && ['/backend/api/v1/tools', '/backend/api/v1/mcp/servers', '/backend/api/v1/api/connections', '/backend/api/v1/credentials', '/backend/api/v1/skills', '/backend/api/v1/clients'].includes(path)) return reply({ items: [] })
    if (path === '/backend/api/v1/onboarding' && method === 'GET') return reply(onboarding())
    if (path === memoryRoot && method === 'GET') {
      expect(Object.keys(query).every((key) => ['q', 'scope', 'tag', 'suppressed', 'limit'].includes(key))).toBe(true)
      if ('suppressed' in query) expect(['true', 'false']).toContain(query.suppressed)
      const limit = Number(query.limit ?? 50)
      expect(Number.isInteger(limit) && limit >= 1 && limit <= 200).toBe(true)
      if (state.listFailure) return failure(503, 'not_ready', '后台暂不可用')
      // Substring AND matching stands in for the FTS5 query; bm25 order is not modelled, so q keeps the updated_at order.
      const words = (query.q ?? '').toLowerCase().split(/\s+/).filter(Boolean)
      const items = state.entries.filter((entry) => entry.suppressed === (query.suppressed === 'true') && (!query.scope || entry.scope === query.scope) && (!query.tag || entry.tags.includes(query.tag)) && words.every((word) => text(entry).includes(word)))
      return reply({ items: [...items].sort((a, b) => b.updated_at.localeCompare(a.updated_at)).slice(0, limit) })
    }
    if (path === memoryRoot && method === 'POST') {
      const value = normalise(body ?? {}, fields)
      if (!value || !value.title || !value.approach || !value.scope) return refuse(422, 'validation_error')
      const candidate = { title: value.title, approach: value.approach, outcome: value.outcome ?? '', scope: value.scope }
      if (state.exists || collides(candidate)) { state.exists = false; return refuse(409, 'memory_exists') }
      const stamp = tick()
      const item = dto({ id: nextId(), ...candidate, tags: value.tags ?? [], verified: value.verified ?? false, source_client: 'user', pinned: false, suppressed: false, version: 1, created_at: stamp, updated_at: stamp })
      state.entries.push(item)
      return reply(item, 201)
    }
    const match = path.match(/^\/backend\/api\/v1\/memory\/entries\/([^/]+)$/)
    if (!match) throw new Error(`Unexpected contract request ${method} ${path}`)
    const item = state.entries.find((candidate) => candidate.id === match[1])
    if (!item) return failure(404, 'not_found', '记忆不存在')
    if (method === 'GET') return reply(item)
    const expected = method === 'DELETE' ? Number(query.expected_version) : body?.expected_version
    expect(Number.isInteger(expected)).toBe(true)
    if (state.conflict) {
      state.conflict = false
      save({ ...item, version: item.version + 1 })
      return failure(409, 'version_conflict', 'Resource was modified')
    }
    if (expected !== item.version) return failure(409, 'version_conflict', 'Resource was modified')
    if (method === 'PATCH') {
      const value = normalise(body!, ['expected_version', ...fields, 'pinned', 'suppressed'])
      if (!value || Object.keys(body!).length < 2) return refuse(422, 'validation_error')
      const next: Entry = { ...item, ...value, version: item.version + 1, updated_at: tick() }
      next.content_hash = hash(next)
      if (state.exists || collides(next, item.id)) { state.exists = false; return refuse(409, 'memory_exists') }
      return save(next)
    }
    if (method === 'DELETE') {
      expect(body).toBeNull()
      expect(Object.keys(query)).toEqual(['expected_version'])
      state.entries = state.entries.filter((candidate) => candidate.id !== item.id)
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
  return { state, fetchMock, mutations: () => state.calls.filter((call) => call.method !== 'GET'), lists: () => state.calls.filter((call) => call.method === 'GET' && call.path === memoryRoot) }
}
