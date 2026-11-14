import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent, { type UserEvent } from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import { navigate, onboarding } from './contract-helpers'
import { reply } from './p2a-mcp-fixture'

// P18c contract §3 / §4: Settings → Backup has no restore command; Restore… lists the daily copies (date, size) and Choose file…, and after
// a confirmation naming the backup posts the choice and shows Restarting… while the backend is down. Settings → Storage: Clear cache… ticks the first three
// categories, leaves Restore leftovers unticked, clears only the ticked keys and shows the sizes the backend answers.
const TOKEN = 'b'.repeat(64)
const RESTORE = '/backend/api/v1/backup/restore'
const COPIES = [{ name: 'superme.sqlite.bak.20261114', date: '2026-11-14', size: 3 * 1024 * 1024 },
  { name: 'superme.sqlite.bak.20261113', date: '2026-11-13', size: 2 * 1024 * 1024 }]
const KEYS = ['skill_downloads', 'tool_caches', 'old_logs', 'restore_leftovers']
const LABELS = [/^Skill downloads/, /^Tool caches/, /^Older logs/, /^Restore leftovers/]  // §4 fixes only the last name
const SIZES = [5 * 1024 * 1024, 6 * 1024 * 1024, 7 * 1024 * 1024, 8 * 1024 * 1024]
const shown = (bytes: number) => new RegExp(`(^|\\D)${bytes / 1024 / 1024}(\\.0)? ?MB`)  // how a size in MB reads
beforeEach(() => { localStorage.clear(); localStorage.setItem('superme.token', TOKEN) })
afterEach(() => localStorage.clear())

type Call = { method: string; path: string; authorization: string | null; type: string | null; filename: string | null; body: unknown }
function mockBackend() {
  const state = { down: false, sizes: [...SIZES], calls: [] as Call[] }
  vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
    const request = typeof input === 'object' && 'url' in input ? input : undefined
    const url = new URL(request?.url ?? String(input), window.location.href)
    const method = (init?.method ?? request?.method ?? 'GET').toUpperCase()
    const headers = new Headers(init?.headers ?? request?.headers)
    const raw = init?.body ?? null
    const body = typeof raw === 'string' ? JSON.parse(raw) : raw
    state.calls.push({ method, path: url.pathname, authorization: headers.get('authorization'), type: headers.get('content-type'), filename: headers.get('x-filename'), body })
    if (state.down) throw new TypeError('Superme is restarting')
    if (url.pathname === '/backend/health') return reply({ status: 'ok', instance_id: 'p18c-independent-ui' })
    if (url.pathname === '/backend/api/v1/onboarding') return reply(onboarding())
    if (url.pathname === RESTORE && method === 'GET') return reply({ copies: COPIES })
    if (url.pathname === RESTORE && method === 'POST') { state.down = true; return reply({ restarting: true }, 202) }
    if (url.pathname === '/backend/api/v1/storage' && method === 'GET') return reply({ items: KEYS.map((key, i) => ({ key, size: state.sizes[i] })) })
    if (url.pathname === '/backend/api/v1/storage/clear' && method === 'POST') {
      for (const key of (body as { keys: string[] }).keys) state.sizes[KEYS.indexOf(key)] = 0
      return reply({ items: KEYS.map((key, i) => ({ key, size: state.sizes[i] })) })
    }
    if (method !== 'GET') throw new Error(`Unexpected write ${method} ${url.pathname}`)
    return reply({ items: [] })
  }))
  return state
}

// The Restore dialog of P18c was redesigned in P18d; its flows are covered by tests/p18d-restore.contract.test.tsx.
describe('P18c Restore and Clear cache in Settings', () => {
  it('Clear cache… ticks all but Restore leftovers, clears only the ticked keys and shows the new sizes', async () => {
    const state = mockBackend()
    const user = userEvent.setup()
    window.history.replaceState({}, '', '/')
    render(<App />)
    await navigate(user, 'Settings')
    const storage = within(await screen.findByRole('region', { name: 'Data' }))  // P18d: Backup and Storage became one Data card
    await user.click(storage.getByRole('button', { name: /^Clear cache(…|\.\.\.)$/ }))
    const dialog = within(await screen.findByRole('dialog'))
    const boxes = dialog.getAllByRole('checkbox')
    expect(boxes).toHaveLength(4)
    boxes.forEach((box, i) => {
      expect(box).toHaveAccessibleName(LABELS[i])
      if (i < 3) expect(box).toBeChecked()
      else expect(box).not.toBeChecked()
    })
    for (const size of SIZES) expect(dialog.getByText(shown(size))).toBeVisible()
    await user.click(dialog.getByRole('button', { name: 'Clear' }))
    await waitFor(() => expect(state.calls.filter((call) => call.method === 'POST')).toEqual([{ method: 'POST', path: '/backend/api/v1/storage/clear',
      authorization: `Bearer ${TOKEN}`, type: expect.stringMatching(/^application\/json/), filename: null, body: { keys: KEYS.slice(0, 3) } }]))
    await waitFor(() => expect(dialog.getAllByText('0 B')).toHaveLength(3))
    expect(dialog.queryByText(shown(SIZES[0]))).not.toBeInTheDocument()
    expect(dialog.getByText(shown(SIZES[3]))).toBeVisible()  // the unticked category keeps its size
  })
})
