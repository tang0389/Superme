/** P20c strict fetch fixture (docs/P20C_TASK_CONTRACT.md §2, §4): one Library folder (Wiki: papers/dapo.pdf, rl/dapo.md, rl/grpo.md), a small
 * graph whose papers live only in node details (attached with a role, or cited as a Source), GET /graph/papers?folder&path for Show in graph,
 * DELETE /graph/attachments/{id}, and two Memory entries. Items in `gone` answer 404 (deleted elsewhere). Any other request is a violation. */
import { screen, within } from '@testing-library/react'
import { vi } from 'vitest'
import { onboarding } from './contract-helpers'
import { failure, reply } from './p2a-mcp-fixture'
import { folderDto, libraryRoot } from './p6-library-fixture'

export const graph = `${libraryRoot}/graph`
export const wiki = folderDto({ name: 'Wiki', path: '/fixture/Wiki' })
const memory = '/backend/api/v1/memory'
const at = '2026-11-16T09:00:00.000Z'
const stamps = { created_by: 'codex', updated_by: 'claude-code', created_at: at, updated_at: at }
const head = (id: string, type: string, name: string, extra = {}) => ({ id, type, name, aliases: [] as string[], ...extra })
export const N = { po: head('n-po', 'direction', 'Policy optimization'), dapo: head('n-dapo', 'technique', 'DAPO'), grpo: head('n-grpo', 'technique', 'GRPO'),
  entropy: head('n-entropy', 'problem', 'Entropy collapse', { source: 'paper' }) }
export const P = {
  dapo: { id: 'p-dapo', title: 'DAPO: An Open-Source LLM RL System at Scale', year: 2025, identifiers: [{ type: 'arxiv', value: '2503.14476' }],
    authors: ['Qiying Yu', 'Zheng Zhang'], venue: 'arXiv', locations: [{ folder: 'Wiki', path: 'papers/dapo.pdf', pages: '2' }], ...stamps },
  entropy: { id: 'p-entropy', title: 'The Entropy Mechanism of RL for Reasoning LMs', year: 2025, identifiers: [], authors: ['Ganqu Cui'], venue: 'NeurIPS', locations: [], ...stamps } }
export const E = [['5e4d3c2b-0000-4000-8000-000000000001', 'Close Quillmesh before reopening'], ['5e4d3c2b-0000-4000-8000-000000000002', 'Prefer WAL for concurrent readers']]
  .map(([id, title]) => ({ id, title, approach: 'Open the store from one process.', outcome: 'No lock errors.', scope: 'superme', verified: false, tags: [] as string[],
    source_client: 'codex', pinned: false, suppressed: false, content_hash: id, version: 1, created_at: at, updated_at: at, updated_by: 'codex', use_count: 0, last_used_at: null, details: [] }))
const files: Record<string, string> = { 'rl/dapo.md': '# DAPO notes\n\n## Clip-Higher\nDAPO raises the upper clip range.\n\n## Token-level loss\nLonger responses weigh more.\n',
  'rl/grpo.md': '# GRPO\n\nGroup relative advantages.\n', 'papers/dapo.pdf': '%PDF-1.4' }
const list = <T,>(items: T[]) => ({ items, more: 0 })
const brief = (p: typeof P.dapo) => ({ id: p.id, title: p.title, year: p.year, identifiers: p.identifiers })
const derived: Record<string, string[]> = { direction: ['children', 'problems', 'techniques', 'findings', 'foundations'], technique: ['alternatives', 'foundations', 'followups', 'team_followups'],
  problem: ['solved_by', 'caused_by', 'revealed_by'] }
type Call = { method: string; path: string; query: Record<string, string> }
export let state: { calls: Call[]; violations: string[]; gone: Set<string>; scrolled: string[] }

function pages(id: string) {
  const live = (p: typeof P.dapo) => !state.gone.has(p.id)
  const solves = { id: 'r-solves', type: 'solves', source: N.dapo, target: N.entropy, problem: null, condition: null, source_status: 'paper', ...stamps,
    evidence: { paper: live(P.entropy) ? brief(P.entropy) : null, location: null, quote: null } }  // adapted: the table shows a paper where no location is given
  const based = { id: 'r-based', type: 'based_on', source: N.dapo, target: N.grpo, problem: null, condition: null, source_status: 'quote', ...stamps,
    evidence: { paper: null, location: { folder: 'Wiki', path: 'rl/dapo.md', anchor: 'Clip-Higher' }, quote: 'DAPO raises the upper clip range' } }
  const belongs = { id: 'r-po', type: 'belongs_to', source: N.dapo, target: N.po, problem: null, condition: null, evidence: null, source_status: 'none', ...stamps }
  const node = Object.values(N).find(n => n.id === id)!
  const page = { node: { description: `${node.name} described.`, kind: null, stage: null, condition: null, pages: [], evidence: null, ...stamps, ...node }, papers: list([] as object[]),
    outgoing: list([] as object[]), incoming: list([] as object[]), derived: Object.fromEntries(derived[node.type].map(key => [key, list([])])) }
  const cited = (...papers: (typeof P.dapo)[]) => papers.filter(live).map(paper => ({ paper }))  // adapted: cited papers come apart from attachments
  if (id === N.dapo.id) Object.assign(page, { papers: list([{ attachment: 'a-1', role: 'proposes', paper: P.dapo }].filter(x => live(x.paper))), cited: cited(P.entropy),
    outgoing: list([solves, based, belongs]) })
  if (id === N.entropy.id) Object.assign(page, { cited: cited(P.dapo, P.entropy), incoming: list([solves]),
    node: { ...page.node, evidence: live(P.dapo) ? { paper: brief(P.dapo), location: null, quote: null } : null } })
  return { cited: [], ...page }
}

export function mockAll() {
  state = { calls: [], violations: [], gone: new Set(), scrolled: [] }
  vi.spyOn(HTMLElement.prototype, 'scrollIntoView').mockImplementation(function (this: HTMLElement) { state.scrolled.push(this.textContent ?? '') })
  Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: vi.fn(() => 'blob:superme/p20c') })
  Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: vi.fn() })
  vi.stubGlobal('fetch', vi.fn<typeof fetch>(async (input, init) => {
    const url = new URL(String(input), window.location.href), method = (init?.method ?? 'GET').toUpperCase(), path = url.pathname, query = Object.fromEntries(url.searchParams)
    const id = path.split('/').pop()!, nodes = Object.values(N).filter(n => !state.gone.has(n.id))
    state.calls.push({ method, path, query })
    if (path === '/backend/health') return reply({ status: 'ok', instance_id: 'p20c-independent-ui' })
    if (path === '/backend/api/v1/onboarding') return reply(onboarding())
    if (method === 'GET' && path === `${memory}/entries`) return reply({ items: E.filter(e => !state.gone.has(e.id) && !query.suppressed && !query.unfiled) })
    if (method === 'GET' && path === `${memory}/topics`) return reply({ items: [], unfiled: E.length })
    const entry = E.find(e => path.startsWith(`${memory}/entries/${e.id}`))
    if (method === 'GET' && entry) return state.gone.has(entry.id) ? failure(404, 'not_found', 'Entry was not found.') : reply(path.endsWith('/history') ? { items: [] } : { ...entry, topics: [] })
    if (method === 'GET' && !path.startsWith(libraryRoot) && !path.startsWith(memory)) return reply({ items: [] })
    if (method === 'GET' && path === `${libraryRoot}/folders`) return reply({ items: [wiki] })
    const file = path.match(/^\/backend\/api\/v1\/library\/folders\/[^/]+\/(entries|read|file)$/)?.[1]
    if (method === 'GET' && file === 'entries') {
      const dir = query.path ?? '', inside = Object.keys(files).filter(key => dir && key.startsWith(`${dir}/`))
      return reply({ folder: 'Wiki', path: dir, truncated: false, hidden: false, entries: dir ? inside.map(key => ({ name: key.split('/').pop(), type: 'file', kind: key.endsWith('.pdf') ? 'pdf' : 'text', size: 9, modified: at, hidden: false }))
        : ['papers', 'rl'].map(name => ({ name, type: 'dir', modified: at, hidden: false })) })
    }
    if (method === 'GET' && file === 'read' && files[query.path]) return reply({ folder: 'Wiki', path: query.path, kind: 'text', total_lines: 7, start_line: 1, end_line: 7, text: files[query.path], next_start_line: null, hidden: false })
    if (method === 'GET' && file === 'file' && files[query.path]) return { ok: true, status: 200, headers: new Headers({ 'Content-Type': 'application/pdf' }), blob: async () => new Blob([files[query.path]]) } as Response
    if (method === 'GET' && path === graph) return reply({ counts: { direction: 1, problem: 1, technique: 2, finding: 0, paper: 2 }, directions: [{ ...N.po, children: [] }] })
    if (method === 'GET' && path === `${graph}/nodes`) return reply(Object.fromEntries((query.type ? [query.type] : ['direction', 'problem', 'technique', 'finding'])
      .map(type => [type, list(nodes.filter(n => n.type === type).map(n => ({ ...n, parents: [] })))])))
    if (method === 'GET' && path === `${graph}/map`) return state.gone.has(query.node) ? failure(404, 'not_found', 'Node was not found.') : reply({ nodes, relations: [], more: 0 })  // P20: a deleted centre is 404
    if (method === 'GET' && path === `${graph}/search`) return reply({ nodes: nodes.filter(n => n.name.toLowerCase().includes(query.q.toLowerCase())), papers: [brief(P.entropy)] })
    if (method === 'GET' && path === `${graph}/log`) return reply({ items: [], next: null })
    if (method === 'GET' && path === `${graph}/papers` && query.folder === wiki.id && query.path)
      return reply({ items: query.path === 'papers/dapo.pdf' && !state.gone.has(P.dapo.id) ? [{ paper: brief(P.dapo), uses: [{ node: N.dapo, role: 'proposes' }, { node: N.entropy, role: null }] }] : [] })  // adapted: {paper, uses}
    if (method === 'GET' && path === `${graph}/nodes/${id}` && Object.values(N).some(n => n.id === id)) return state.gone.has(id) ? failure(404, 'not_found', 'Node was not found.') : reply(pages(id))
    if (method === 'DELETE' && path === `${graph}/attachments/a-1` && !state.gone.has(P.dapo.id)) { state.gone.add(P.dapo.id); return reply(null, 204) }  // supervisor (user 2026-11-16): taken off its node, unused, it goes
    state.violations.push(`${method} ${path}${url.search}`)
    return failure(400, 'unexpected', 'Not in the P20c fixture')
  }))
}

export const side = () => within(screen.getByRole('complementary', { name: 'Graph browser' }))
export const browser = () => within(screen.getByRole('complementary', { name: 'Library browser' }))
export const svg = () => screen.getByRole('group', { name: /^Map around /, hidden: true })  // also behind an open dialog
// v0.30.1 (user 2026-11-18): with nothing selected the Graph shows its browser and nothing on the right
export const blank = () => !!screen.queryByRole('complementary', { name: 'Graph browser' }) && !screen.queryByRole('group', { name: /^Map around /, hidden: true }) && !screen.queryByRole('button', { name: 'Details' })
export const button = (name: string | RegExp) => screen.getByRole('button', { name })
export const writes = () => state.calls.filter(call => call.method !== 'GET').map(call => `${call.method} ${call.path}`)
