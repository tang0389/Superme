/** P17 Library settings and "Hidden from Agents" (docs/P17_TASK_CONTRACT.md §2, §4): one folder over a small tree whose `hidden` marks
 * follow the §2 rules, plus PATCH, PUT …/hidden and DELETE. Any other library request is recorded as a violation. */
import { expect, vi } from 'vitest'
import { onboarding } from './contract-helpers'
import { reply, type Recorded } from './p2a-mcp-fixture'
import { folderDto, libraryRoot } from './p6-library-fixture'

export type Folder = ReturnType<typeof folderDto> & { included: string[] }
export type Call = Recorded & { query: Record<string, string> }
export const folder = (excluded: string[], included: string[], version = 1): Folder => ({ ...folderDto({ excluded, version }), included })
const tree = ['outputs/', 'outputs/run1/', 'outputs/run2/', 'notes.md', 'outputs/run1/a.txt', 'outputs/run2/a.txt']
const parent = (path: string) => path.slice(0, Math.max(path.lastIndexOf('/'), 0))
// §2: the rule on a path or on its nearest ancestor decides; a directory with a visible rule below it is visible as well.
function ruled(rules: Folder, path: string): boolean {
  for (let at = path; at; at = parent(at)) if (rules.excluded.includes(at) || rules.included.includes(at)) return rules.excluded.includes(at)
  return false
}
const hidden = (rules: Folder, path: string) => ruled(rules, path) && !rules.included.some((rule) => rule.startsWith(`${path}/`))
function set(rules: Folder, path: string, hide: boolean) {
  const keep = (list: string[]) => list.filter((rule) => rule !== path && !rule.startsWith(`${path}/`))
  const next = { ...rules, excluded: keep(rules.excluded), included: keep(rules.included) }
  if (ruled(next, parent(path)) !== hide) (hide ? next.excluded : next.included).push(path)
  return next
}
let violations: unknown[] = []
export const expectNoViolations = () => expect(violations, 'The UI must only send P17 contract requests').toEqual([])
export function mockSettings(initial: Folder) {
  violations = []
  const state = { folders: [structuredClone(initial)], calls: [] as Call[] }
  vi.stubGlobal('fetch', vi.fn<typeof fetch>(async (input, init) => {
    const url = new URL(String(input), window.location.href)
    const method = (init?.method ?? 'GET').toUpperCase(), path = url.pathname, query = Object.fromEntries(url.searchParams)
    const body = init?.body ? JSON.parse(String(init.body)) as Record<string, unknown> : null
    state.calls.push({ method, path, query, body })
    if (path === '/backend/health') return reply({ status: 'ok', instance_id: 'p17-independent-ui' })
    if (path === '/backend/api/v1/onboarding') return reply(onboarding())
    if (method === 'GET' && !path.startsWith(libraryRoot)) return reply({ items: [] })
    if (method === 'GET' && path === `${libraryRoot}/folders`) return reply({ items: state.folders })
    if (method === 'GET' && path === `${libraryRoot}/graph/papers`) return reply({ items: [] })  // P20c: Show in graph asks about the open file
    const [, id, action = ''] = path.match(/^\/backend\/api\/v1\/library\/folders\/([^/]+)(?:\/(entries|read|hidden))?$/) ?? []
    const item = state.folders.find((candidate) => candidate.id === id)
    const route = `${method} ${action}`
    if (!item || (route !== 'GET entries' && route !== 'GET read' && body?.expected_version !== item.version && query.expected_version !== String(item.version))) {
      violations.push(`${method} ${path}`)
      throw new Error(`Unexpected request ${method} ${path}`)
    }
    const save = (next: Folder) => reply(state.folders[0] = { ...next, version: item.version + 1 })
    if (route === 'PATCH ') {
      const { expected_version: _version, ...fields } = body ?? {}
      return save({ ...item, ...fields } as Folder)
    }
    if (route === 'PUT hidden') return save(set(item, String(body?.path), body?.hidden === true))
    if (route === 'DELETE ') {
      state.folders = []
      return reply(null, 204)
    }
    const at = query.path ?? ''
    if (route === 'GET read') return reply({ folder: item.name, path: at, kind: 'text', total_lines: 1, start_line: 1, end_line: 1, text: `Body of ${at}`, next_start_line: null, hidden: hidden(item, at) })
    const entries = tree.filter((key) => parent(key.replace(/\/$/, '')) === at).map((key) => {
      const rel = key.replace(/\/$/, ''), name = rel.slice(rel.lastIndexOf('/') + 1)
      return { name, type: key.endsWith('/') ? 'dir' : 'file', modified: initial.created_at, hidden: hidden(item, rel), ...(key.endsWith('/') ? {} : { kind: 'text', size: 9 }) }
    })
    return reply({ folder: item.name, path: at, entries, truncated: false, hidden: at ? hidden(item, at) : false })
  }))
  return { state, writes: () => state.calls.filter((call) => call.method !== 'GET' && call.path.startsWith(libraryRoot)) }
}
