/** Memory page fixture: entries with details and topics, the topics API with versions and
 * the citation check, and a Retrieval DTO without the graph layer. Every request outside that interface is recorded as a violation. */
import { expect, vi } from 'vitest'
import { onboarding } from './contract-helpers'
import { failure, reply } from './mcp-fixture'

export const root = '/backend/api/v1/memory'
const stamp = (n: number) => `2026-11-12T09:00:${String(n).padStart(2, '0')}+00:00`
export const ranking = { keyword_weight: 1.0, semantic_weight: 0.6, min_similarity: 0.1, duplicate_threshold: 0.57, recency_weight: 0.3, half_life_days: 90, top_k: 5 }
export type Detail = Record<string, unknown> & { kind: 'version' | 'number' | 'identifier' }
export type Entry = Record<string, unknown> & { id: string; title: string; version: number; superseded: boolean; suppressed: boolean; details: Detail[] }
export type Topic = { id: string; title: string; description: string; summary: string; version: number; updated_by: string; updated_at: string; refs: string[] }
export const id = (n: number) => `5e4d3c2b-0000-4000-8000-${String(n).padStart(12, '0')}`
export function entry(n: number, title: string, overrides: Partial<Entry> = {}): Entry {
  return { id: id(n), title, approach: 'Open the store from one process.', outcome: 'No lock errors.', scope: 'superme', verified: false, tags: [],
    source_client: 'codex', pinned: false, suppressed: false, content_hash: `hash-${n}`, version: 1, created_at: stamp(n), updated_at: stamp(n), superseded: false,
    superseded_reason: '', superseded_by: null, updated_by: 'codex', use_count: 0, last_used_at: null, details: [], ...overrides }
}
export function topic(n: number, title: string, overrides: Partial<Topic> = {}): Topic {
  return { id: `7a6b5c4d-0000-4000-8000-${String(n).padStart(12, '0')}`, title, description: `${title} notes.`, summary: '', version: 1, updated_by: 'codex',
    updated_at: stamp(30 + n), refs: [], ...overrides }
}
const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi
export type Call = { method: string; path: string; query: Record<string, string>; body: Record<string, unknown> | null }
export function mockMemory(initial: { entries: Entry[]; topics?: Topic[] }) {
  const state = { entries: structuredClone(initial.entries), topics: structuredClone(initial.topics ?? []), calls: [] as Call[], violations: [] as string[], conflicts: false,
    ranking: { ...ranking }, retrievalVersion: 1 }
  const live = (topicItem: Topic) => topicItem.refs.filter((ref) => state.entries.some((item) => item.id === ref))
  const head = (topicItem: Topic) => ({ id: topicItem.id, title: topicItem.title, description: topicItem.description, version: topicItem.version,
    updated_by: topicItem.updated_by, updated_at: topicItem.updated_at,
    entries: live(topicItem).filter((ref) => !state.entries.find((item) => item.id === ref)!.suppressed).length })
  const filed = (key: string) => state.topics.some((topicItem) => topicItem.refs.includes(key))
  const full = (item: Entry) => ({ ...item, topics: state.topics.filter((topicItem) => topicItem.refs.includes(item.id)).map(({ id: key, title }) => ({ id: key, title })) })
  const retrieval = () => ({ version: state.retrievalVersion, endpoints: [], keyword: { enabled: true },
    semantic: { enabled: false, embedding: null, rerank: null, dimension: null, indexed: 0, pending: 0, failed: 0, last_error: null }, ranking: state.ranking })
  const refuse = (call: Call) => { state.violations.push(`${call.method} ${call.path} ${JSON.stringify(call.body ?? call.query)}`); return failure(400, 'unexpected', 'Not in the interface') }
  vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
    const url = new URL(String(input), window.location.href)
    const method = (init?.method ?? 'GET').toUpperCase(), path = url.pathname, query = Object.fromEntries(url.searchParams)
    const body = init?.body ? JSON.parse(String(init.body)) as Record<string, unknown> : null
    const call = { method, path, query, body }
    state.calls.push(call)
    if (path === '/backend/health') return reply({ status: 'ok', instance_id: 'p18-independent-ui' })
    if (path === '/backend/api/v1/onboarding') return reply(onboarding())
    if (method === 'GET' && !path.startsWith(root)) return reply({ items: [] })
    if (path === `${root}/retrieval`) return method === 'GET' ? reply(retrieval()) : refuse(call)
    if (path === `${root}/retrieval/ranking` && method === 'PUT') {
      const { expected_version: version, ...fields } = body ?? {}
      if (version !== state.retrievalVersion || Object.keys(fields).sort().join() !== Object.keys(ranking).sort().join()) return refuse(call)
      state.ranking = fields as typeof ranking
      state.retrievalVersion += 1
      return reply(retrieval())
    }
    if (path === `${root}/entries` && method === 'GET') {
      if (!Object.keys(query).every((key) => ['q', 'scope', 'tag', 'suppressed', 'superseded', 'unfiled', 'limit'].includes(key))) return refuse(call)
      const items = state.entries.filter((item) => query.suppressed === 'true' ? item.suppressed : !item.suppressed && item.superseded === (query.superseded === 'true'))
        .filter((item) => query.unfiled !== 'true' || !filed(item.id))
      return reply({ items })
    }
    const found = path.match(/^\/backend\/api\/v1\/memory\/entries\/([^/]+)(\/history)?$/)
    const item = state.entries.find((candidate) => candidate.id === found?.[1])
    if (item && method === 'GET') return reply(found![2] ? { items: [] } : full(item))
    if (item && method === 'PATCH') {
      if (body?.expected_version !== item.version) return refuse(call)
      const { expected_version: _version, ...fields } = body
      const next = { ...item, ...fields, version: item.version + 1, updated_by: 'user' } as Entry
      state.entries = state.entries.map((candidate) => candidate.id === item.id ? next : candidate)
      return reply(full(next))
    }
    if (path === `${root}/topics` && method === 'GET') {
      const items = state.topics.map(head).sort((a, b) => b.entries - a.entries || a.title.localeCompare(b.title))
      return reply({ items, unfiled: state.entries.filter((candidate) => !candidate.suppressed && !candidate.superseded && !filed(candidate.id)).length })
    }
    if (path === `${root}/topics` && method === 'POST') {
      if (!body || typeof body.title !== 'string' || typeof body.description !== 'string' || !body.title || !body.description) return refuse(call)
      const made = topic(state.topics.length + 50, body.title, { description: body.description, summary: String(body.summary ?? ''), updated_by: 'user' })
      state.topics.push(made)
      return reply(head(made), 201)
    }
    const match = path.match(/^\/backend\/api\/v1\/memory\/topics\/([^/]+)$/)
    const current = state.topics.find((candidate) => candidate.id === match?.[1])
    if (!current) return match && method === 'GET' ? failure(404, 'not_found', 'Topic was not found.') : refuse(call)  // a deleted topic read again
    const page = () => {
      const rows = live(current).map((ref) => state.entries.find((candidate) => candidate.id === ref)!)
        .map(({ id: key, title, scope, verified, pinned, superseded, suppressed, updated_at }) => ({ id: key, title, scope, verified, pinned, superseded, suppressed, updated_at }))
      return reply({ ...head(current), summary: current.summary, entries: rows })
    }
    if (method === 'GET') return page()
    const version = method === 'DELETE' ? Number(query.expected_version) : body?.expected_version
    if (version !== current.version) return state.conflicts ? failure(409, 'version_conflict', 'Resource was modified') : refuse(call)
    if (method === 'DELETE') {
      state.topics = state.topics.filter((candidate) => candidate !== current)
      return reply(null, 204)
    }
    if (method !== 'PATCH' || !body) return refuse(call)
    const refs = [...new Set([...live(current), ...((body.add as string[]) ?? [])])].filter((ref) => !((body.remove as string[]) ?? []).includes(ref))
    const summary = typeof body.summary === 'string' ? body.summary : current.summary
    const missing = [...new Set(summary.match(UUID) ?? [])].filter((ref) => !refs.includes(ref))
    if (missing.length) return failure(422, 'topic_citation', `The summary cites entries this topic does not reference: ${missing.join(', ')}.`)
    Object.assign(current, { title: body.title ?? current.title, description: body.description ?? current.description, summary, refs, version: current.version + 1,
      updated_by: 'user' })
    return page()  // as the backend answers: the whole topic
  }))
  return { state, writes: () => state.calls.filter((call) => call.method !== 'GET'), lists: () => state.calls.filter((call) => call.method === 'GET' && call.path === `${root}/entries`) }
}
export const expectClean = (state: { violations: string[] }) => expect(state.violations, 'The UI must only send contract requests').toEqual([])
