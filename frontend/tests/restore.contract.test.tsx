import { render, screen, within } from '@testing-library/react'
import userEvent, { type UserEvent } from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import { entry, onboarding } from './contract-helpers'
import { reply } from './mcp-fixture'

// Settings has one Data card with the rows Back up / Restore / Cache (Back up says what a backup holds; the Cache row
// reads no sizes up front). The Restore dialog has Automatic backups (a row per day: date, Today / Yesterday / N days ago, size, Restore; or
// "No automatic backups yet.") and From a file (Choose file…, the chosen name, Restore from file disabled until a file is chosen). Any
// Restore asks in place "Replace memory and Library with <date or file name>?" with Cancel / Restore, then posts as and restarts.
const TOKEN = 'd'.repeat(64)
const RESTORE = '/backend/api/v1/backup/restore'
const MB = 1024 * 1024
const HOLDS = 'Choose modules: memory, Library, graph, wiki, MCP, API, Tools, Skills. Keychain values stay out.'  
const MODULES = [{ key: 'memory', count: 2 }, { key: 'library', count: 1 }, { key: 'graph', count: 0 }, { key: 'wiki', count: 0 }]
const shown = (bytes: number) => new RegExp(`(^|\\D)${bytes / MB}(\\.0)? ?MB`)
const COPIES = [0, 1, 3].map((ago, i) => {  // today, yesterday and three days ago, local dates as the backend answers them
  const day = new Date(new Date().setDate(new Date().getDate() - ago))
  const [y, m, d] = [day.getFullYear(), day.getMonth() + 1, day.getDate()].map((n) => String(n).padStart(2, '0'))
  return { name: `superme-backup-${y}${m}${d}.zip`, date: `${y}-${m}-${d}`, size: (3 - i) * MB }
})
const AGES = ['Today', 'Yesterday', '3 days ago']
const ROW = /^Restore(?! from file)/  // a row's button reads Restore; its accessible name may add the date
beforeEach(() => { localStorage.clear(); localStorage.setItem('superme.token', TOKEN) })
afterEach(() => localStorage.clear())

type Call = { method: string; path: string; authorization: string | null; type: string | null; filename: string | null; body: unknown }
function mockBackend(copies: typeof COPIES) {
  const state = { down: false, instance: 'p18d-independent-ui', outcome: 'restored' as string | null, calls: [] as Call[] }
  vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
    const request = typeof input === 'object' && 'url' in input ? input : undefined
    const url = new URL(request?.url ?? String(input), window.location.href)
    const method = (init?.method ?? request?.method ?? 'GET').toUpperCase()
    const headers = new Headers(init?.headers ?? request?.headers)
    const raw = init?.body ?? null
    state.calls.push({ method, path: url.pathname, authorization: headers.get('authorization'), type: headers.get('content-type'),
      filename: headers.get('x-filename'), body: typeof raw === 'string' ? JSON.parse(raw) : raw })
    if (state.down) throw new TypeError('Superme is restarting')
    if (url.pathname === '/backend/health') return reply({ status: 'ok', instance_id: state.instance })
    if (url.pathname === '/backend/api/v1/onboarding') return reply(onboarding())
    if (url.pathname === RESTORE && method === 'GET') return reply({ copies })
    if (url.pathname === `${RESTORE}/check`) return reply({ file: typeof raw === 'string' ? JSON.parse(raw).copy : 'f'.repeat(32), modules: MODULES })  
    if (url.pathname === RESTORE && method === 'POST') { state.down = true; return reply({ resources: [], restarting: true }, 202) }
    if (url.pathname === `${RESTORE}/result`) return reply({ result: state.outcome })
    if (method !== 'GET') throw new Error(`Unexpected write ${method} ${url.pathname}`)
    return reply({ items: [] })
  }))
  return state
}
const posts = (state: ReturnType<typeof mockBackend>) => state.calls.filter((call) => call.method === 'POST' && call.path === RESTORE)  // checking is not restoring
const ALL = MODULES.map((item) => item.key)

/** The nearest ancestor of `element` that also holds `wanted` (a row around its Restore button, the in-place question with its buttons). */
function around(element: HTMLElement, wanted: (scope: HTMLElement) => boolean) {
  let scope: HTMLElement | null = element
  while (scope && !wanted(scope)) scope = scope.parentElement
  expect(scope).not.toBeNull()
  return scope as HTMLElement
}
const question = (ask: HTMLElement) => within(around(ask, (scope) => within(scope).queryAllByRole('button', { name: 'Cancel' }).length > 0))

async function openRestore(user: UserEvent, state: ReturnType<typeof mockBackend>) {
  window.history.replaceState({}, '', '/')
  render(<App />)
  await user.click(entry('Settings'))
  const data = await screen.findByRole('region', { name: 'Data' })
  expect(screen.queryByRole('region', { name: 'Backup' })).not.toBeInTheDocument()
  expect(screen.queryByRole('region', { name: 'Storage' })).not.toBeInTheDocument()  // one card, not two
  const text = data.textContent ?? ''
  const at = ['Back up', 'Restore', 'Cache'].map((name) => text.indexOf(name))  // the three rows, in this order
  expect(at[0] > -1 && at[0] < at[1] && at[1] < at[2]).toBe(true)
  expect(within(data).getByText(HOLDS)).toBeVisible()
  expect(text).not.toMatch(/\d ?(B|KB|MB|GB)\b/)  // the Cache row reads no sizes up front; the Clear cache dialog shows them
  expect(state.calls.filter((call) => call.path === '/backend/api/v1/storage')).toEqual([])
  expect(text).not.toMatch(/--restore|python3? -m superme/)
  await user.click(within(data).getByRole('button', { name: /^Restore(…|\.\.\.)$/ }))
  return within(await screen.findByRole('dialog'))
}

describe('Data card and Restore dialog', () => {
  it('lists a row per day with its age and size; a row asks in place, Cancel sends nothing, Restore posts that copy', async () => {
    const state = mockBackend(COPIES)
    const user = userEvent.setup()
    const dialog = await openRestore(user, state)
    expect(dialog.getByText('Automatic backups')).toBeVisible()
    expect(dialog.getByText('From a file')).toBeVisible()
    const rows = await dialog.findAllByRole('button', { name: ROW })
    expect(rows).toHaveLength(3)
    rows.forEach((button, i) => {  // fixes the age words, not how the date reads: the row holds the day's year and day of the month
      const row = around(button, (scope) => /Today|Yesterday|days ago/.test(scope.textContent ?? ''))
      expect(row.textContent).toContain(AGES[i])
      expect(row.textContent).toMatch(shown(COPIES[i].size))
      expect(row.textContent).toContain(COPIES[i].date.slice(0, 4))
      expect(AGES.filter((age) => (row.textContent ?? '').includes(age))).toEqual([AGES[i]])  // one day per row
    })
    expect(dialog.queryByText('No automatic backups yet.')).not.toBeInTheDocument()
    await user.click(rows[1])
    const ask = await dialog.findByText(/^Restore from .+$/)
    const label = /^Restore from (.+)$/.exec(ask.textContent ?? '')![1]
    expect(around(rows[1], (scope) => /Yesterday/.test(scope.textContent ?? '')).textContent).toContain(label)  // the date that row shows
    expect(label).toMatch(new RegExp(`(^|\\D)${Number(COPIES[1].date.slice(8))}(\\D|$)`))
    await user.click(question(ask).getByRole('button', { name: 'Cancel' }))
    expect(dialog.queryByText(/^Restore from (?!file$)/)).not.toBeInTheDocument()
    expect(posts(state)).toEqual([])
    await user.click(dialog.getAllByRole('button', { name: ROW })[1])
    await user.click(question(await dialog.findByText(`Restore from ${label}`)).getByRole('button', { name: 'Restore' }))
    expect(await screen.findByText(/Restarting(…|\.\.\.)/)).toBeVisible()
    expect(posts(state)).toEqual([{ method: 'POST', path: RESTORE, authorization: `Bearer ${TOKEN}`, type: expect.stringMatching(/^application\/json/),
      filename: null, body: { file: COPIES[1].name, modules: ALL } }])
  })

  it.each([['restored', 'Restored.'], ['failed', 'Restore failed. Your current data was kept.'], [null, 'Restore failed. Your current data was kept.']])('after the restart says how the restore ended (%s)', async (outcome, text) => {
    const state = mockBackend(COPIES)
    state.outcome = outcome
    const user = userEvent.setup()
    const dialog = await openRestore(user, state)
    await user.click((await dialog.findAllByRole('button', { name: ROW }))[0])
    await user.click(question(await dialog.findByText(/^Restore from .+$/)).getByRole('button', { name: 'Restore' }))
    expect(await screen.findByText(/Restarting(…|\.\.\.)/)).toBeVisible()
    Object.assign(state, { down: false, instance: 'the-next-process' })  // the backend comes back either way
    expect(await screen.findByText(text, {}, { timeout: 4000 })).toBeVisible()
    if (outcome !== 'restored') expect(screen.queryByText('Restored.')).not.toBeInTheDocument()
  })

  it('says when there are no automatic backups; Restore from file is disabled until a file is chosen, then asks in place and uploads it', async () => {
    const state = mockBackend([])
    const user = userEvent.setup()
    const dialog = await openRestore(user, state)
    expect(await dialog.findByText('No automatic backups yet.')).toBeVisible()
    expect(dialog.queryAllByRole('button', { name: ROW })).toEqual([])
    const fromFile = dialog.getByRole('button', { name: 'Restore from file' })
    expect(fromFile).toBeDisabled()
    expect(dialog.getByRole('button', { name: /^Choose file(…|\.\.\.)$/ })).toBeVisible()
    const file = new File(['PK backup bytes'], 'superme-backup-20261101-090000.zip', { type: 'application/zip' })
    await user.upload(dialog.getByLabelText('Backup file'), file)  // the file input's label
    expect(dialog.getByText(file.name)).toBeVisible()
    expect(fromFile).toBeEnabled()
    await user.click(fromFile)
    expect(posts(state)).toEqual([])
    await user.click(question(await dialog.findByText(`Restore from ${file.name}`)).getByRole('button', { name: 'Restore' }))
    expect(await screen.findByText(/Restarting(…|\.\.\.)/)).toBeVisible()
    expect(posts(state)).toEqual([{ method: 'POST', path: RESTORE, authorization: `Bearer ${TOKEN}`, type: expect.stringMatching(/^application\/json/),
      filename: null, body: { file: 'f'.repeat(32), modules: ALL } }])
    expect(state.calls.find((call) => call.path === `${RESTORE}/check`)?.body).toBe(file)  // the file is uploaded to be checked first
  })
})
