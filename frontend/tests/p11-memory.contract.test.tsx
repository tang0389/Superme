import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import { onboarding } from './contract-helpers'
import { failure, reply } from './p2a-mcp-fixture'

// P11 contract §3 (Retrieval window) and §5 (Memory page), shapes from docs/reports/P11_INTERFACES.md. Every other page read answers an
// empty list; a refusal carries a sentinel message the UI must never render; any request outside the frozen interface is recorded.
const root = '/backend/api/v1/memory'
const SENTINEL = 'server-text-7f3e'
const stamp = '2026-11-06T09:00:00+00:00'
const ranking = { keyword_weight: 1.0, semantic_weight: 0.6, graph_weight: 0.3, min_similarity: 0.35, max_depth: 2, entity_threshold: 0.75, duplicate_threshold: 0.85,
  recency_weight: 0.3, half_life_days: 90, top_k: 5 }
const CF = '4b1d6c0e-0000-4000-8000-0000000000c1'
const endpoints = [
  { resource_id: CF, connection: 'Cloudflare', endpoint: 'qwen3', capability: 'embed', label: 'Cloudflare · qwen3' },
  { resource_id: CF, connection: 'Cloudflare', endpoint: 'bge', capability: 'rerank', label: 'Cloudflare · bge' },
  { resource_id: CF, connection: 'Cloudflare', endpoint: 'llama', capability: 'generate', label: 'Cloudflare · llama' }]
type Layer = Record<string, unknown> & { enabled: boolean }
function retrievalDto(overrides: { endpoints?: unknown[]; semantic?: Partial<Layer>; graph?: Partial<Layer>; version?: number } = {}) {
  return { version: overrides.version ?? 1, endpoints: overrides.endpoints ?? [], keyword: { enabled: true },
    semantic: { enabled: false, embedding: null, rerank: null, dimension: null, indexed: 0, pending: 0, failed: 0, last_error: null, ...overrides.semantic },
    graph: { enabled: false, model: null, query_keywords: false, indexed: 0, pending: 0, failed: 0, entities: 0, relationships: 0, last_error: null, ...overrides.graph },
    ranking: { ...ranking } }
}
type Entry = Record<string, unknown> & { id: string; title: string; version: number; superseded: boolean; suppressed: boolean }
function entry(overrides: Partial<Entry> & { id: string; title: string }): Entry {
  return { approach: 'Open the store from one process.', outcome: 'No lock errors.', scope: 'superme', verified: false, tags: [], source_client: 'codex',
    pinned: false, suppressed: false, content_hash: `hash-${overrides.id}`, version: 1, created_at: stamp, updated_at: stamp, superseded: false,
    superseded_reason: '', superseded_by: null, updated_by: 'codex', use_count: 0, last_used_at: null, ...overrides }
}
function mockBackend(initial: { entries?: Entry[]; retrieval?: ReturnType<typeof retrievalDto> } = {}) {
  const state = { entries: structuredClone(initial.entries ?? []), retrieval: structuredClone(initial.retrieval ?? retrievalDto()), refuse: null as string | null,
    writes: [] as Array<{ method: string; path: string; body: unknown }>, lists: [] as Array<Record<string, string>>, violations: [] as string[] }
  vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
    const request = typeof input === 'object' && 'url' in input ? input : undefined
    const url = new URL(request?.url ?? String(input), window.location.href)
    const method = (init?.method ?? request?.method ?? 'GET').toUpperCase()
    const body = init?.body ? JSON.parse(String(init.body)) as Record<string, unknown> : null
    const path = url.pathname, query = Object.fromEntries(url.searchParams)
    if (path === '/backend/health') return reply({ status: 'ok', instance_id: 'p11-independent-ui' })
    if (path === '/backend/api/v1/onboarding') return reply(onboarding())
    if (method === 'GET' && !path.startsWith(root)) return reply({ items: [] })
    if (method === 'GET' && path === `${root}/retrieval`) return reply(state.retrieval)
    if (method === 'GET' && path === `${root}/entries`) {
      state.lists.push(query)
      if (!Object.keys(query).every((key) => ['q', 'scope', 'tag', 'suppressed', 'superseded', 'limit'].includes(key))) state.violations.push(`GET ${url.search}`)
      const items = query.suppressed === 'true' ? state.entries.filter((item) => item.suppressed)
        : state.entries.filter((item) => !item.suppressed && item.superseded === (query.superseded === 'true'))
      return reply({ items })
    }
    const found = path.match(/^\/backend\/api\/v1\/memory\/entries\/([^/]+)(\/history)?$/)
    const item = state.entries.find((candidate) => candidate.id === found?.[1])
    if (method === 'GET' && item && found?.[2]) return reply({ items: (item.history as unknown[]) ?? [] })
    if (method === 'GET' && item) return reply({ entities: [], relationships: [], ...item })
    state.writes.push({ method, path, body: method === 'DELETE' ? query : body })
    const version = Number(method === 'DELETE' ? query.expected_version : body?.expected_version)
    if (state.refuse) { const code = state.refuse; state.refuse = null; return failure(code === 'memory_endpoint_failed' ? 502 : 422, code, `refused ${SENTINEL}`) }
    if (method === 'PATCH' && item && version === item.version) {
      const next = { ...item, ...body, expected_version: undefined, version: item.version + 1, updated_by: 'user', updated_at: stamp } as Entry
      if (body?.superseded === false) Object.assign(next, { superseded_reason: '', superseded_by: null })
      state.entries = state.entries.map((candidate) => candidate.id === item.id ? next : candidate)
      return reply(next)
    }
    const layer = path.match(/^\/backend\/api\/v1\/memory\/retrieval\/(semantic|graph|ranking)(\/reindex)?$/)
    if (!layer || version !== state.retrieval.version) { state.violations.push(`${method} ${path}`); return failure(409, 'version_conflict', `refused ${SENTINEL}`) }
    const next = structuredClone(state.retrieval)
    next.version += 1
    const pick = (value: unknown) => value ? { ...(value as object), label: endpoints.find((e) => e.endpoint === (value as { endpoint: string }).endpoint)?.label } : null
    if (layer[1] === 'ranking' && method === 'PUT') next.ranking = Object.fromEntries(Object.keys(ranking).map((key) => [key, body![key]])) as typeof ranking
    else if (layer[2] && method === 'POST') Object.assign(next[layer[1] as 'semantic'], { pending: 3, indexed: 0 })
    else if (layer[1] === 'semantic' && method === 'PUT') Object.assign(next.semantic, { enabled: true, embedding: pick(body!.embedding), rerank: pick(body!.rerank), dimension: 1024, pending: 3 })
    else if (layer[1] === 'graph' && method === 'PUT') Object.assign(next.graph, { enabled: true, model: pick(body!.model), query_keywords: Boolean(body!.query_keywords), pending: 3 })
    else { state.violations.push(`${method} ${path}`); return failure(405, 'method_not_allowed', `refused ${SENTINEL}`) }
    state.retrieval = next
    return reply(next)
  }))
  return state
}
const user = () => userEvent.setup()
async function openRetrieval(actor: ReturnType<typeof user>) {
  await actor.click(await screen.findByRole('button', { name: /^Retrieval$/ }))
  return within(await screen.findByRole('dialog', { name: /Retrieval/ }))
}
const toggle = (dialog: ReturnType<typeof within>, name: RegExp) => dialog.getByRole('switch', { name })
beforeEach(() => window.history.replaceState({}, '', '/memory'))

describe('P11 Retrieval window and Memory page with a strict /api/v1/memory fixture', () => {
  it('keeps Keyword search always on, describes the optional layers, and cannot turn one on before an API is registered', async () => {
    const state = mockBackend()
    const actor = user()
    render(<App />)
    const dialog = await openRetrieval(actor)
    const keyword = within(dialog.getByRole('region', { name: 'Keyword search' }))
    expect(keyword.getByText('Always on')).toBeVisible()  // always on: shown as such, with nothing to switch off
    expect(dialog.queryByRole('switch', { name: /Keyword search/ })).not.toBeInTheDocument()
    expect(dialog.getByText('Search by meaning.')).toBeVisible()
    expect(dialog.getByText('Entities and relationships, extracted by an LLM.')).toBeVisible()
    expect(await dialog.findByText('Register an API first.')).toBeVisible()
    for (const name of [/Semantic search/, /Knowledge graph/]) {
      expect(toggle(dialog, name)).toHaveAttribute('aria-checked', 'false')
      expect(toggle(dialog, name)).toBeDisabled()  // no endpoint to choose: the layer cannot turn on
    }
    expect(state.writes).toEqual([])
    expect(state.violations).toEqual([])
  })

  it('turns Semantic search on with the picked Embedding model only after the test passes, shows the counts, and reindexes', async () => {
    const state = mockBackend({ retrieval: retrievalDto({ endpoints }) })
    state.refuse = 'memory_endpoint_format'
    const actor = user()
    render(<App />)
    const dialog = await openRetrieval(actor)
    await actor.click(toggle(dialog, /Semantic search/))  // opens the layer's own configuration first
    const config = within(await screen.findByRole('dialog', { name: 'Semantic search' }))
    expect(config.getByText('Entries are sent to this API.')).toBeVisible()
    await actor.selectOptions(config.getByRole('combobox', { name: /Embedding model/ }), 'Cloudflare · qwen3')
    expect(config.getByRole('combobox', { name: /Rerank model/ })).toHaveValue('')  // optional, none by default
    const enable = () => config.getByRole('button', { name: /^(Test and enable|Test & enable|Enable|Test)$/ })
    await actor.click(enable())
    expect(await config.findByRole('alert')).toBeVisible()  // the test failed: nothing turns on
    expect(state.retrieval.semantic.enabled).toBe(false)
    await actor.click(enable())
    await waitFor(() => expect(toggle(dialog, /Semantic search/)).toHaveAttribute('aria-checked', 'true'))
    const put = { method: 'PUT', path: `${root}/retrieval/semantic`, body: { expected_version: 1, embedding: { resource_id: CF, endpoint: 'qwen3' }, rerank: null } }
    expect(state.writes).toEqual([put, put])
    expect(dialog.getByText(/Pending/)).toBeVisible()
    expect(dialog.getByText('Cloudflare · qwen3', { exact: false })).toBeVisible()
    await actor.click(dialog.getAllByRole('button', { name: /^Reindex/ })[0])
    await waitFor(() => expect(state.writes.at(-1)).toEqual({ method: 'POST', path: `${root}/retrieval/semantic/reindex`, body: { expected_version: 2 } }))
    expect(state.violations).toEqual([])
  })

  it('edits Ranking and sends all ten fields with the version', async () => {
    const state = mockBackend()
    const actor = user()
    render(<App />)
    const dialog = await openRetrieval(actor)
    for (const label of ['Keyword weight', 'Semantic weight', 'Graph weight', 'Max depth', 'Entity match threshold', 'Duplicate threshold', 'Min similarity', 'Recency weight', 'Half-life', 'Top K']) {
      expect(dialog.getByRole('spinbutton', { name: new RegExp(`^${label}`) })).toBeVisible()
    }
    const topK = dialog.getByRole('spinbutton', { name: /^Top K/ })
    await actor.clear(topK)
    await actor.type(topK, '8')
    const save = dialog.queryByRole('button', { name: /^(Save|Apply)( ranking)?$/i })
    if (save) await actor.click(save)
    else await actor.tab()
    await waitFor(() => expect(state.writes).toEqual([{ method: 'PUT', path: `${root}/retrieval/ranking`, body: { expected_version: 1, ...ranking, top_k: 8 } }]))
    expect(state.violations).toEqual([])
  })

  it('marks Superseded and Disabled entries with the last changer, filters by them, restores one, and shows History and Entities', async () => {
    const kept = entry({ id: '1a', title: 'Open Qdrant from one process', verified: true, pinned: true, version: 2 })
    const old = entry({ id: '2b', title: 'Delete the Qdrant lock file', superseded: true, superseded_reason: 'Merged', superseded_by: '1a', updated_by: 'claude-code', version: 3,
      history: [{ version: 2, changed_by: 'codex', changed_at: stamp, entry: { title: 'Remove the stale lock', approach: 'rm .lock', outcome: '', scope: 'superme', tags: [],
        verified: false, pinned: false, suppressed: false, superseded: false, superseded_reason: '', superseded_by: null } }],
      entities: [{ id: 'e1', name: 'Quillmesh', type: 'library', aliases: ['quillmesh-py'] }], relationships: [] })
    const off = entry({ id: '3c', title: 'Old proxy settings', suppressed: true, updated_by: 'user' })
    const state = mockBackend({ entries: [kept, old, off], retrieval: retrievalDto({ endpoints, graph: { enabled: true, model: { resource_id: CF, endpoint: 'llama', label: 'Cloudflare · llama' } } }) })
    const actor = user()
    render(<App />)
    const list = within(await screen.findByRole('complementary', { name: 'Memory list' }))
    const row = await list.findByRole('button', { name: /Open Qdrant from one process/ })
    expect(row).toHaveTextContent('Verified')
    expect(row).toHaveTextContent('codex')
    expect(list.queryByRole('button', { name: /Delete the Qdrant lock file/ })).not.toBeInTheDocument()
    await actor.click(list.getByRole('button', { name: /^Superseded$/ }))
    const superseded = await list.findByRole('button', { name: /Delete the Qdrant lock file/ })
    expect(superseded).toHaveTextContent('Superseded')
    expect(superseded).toHaveTextContent('claude-code')
    expect(state.lists.at(-1)).toMatchObject({ superseded: 'true' })
    await actor.click(superseded)
    expect(await screen.findByText('Quillmesh')).toBeVisible()
    await actor.click(screen.getByRole('button', { name: /^History/ }))
    const past = within(await screen.findByRole('dialog', { name: 'History' }))
    expect(await past.findByText(/Remove the stale lock/)).toBeVisible()
    expect(past.getByText(/codex/)).toBeVisible()  // who made that version
    await actor.keyboard('{Escape}')
    await actor.click(await screen.findByRole('button', { name: /^Restore/ }))
    await waitFor(() => expect(state.writes).toEqual([{ method: 'PATCH', path: `${root}/entries/2b`, body: { expected_version: 3, superseded: false } }]))
    await actor.click(list.getByRole('button', { name: /^Disabled$/ }))
    expect(await list.findByRole('button', { name: /Old proxy settings/ })).toHaveTextContent('Disabled')
    expect(state.lists.at(-1)).toMatchObject({ suppressed: 'true' })
    expect(state.violations).toEqual([])
  })
})
