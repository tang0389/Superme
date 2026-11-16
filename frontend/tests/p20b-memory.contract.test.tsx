import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import { onboarding } from './contract-helpers'
import { failure, reply } from './p2a-mcp-fixture'

// P20b contract §2 (Memory page) over a strict fetch fixture: the filters are All, Pinned, Unfiled and Disabled; an entry the migration
// disabled shows Disabled with no Superseded label, reason, "superseded by" or Restore; an old history snapshot that still carries the
// superseded fields shows none of them; topic pages mark no entry Superseded. Any write, or any request naming superseded, is a violation.
const root = '/backend/api/v1/memory'
const at = '2026-11-16T09:00:00+00:00'
const entry = (n: number, title: string, extra: Record<string, unknown> = {}) => ({ id: `5e4d3c2b-0000-4000-8000-00000000000${n}`, title, approach: 'Open the store from one process.',
  outcome: 'No lock errors.', scope: 'superme', verified: false, tags: [] as string[], source_client: 'codex', pinned: false, suppressed: false, content_hash: `hash-${n}`,
  version: 2, created_at: at, updated_at: at, updated_by: 'codex', use_count: 0, last_used_at: null, details: [], ...extra })
const kept = entry(1, 'Close Quillmesh before reopening', { pinned: true, verified: true })
const merged = entry(2, 'Delete the Quillmesh lock file', { suppressed: true, updated_by: 'claude-code' })  // superseded at 0.27, disabled by the migration
const loose = entry(3, 'Loose note nobody filed')
const past = { version: 1, changed_by: 'claude-code', changed_at: at, entry: { title: 'Delete the stale lock', approach: 'rm .lock', outcome: '', scope: 'superme', tags: [],
  verified: false, pinned: false, suppressed: false, superseded: true, superseded_reason: 'Merged into the close() entry', superseded_by: kept.id } }  // §2: old snapshots may keep them
const topic = { id: '7a6b5c4d-0000-4000-8000-000000000001', title: 'Local stores', description: 'How local stores behave.', version: 1, updated_by: 'codex', updated_at: at, entries: 1 }
const row = ({ id, title, scope, verified, pinned, suppressed, updated_at }: ReturnType<typeof entry>) => ({ id, title, scope, verified, pinned, suppressed, updated_at })
let state: { lists: Record<string, string>[]; violations: string[] }

beforeEach(() => {
  window.history.replaceState({}, '', '/memory')
  state = { lists: [], violations: [] }
  vi.stubGlobal('fetch', vi.fn<typeof fetch>(async (input, init) => {
    const url = new URL(String(input), window.location.href), method = (init?.method ?? 'GET').toUpperCase(), path = url.pathname, query = Object.fromEntries(url.searchParams)
    const said = `${method} ${path}${url.search} ${init?.body ?? ''}`
    if (path === '/backend/health') return reply({ status: 'ok', instance_id: 'p20b-independent-ui' })
    if (path === '/backend/api/v1/onboarding') return reply(onboarding())
    if (method !== 'GET' || /supersed/i.test(said)) { state.violations.push(said); return failure(400, 'unexpected', 'Not in the P20b interface') }
    if (!path.startsWith(root)) return reply({ items: [] })
    if (path === `${root}/entries`) {
      state.lists.push(query)
      return reply({ items: [kept, merged, loose].filter(e => query.suppressed === 'true' ? e.suppressed : !e.suppressed).filter(e => query.unfiled !== 'true' || e === loose) })
    }
    const item = [kept, merged, loose].find(e => path.startsWith(`${root}/entries/${e.id}`))
    if (item) return reply(path.endsWith('/history') ? { items: item === merged ? [past] : [] } : { ...item, topics: item === loose ? [] : [{ id: topic.id, title: topic.title }] })
    if (path === `${root}/topics`) return reply({ items: [topic], unfiled: 1 })
    if (path === `${root}/topics/${topic.id}`) return reply({ ...topic, summary: '', entries: [row(kept), row(merged)] })
    state.violations.push(said)
    return failure(404, 'not_found', 'Not in the P20b fixture')
  }))
})
afterEach(() => expect(state.violations, 'The UI must only read, and never name superseded').toEqual([]))
const nothingSuperseded = () => expect(screen.queryAllByText(/supersed|Merged into the close/i)).toEqual([])

describe('P20b Memory page without Superseded (contract §2)', () => {
  it('filters All, Pinned, Unfiled and Disabled and never shows Superseded, its reason or Restore, in entries, history or topics', async () => {
    const user = userEvent.setup()
    render(<App />)
    const list = within(await screen.findByRole('complementary', { name: 'Memory list' }))
    expect(await list.findByRole('button', { name: /Close Quillmesh before reopening/ })).toBeVisible()
    expect(list.getAllByRole('button').map(b => b.textContent).filter(text => /^(All|Pinned|Unfiled|Disabled|Superseded)$/.test(text ?? ''))).toEqual(['All', 'Pinned', 'Unfiled', 'Disabled'])
    await user.click(list.getByRole('button', { name: 'Disabled' }))
    const off = await list.findByRole('button', { name: /Delete the Quillmesh lock file/ })
    expect(off).toHaveTextContent('Disabled')
    expect(state.lists.at(-1)).toEqual({ suppressed: 'true' })
    await user.click(off)
    expect(await screen.findByDisplayValue('Delete the Quillmesh lock file')).toBeVisible()
    expect(screen.queryByRole('button', { name: /^Restore/ })).toBeNull()
    nothingSuperseded()
    await user.click(screen.getByRole('button', { name: /^History/ }))
    expect(await within(await screen.findByRole('dialog', { name: 'History' })).findByText(/Delete the stale lock/)).toBeVisible()
    nothingSuperseded()
    await user.keyboard('{Escape}')
    await user.click(screen.getByRole('button', { name: 'Topics' }))
    await user.click(await within(screen.getByRole('complementary', { name: /list/i })).findByRole('button', { name: /Local stores/ }))
    expect(await screen.findByRole('button', { name: /^Delete the Quillmesh lock file/ })).toBeVisible()
    nothingSuperseded()
  })
})
