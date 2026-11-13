import { keepPreviousData, useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { isObject } from './api'
import { MCPError } from './mcp'
import { authHeaders, tokenRequired } from './token'

export interface MemoryEntry {
  id: string
  title: string
  approach: string
  outcome: string
  scope: string
  verified: boolean
  tags: string[]
  source_client: string | null
  pinned: boolean
  suppressed: boolean
  content_hash: string
  version: number
  created_at: string
  updated_at: string
  superseded: boolean
  superseded_reason: string
  superseded_by: string | null
  updated_by: string | null
  use_count: number
  last_used_at: string | null
  /** P18: typed details, the precise part of the evidence (agents add them; the user may remove them). */
  details: Detail[]
}
export type Detail = { kind: 'version'; subject: string; version: string; condition?: string }
  | { kind: 'number'; name: string; value: number; unit?: string; condition?: string }
  | { kind: 'identifier'; value: string; condition?: string }
export interface TopicRef { id: string; title: string }
/** GET by id: the entry plus the topics that reference it. */
export type MemoryFull = MemoryEntry & { topics: TopicRef[] }
export interface TopicHeader { id: string; title: string; description: string; entries: number; version: number; updated_by: string | null; updated_at: string }
export interface TopicEntry { id: string; title: string; scope: string; verified: boolean; pinned: boolean; superseded: boolean; suppressed: boolean }
export interface Topic { id: string; title: string; description: string; summary: string; version: number; created_by: string | null; updated_by: string | null; created_at: string; updated_at: string; entries: TopicEntry[]; count: number }
export type TopicInput = { title: string; description: string; summary: string }
export type TopicPatch = { expected_version: number } & Partial<TopicInput & { add: string[]; remove: string[] }>
export interface MemoryVersion { version: number; changed_by: string | null; changed_at: string; entry: Pick<MemoryEntry, 'title' | 'approach' | 'outcome' | 'scope' | 'tags' | 'verified' | 'pinned' | 'suppressed' | 'superseded' | 'superseded_reason' | 'superseded_by'> }
export type MemoryInput = { title: string; approach: string; outcome: string; scope: string; tags: string[]; verified: boolean }
export type MemoryPatch = { expected_version: number } & Partial<MemoryInput & { pinned: boolean; suppressed: boolean; superseded: boolean; details: Detail[] }>
export type MemoryFilter = { q?: string; scope?: string; tag?: string; suppressed?: boolean; superseded?: boolean; unfiled?: boolean; limit?: number }
/** Same shape as MCPError so displayError treats every backend client alike. */
export class MemoryError extends MCPError {}

export type Layer = 'semantic'
export interface ModelRef { resource_id: string; endpoint: string; label: string }
export interface RetrievalEndpoint extends ModelRef { connection: string; capability: string | null }
interface LayerState { enabled: boolean; indexed: number; pending: number; failed: number; last_error: string | null }
export interface Ranking { top_k: number; keyword_weight: number; semantic_weight: number; duplicate_threshold: number; recency_weight: number; half_life_days: number; min_similarity: number }
export interface Retrieval {
  version: number
  endpoints: RetrievalEndpoint[]
  keyword: { enabled: boolean }
  semantic: LayerState & { embedding: ModelRef | null; rerank: ModelRef | null; dimension: number | null }
  ranking: Ranking
}
export type LayerConfig = { embedding: { resource_id: string; endpoint: string }; rerank: { resource_id: string; endpoint: string } | null }

export const memoryKeys = { all: ['memory'] as const, lists: ['memory', 'list'] as const, list: (filter: MemoryFilter) => ['memory', 'list', filter] as const, detail: (id: string) => ['memory', 'entry', id] as const, full: (id: string) => ['memory', 'full', id] as const, history: (id: string) => ['memory', 'history', id] as const, retrieval: ['memory-retrieval'] as const,
  topics: ['memory', 'topics'] as const, topic: (id: string) => ['memory', 'topics', id] as const }
const stringArray = (value: unknown): value is string[] => Array.isArray(value) && value.every(item => typeof item === 'string')
const isString = (value: unknown): value is string => typeof value === 'string'
const nullableString = (value: unknown) => value === null || typeof value === 'string'
const isCount = (value: unknown) => Number.isInteger(value) && Number(value) >= 0
function isP5Entry(value: unknown): value is Record<string, unknown> {
  return isObject(value) && typeof value.id === 'string' && typeof value.title === 'string' && typeof value.approach === 'string' && typeof value.outcome === 'string' && typeof value.scope === 'string' && typeof value.verified === 'boolean' && stringArray(value.tags) && (value.source_client === null || typeof value.source_client === 'string') && typeof value.pinned === 'boolean' && typeof value.suppressed === 'boolean' && typeof value.content_hash === 'string' && Number.isInteger(value.version) && Number(value.version) > 0 && typeof value.created_at === 'string' && typeof value.updated_at === 'string'
}
// P11 fields are checked when present; a P5-shaped entry reads as not superseded and never used.
const p11Fields: Array<[string, (value: unknown) => boolean]> = [['superseded', value => typeof value === 'boolean'], ['superseded_reason', isString], ['superseded_by', nullableString], ['updated_by', nullableString], ['use_count', isCount], ['last_used_at', nullableString]]
const p11Defaults = { superseded: false, superseded_reason: '', superseded_by: null, updated_by: null, use_count: 0, last_used_at: null, details: [] }
const isDetail = (value: unknown) => isObject(value) && (value.kind === 'version' ? isString(value.subject) && isString(value.version)
  : value.kind === 'number' ? isString(value.name) && typeof value.value === 'number' : value.kind === 'identifier' && isString(value.value))
function one(value: unknown): MemoryEntry {
  if (!isP5Entry(value) || !p11Fields.every(([key, check]) => value[key] === undefined || check(value[key]))
    || (value.details !== undefined && !(Array.isArray(value.details) && value.details.every(isDetail)))) throw new Error('invalid_response')
  return { ...p11Defaults, ...value } as unknown as MemoryEntry
}
const many = (value: unknown): MemoryEntry[] => { if (!isObject(value) || !Array.isArray(value.items)) throw new Error('invalid_response'); return value.items.map(one) }
const isTopicRef = (value: unknown) => isObject(value) && isString(value.id) && isString(value.title)
function full(value: unknown): MemoryFull {
  const entry = one(value), { topics = [] } = value as Record<string, unknown>
  if (!Array.isArray(topics) || !topics.every(isTopicRef)) throw new Error('invalid_response')
  return { ...entry, topics: topics as TopicRef[] }
}
const isTopicHeader = (value: unknown) => isObject(value) && isString(value.id) && isString(value.title) && isString(value.description) && isCount(value.entries) && isCount(value.version)
function topicList(value: unknown): { items: TopicHeader[]; unfiled: number } {
  if (!isObject(value) || !Array.isArray(value.items) || !value.items.every(isTopicHeader) || !isCount(value.unfiled)) throw new Error('invalid_response')
  return value as unknown as { items: TopicHeader[]; unfiled: number }
}
const isTopicEntry = (value: unknown) => isObject(value) && isString(value.id) && isString(value.title) && typeof value.superseded === 'boolean'
function topic(value: unknown): Topic {
  if (!isObject(value) || !isString(value.id) || !isString(value.title) || !isString(value.description) || !isString(value.summary) || !isCount(value.version)
    || !Array.isArray(value.entries) || !value.entries.every(isTopicEntry)) throw new Error('invalid_response')
  return value as unknown as Topic
}
function history(value: unknown): MemoryVersion[] {
  const ok = isObject(value) && Array.isArray(value.items) && value.items.every(item => isObject(item) && isCount(item.version) && nullableString(item.changed_by) && isString(item.changed_at) && isObject(item.entry) && ['title', 'approach', 'outcome', 'scope'].every(key => isString((item.entry as Record<string, unknown>)[key])) && stringArray(item.entry.tags))
  if (!ok) throw new Error('invalid_response')
  return value.items as MemoryVersion[]
}
const rankingKeys: Array<keyof Ranking> = ['top_k', 'keyword_weight', 'semantic_weight', 'duplicate_threshold', 'recency_weight', 'half_life_days', 'min_similarity']
const isRef = (value: unknown): value is Record<string, unknown> => isObject(value) && isString(value.resource_id) && isString(value.endpoint) && isString(value.label)
const nullOrRef = (value: unknown) => value === null || isRef(value)
const isLayer = (value: unknown): value is Record<string, unknown> => isObject(value) && typeof value.enabled === 'boolean' && isCount(value.indexed) && isCount(value.pending) && isCount(value.failed) && nullableString(value.last_error)
function retrieval(value: unknown): Retrieval {
  const ok = isObject(value) && isCount(value.version) && Array.isArray(value.endpoints) && value.endpoints.every(item => isRef(item) && isString(item.connection) && nullableString(item.capability)) && isObject(value.keyword)
    && isLayer(value.semantic) && nullOrRef(value.semantic.embedding) && nullOrRef(value.semantic.rerank)
    && isObject(value.ranking) && rankingKeys.every(key => typeof (value.ranking as Record<string, unknown>)[key] === 'number')
  if (!ok) throw new Error('invalid_response')
  return value as unknown as Retrieval
}

// Fixed texts per contract §4: a refusal carries only its code, and the UI never renders the backend message.
const codeText: Record<string, string> = {
  memory_exists: 'A memory with the same content already exists.',
  version_conflict: 'This memory was updated elsewhere. Refresh and retry.',
}
// P11 Retrieval: a failed endpoint test shows the backend's own error (it names the format or upstream problem).
const retrievalText: Record<string, string> = {
  memory_no_endpoint: 'Register an API first.',
  memory_endpoint_format: 'The endpoint request or response format was not recognized.',
  memory_layer_off: 'Turn this layer on first.',
  validation_error: 'A value is out of range.',
  version_conflict: 'Retrieval settings changed elsewhere. Refresh and retry.',
}
// P18 topics: the backend's own text names the problem (which cited ids, which existing title).
const topicMessages = new Set(['topic_citation', 'topic_exists', 'memory_topic'])
const topicText: Record<string, string> = { version_conflict: 'This topic was updated elsewhere. Refresh and retry.' }
export const limitsText = 'Fields failed validation (title 1–120, approach 1–4000, outcome ≤4000, scope 1–200, up to 10 tags of ≤32 characters each).'
function errorMessage(status: number, code: string, retrieving: boolean, topics = false): string {
  if (status === 401) return tokenRequired
  if (topics && status === 404) return 'This topic or one of its memories no longer exists. Refresh the list.'
  const texts = retrieving ? retrievalText : topics ? topicText : codeText
  if (texts[code]) return texts[code]
  if (status === 409) return texts.version_conflict
  if (status === 404) return 'This memory no longer exists. Refresh the list.'
  if (status === 422) return retrieving ? retrievalText.validation_error : limitsText
  if (status === 502 || status === 504) return 'The endpoint test failed.'
  if (status === 503) return 'Backend is not ready yet. Try again later.'
  return 'Request failed. Try again later.'
}
/** testing: a PUT that calls the chosen endpoint on the spot; it waits longer, and its 422 / 502 / 504 are definite failures. */
async function request<T>(path: string, parse: (value: unknown) => T, method = 'GET', body?: unknown, testing = false): Promise<T> {
  const writing = method !== 'GET', retrieving = path.startsWith('/retrieval'), topics = path.startsWith('/topics')
  const controller = new AbortController()
  let timer: ReturnType<typeof setTimeout> | undefined
  const work = async () => {
    let response: Response
    try {
      response = await fetch(`/backend/api/v1/memory${path}`, { method, body: body === undefined ? undefined : JSON.stringify(body), headers: body === undefined ? authHeaders() : { ...authHeaders(), 'Content-Type': 'application/json' }, credentials: 'omit', cache: 'no-store', signal: controller.signal })
    } catch { throw new MemoryError(writing ? 'Request interrupted; the outcome is unknown. Refresh the list to check before retrying.' : 'Could not read backend data. Make sure the backend is running and retry.', 0, writing) }
    if (!response.ok) {
      let code = '', message = ''
      try { const payload: unknown = await response.json(); if (isObject(payload) && isObject(payload.error)) { if (typeof payload.error.code === 'string') code = payload.error.code; if (typeof payload.error.message === 'string') message = payload.error.message.trim().slice(0, 300) } } catch { /* no usable error body */ }
      const failedTest = testing && ([502, 504].includes(response.status) || code === 'memory_endpoint_format')
      const uncertain = writing && response.status >= 500 && !failedTest
      throw new MemoryError(uncertain ? 'The backend did not confirm the outcome. Refresh the list to check before retrying.' : failedTest && message ? message : topics && topicMessages.has(code) && message ? message : errorMessage(response.status, code, retrieving, topics), response.status, uncertain)
    }
    try { return parse(response.status === 204 ? null : await response.json()) }
    catch { throw new MemoryError(writing ? 'The backend response could not be verified; the outcome is unknown. Refresh the list to check before retrying.' : 'Backend response has an unexpected shape. Retry.', response.status, writing) }
  }
  try {
    return await Promise.race([work(), new Promise<never>((_, reject) => {
      timer = setTimeout(() => { controller.abort(); reject(new MemoryError(writing ? 'Request timed out; the outcome is unknown. Refresh the list to check before retrying.' : 'Read timed out. Retry.', 0, writing)) }, testing ? 75000 : 10000)
    })])
  } finally { if (timer !== undefined) clearTimeout(timer) }
}

const encode = encodeURIComponent
// Only non-default filters travel; the bare list is the contract default (no suppressed or superseded entries, limit 50).
function search(filter: MemoryFilter): string {
  const params = new URLSearchParams()
  if (filter.q) params.set('q', filter.q)
  if (filter.scope) params.set('scope', filter.scope)
  if (filter.tag) params.set('tag', filter.tag)
  if (filter.suppressed) params.set('suppressed', 'true')
  if (filter.superseded) params.set('superseded', 'true')
  if (filter.unfiled) params.set('unfiled', 'true')
  if (filter.limit) params.set('limit', String(filter.limit))
  const text = params.toString()
  return text ? `?${text}` : ''
}
export const memoryAPI = {
  list: (filter: MemoryFilter = {}) => request(`/entries${search(filter)}`, many),
  get: (id: string) => request(`/entries/${encode(id)}`, full),
  history: (id: string) => request(`/entries/${encode(id)}/history`, history),
  add: (body: MemoryInput) => request('/entries', one, 'POST', body),
  edit: (id: string, body: MemoryPatch) => request(`/entries/${encode(id)}`, one, 'PATCH', body),
  remove: (id: string, version: number) => request(`/entries/${encode(id)}?expected_version=${version}`, () => undefined, 'DELETE'),
  retrieval: () => request('/retrieval', retrieval),
  enable: (layer: Layer, version: number, config: LayerConfig) => request(`/retrieval/${layer}`, retrieval, 'PUT', { expected_version: version, ...config }, true),
  disable: (layer: Layer, version: number) => request(`/retrieval/${layer}?expected_version=${version}`, retrieval, 'DELETE'),
  reindex: (layer: Layer, version: number) => request(`/retrieval/${layer}/reindex`, retrieval, 'POST', { expected_version: version }),
  ranking: (version: number, ranking: Ranking) => request('/retrieval/ranking', retrieval, 'PUT', { expected_version: version, ...ranking }),
  topics: () => request('/topics', topicList),
  topic: (id: string) => request(`/topics/${encode(id)}`, topic),
  addTopic: (body: TopicInput) => request('/topics', topic, 'POST', body),
  editTopic: (id: string, body: TopicPatch) => request(`/topics/${encode(id)}`, topic, 'PATCH', body),
  removeTopic: (id: string, version: number) => request(`/topics/${encode(id)}?expected_version=${version}`, () => undefined, 'DELETE'),
}
export const sourceLabel = (entry: MemoryEntry) => entry.source_client && entry.source_client !== 'user' ? entry.source_client : 'User'
export const editorName = (name: string | null) => name === 'user' ? 'User' : name || 'Unknown'
/** The last editor; an entry never changed since P11 counts its creator. */
export const editorLabel = (entry: MemoryEntry) => entry.updated_by ? editorName(entry.updated_by) : sourceLabel(entry)
// Tags split on the ASCII comma and the full-width comma (U+FF0C) alike, so CJK input keeps working.
export const parseTags = (text: string) => [...new Set(text.split(/[,\uFF0C]/).map(tag => tag.trim()).filter(Boolean))]
// The default list holds enabled, current entries; "Superseded" holds enabled, superseded ones; "Disabled" holds every disabled one.
const belongs = (entry: MemoryEntry, filter: MemoryFilter = {}) => filter.suppressed ? entry.suppressed : !entry.suppressed && entry.superseded === !!filter.superseded
/** Keeps every loaded list consistent: a changed entry stays in place where it still belongs, joins at the top when new, and leaves lists it no longer matches. */
export function placeEntry(client: QueryClient, id: string, entry: MemoryEntry | undefined) {
  if (entry) client.setQueryData(memoryKeys.detail(id), entry)
  else client.removeQueries({ queryKey: memoryKeys.detail(id) })
  for (const [key, old] of client.getQueriesData<MemoryEntry[]>({ queryKey: memoryKeys.lists })) {
    if (!old) continue
    const placed = entry && belongs(entry, key[2] as MemoryFilter | undefined) ? entry : undefined
    const next = old.flatMap(item => item.id !== id ? [item] : placed ? [placed] : [])
    client.setQueryData(key, placed && !old.some(item => item.id === id) ? [placed, ...next] : next)
  }
}
export function useMemories(filter: MemoryFilter) {
  return useQuery({ queryKey: memoryKeys.list(filter), queryFn: () => memoryAPI.list(filter), networkMode: 'always', retry: false, refetchOnMount: 'always', placeholderData: keepPreviousData })
}
/** The selected entry's topics (GET by id); an older or failed read just shows none. */
export function useMemoryFull(id: string) {
  return useQuery({ queryKey: memoryKeys.full(id), queryFn: () => memoryAPI.get(id), enabled: !!id, networkMode: 'always', retry: false })
}
export function useTopics(enabled = true) {
  return useQuery({ queryKey: memoryKeys.topics, queryFn: memoryAPI.topics, enabled, networkMode: 'always', retry: false, refetchOnMount: 'always' })
}
export function useTopic(id: string) {
  return useQuery({ queryKey: memoryKeys.topic(id), queryFn: () => memoryAPI.topic(id), enabled: !!id, networkMode: 'always', retry: false, refetchOnMount: 'always' })
}
export function useMemoryHistory(id: string, open: boolean) {
  return useQuery({ queryKey: memoryKeys.history(id), queryFn: () => memoryAPI.history(id), enabled: open && !!id, networkMode: 'always', retry: false, refetchOnMount: 'always' })
}
export function useMemoryMutation<T>(id: string, action: (input: T) => Promise<MemoryEntry | undefined>, operation = 'update') {
  const client = useQueryClient()
  return useMutation({
    mutationKey: ['memory-operation', id, operation],
    mutationFn: action,
    networkMode: 'always',
    retry: false,
    onSuccess: entry => placeEntry(client, id, entry),
    onSettled: async () => { await client.invalidateQueries({ queryKey: memoryKeys.all }) },
  })
}
export function useRetrieval() {
  return useQuery({ queryKey: memoryKeys.retrieval, queryFn: memoryAPI.retrieval, networkMode: 'always', retry: false, refetchOnMount: 'always' })
}
/** Every Retrieval write answers with the whole DTO; a conflict or an unconfirmed write rereads it. */
export function useRetrievalMutation<T>(action: (input: T) => Promise<Retrieval>, operation: string) {
  const client = useQueryClient()
  return useMutation({
    mutationKey: ['memory-retrieval', operation],
    mutationFn: action,
    networkMode: 'always',
    retry: false,
    onSuccess: data => client.setQueryData(memoryKeys.retrieval, data),
    onError: async error => { if (error instanceof MemoryError && (error.status === 409 || error.uncertain)) await client.invalidateQueries({ queryKey: memoryKeys.retrieval }) },
  })
}
