// P24: the Library wiki over HTTP (the user's view: full addresses, every file link's state). Agents write it; the user reads,
// restores an old version, deletes a page or imports a folder once.
import { isObject } from './api'
import { json, query, request } from './library'

export type LinkState = 'ok' | 'hidden' | 'missing'
export interface WikiHead { name: string; size: number; version: number; updated_by: string | null; updated_at: string }
export interface WikiPage extends WikiHead { id: string; text: string; created_by: string | null; created_at: string; links: Record<string, LinkState>; dirs: string[] }
export interface WikiVersion { version: number; op: string; name: string; client: string; time: string }
export interface WikiHit { page: string; line: number; text: string }

export const wikiKeys = { all: ['library', 'wiki'] as const, pages: ['library', 'wiki', 'pages'] as const }
const shaped = <T>(test: (value: Record<string, unknown>) => boolean) => (value: unknown): T => { if (!isObject(value) || !test(value)) throw new Error('invalid_response'); return value as T }
const at = (name: string) => `/wiki/pages/${encodeURIComponent(name)}`
export const wikiAPI = {
  pages: () => request('/wiki/pages', json(shaped<{ pages: WikiHead[] }>(value => Array.isArray(value.pages)))),
  search: (q: string) => request(`/wiki/search${query({ q })}`, json(shaped<{ hits: WikiHit[]; truncated: boolean }>(value => Array.isArray(value.hits))), 'GET', undefined, 20000),
  page: (name: string) => request(at(name), json(shaped<WikiPage>(value => typeof value.text === 'string' && isObject(value.links)))),
  history: (name: string, before?: number) => request(`${at(name)}/history${query({ before })}`, json(shaped<{ versions: WikiVersion[]; more: boolean }>(value => Array.isArray(value.versions)))),
  version: (name: string, version: number) => request(`${at(name)}/versions/${version}`, json(shaped<WikiVersion & { text: string }>(value => typeof value.text === 'string'))),
  restore: (name: string, version: number) => request(`${at(name)}/versions/${version}/restore`, json(shaped<{ version: number }>(value => typeof value.version === 'number')), 'POST'),
  remove: (name: string) => request(at(name), async () => undefined, 'DELETE'),
}
// A library: link's folder/path, decoded as the backend keys its states.
export function libraryTarget(href: string): { folder: string; path: string; anchor?: string; page?: string } | null {
  if (!href.startsWith('library:')) return null
  const [target, fragment = ''] = href.slice(8).split('#') as [string, string?]
  const cut = target.indexOf('/')
  const decode = (text: string) => { try { return decodeURIComponent(text) } catch { return text } }
  const parts: string[] = []  // normalised like the backend's posixpath.normpath
  for (const part of decode(cut < 0 ? '' : target.slice(cut + 1)).split('/')) if (part === '..') parts.pop(); else if (part && part !== '.') parts.push(part)
  const folder = decode(cut < 0 ? target : target.slice(0, cut)), path = parts.join('/')
  const page = /^page=(\d+)/.exec(fragment)?.[1]
  return { folder, path, ...(page ? { page } : fragment ? { anchor: decode(fragment) } : {}) }
}
