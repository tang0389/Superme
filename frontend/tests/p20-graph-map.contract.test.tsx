import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import { accessibleName, onboarding } from './contract-helpers'
import { reply } from './p2a-mcp-fixture'
import { folderDto, libraryRoot } from './p6-library-fixture'

// P20 contract §3 over a strict fetch fixture (protocol simulation in jsdom): nothing with nothing selected (v0.30.1), the two layers around
// a selected node, focusable "type name" node buttons that select on click or Enter, the legend, "+N more", hidden marks, and
// the same positions for the same data. Adapted after reading the implementation: map names, hover texts, aria-pressed, transforms.
// P20c (user 2026-11-16): the right side is always the map (no Map / Details switch, no paper page); a Details button opens the node's details.
const graph = `${libraryRoot}/graph`
const at = '2026-11-15T09:00:00.000Z'
const stamps = { created_by: 'codex', updated_by: 'codex', created_at: at, updated_at: at }
const head = (id: string, type: string, name: string, extra = {}) => ({ id, type, name, aliases: [] as string[], ...extra })
const N: Record<string, ReturnType<typeof head>> = Object.fromEntries([head('n-root', 'direction', 'Reinforcement learning for LLMs'),
  head('n-po', 'direction', 'Policy optimization'), head('n-agents', 'direction', 'Agentic RL'), head('n-dapo', 'technique', 'DAPO'), head('n-grpo', 'technique', 'GRPO'),
  head('n-entropy', 'problem', 'Entropy collapse', { source: 'quote' }), head('n-secret', 'problem', 'Entropy drops early', { source: 'quote', hidden: true }),
  head('n-finding', 'finding', 'Clipping keeps entropy up', { source: 'none' })].map(n => [n.id, n]))
const R = ([['n-po', 'belongs_to', 'n-root'], ['n-dapo', 'belongs_to', 'n-po'], ['n-grpo', 'belongs_to', 'n-po'], ['n-entropy', 'belongs_to', 'n-po'], ['n-dapo', 'based_on', 'n-grpo'],
  ['n-dapo', 'solves', 'n-entropy'], ['n-dapo', 'solves', 'n-secret', true], ['n-finding', 'inspires', 'n-dapo']] as [string, string, string, boolean?][])
  .map(([source, type, target, hidden], i) => ({ id: `r-${i}`, type, source, target, ...(hidden ? { hidden } : {}) }))
const around: Record<string, string[]> = { '': Object.keys(N), 'n-root': ['n-root', 'n-po', 'n-dapo', 'n-entropy', 'n-grpo'],
  'n-po': ['n-po', 'n-root', 'n-dapo', 'n-entropy', 'n-grpo', 'n-finding', 'n-secret'], 'n-agents': ['n-agents'], 'n-finding': ['n-finding', 'n-dapo'] }
const list = <T,>(items: T[]) => ({ items, more: 0 })
const derived: Record<string, string[]> = { direction: ['children', 'problems', 'techniques', 'findings', 'foundations'], technique: ['alternatives', 'foundations', 'followups', 'team_followups'],
  problem: ['solved_by', 'caused_by', 'revealed_by'], finding: ['inspires', 'supported_by', 'refuted_by'] }
type Call = { method: string; path: string; query: Record<string, string> }
let state: { calls: Call[]; violations: string[] }

function mockGraph() {
  state = { calls: [], violations: [] }
  vi.stubGlobal('fetch', vi.fn<typeof fetch>(async (input, init) => {
    const url = new URL(String(input), window.location.href), method = (init?.method ?? 'GET').toUpperCase()
    const path = url.pathname, query = Object.fromEntries(url.searchParams), id = path.split('/').pop()!
    state.calls.push({ method, path, query })
    if (path === '/backend/health') return reply({ status: 'ok', instance_id: 'p20-independent-ui' })
    if (path === '/backend/api/v1/onboarding') return reply(onboarding())
    if (method === 'GET' && !path.startsWith(libraryRoot)) return reply({ items: [] })
    if (method === 'GET' && path === `${libraryRoot}/folders`) return reply({ items: [folderDto({ name: 'Wiki', path: '/fixture/Wiki' })] })
    if (method === 'GET' && path.endsWith('/entries')) return reply({ folder: 'Wiki', path: '', truncated: false, hidden: false, entries: [] })
    if (method === 'GET' && path === graph) return reply({ counts: { direction: 3, problem: 0, technique: 0, finding: 0, paper: 0 }, unsourced: 0,
      directions: [{ ...N['n-root'], children: [{ ...N['n-po'], children: [] }] }, { ...N['n-agents'], children: [] }] })
    const ids = new Set(around[query.node ?? ''])
    if (method === 'GET' && path === `${graph}/nodes`) return reply(Object.fromEntries((query.type ? [query.type] : ['direction', 'problem', 'technique', 'finding']).map(kind => [kind, list(Object.values(N).filter(n => n.type === kind).sort((a, b) => a.name.localeCompare(b.name))
      .map(n => ({ ...n, parents: R.filter(r => r.source === n.id && ['belongs_to', 'based_on'].includes(r.type) && N[r.target].type === kind).map(r => r.target) })))])))  // P20: lists by type with same-type parents
    if (method === 'GET' && path === `${graph}/map`) return reply({ nodes: [...ids].map(key => N[key]), relations: R.filter(r => ids.has(r.source) && ids.has(r.target)), more: query.node === 'n-po' ? 7 : 0 })
    if (method === 'GET' && path === `${graph}/nodes/${id}` && N[id]) return reply({ node: { description: null, kind: null, stage: null, condition: null, pages: [], evidence: null, ...stamps, ...N[id] },
      papers: list([]), cited: [], outgoing: list([]), incoming: list([]), derived: Object.fromEntries(derived[N[id].type].map(key => [key, list([])])) })
    state.violations.push(`${method} ${path}`)
    throw new Error(`Unexpected request ${method} ${path}`)
  }))
}

beforeEach(() => { window.history.replaceState({}, '', '/library'); mockGraph() })
afterEach(() => expect(state.violations, 'The UI must only send P19 and P20 contract requests').toEqual([]))
const page = () => within(screen.getByRole('article', { name: 'Graph page' }))
const side = () => within(screen.getByRole('complementary', { name: 'Graph browser' }))
const svg = () => screen.getByRole('group', { name: /^Map around / })  // adapted: a centred map is named after its centre
const map = () => within(svg())
const tips = (el: Element) => [...el.querySelectorAll('title')].map(title => title.textContent ?? '')  // SVG hover texts
const dot = (type: string, name: string) => map().getByRole('button', { name: new RegExp(`^${type}\\W*${name}$`, 'i') })
const dots = () => map().getAllByRole('button').filter(b => /^(direction|problem|technique|finding)\b/i.test(accessibleName(b)))
const maps = () => state.calls.filter(call => call.path === `${graph}/map`).map(call => call.query)
const control = (name: string) => screen.queryAllByRole('button', { name })
const spots = () => Object.fromEntries(dots().map(b => [accessibleName(b), b.getAttribute('transform') ?? '']))  // adapted: a node sits at its transform
async function openGraph(user: ReturnType<typeof userEvent.setup>) {
  const view = render(<App />)
  await user.click(await screen.findByRole('button', { name: 'Graph' }))
  return view
}

describe('P20 Library graph map (contract §3)', () => {
  it('draws nothing until a node is selected, then typed node buttons, hidden marks, the legend, "+N more" and the same positions twice', async () => {  // v0.30.1 (user 2026-11-18)
    const user = userEvent.setup()
    const choose = async () => {
      await user.click(await side().findByRole('button', { name: /^Directions/ }))
      await user.click(side().getByRole('button', { name: 'Expand Reinforcement learning for LLMs' }))
      await user.click(side().getByRole('button', { name: /^Policy optimization/ }))
      await waitFor(() => expect(dots()).toHaveLength(7))
    }
    const view = await openGraph(user)
    expect(await side().findByRole('button', { name: /^Directions/ })).toBeVisible()
    expect([screen.queryByRole('group', { name: /^Map around / }), control('Details'), maps()]).toEqual([null, [], []])
    await choose()
    expect(maps().every(query => query.node === 'n-po')).toBe(true)
    expect(screen.getByText('+7 more')).toBeVisible()
    // adapted: the dash lives in styles.css, which jsdom does not apply (user terminal); the hover text carries the hidden mark here
    expect(['Entropy drops early', 'Entropy collapse'].map(name => tips(dot('problem', name)).some(tip => /hidden/i.test(tip)))).toEqual([true, false])
    expect(tips(svg()).filter(tip => /\bbased on\b/i.test(tip))).toHaveLength(1)  // a line's hover names its relation type
    for (const type of ['Direction', 'Problem', 'Technique', 'Finding']) expect(page().getByText(type)).toBeVisible()
    const first = spots()
    expect([new Set(Object.values(first)).size, Object.values(first).every(s => /\d/.test(s) && !/NaN|Infinity/.test(s))]).toEqual([7, true])
    view.unmount()
    await openGraph(user)
    await choose()
    expect(spots()).toEqual(first)
  })

  it('draws the two layers around a selected node and keeps that map beside its Details dialog', async () => {  // P20c: was the Map / Details switch
    const user = userEvent.setup()
    await openGraph(user)
    await user.click(await side().findByRole('button', { name: /^Directions/ }))  // user 2026-11-15 (supervisor): closed type groups; a selection recentres the Map
    await user.click(await side().findByRole('button', { name: /^Reinforcement learning for LLMs/ }))
    await waitFor(() => expect(dots().map(accessibleName)).toHaveLength(5))
    expect([maps().at(-1)?.node, maps().at(-1)?.depth ?? '2']).toEqual(['n-root', '2'])
    expect(control('Details')).toHaveLength(1)
    expect(control('Details')[0]).toBeEnabled()
    expect(dot('direction', 'Policy optimization')).toBeVisible()
    await user.click(control('Details')[0])
    const details = within(await screen.findByRole('dialog', { name: 'Details' }))
    expect(await details.findByRole('heading', { name: 'Reinforcement learning for LLMs' })).toBeVisible()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(dots().map(accessibleName)).toHaveLength(5))  // the map behind the dialog still draws the two layers
    expect(maps().filter(query => query.node).every(query => query.node === 'n-root')).toBe(true)
  })

  it('shows one closed group per type under All types and only the filtered one under a type, nesting as the graph does', async () => {  // user 2026-11-15 (supervisor)
    const user = userEvent.setup()
    await openGraph(user)
    const types = side().getByRole('combobox', { name: 'Node type' }), group = (name: string) => side().getByRole('button', { name: new RegExp(`^${name}`) })
    const names = () => side().getAllByRole('button').map(accessibleName).filter(name => /^(Agentic|Reinforcement|Policy|Clipping|DAPO|GRPO|Entropy)/.test(name)).map(name => name.split(/\s|(?=Direction|Problem|Technique|Finding)/)[0])
    expect(await side().findByRole('button', { name: /^Findings/ })).toHaveAttribute('aria-expanded', 'false')
    expect(['Directions', 'Problems', 'Techniques'].map(name => group(name).getAttribute('aria-expanded'))).toEqual(['false', 'false', 'false'])
    expect(names()).toEqual([])
    await user.click(group('Techniques'))
    await waitFor(() => expect(names()).toEqual(['GRPO']))  // DAPO is based on GRPO, so it sits under it
    await user.click(side().getByRole('button', { name: 'Expand GRPO' }))
    expect(names()).toEqual(['GRPO', 'DAPO'])
    await user.click(group('Directions'))
    expect(names()).toEqual(['Agentic', 'Reinforcement', 'GRPO', 'DAPO'])  // the top directions by name; subdirections open from their rows
    await user.click(side().getByRole('button', { name: 'Expand Reinforcement learning for LLMs' }))
    expect(names()).toEqual(['Agentic', 'Reinforcement', 'Policy', 'GRPO', 'DAPO'])
    await user.selectOptions(types, 'problem')
    await waitFor(() => expect(names()).toEqual(['Entropy', 'Entropy']))  // problems have no same-type relation: flat
    expect(side().queryByRole('button', { name: /^Expand Entropy/ })).toBeNull()
    await user.selectOptions(types, 'finding')
    expect(side().queryByRole('button', { name: /^Directions/ })).toBeNull()
    await waitFor(() => expect(names()).toEqual(['Clipping']))
    expect(group('Findings')).toHaveAttribute('aria-expanded', 'true')
    await user.click(side().getByRole('button', { name: /^Clipping keeps entropy up/ }))
    await waitFor(() => expect(maps().at(-1)?.node).toBe('n-finding'))
    expect(state.calls.filter(call => call.path === `${graph}/nodes`).map(call => call.query.type ?? '')).toEqual(['', 'problem', 'finding'])
  })

  it('selects a node by click or by Enter on its focused button: the tree follows and the map recentres on it', async () => {
    const user = userEvent.setup()
    await openGraph(user)
    await user.click(await side().findByRole('button', { name: /^Directions/ }))
    await user.click(side().getByRole('button', { name: /^Reinforcement learning for LLMs/ }))
    await waitFor(() => expect(maps().at(-1)?.node).toBe('n-root'))
    await waitFor(() => expect(dots()).toHaveLength(5))
    const po = dot('direction', 'Policy optimization')
    act(() => po.focus())
    expect(po).toHaveFocus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(maps().at(-1)?.node).toBe('n-po'))
    expect(await waitFor(() => dot('problem', 'Entropy drops early'))).toBeVisible()
    expect(side().getByRole('button', { name: /^Policy optimization/ })).toHaveAttribute('aria-pressed', 'true')  // adapted: the tree marks the selection so
    await user.click(dot('direction', 'Reinforcement learning for LLMs'))
    await waitFor(() => expect(maps().at(-1)?.node).toBe('n-root'))
    expect(side().getByRole('button', { name: /^Reinforcement learning for LLMs/ })).toHaveAttribute('aria-pressed', 'true')
    expect(maps().filter(query => query.node).map(query => query.depth ?? '2')).toEqual(['2', '2', '2'])
    await user.click(side().getByRole('button', { name: /^Agentic RL/ }))  // user 2026-11-15 (supervisor): a sidebar selection recentres the map
    await waitFor(() => expect(maps().at(-1)?.node).toBe('n-agents'))
    expect(svg()).toHaveAccessibleName('Map around Agentic RL')
  })
})
