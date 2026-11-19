/** Frozen P6 library contract (docs/P6_TASK_CONTRACT.md §4, §5): an in-memory folder tree behind strict HTTP handlers. Unexpected calls fail. */
import { expect, vi } from 'vitest'
import { onboarding } from './contract-helpers'
import { failure, reply, type Recorded } from './p2a-mcp-fixture'

export type Folder = { id: string; name: string; path: string; description: string; excluded: string[]; included: string[]; version: number; created_at: string; updated_at: string }
export type Call = Recorded & { query: Record<string, string> }
export const libraryRoot = '/backend/api/v1/library'
const stamp = '2026-10-29T10:00:00.000Z'
export const folderDto = (overrides: Partial<Folder> = {}): Folder => ({ id: '6f0e0d0c-0b0a-4908-8706-050403020100', name: 'Docs', path: '/fixture/Docs', description: 'Team notes', excluded: [], included: [], version: 1, created_at: stamp, updated_at: stamp, ...overrides })
// One registered tree; directories are keys ending in '/', files map to text (kind by extension per §2).
export const tree: Record<string, string> = {
  'readme.md': '# Docs guide\nStart in notes.\n',
  'notes/': '',
  'notes/guide.md': '# Guide page\n\nSee [[Target Note]] for details and [jump down](#setup).\n\n<b id="rawhtml">raw</b>\n\n$$E = mc^2$$\n\n<a id="setup"></a>\n\n## Setup\n\nSetup body.\n',
  'notes/target note.md': '# Target heading\n\nReached through the wiki link.\n',
  'notes/plain.txt': 'plain text body\n',
  'zeta/': '',
}
const kindOf = (path: string) => /\.pdf$/i.test(path) ? 'pdf' : /\.(png|jpe?g|gif|webp)$/i.test(path) ? 'image' : /\.html?$/i.test(path) ? 'html' : 'text'
const base = (path: string) => path.slice(path.lastIndexOf('/') + 1)
function entries(dir: string) {
  const prefix = dir ? `${dir}/` : ''
  const direct = Object.keys(tree).filter((key) => key.startsWith(prefix) && key !== prefix && !key.slice(prefix.length).replace(/\/$/, '').includes('/'))
  const dirs = direct.filter((key) => key.endsWith('/')).map((key) => ({ name: base(key.slice(0, -1)), type: 'dir', modified: stamp }))
  const files = direct.filter((key) => !key.endsWith('/')).map((key) => ({ name: base(key), type: 'file', kind: kindOf(key), size: tree[key].length, modified: stamp }))
  const sort = (a: { name: string }, b: { name: string }) => a.name.localeCompare(b.name)
  const guide = files.find((file) => /^(agents|readme|index)\.md$/i.test(file.name))
  return { dirs: dirs.sort(sort), files: files.sort(sort), guide: guide && { name: guide.name, text: tree[prefix + guide.name] } }
}
let contractViolations: unknown[] = []
export function expectNoContractViolations() {
  expect(contractViolations, 'The UI must only send frozen contract requests').toEqual([])
}
export function mockLibrary(initial: { folders?: Folder[] } = {}) {
  contractViolations = []
  const state = { folders: structuredClone(initial.folders ?? []), calls: [] as Call[] }
  const handle: typeof fetch = async (input, init) => {
    const url = new URL(String(input), window.location.href)
    expect(url.origin).toBe(window.location.origin)
    const method = (init?.method ?? 'GET').toUpperCase()
    const body = init?.body ? JSON.parse(String(init.body)) as Record<string, unknown> : null
    const path = url.pathname, query = Object.fromEntries(url.searchParams)
    if (path === '/backend/api/v1/icons') return new Response(null, { status: 404 })  // v0.30.1: resource icons come from the image cache
    if (path === '/backend/api/v1/resource-order') return new Response(JSON.stringify({ lists: {} }), { status: 200, headers: { 'Content-Type': 'application/json' } })  // v0.30.2: the page's display order
    state.calls.push({ method, path, query, body })
    if (path === '/backend/health' && method === 'GET') return reply({ status: 'ok', instance_id: 'p6-independent-ui' })
    if (method === 'GET' && ['/backend/api/v1/tools', '/backend/api/v1/mcp/servers', '/backend/api/v1/api/connections', '/backend/api/v1/credentials', '/backend/api/v1/skills', '/backend/api/v1/clients', '/backend/api/v1/memory/entries'].includes(path)) return reply({ items: [] })
    if (path === '/backend/api/v1/onboarding' && method === 'GET') return reply(onboarding())
    if (path === `${libraryRoot}/folders` && method === 'GET') return reply({ items: state.folders })
    if (path === `${libraryRoot}/graph/papers` && method === 'GET') return reply({ items: [] })  // P20c: Show in graph asks about the open file
    if (path === `${libraryRoot}/folders` && method === 'POST') {
      expect(Object.keys(body ?? {}).every((key) => ['path', 'name', 'description', 'excluded'].includes(key))).toBe(true)
      const target = String(body?.path ?? '')
      if (!target.startsWith('/')) return failure(422, 'folder_invalid', 'refused')
      const name = String(body?.name ?? base(target.replace(/\/$/, '')))
      if (state.folders.some((item) => item.name === name || item.path === target)) return failure(409, 'folder_exists', 'refused')
      const item = folderDto({ id: `6f0e0d0c-0000-4000-8000-00000000000${state.folders.length + 1}`, name, path: target, description: String(body?.description ?? '') })
      state.folders.push(item)
      return reply(item, 201)
    }
    if (path === `${libraryRoot}/search` && method === 'GET') {
      expect(Object.keys(query).every((key) => ['q', 'folder', 'path', 'limit'].includes(key))).toBe(true)
      const words = (query.q ?? '').toLowerCase().split(/\s+/).filter(Boolean)
      expect(words.length > 0 && query.q.length <= 200).toBe(true)
      const scope = state.folders.filter((item) => !query.folder || item.name === query.folder)
      const files = Object.keys(tree).filter((key) => !key.endsWith('/'))
      const hits = scope.flatMap((item) => [
        ...files.filter((key) => words.every((word) => key.toLowerCase().includes(word))).map((key) => ({ folder: item.name, path: key, kind: 'name' })),
        ...files.flatMap((key) => tree[key].split('\n').flatMap((line, index) => words.every((word) => line.toLowerCase().includes(word)) ? [{ folder: item.name, path: key, kind: 'line', line: index + 1, text: line }] : []))])
      return reply({ hits: hits.slice(0, Number(query.limit ?? 20)), truncated: false, scanned_files: files.length })
    }
    const match = path.match(/^\/backend\/api\/v1\/library\/folders\/([^/]+)(?:\/(entries|read|file))?$/)
    const item = match && state.folders.find((candidate) => candidate.id === match[1])
    if (!match || !item || method !== 'GET' || !match[2]) throw new Error(`Unexpected contract request ${method} ${path}`)
    const rel = query.path ?? ''
    if (match[2] === 'entries') {
      if (rel && !(`${rel}/` in tree)) return failure(404, 'not_found', 'refused')
      const { dirs, files, guide } = entries(rel)
      return reply({ folder: item.name, path: rel, entries: [...dirs, ...files], truncated: false, ...(guide ? { guide } : {}) })
    }
    if (!(rel in tree) || rel.endsWith('/')) return failure(404, 'not_found', 'refused')
    if (match[2] === 'file') return { ok: true, status: 200, headers: new Headers({ 'Content-Type': 'text/plain' }), blob: async () => new Blob([tree[rel]]) } as Response
    const lines = tree[rel].split('\n')
    return reply({ folder: item.name, path: rel, kind: kindOf(rel), total_lines: lines.length, start_line: 1, end_line: lines.length, text: tree[rel], next_start_line: null })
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
  const library = () => state.calls.filter((call) => call.path.startsWith(libraryRoot))
  return { state, fetchMock, library, reads: () => library().filter((call) => call.path.endsWith('/read')).map((call) => call.query.path) }
}
