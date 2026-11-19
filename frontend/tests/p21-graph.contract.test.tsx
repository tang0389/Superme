import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import { reply } from './p2a-mcp-fixture'
import { N, graph, mockAll, side, state, svg } from './p20c-fixture'

// P21 contract §6-§7 over P20c's strict fetch fixture plus the P21 routes (jsdom protocol simulation): records never reach the map, the
// sidebar or the search list; a technique's details have Training data, Evaluations, a Results table (Quote / Missing / Hidden) and Spawned
// directions; a record row expands to its kind, description, aliases, lineage, overlaps and adoptions and is taken off the node after a
// confirm; a result row expands to the ranking from the record page and is deleted after "Delete this result?"; a direction's details list
// the evaluations measuring it; the Log names record and result writes. Any other request is a P20c violation.
const at = '2026-11-17T09:00:00.000Z'
const stamps = { created_by: 'codex', updated_by: 'codex', created_at: at, updated_at: at }
const rec = (id: string, type: string, kind: string, name: string, aliases: string[] = []) => ({ id, type, kind, name, aliases })
const R = { mix: rec('rec-mix', 'training_data', 'dataset', 'DAPO-Math-17K', ['DAPO-17K']), raw: rec('rec-raw', 'training_data', 'dataset', 'Raw math pool'),
  aime: rec('rec-aime', 'evaluation', 'benchmark', 'AIME 2024'), suite: rec('rec-suite', 'evaluation', 'suite', 'Math suite') }
const quote = (missing = false) => ({ paper: null, location: { folder: 'Wiki', path: 'rl/dapo.md', anchor: 'Clip-Higher', ...(missing ? { missing } : {}) }, quote: 'DAPO raises the upper clip range' })
const link = (attachment: string, role: string, record: object, extra = {}) => ({ attachment, role, record, evidence: quote(), source_status: 'quote', ...extra })
const result = (id: string, technique: object, metric: string, value: number, extra = {}) => ({ id, technique, evaluation: R.aime, metric, value, unit: null,
  lower_is_better: false, setting: { model: 'Qwen2.5-32B', seeds: 3 }, evidence: quote(), source_status: 'quote', ...stamps, ...extra })
const math = { id: 'n-math', type: 'direction', name: 'Math reasoning', aliases: [] }
const pages: Record<string, object> = {
  'rec-mix': { record: { ...R.mix, description: 'Integer-answer math problems.', derived_from: [R.raw], overlaps: [R.aime], ...stamps }, attachments: { items: [], more: 0 }, upstream: [R.raw], downstream: [] },
  'rec-aime': { record: { ...R.aime, description: 'AIME 2024 problems.', adopts: [], ...stamps }, attachments: { items: [], more: 0 }, adopted_by: [R.suite], overlapped_by: [R.mix],
    comparison: [{ metric: 'avg@32', lower_is_better: false, results: [result('r-1', N.dapo, 'avg@32', 50), result('r-g', N.grpo, 'avg@32', 30)], more: 0 }] } }
const logged = [{ id: 9, time: at, client: 'user', op: 'delete', kind: 'result', item: 'r-1', before: { metric: 'avg@32', value: 50 }, after: null, cascade: null },
  { id: 8, time: at, client: 'codex', op: 'update', kind: 'result', item: 'r-1', before: { metric: 'avg@32', value: 48 }, after: { metric: 'avg@32', value: 50 }, cascade: null },
  { id: 7, time: at, client: 'codex', op: 'create', kind: 'record', item: 'rec-mix', before: null, after: { type: 'training_data', kind: 'dataset', name: 'DAPO-Math-17K' }, cascade: null }]
let mine: string[], gone: Set<string>

beforeEach(() => {
  window.history.replaceState({}, '', '/library')
  mockAll()
  mine = []
  gone = new Set()
  const inner = globalThis.fetch
  vi.stubGlobal('fetch', vi.fn<typeof fetch>(async (input, init) => {
    const url = new URL(String(input), window.location.href), method = (init?.method ?? 'GET').toUpperCase(), path = url.pathname
    const extra: Record<string, object> = {
      [N.dapo.id]: { records: { items: [link('l-mix', 'rl', R.mix), link('l-raw', 'builds', R.raw, { evidence: { paper: { id: 'p-dapo', title: 'DAPO', year: 2025, identifiers: [] }, location: null, quote: null }, source_status: 'paper' }),
        link('l-aime', 'evaluated_on', R.aime)].filter(l => !gone.has(l.attachment)), more: 0 },
        results: [result('r-1', N.dapo, 'avg@32', 50), result('r-2', N.dapo, 'pass@1', 32.5, { evidence: quote(true) }), result('r-3', N.dapo, 'avg@32', 47.5, { setting: { model: 'Qwen2.5-7B' }, hidden: true })].filter(r => !gone.has(r.id)) },
      [N.po.id]: { records: { items: [link('l-suite', 'measures', R.suite)], more: 0 } } }
    if (method === 'GET' && path.startsWith(`${graph}/records/`) && pages[path.split('/').pop()!]) { mine.push(`GET ${path}`); return reply(pages[path.split('/').pop()!]) }
    if (method === 'DELETE' && (path === `${graph}/attachments/l-mix` || path === `${graph}/results/r-1`)) { mine.push(`DELETE ${path}`); gone.add(path.split('/').pop()!); return reply(null, 204) }
    if (method === 'GET' && path === `${graph}/log`) return reply({ items: logged, next: null })
    const base = await inner(input, init)
    if (method === 'GET' && path === `${graph}/search`) return reply({ ...(await base.json()), records: [R.aime, R.mix] })  // the backend answers records too
    if (method === 'GET' && path === graph) return reply({ ...(await base.json()), counts: { direction: 1, problem: 1, technique: 2, finding: 0, paper: 2, training_data: 2, evaluation: 2, result: 3 } })
    const id = path.split('/').pop()!
    if (method === 'GET' && path === `${graph}/nodes/${id}` && extra[id]) {
      const page = await base.json()
      return reply({ ...page, ...extra[id], derived: id === N.dapo.id ? { ...page.derived, spawned_directions: { items: [{ ...math, count: 2 }], more: 0 } } : page.derived })
    }
    return base
  }))
})
afterEach(() => expect(state.violations, 'The UI must only send P21 contract requests').toEqual([]))
const dialog = async () => within(await screen.findByRole('dialog', { name: 'Details' }))
const open = async (user: ReturnType<typeof userEvent.setup>, group: RegExp, name: RegExp) => {
  await user.click(await side().findByRole('button', { name: group }))
  await user.click(await side().findByRole('button', { name }))
  await user.click(await screen.findByRole('button', { name: 'Details' }))
  return dialog()
}
const lines = (region: HTMLElement) => within(region).getAllByRole('listitem').map(item => item.textContent)

describe('P21 records and results in node details (contract §6-§7)', () => {
  it('keeps records off the map, the sidebar and the search list, and shows, expands, removes and deletes them in a technique’s details', async () => {
    const user = userEvent.setup()
    render(<App />)
    await user.click(await screen.findByRole('button', { name: 'Graph' }))
    expect(await side().findByRole('button', { name: /^Techniques/ })).toBeVisible()
    expect(side().queryByRole('button', { name: /^(Training data|Evaluations|Records|Results)/ })).toBeNull()
    await user.type(side().getByRole('searchbox', { name: 'Search graph' }), 'a')
    expect(await side().findByRole('button', { name: /^DAPO/ })).toBeVisible()
    expect(side().queryByRole('button', { name: /AIME 2024|DAPO-Math-17K/ })).toBeNull()
    await user.click(side().getByRole('button', { name: 'Clear search' }))
    const box = await open(user, /^Techniques/, /^DAPO/)
    expect(svg().textContent).not.toMatch(/DAPO-Math-17K|AIME 2024/)
    expect(lines(box.getByRole('region', { name: 'Training data' }))).toEqual([expect.stringMatching(/DAPO-Math-17K.*Dataset.*RL.*Quote/i), expect.stringMatching(/Raw math pool.*Builds.*Paper/i)])
    expect(lines(box.getByRole('region', { name: 'Evaluations' }))).toEqual([expect.stringMatching(/AIME 2024.*Benchmark/i)])
    const rows = () => within(box.getByRole('table', { name: 'Results' })).getAllByRole('row').slice(1)
    expect(rows().map(row => row.textContent)).toEqual([expect.stringMatching(/AIME 2024.*avg@32.*50.*Qwen2\.5-32B.*Quote/), expect.stringMatching(/AIME 2024.*pass@1.*32\.5.*Missing/),
      expect.stringMatching(/AIME 2024.*avg@32.*47\.5.*Hidden/)])
    expect(box.getByRole('region', { name: 'Spawned directions' })).toHaveTextContent(/Math reasoning\s*2/)  // adapted: derived groups list links, not list items
    const training = within(box.getByRole('region', { name: 'Training data' }))
    await user.click(training.getByRole('button', { name: 'Details of DAPO-Math-17K' }))
    await waitFor(() => expect(training.getAllByRole('listitem')[0].textContent).toMatch(/Integer-answer math problems/))
    for (const text of [/DAPO-17K/, /Raw math pool/, /AIME 2024/]) expect(training.getAllByRole('listitem')[0].textContent).toMatch(text)
    await user.click(training.getByRole('button', { name: 'Remove DAPO-Math-17K from DAPO' }))
    await user.click(within(screen.getByRole('dialog', { name: 'Remove this record from the node?' })).getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(lines(box.getByRole('region', { name: 'Training data' }))).toEqual([expect.stringMatching(/Raw math pool/)]))
    await user.click(within(rows()[0]).getByRole('button', { name: /^Ranking/ }))
    const ranking = await box.findByRole('list', { name: 'Ranking on AIME 2024 avg@32' })  // adapted: an ordered list named by evaluation and metric
    expect(lines(ranking)).toEqual([expect.stringMatching(/DAPO.*50/), expect.stringMatching(/GRPO.*30/)])
    await user.click(within(rows()[0]).getByRole('button', { name: /^Delete/ }))
    await user.click(within(screen.getByRole('dialog', { name: 'Delete this result?' })).getByRole('button', { name: 'Confirm delete' }))  // adapted: the house confirm button
    await waitFor(() => expect(rows()).toHaveLength(2))
    expect(mine.filter(call => call.startsWith('DELETE'))).toEqual([`DELETE ${graph}/attachments/l-mix`, `DELETE ${graph}/results/r-1`])
    expect(mine).toEqual(expect.arrayContaining([`GET ${graph}/records/rec-mix`, `GET ${graph}/records/rec-aime`]))
    expect(state.calls.filter(call => call.method !== 'GET')).toEqual([])
  })

  it('lists the evaluations measuring a direction and names record and result writes in the Log', async () => {
    const user = userEvent.setup()
    render(<App />)
    await user.click(await screen.findByRole('button', { name: 'Graph' }))
    const box = await open(user, /^Directions/, /^Policy optimization/)
    expect(lines(box.getByRole('region', { name: 'Evaluations' }))).toEqual([expect.stringMatching(/Math suite.*Suite/i)])
    expect(box.queryByRole('region', { name: 'Training data' })).toBeNull()
    expect(box.queryByRole('table', { name: 'Results' })).toBeNull()
    await user.keyboard('{Escape}')
    await user.click(await side().findByRole('button', { name: 'Log' }))
    const log = within(await screen.findByRole('dialog', { name: 'Log' }))
    const cells = () => log.getAllByRole('row').slice(1).filter(row => row.querySelectorAll('td').length === 4).map(row => [...row.querySelectorAll('td')].slice(1, 4).map(cell => cell.textContent))
    await waitFor(() => expect(cells()).toHaveLength(3))
    expect(cells()).toEqual([['User', 'Delete', expect.stringMatching(/^Result/)], ['codex', 'Update', expect.stringMatching(/^Result/)], ['codex', 'Create', expect.stringMatching(/^Record · DAPO-Math-17K/)]])
  })
})
