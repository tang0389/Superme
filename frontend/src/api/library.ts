import { isObject } from './api'
import { MCPError } from './mcp'
import { authHeaders, tokenRequired } from './token'

// The Library is read-only; only folder registrations change, under expected_version CAS.
export interface Folder { id: string; name: string; path: string; description: string; excluded: string[]; included: string[]; version: number; created_at: string; updated_at: string }
// `hidden` marks what Agents cannot see; the Web UI still lists and reads it.
export interface Entry { name: string; type: 'dir' | 'file'; kind?: string; size?: number; modified?: string; hidden?: boolean }
export interface Listing { folder: string; path: string; hidden?: boolean; entries: Entry[]; truncated: boolean; guide?: { name: string; text: string } | null }
export interface ReadResult { folder: string; path: string; kind: string; hidden?: boolean; text?: string; total_lines?: number; start_line?: number; end_line?: number; next_start_line?: number | null; size?: number; modified?: string; mime_type?: string }
export interface Hit { folder: string; path: string; kind: 'name' | 'line'; line?: number; text?: string; hidden?: boolean }
export interface SearchResult { hits: Hit[]; truncated: boolean; scanned_files: number }
export class LibraryError extends MCPError {}

export const libraryKeys = { all: ['library'] as const, folders: ['library', 'folders'] as const }
const isFolder = (value: unknown): value is Folder => isObject(value) && typeof value.id === 'string' && typeof value.name === 'string' && typeof value.path === 'string' && typeof value.description === 'string' && Array.isArray(value.excluded) && Array.isArray(value.included) && Number.isInteger(value.version)
const isEntry = (value: unknown): value is Entry => isObject(value) && typeof value.name === 'string' && (value.type === 'dir' || value.type === 'file')
const folder = (value: unknown): Folder => { if (!isFolder(value)) throw new Error('invalid_response'); return value }
const folders = (value: unknown): Folder[] => { if (!isObject(value) || !Array.isArray(value.items) || !value.items.every(isFolder)) throw new Error('invalid_response'); return value.items }
const listing = (value: unknown): Listing => { if (!isObject(value) || !Array.isArray(value.entries) || !value.entries.every(isEntry)) throw new Error('invalid_response'); return value as unknown as Listing }
const read = (value: unknown): ReadResult => { if (!isObject(value) || typeof value.kind !== 'string' || typeof value.path !== 'string') throw new Error('invalid_response'); return value as unknown as ReadResult }
const hits = (value: unknown): SearchResult => { if (!isObject(value) || !Array.isArray(value.hits) || !value.hits.every(hit => isObject(hit) && typeof hit.path === 'string' && typeof hit.folder === 'string')) throw new Error('invalid_response'); return value as unknown as SearchResult }

const codeText: Record<string, string> = {
  folder_invalid: 'Enter the absolute path of an existing, readable folder.',
  folder_exists: 'A folder with this name or path is already registered.',
  pdf_too_large: 'This PDF is over 64 MiB, so its text is not shown.',
  pdf_unreadable: 'The text of this PDF could not be read.',
  version_conflict: 'This folder was changed elsewhere. Refresh and retry.',
}
function errorMessage(status: number, code: string): string {
  if (status === 401) return tokenRequired
  if (codeText[code]) return codeText[code]
  if (status === 409) return codeText.version_conflict
  if (status === 404) return 'Not found in this folder. Refresh and retry.'
  if (status === 422) return 'Fields failed validation (name 1–64 characters, description up to 500, up to 200 hidden paths inside the folder, search 1–200).'
  if (status === 503) return 'Backend is not ready yet. Try again later.'
  return 'Request failed. Try again later.'
}
export async function request<T>(path: string, parse: (response: Response) => Promise<T>, method = 'GET', body?: unknown, timeout = 10000): Promise<T> {
  const writing = method !== 'GET'
  const controller = new AbortController()
  let timer: ReturnType<typeof setTimeout> | undefined
  const work = async () => {
    let response: Response
    try {
      response = await fetch(`/backend/api/v1/library${path}`, { method, body: body === undefined ? undefined : JSON.stringify(body), headers: body === undefined ? authHeaders() : { ...authHeaders(), 'Content-Type': 'application/json' }, credentials: 'omit', cache: 'no-store', signal: controller.signal })
    } catch { throw new LibraryError(writing ? 'Request interrupted; the outcome is unknown. Refresh the list to check before retrying.' : 'Could not read backend data. Make sure the backend is running and retry.', 0, writing) }
    if (!response.ok) {
      let code = ''
      try { const payload: unknown = await response.json(); if (isObject(payload) && isObject(payload.error) && typeof payload.error.code === 'string') code = payload.error.code } catch { /* never render untrusted error text */ }
      const uncertain = writing && response.status >= 500
      throw new LibraryError(uncertain ? 'The backend did not confirm the outcome. Refresh the list to check before retrying.' : errorMessage(response.status, code), response.status, uncertain)
    }
    try { return await parse(response) }
    catch { throw new LibraryError(writing ? 'The backend response could not be verified; the outcome is unknown. Refresh the list to check before retrying.' : 'Backend response has an unexpected shape. Retry.', response.status, writing) }
  }
  try {
    return await Promise.race([work(), new Promise<never>((_, reject) => {
      timer = setTimeout(() => { controller.abort(); reject(new LibraryError(writing ? 'Request timed out; the outcome is unknown. Refresh the list to check before retrying.' : 'Read timed out. Retry.', 0, writing)) }, timeout)
    })])
  } finally { if (timer !== undefined) clearTimeout(timer) }
}
export const json = <T>(check: (value: unknown) => T) => async (response: Response) => check(await response.json())
export const query = (params: Record<string, string | number | undefined>) => {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) if (value !== undefined && value !== '') search.set(key, String(value))
  const text = search.toString()
  return text ? `?${text}` : ''
}
const at = (id: string) => `/folders/${encodeURIComponent(id)}`
export const libraryAPI = {
  folders: () => request('/folders', json(folders)),
  add: (body: { path: string; name?: string; description?: string; excluded?: string[] }) => request('/folders', json(folder), 'POST', body),
  update: (id: string, version: number, changes: { name?: string; description?: string; excluded?: string[]; included?: string[] }) => request(at(id), json(folder), 'PATCH', { expected_version: version, ...changes }),
  setHidden: (id: string, version: number, path: string, hidden: boolean) => request(`${at(id)}/hidden`, json(folder), 'PUT', { expected_version: version, path, hidden }),
  remove: (id: string, version: number) => request(`${at(id)}?expected_version=${version}`, async () => undefined, 'DELETE'),
  entries: (id: string, path = '', offset = 0) => request(`${at(id)}/entries${query({ path, offset: offset || undefined })}`, json(listing)),
  read: (id: string, path: string, options: { start_line?: number; anchor?: string; pages?: string } = {}) => request(`${at(id)}/read${query({ path, ...options })}`, json(read)),
  file: (id: string, path: string) => request(`${at(id)}/file${query({ path })}`, response => response.blob(), 'GET', undefined, 60000),
  search: (q: string, options: { folder?: string; path?: string; limit?: number } = {}) => request(`/search${query({ q, ...options })}`, json(hits), 'GET', undefined, 20000),
}
