import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import { onboarding } from './contract-helpers'
import { failure, reply } from './p2a-mcp-fixture'
import { folderDto, libraryRoot } from './p6-library-fixture'

// P19 contract §6 (docs/P19_STATUS.md Design shapes): the Graph view of the Library page over a strict fetch fixture: the direction tree,
// node pages with Hidden marks, search with the type filter, deleting a node or a relation after confirmation, the Log
// (newest first, Load more with `before`, a node's own log with `item`) and a location opening the Library reader. Any other request is a violation.
// P20c (user 2026-11-16): a node page is the Details dialog opened from the map; there is no paper page, and a paper (with its locations)
// shows in the Papers section of its nodes' details.
const graph = `${libraryRoot}/graph`
const wiki = folderDto({ name: 'Wiki', path: '/fixture/Wiki' })
const at = '2026-11-14T09:00:00.000Z'
const stamps = { created_by: 'codex', updated_by: 'codex', created_at: at, updated_at: at }
const head = (id: string, type: string, name: string, extra: Record<string, unknown> = {}) => ({ id, type, name, aliases: [] as string[], ...extra })
const N = { root: head('n-root', 'direction', 'Reinforcement learning for LLMs'), po: head('n-po', 'direction', 'Policy optimization'),
  agents: head('n-agents', 'direction', 'Agentic RL'), dapo: head('n-dapo', 'technique', 'DAPO', { aliases: ['Decoupled Clip'] }),
  grpo: head('n-grpo', 'technique', 'GRPO'), ppo: head('n-ppo', 'technique', 'PPO'), clipcov: head('n-clipcov', 'technique', 'Clip-Cov'),
  entropy: head('n-entropy', 'problem', 'Entropy collapse', { source: 'quote' }), length: head('n-length', 'problem', 'Length bias', { source: 'none' }),
  secret: head('n-secret', 'problem', 'Entropy drops early', { source: 'quote', hidden: true }) }
const dapoPaper = { id: 'p-dapo', title: 'DAPO: An Open-Source LLM RL System at Scale', year: 2025, identifiers: [{ type: 'arxiv', value: '2503.14476' }] }
const entropyPaper = { id: 'p-entropy', title: 'The Entropy Mechanism of RL for Reasoning LMs', year: 2025, identifiers: [] }
const dapoInfo = { ...dapoPaper, authors: ['Qiying Yu'], venue: 'arXiv', locations: [{ folder: 'Wiki', path: 'papers/dapo.pdf', pages: '2' }], updated_by: 'codex', updated_at: at }  // P20c: the node page carries what the paper page showed
const list = <T,>(items: T[]) => ({ items, more: 0 })
const relation = (id: string, type: string, source: object, target: object, evidence: object | null, status: string, extra = {}) =>
  ({ id, type, source, target, problem: null, condition: null, evidence, source_status: status, ...stamps, ...extra })
const relations = [
  relation('r-solves', 'solves', N.dapo, N.entropy, { paper: null, location: { folder: 'Wiki', path: 'rl/dapo.md', anchor: 'Clip-Higher' }, quote: 'the policy does not collapse into low entropy' }, 'quote'),
  relation('r-based', 'based_on', N.dapo, N.grpo, null, 'none'),
  relation('r-hidden', 'solves', N.dapo, N.secret, { paper: null, location: { folder: 'Wiki', path: 'private/notes.md', anchor: 'Entropy', hidden: true }, quote: 'Policy entropy drops sharply' }, 'quote', { hidden: true })]
const node = (base: object, extra: object = {}) => ({ description: null, kind: null, stage: null, condition: null, pages: [], evidence: null, ...stamps, ...base, ...extra })
const pages: Record<string, () => object> = {
  'n-po': () => ({ node: node(N.po, { pages: [{ folder: 'Wiki', path: 'rl/grpo.md' }, { folder: 'Shelf', path: 'survey.md', missing: true }] }), papers: list([]),
    outgoing: list([relation('r-po', 'belongs_to', N.po, N.root, null, 'none')]), incoming: list([]),
    derived: { children: list([]), problems: list([N.entropy, N.length]), techniques: list([N.dapo, N.grpo, N.ppo]), findings: list([]), foundations: list([N.ppo]) } }),
  'n-dapo': () => ({ node: node(N.dapo, { description: 'Raises the upper clip range.', kind: 'method', stage: 'post_training' }),
    papers: list([{ attachment: 'a-1', role: 'proposes', paper: dapoInfo }]), cited: [], outgoing: list(relations.filter(r => !state.deleted.has(r.id))), incoming: list([]),
    derived: { alternatives: list([N.clipcov]), foundations: list([N.grpo, N.ppo]), followups: list([]), team_followups: list([]) } }),
}
const log = Array.from({ length: 53 }, (_, n) => ({ id: 53 - n, time: new Date(Date.parse(at) + (53 - n) * 60000).toISOString(), client: n % 2 ? 'codex' : 'user',
  op: n ? 'create' : 'delete', kind: 'node', item: `n-${53 - n}`, before: n ? null : { name: 'Old node' }, after: n ? { name: `Node ${53 - n}` } : null, cascade: null }))
const nodeLog = [{ id: 60, time: at, client: 'claude-code', op: 'update', kind: 'node', item: 'n-dapo', before: { name: 'DAPO', description: 'old' }, after: { name: 'DAPO', description: 'Raises the upper clip range.' }, cascade: null },
  { id: 59, time: at, client: 'codex', op: 'create', kind: 'node', item: 'n-dapo', before: null, after: { name: 'DAPO' }, cascade: null }]
const files: Record<string, string> = { 'rl/dapo.md': '# DAPO notes\n\n## Clip-Higher\nDAPO raises the upper clip range.\n\n## Token-level loss\nLonger responses weigh more.\n', 'papers/dapo.pdf': '%PDF-1.4' }
type Call = { method: string; path: string; query: Record<string, string> }
let state: { calls: Call[]; violations: string[]; deleted: Set<string> }

function mockGraph() {
  state = { calls: [], violations: [], deleted: new Set() }
  vi.stubGlobal('fetch', vi.fn<typeof fetch>(async (input, init) => {
    const url = new URL(String(input), window.location.href), method = (init?.method ?? 'GET').toUpperCase()
    const path = url.pathname, query = Object.fromEntries(url.searchParams)
    state.calls.push({ method, path, query })
    if (path === '/backend/health') return reply({ status: 'ok', instance_id: 'p19-independent-ui' })
    if (path === '/backend/api/v1/onboarding') return reply(onboarding())
    if (method === 'GET' && !path.startsWith(libraryRoot)) return reply({ items: [] })
    if (method === 'GET' && path === `${libraryRoot}/folders`) return reply({ items: [wiki] })
    const file = path.match(/^\/backend\/api\/v1\/library\/folders\/[^/]+\/(entries|read|file)$/)?.[1]
    if (method === 'GET' && file === 'entries') {
      const dir = query.path ?? '', inside = Object.keys(files).filter(key => key.startsWith(dir ? `${dir}/` : '') && !key.slice(dir ? dir.length + 1 : 0).includes('/'))
      return reply({ folder: 'Wiki', path: dir, truncated: false, hidden: false, entries: dir ? inside.map(key => ({ name: key.split('/').pop(), type: 'file', kind: key.endsWith('.pdf') ? 'pdf' : 'text', size: 9, modified: at, hidden: false }))
        : ['papers', 'rl'].map(name => ({ name, type: 'dir', modified: at, hidden: false })) })
    }
    if (method === 'GET' && file === 'read' && files[query.path]) return reply({ folder: 'Wiki', path: query.path, kind: 'text', total_lines: 7, start_line: 1, end_line: 7, text: files[query.path], next_start_line: null, hidden: false })
    if (method === 'GET' && file === 'file' && files[query.path]) return { ok: true, status: 200, headers: new Headers({ 'Content-Type': 'application/pdf' }), blob: async () => new Blob([files[query.path]]) } as Response
    if (method === 'GET' && path === graph) return reply({ counts: { direction: 3, problem: 3, technique: 4, finding: 0, paper: 2 },  // P20b: no unsourced count
      directions: [{ ...N.root, children: [{ ...N.po, children: [] }] }, { ...N.agents, children: [] }].filter(d => !state.deleted.has(d.id)) })
    if (method === 'GET' && path === `${graph}/search`) {
      const q = (query.q ?? '').toLowerCase()
      return reply({ nodes: Object.values(N).filter(n => n.name.toLowerCase().includes(q) && !state.deleted.has(n.id)), papers: [dapoPaper, entropyPaper].filter(p => p.title.toLowerCase().includes(q)) })
    }
    if (method === 'GET' && path === `${graph}/nodes`) return reply(Object.fromEntries((query.type ? [query.type] : ['direction', 'problem', 'technique', 'finding']).map(kind => [kind, list(Object.values(N).filter(n => n.type === kind && !state.deleted.has(n.id)).sort((a, b) => a.name.localeCompare(b.name))
      .map(n => ({ ...n, parents: n.id === N.po.id ? [N.root.id] : n.id === N.dapo.id ? [N.grpo.id] : [] })))])))  // P20: lists by type with same-type parents
    if (method === 'GET' && path === `${graph}/map`) return reply({ nodes: Object.values(N).filter(n => !state.deleted.has(n.id)), relations: [], more: 0 })  // P20: the map around the selected node
    if (method === 'GET' && path === `${graph}/papers` && query.folder && query.path) return reply({ items: [] })  // P20c: Files' Show in graph for the open file
    if (method === 'GET' && path === `${graph}/log`) {
      if (query.item) return reply({ items: nodeLog.filter(row => row.item === query.item), next: null })
      const older = log.filter(row => !query.before || row.id < Number(query.before)), page = older.slice(0, 50)
      return reply({ items: page, next: older.length > 50 ? page.at(-1)!.id : null })
    }
    const [, kind, id] = path.match(/^\/backend\/api\/v1\/library\/graph\/(nodes|papers|relations)\/([^/]+)$/) ?? []
    if (method === 'GET' && kind === 'nodes' && pages[id]) return state.deleted.has(id) ? failure(404, 'not_found', 'Node was not found.') : reply(pages[id]())
    if (method === 'DELETE' && (kind === 'nodes' || kind === 'relations') && !state.deleted.has(id)) {
      state.deleted.add(id)
      return reply(null, 204)
    }
    state.violations.push(`${method} ${path}`)
    throw new Error(`Unexpected request ${method} ${path}`)
  }))
}

beforeEach(() => { window.history.replaceState({}, '', '/library'); mockGraph() })
afterEach(() => expect(state.violations, 'The UI must only send P19 contract requests').toEqual([]))
const side = () => within(screen.getByRole('complementary', { name: 'Graph browser' }))
const page = () => within(screen.getByRole('article', { name: 'Graph page' }))
const details = () => within(screen.getByRole('dialog', { name: 'Details' }))  // P20c: the node page; while open, the rest of the window is inert
const section = (name: string) => within(details().getByRole('region', { name }))
const names = (scope: ReturnType<typeof within>) => scope.getAllByRole('button').map((button: HTMLElement) => button.textContent)
const writes = () => state.calls.filter(call => call.method !== 'GET').map(call => `${call.method} ${call.path}`)
const graphReads = () => [...new Set(state.calls.filter(call => call.method === 'GET' && call.path.startsWith(graph)).map(call => call.path.slice(graph.length) + new URLSearchParams(call.query).toString().replace(/^./, s => `?${s}`)))]
// P20 (user 2026-11-15): the sidebar starts with closed type groups. P20c: the right side is the map; its Details button opens the dialog.
const directionsGroup = async (user: ReturnType<typeof userEvent.setup>) => user.click(await side().findByRole('button', { name: /^Directions/ }))
const toDetails = async (user: ReturnType<typeof userEvent.setup>) => { await user.click(await page().findByRole('button', { name: 'Details' })); await screen.findByRole('dialog', { name: 'Details' }) }
async function openDapo(user: ReturnType<typeof userEvent.setup>) {
  render(<App />)
  await user.click(await screen.findByRole('button', { name: 'Graph' }))
  await directionsGroup(user)
  await user.click(await side().findByRole('button', { name: 'Expand Reinforcement learning for LLMs' }))
  await user.click(await side().findByRole('button', { name: /^Policy optimization/ }))
  await toDetails(user)
  expect(await details().findByRole('heading', { name: 'Policy optimization' })).toBeVisible()
  await user.click(section('Techniques').getByRole('button', { name: 'DAPO' }))
  expect(await details().findByRole('heading', { name: 'DAPO' })).toBeVisible()
}

describe('P19 Library Graph view (contract §6)', () => {
  it('browses the direction tree to a node page with relations, papers, derived lists, source badges and Hidden marks', async () => {
    const user = userEvent.setup()
    render(<App />)
    await user.click(await screen.findByRole('button', { name: 'Graph' }))
    await directionsGroup(user)
    expect(await side().findByRole('button', { name: /^Reinforcement learning for LLMs/ })).toBeVisible()
    expect(side().queryByRole('button', { name: /^Policy optimization/ })).toBeNull()
    expect(side().getByText('10 nodes')).toBeVisible()  // P20c: papers are not counted; they are no sidebar item
    await user.click(side().getByRole('button', { name: 'Expand Reinforcement learning for LLMs' }))
    await user.click(await side().findByRole('button', { name: /^Policy optimization/ }))
    await toDetails(user)
    expect(await details().findByRole('heading', { name: 'Policy optimization' })).toBeVisible()
    expect(within(details().getByRole('table', { name: 'Relations' })).queryByText('Unsourced')).toBeNull()  // P20 (user 2026-11-15): its belongs_to has no source and no badge
    expect([names(section('Techniques')), names(section('Problems')), names(section('Foundations'))]).toEqual([['DAPO', 'GRPO', 'PPO'], ['Entropy collapse', 'Length bias'], ['PPO']])
    await user.click(section('Techniques').getByRole('button', { name: 'DAPO' }))  // P20c: the dialog shows the node picked inside it
    expect(await details().findByRole('heading', { name: 'DAPO' })).toBeVisible()
    expect(details().getByText('Raises the upper clip range.')).toBeVisible()
    const [solves, based, hidden] = within(details().getByRole('table', { name: 'Relations' })).getAllByRole('row').slice(1)  // supervisor: relations became one framed table (UI review)
    expect(within(solves).getByText('Quote')).toBeVisible()
    expect(solves.querySelector('[title="the policy does not collapse into low entropy"]')).not.toBeNull()  // the quote is the location's tooltip
    expect(within(based).queryByText('Unsourced')).toBeNull()  // P20b (user 2026-11-16): no Unsourced badge
    expect(within(hidden).getAllByText('Hidden').length).toBeGreaterThan(0)
    expect(within(solves).queryByText('Hidden')).toBeNull()
    await user.click(section('Papers').getByRole('button', { name: `Details of ${dapoPaper.title}` }))  // P20c: a paper row opens to its details
    expect(section('Papers').getByRole('listitem')).toHaveTextContent(/DAPO: An Open-Source LLM RL System at Scale.*Proposes.*Qiying Yu.*arxiv:2503\.14476/)
    expect([names(section('Alternatives')), names(section('Foundations'))]).toEqual([['Clip-Cov'], ['GRPO', 'PPO']])
    expect(details().queryByRole('region', { name: 'Follow-ups' })).toBeNull()
    expect(writes()).toEqual([])
    expect(graphReads().filter(read => !read.startsWith('/map') && read !== '/nodes')).toEqual(['?depth=4', '/nodes/n-po', '/nodes/n-dapo'])  // adapted: the overview asks for the default depth explicitly; P20: the map before a selection and the lists by type
  })

  it('searches with the node type filter', async () => {  // P20b (user 2026-11-16): the Unsourced list is gone
    const user = userEvent.setup()
    render(<App />)
    await user.click(await screen.findByRole('button', { name: 'Graph' }))
    await user.type(await side().findByRole('searchbox', { name: 'Search graph' }), 'entropy')
    expect(await side().findByText('Results')).toBeVisible()  // P20c: results list only nodes, so wait for the Results heading, not a paper row
    expect(side().getByRole('button', { name: /^Entropy collapse/ })).toBeVisible()
    const hiddenRow = side().getByRole('button', { name: /^Entropy drops early/ })
    expect(within(hiddenRow).getByText('Hidden')).toBeVisible()
    expect(state.calls.filter(call => call.path === `${graph}/search`).at(-1)?.query).toEqual({ q: 'entropy' })
    await user.selectOptions(side().getByRole('combobox', { name: 'Node type' }), 'problem')
    expect(side().getByRole('button', { name: /^Entropy collapse/ })).toBeVisible()
    await user.selectOptions(side().getByRole('combobox', { name: 'Node type' }), 'technique')
    expect(side().getByText('No matches')).toBeVisible()
    await user.click(side().getByRole('button', { name: 'Clear search' }))
    expect(side().queryByRole('button', { name: 'Unsourced' })).toBeNull()
    expect(writes()).toEqual([])
  })

  it('deletes a relation and then the node only after confirming, and Cancel sends nothing', async () => {
    const user = userEvent.setup()
    await openDapo(user)
    await user.click(details().getByRole('button', { name: 'Delete relation Based on GRPO' }))
    expect(screen.getByRole('dialog', { name: 'Delete this relation?' })).toHaveTextContent('"DAPO based on GRPO" will be deleted.')  // adjusted (user 2026-11-16): a dialog as on the Memory page
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog', { name: 'Delete this relation?' })).toBeNull()  // P20c: the Details dialog stays open
    expect(writes()).toEqual([])
    await user.click(details().getByRole('button', { name: 'Delete relation Based on GRPO' }))
    await user.click(screen.getByRole('button', { name: 'Confirm delete' }))
    await waitFor(() => expect(section('Relations').queryByRole('button', { name: 'GRPO' })).toBeNull())
    expect(within(details().getByRole('table', { name: 'Relations' })).getAllByRole('row').slice(1)).toHaveLength(2)
    await user.click(details().getByRole('button', { name: 'Delete DAPO' }))
    expect(screen.getByRole('dialog', { name: 'Delete this node?' })).toHaveTextContent('with its relations and attachments')
    await user.click(screen.getByRole('button', { name: 'Confirm delete' }))
    await waitFor(() => expect([!!screen.queryByRole('dialog', { name: 'Details' }), page().queryByRole('group', { name: /^Map around / })]).toEqual([false, null]))  // P20c: the dialog closed; v0.30.1: nothing on the right
    expect(writes()).toEqual([`DELETE ${graph}/relations/r-based`, `DELETE ${graph}/nodes/n-dapo`])
  })

  it('lists the Log newest first, expands a row to before and after, loads more with before, and shows one node’s log', async () => {
    const user = userEvent.setup()
    await openDapo(user)
    await user.keyboard('{Escape}')  // P20c: close the Details dialog to reach the sidebar
    await user.click(await side().findByRole('button', { name: 'Log' }))
    const dialog = within(await screen.findByRole('dialog', { name: 'Log' }))
    const rows = () => dialog.getAllByRole('row').slice(1).filter(row => row.querySelectorAll('td').length === 4)
    await waitFor(() => expect(rows()).toHaveLength(50))
    expect([...rows()[0].querySelectorAll('td')].slice(1).map(cell => cell.textContent)).toEqual(['User', 'Delete', 'Node · Old node'])
    expect([...rows()[1].querySelectorAll('td')].slice(1).map(cell => cell.textContent)).toEqual(['codex', 'Create', 'Node · Node 52'])
    expect(rows()[0].querySelector('time')?.getAttribute('dateTime')).toBe(log[0].time)
    await user.click(within(rows()[0]).getByRole('button'))
    expect(within(rows()[0]).getByRole('button')).toHaveAttribute('aria-expanded', 'true')
    expect(dialog.getByText('Before')).toBeVisible()
    expect(dialog.queryByText('After')).toBeNull()
    expect(dialog.getByText(/"name": "Old node"/)).toBeVisible()
    await user.click(dialog.getByRole('button', { name: 'Load more' }))
    await waitFor(() => expect(rows()).toHaveLength(53))
    expect(dialog.queryByRole('button', { name: 'Load more' })).toBeNull()
    await user.keyboard('{Escape}')
    await toDetails(user)
    await user.click(await details().findByRole('button', { name: 'Log of DAPO' }))
    const own = within(await screen.findByRole('dialog', { name: 'Log' }))
    await waitFor(() => expect(own.getAllByRole('row').slice(1).map(row => row.querySelectorAll('td')[2]?.textContent)).toEqual(['Update', 'Create']))
    expect(state.calls.filter(call => call.path === `${graph}/log`).map(call => call.query)).toEqual([{}, { before: '4' }, { item: 'n-dapo' }])
  })

  it('opens a location in the Library reader at its anchor or PDF page, and a location in a removed folder cannot open', async () => {
    const scrolled: string[] = []
    vi.spyOn(HTMLElement.prototype, 'scrollIntoView').mockImplementation(function (this: HTMLElement) { scrolled.push(this.textContent ?? '') })
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: vi.fn(() => 'blob:superme/p19') })
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: vi.fn() })
    const user = userEvent.setup()
    await openDapo(user)
    await user.click(section('Relations').getByRole('button', { name: 'Wiki / rl/dapo.md #Clip-Higher' }))
    const reader = within(await screen.findByRole('article', { name: 'Reader' }))
    expect(await reader.findByRole('heading', { name: 'dapo.md' })).toBeVisible()
    await waitFor(() => expect(scrolled).toContain('Clip-Higher'))
    expect(state.calls.some(call => call.path.endsWith('/read') && call.query.path === 'rl/dapo.md')).toBe(true)
    await user.click(screen.getByRole('button', { name: 'Graph' }))
    await toDetails(user)
    expect(await details().findByRole('heading', { name: 'DAPO' })).toBeVisible()
    await user.click(section('Papers').getByRole('button', { name: 'Wiki / papers/dapo.pdf p. 2' }))  // P20c: no paper page; its row holds the location
    expect(await screen.findByTitle('dapo.pdf')).toHaveAttribute('src', 'blob:superme/p19#page=2')
    expect(state.calls.some(call => call.path.endsWith('/file') && call.query.path === 'papers/dapo.pdf')).toBe(true)
    await user.click(screen.getByRole('button', { name: 'Graph' }))
    await directionsGroup(user)
    await user.click(await side().findByRole('button', { name: 'Expand Reinforcement learning for LLMs' }))
    await user.click(await side().findByRole('button', { name: /^Policy optimization/ }))
    await toDetails(user)
    const places = await waitFor(() => section('Pages').getAllByRole('listitem'))
    expect(within(places[0]).getByRole('button', { name: 'Wiki / rl/grpo.md' })).toBeVisible()
    expect(within(places[1]).queryByRole('button')).toBeNull()
    expect(places[1]).toHaveTextContent('Shelf / survey.md')
    expect(within(places[1]).getByText('Unavailable')).toBeVisible()
    expect(writes()).toEqual([])
  })
})
