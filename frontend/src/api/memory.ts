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
}
export type MemoryInput = { title: string; approach: string; outcome: string; scope: string; tags: string[]; verified: boolean }
export type MemoryPatch = { expected_version: number } & Partial<MemoryInput & { pinned: boolean; suppressed: boolean }>
export type MemoryFilter = { q?: string; scope?: string; tag?: string; suppressed?: boolean; limit?: number }
/** Same shape as MCPError so displayError treats every backend client alike. */
export class MemoryError extends MCPError {}

export const memoryKeys = { all: ['memory'] as const, lists: ['memory', 'list'] as const, list: (filter: MemoryFilter) => ['memory', 'list', filter] as const, detail: (id: string) => ['memory', 'entry', id] as const }
const stringArray = (value: unknown): value is string[] => Array.isArray(value) && value.every(item => typeof item === 'string')
function isEntry(value: unknown): value is MemoryEntry {
  return isObject(value) && typeof value.id === 'string' && typeof value.title === 'string' && typeof value.approach === 'string' && typeof value.outcome === 'string' && typeof value.scope === 'string' && typeof value.verified === 'boolean' && stringArray(value.tags) && (value.source_client === null || typeof value.source_client === 'string') && typeof value.pinned === 'boolean' && typeof value.suppressed === 'boolean' && typeof value.content_hash === 'string' && Number.isInteger(value.version) && Number(value.version) > 0 && typeof value.created_at === 'string' && typeof value.updated_at === 'string'
}
const one = (value: unknown): MemoryEntry => { if (!isEntry(value)) throw new Error('invalid_response'); return value }
const many = (value: unknown): MemoryEntry[] => { if (!isObject(value) || !Array.isArray(value.items) || !value.items.every(isEntry)) throw new Error('invalid_response'); return value.items }

// Fixed texts per contract §4: a refusal carries only its code, and the UI never renders the backend message.
const codeText: Record<string, string> = {
  memory_exists: 'A memory with the same content already exists.',
  version_conflict: 'This memory was updated elsewhere. Refresh and retry.',
}
export const limitsText = 'Fields failed validation (title 1–120, approach 1–4000, outcome ≤4000, scope 1–200, up to 10 tags of ≤32 characters each).'
function errorMessage(status: number, code: string): string {
  if (status === 401) return tokenRequired
  if (codeText[code]) return codeText[code]
  if (status === 409) return codeText.version_conflict
  if (status === 404) return 'This memory no longer exists. Refresh the list.'
  if (status === 422) return limitsText
  if (status === 503) return 'Backend is not ready yet. Try again later.'
  return 'Request failed. Try again later.'
}
async function request<T>(path: string, parse: (value: unknown) => T, method = 'GET', body?: unknown): Promise<T> {
  const writing = method !== 'GET'
  const controller = new AbortController()
  let timer: ReturnType<typeof setTimeout> | undefined
  const work = async () => {
    let response: Response
    try {
      response = await fetch(`/backend/api/v1/memory/entries${path}`, { method, body: body === undefined ? undefined : JSON.stringify(body), headers: body === undefined ? authHeaders() : { ...authHeaders(), 'Content-Type': 'application/json' }, credentials: 'omit', cache: 'no-store', signal: controller.signal })
    } catch { throw new MemoryError(writing ? 'Request interrupted; the outcome is unknown. Refresh the list to check before retrying.' : 'Could not read backend data. Make sure the backend is running and retry.', 0, writing) }
    if (!response.ok) {
      let code = ''
      try { const payload: unknown = await response.json(); if (isObject(payload) && isObject(payload.error) && typeof payload.error.code === 'string') code = payload.error.code } catch { /* never render untrusted error text */ }
      const uncertain = writing && response.status >= 500
      throw new MemoryError(uncertain ? 'The backend did not confirm the outcome. Refresh the list to check before retrying.' : errorMessage(response.status, code), response.status, uncertain)
    }
    try { return parse(response.status === 204 ? null : await response.json()) }
    catch { throw new MemoryError(writing ? 'The backend response could not be verified; the outcome is unknown. Refresh the list to check before retrying.' : 'Backend response has an unexpected shape. Retry.', response.status, writing) }
  }
  try {
    return await Promise.race([work(), new Promise<never>((_, reject) => {
      timer = setTimeout(() => { controller.abort(); reject(new MemoryError(writing ? 'Request timed out; the outcome is unknown. Refresh the list to check before retrying.' : 'Read timed out. Retry.', 0, writing)) }, 10000)
    })])
  } finally { if (timer !== undefined) clearTimeout(timer) }
}

const encode = encodeURIComponent
// Only non-default filters travel; the bare list is the contract default (no suppressed entries, limit 50).
function search(filter: MemoryFilter): string {
  const params = new URLSearchParams()
  if (filter.q) params.set('q', filter.q)
  if (filter.scope) params.set('scope', filter.scope)
  if (filter.tag) params.set('tag', filter.tag)
  if (filter.suppressed) params.set('suppressed', 'true')
  if (filter.limit) params.set('limit', String(filter.limit))
  const text = params.toString()
  return text ? `?${text}` : ''
}
export const memoryAPI = {
  list: (filter: MemoryFilter = {}) => request(search(filter), many),
  get: (id: string) => request(`/${encode(id)}`, one),
  add: (body: MemoryInput) => request('', one, 'POST', body),
  edit: (id: string, body: MemoryPatch) => request(`/${encode(id)}`, one, 'PATCH', body),
  remove: (id: string, version: number) => request(`/${encode(id)}?expected_version=${version}`, () => undefined, 'DELETE'),
}
export const sourceLabel = (entry: MemoryEntry) => entry.source_client && entry.source_client !== 'user' ? entry.source_client : 'User'
// Tags split on the ASCII comma and the full-width comma (U+FF0C) alike, so CJK input keeps working.
export const parseTags = (text: string) => [...new Set(text.split(/[,\uFF0C]/).map(tag => tag.trim()).filter(Boolean))]
/** Keeps every loaded list consistent: a changed entry stays in place where it still belongs, joins at the top when new, and leaves lists it no longer matches. */
export function placeEntry(client: QueryClient, id: string, entry: MemoryEntry | undefined) {
  if (entry) client.setQueryData(memoryKeys.detail(id), entry)
  else client.removeQueries({ queryKey: memoryKeys.detail(id) })
  for (const [key, old] of client.getQueriesData<MemoryEntry[]>({ queryKey: memoryKeys.lists })) {
    if (!old) continue
    const placed = entry && entry.suppressed === !!(key[2] as MemoryFilter | undefined)?.suppressed ? entry : undefined
    const next = old.flatMap(item => item.id !== id ? [item] : placed ? [placed] : [])
    client.setQueryData(key, placed && !old.some(item => item.id === id) ? [placed, ...next] : next)
  }
}
export function useMemories(filter: MemoryFilter) {
  return useQuery({ queryKey: memoryKeys.list(filter), queryFn: () => memoryAPI.list(filter), networkMode: 'always', retry: false, refetchOnMount: 'always', placeholderData: keepPreviousData })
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
