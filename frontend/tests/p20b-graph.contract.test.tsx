import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import { onboarding } from './contract-helpers'
import { reply } from './p2a-mcp-fixture'
import { folderDto, libraryRoot } from './p6-library-fixture'

// P20b contract §3 (Graph view) over a strict fetch fixture: the overview has no unsourced count and the browser no Unsourced filter; a node
// page keeps the Quote and Paper badges and tags items without a source (source none: kept from schema 17 or after a paper delete) Missing,
// except belongs_to, which needs none (user closeout 2026-11-16); a paper delete's Log row counts only what it deleted; a Papers group
// lists every paper record (unlinked ones tagged) and a paper page deletes the record after a confirm. A request for /graph/unsourced,
// or any other write, is a violation.
const graph = `${libraryRoot}/graph`
const at = '2026-11-16T09:00:00.000Z'
const stamps = { created_by: 'codex', updated_by: 'codex', created_at: at, updated_at: at }
const head = (id: string, type: string, name: string, extra = {}) => ({ id, type, name, aliases: [] as string[], ...extra })
const N = { po: head('n-po', 'direction', 'Policy optimization'), dapo: head('n-dapo', 'technique', 'DAPO'), grpo: head('n-grpo', 'technique', 'GRPO'),
  ppo: head('n-ppo', 'technique', 'PPO'), entropy: head('n-entropy', 'problem', 'Entropy collapse', { source: 'none' }) }
const paper = { id: 'p-dapo', title: 'DAPO: An Open-Source LLM RL System at Scale', year: 2025, identifiers: [] }
const list = <T,>(items: T[]) => ({ items, more: 0 })
const relation = (id: string, type: string, source: object, target: object, evidence: object | null, status: string) =>
  ({ id, type, source, target, problem: null, condition: null, evidence, source_status: status, ...stamps })
const page = { node: { description: null, kind: null, stage: null, condition: null, pages: [], evidence: null, ...stamps, ...N.entropy }, papers: list([]),
  outgoing: list([relation('r-po', 'belongs_to', N.entropy, N.po, null, 'none')]),
  incoming: list([relation('r-quote', 'solves', N.dapo, N.entropy, { paper: null, location: { folder: 'Wiki', path: 'rl/dapo.md', anchor: 'Clip-Higher' }, quote: 'the policy does not collapse' }, 'quote'),
    relation('r-paper', 'solves', N.grpo, N.entropy, { paper, location: null, quote: null }, 'paper'), relation('r-old', 'causes', N.ppo, N.entropy, null, 'none')]),
  derived: { solved_by: list([N.dapo, N.grpo]), caused_by: list([N.ppo]), revealed_by: list([]) } }
const removal = { id: 7, time: at, client: 'codex', op: 'delete', kind: 'paper', item: 'p-old', before: { title: 'Old paper' }, after: null,
  cascade: [{ kind: 'node', id: 'n-gone', name: 'Gone finding' }, { kind: 'relation', id: 'r-gone' }, { kind: 'source', id: N.entropy.id, evidence: { paper: 'p-old' } }] }
const old = { id: 'p-old', title: 'Old paper', year: 2024, identifiers: [] }
let violations: string[], deleted: string[]

beforeEach(() => {
  window.history.replaceState({}, '', '/library')
  violations = []
  deleted = []
  vi.stubGlobal('fetch', vi.fn<typeof fetch>(async (input, init) => {
    const url = new URL(String(input), window.location.href), method = (init?.method ?? 'GET').toUpperCase(), path = url.pathname
    if (path === '/backend/health') return reply({ status: 'ok', instance_id: 'p20b-independent-ui' })
    if (path === '/backend/api/v1/onboarding') return reply(onboarding())
    if (method === 'GET' && !path.startsWith(libraryRoot)) return reply({ items: [] })
    if (method === 'GET' && path === `${libraryRoot}/folders`) return reply({ items: [folderDto({ name: 'Wiki', path: '/fixture/Wiki' })] })
    if (method === 'GET' && path === graph) return reply({ counts: { direction: 1, problem: 1, technique: 3, finding: 0, paper: 2 }, directions: [{ ...N.po, children: [] }] })
    if (method === 'GET' && path === `${graph}/nodes`) return reply(Object.fromEntries(['direction', 'problem', 'technique', 'finding'].map(type =>
      [type, list(Object.values(N).filter(n => n.type === type).map(n => ({ ...n, parents: [] })))])))
    if (method === 'GET' && path === `${graph}/map`) return reply({ nodes: Object.values(N), relations: [], more: 0 })
    if (method === 'GET' && path === `${graph}/nodes/${N.entropy.id}`) return reply(page)
    if (method === 'GET' && path === `${graph}/log`) return reply({ items: [removal], next: null })
    if (method === 'GET' && path === `${graph}/papers`) return reply(list([paper, { ...old, unlinked: true }].filter(p => !deleted.includes(p.id))))
    if (method === 'GET' && path === `${graph}/papers/${old.id}`) return reply({ paper: { ...old, authors: [], venue: null, locations: [], ...stamps }, attachments: list([]) })
    if (method === 'DELETE' && path === `${graph}/papers/${old.id}`) { deleted.push(old.id); return reply(null, 204) }
    violations.push(`${method} ${path}`)
    throw new Error(`Unexpected request ${method} ${path}`)
  }))
})
afterEach(() => expect(violations, 'The UI must only read the P20b graph interface').toEqual([]))

describe('P20b Graph view without Unsourced (contract §3)', () => {
  it('has no Unsourced filter, tags a missing source, lists every paper record and deletes one', async () => {
    const user = userEvent.setup()
    render(<App />)
    await user.click(await screen.findByRole('button', { name: 'Graph' }))
    const side = within(await screen.findByRole('complementary', { name: 'Graph browser' }))
    await user.click(await side.findByRole('button', { name: /^Problems/ }))
    expect(side.queryByRole('button', { name: /Unsourced/i })).toBeNull()
    await user.click(await side.findByRole('button', { name: /^Entropy collapse/ }))
    const article = within(screen.getByRole('article', { name: 'Graph page' }))
    await user.click(await article.findByRole('button', { name: 'Details' }))
    expect(await article.findByRole('heading', { name: 'Entropy collapse' })).toBeVisible()
    const rows = within(article.getByRole('table', { name: 'Relations' })).getAllByRole('row').slice(1)
    expect(rows.map(r => [/PPO|GRPO|DAPO|Policy optimization/.exec(r.textContent ?? '')?.[0], within(r).queryByText(/^(Quote|Paper|Missing)$/)?.textContent ?? null]))
      .toEqual(expect.arrayContaining([['DAPO', 'Quote'], ['GRPO', 'Paper'], ['PPO', 'Missing'], ['Policy optimization', null]]))
    expect(rows).toHaveLength(4)
    expect(screen.queryAllByText(/unsourced/i)).toEqual([])
    expect(article.getByText('Source', { selector: '.detail-facts span' }).nextSibling).toHaveTextContent('Missing')
    await user.click(article.getByRole('button', { name: 'Log of Entropy collapse' }))
    const log = within(await screen.findByRole('dialog', { name: 'Log' }))
    await user.click(within((await log.findAllByRole('row'))[1]).getByRole('button', { name: 'Changes' }))
    expect(log.getByText('Also deleted: 2')).toBeVisible()
    expect(log.getByText('Source removed: 1')).toBeVisible()
    await user.keyboard('{Escape}')
    await user.click(side.getByRole('button', { name: /^Papers/ }))
    const listed = await side.findByRole('button', { name: /^Old paper/ })
    expect(within(listed).getByText('Unlinked')).toBeVisible()
    expect(within(side.getByRole('button', { name: /^DAPO: An Open-Source/ })).queryByText('Unlinked')).toBeNull()
    await user.click(listed)
    await user.click(await article.findByRole('button', { name: 'Delete Old paper' }))
    expect(screen.getByRole('dialog', { name: 'Delete this paper record?' })).toHaveTextContent(/The file stays in the Library/)
    await user.click(screen.getByRole('button', { name: 'Confirm delete' }))
    await vi.waitFor(() => expect(side.queryByRole('button', { name: /^Old paper/ })).toBeNull())
    expect(deleted).toEqual([old.id])
  })
})
