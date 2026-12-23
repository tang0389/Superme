// Restore from Settings (the backend restarts itself to apply it) and Clear cache.
import { isObject } from './api'
import { ClientError } from './clients'
import { authHeaders, tokenRequired } from './token'

export interface BackupCopy { name: string; date: string; size: number }
// Backups and restores by module; data modules are replaced, resources only fill gaps.
export const moduleKeys = ['memory', 'library', 'graph', 'wiki', 'mcp', 'api', 'tools', 'skills'] as const
export type ModuleKey = typeof moduleKeys[number]
export const dataModules: readonly ModuleKey[] = ['memory', 'library', 'graph', 'wiki']
export interface ModuleCount { key: ModuleKey; count: number }
export interface RestoredItem { module: ModuleKey; name: string; result: 'added' | 'exists' | 'refused' | 'credential_missing'; reason?: string; needs?: string[] }
export const cacheKeys = ['skill_downloads', 'tool_caches', 'old_logs', 'cached_images'] as const
export type CacheKey = typeof cacheKeys[number]
export interface CacheItem { key: CacheKey; size: number }

// Fixed texts: the status alone picks the message.
function failure(status: number): ClientError {
  if (status === 401) return new ClientError(tokenRequired, status)
  if (status === 413) return new ClientError('The file is larger than 256 MB.', status)
  if (status === 422) return new ClientError('Not a Superme backup, or made by a newer Superme.', status)
  if (status === 404) return new ClientError('That backup is gone. Refresh.', status)
  return new ClientError('Request failed. Try again later.', status)
}
async function call<T>(path: string, parse: (value: unknown) => T, init: RequestInit = {}): Promise<T> {
  let response: Response
  try {
    response = await fetch(`/backend/api/v1${path}`, { ...init, headers: { ...authHeaders(), ...init.headers as Record<string, string> }, credentials: 'omit', cache: 'no-store' })
  } catch { throw new ClientError('Could not reach the backend. Make sure it is running and retry.') }
  if (!response.ok) throw failure(response.status)
  try { return parse(await response.json()) } catch { throw new ClientError('Backend response has an unexpected shape. Retry.', response.status) }
}
const copies = (value: unknown): BackupCopy[] => {
  const items = isObject(value) && Array.isArray(value.copies) ? value.copies : null
  if (!items || !items.every(item => isObject(item) && typeof item.name === 'string' && typeof item.date === 'string' && typeof item.size === 'number')) throw new Error('invalid_response')
  return items as BackupCopy[]
}
const caches = (value: unknown): CacheItem[] => {
  const items = isObject(value) && Array.isArray(value.items) ? value.items : null
  if (!items || !items.every(item => isObject(item) && cacheKeys.includes(item.key as CacheKey) && typeof item.size === 'number')) throw new Error('invalid_response')
  return items as CacheItem[]
}
const counts = (value: unknown): ModuleCount[] => {
  const items = isObject(value) && Array.isArray(value.modules) ? value.modules : null
  if (!items || !items.every(item => isObject(item) && moduleKeys.includes(item.key as ModuleKey) && typeof item.count === 'number')) throw new Error('invalid_response')
  return items as ModuleCount[]
}
const checked = (value: unknown): { file: string; modules: ModuleCount[] } => {
  if (!isObject(value) || typeof value.file !== 'string') throw new Error('invalid_response')
  return { file: value.file, modules: counts(value) }
}
const results = (value: unknown): { restarting: boolean; resources: RestoredItem[] } => {
  if (!isObject(value) || typeof value.restarting !== 'boolean' || !Array.isArray(value.resources)) throw new Error('invalid_response')
  if (!value.resources.every(item => isObject(item) && typeof item.name === 'string' && typeof item.result === 'string')) throw new Error('invalid_response')
  return { restarting: value.restarting, resources: value.resources as RestoredItem[] }
}
const outcome = (value: unknown): boolean => { if (!isObject(value)) throw new Error('invalid_response'); return value.result === 'restored' }
const restarting = (value: unknown): boolean => { if (!isObject(value) || typeof value.restarting !== 'boolean') throw new Error('invalid_response'); return value.restarting }

async function instance(): Promise<string | null> {
  try {
    const response = await fetch('/backend/health', { cache: 'no-store', credentials: 'omit' })
    const body: unknown = response.ok ? await response.json() : null
    return isObject(body) && typeof body.instance_id === 'string' ? body.instance_id : null
  } catch { return null }
}
/** Resolves once a new backend process answers /health, or false after three minutes (a large restore takes time). */
async function restarted(previous: string | null): Promise<boolean> {
  let down = false
  for (let attempt = 0; attempt < 180; attempt += 1) {
    await new Promise(resolve => setTimeout(resolve, 1000))
    const current = await instance()
    if (current && (previous ? current !== previous : down)) return true
    if (!current) down = true
  }
  return false
}

/** A resource's official icon from Superme's image cache, as an object URL (Superme downloads it on first view). */
async function icon(src: string): Promise<string> {
  const response = await fetch(`/backend/api/v1/icons?src=${encodeURIComponent(src)}`, { headers: authHeaders(), credentials: 'omit' })
  if (!response.ok) throw failure(response.status)
  return URL.createObjectURL(await response.blob())
}

export const storageAPI = {
  icon,
  copies: () => call('/backup/restore', copies),
  restore: async (source: { copy: string } | { file: File }) => {
    const before = await instance()
    const init: RequestInit = 'copy' in source
      ? { method: 'POST', body: JSON.stringify({ copy: source.copy }), headers: { 'Content-Type': 'application/json' } }
      : { method: 'POST', body: source.file, headers: { 'Content-Type': 'application/octet-stream', 'X-Filename': encodeURIComponent(source.file.name) } }
    return { restarting: await call('/backup/restore', restarting, init), back: () => restarted(before) }
  },
  modules: () => call('/backup/modules', counts),
  check: (source: { copy: string } | { file: File }) => call('/backup/restore/check', checked, 'copy' in source
    ? { method: 'POST', body: JSON.stringify({ copy: source.copy }), headers: { 'Content-Type': 'application/json' } }
    : { method: 'POST', body: source.file, headers: { 'Content-Type': 'application/octet-stream' } }),
  restoreModules: async (file: string, modules: ModuleKey[]) => {
    const before = await instance()
    const done = await call('/backup/restore', results, { method: 'POST', body: JSON.stringify({ file, modules }), headers: { 'Content-Type': 'application/json' } })
    return { ...done, back: () => restarted(before) }
  },
  /** Whether the restart applied the restore; the backend also comes back after one that failed, with the data it had. */
  restored: () => call('/backup/restore/result', outcome),
  caches: () => call('/storage', caches),
  clear: (keys: CacheKey[]) => call('/storage/clear', caches, { method: 'POST', body: JSON.stringify({ keys }), headers: { 'Content-Type': 'application/json' } }),
}

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB']
  let value = bytes / 1024, unit = 0
  while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit += 1 }
  return `${value.toFixed(value < 10 ? 1 : 0)} ${units[unit]}`
}
