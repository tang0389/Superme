import { act, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import { credential, dto as connection, endpoint, expectNoContractViolations as apiClean, mockApi } from './p3-api-fixture'
import { dto as skill, expectNoContractViolations, mockSkills, type Skill } from './p4-skills-fixture'

// v0.30.2 (user 2026-11-19): holding a Resources row for half a second lets it be dragged within its own list. A skill collection and an
// API connection move as one row; their skills and endpoints are ordered only among themselves. The order is for display only: it is
// saved as the page's order and no resource is written. A click, and a press that moves at once, behave as before.
beforeEach(() => window.history.replaceState({}, '', '/'))
afterEach(() => { expectNoContractViolations(); apiClean() })
const skills = () => within(screen.getByRole('region', { name: 'Skills' }))
const hold = () => act(() => new Promise(resolve => setTimeout(resolve, 600)))
const one = (index: number, name: string, collection?: string): Skill => Object.assign(skill({ id: `7f3e2d1c-0b9a-4c8d-9e7f-6a5b4c3d2e2${index}`, name, skill_name: name,
  source_path: `/Users/me/skills/${name}` }), collection ? { collection } : {})
const SKILLS = [one(0, 'eli5'), one(1, 'tdd', 'mattpocock/skills'), one(2, 'grill-me', 'mattpocock/skills'), one(3, 'write-a-prd', 'mattpocock/skills'), one(4, 'asd')]
const id = (name: string) => SKILLS.find(item => item.name === name)!.id
/** The page's saved display order over a strict fixture: GET returns it, PUT replaces one list. */
function withOrder(base: typeof fetch) {
  const lists: Record<string, string[]> = {}, orders: { name: string; keys: string[] }[] = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input) !== '/backend/api/v1/resource-order') return base(input, init)
    if (!init?.method || init.method === 'GET') return new Response(JSON.stringify({ lists }), { status: 200, headers: { 'Content-Type': 'application/json' } })
    expect(init.method).toBe('PUT')
    const body = JSON.parse(String(init.body)) as { name: string; keys: string[] }
    orders.push(body)
    lists[body.name] = body.keys
    return new Response(null, { status: 204 })
  })
  return orders
}
function mock() {
  const fixture = mockSkills({ skills: SKILLS })
  return { fixture, orders: withOrder(fixture.fetchMock) }
}
const names = (scope: Element) => [...scope.querySelectorAll(':scope > [data-sort-key]')].map(row => {
  const name = row.querySelector('.resource-name')!
  return name.getAttribute('aria-label') ?? name.querySelector('span')!.textContent
})

describe('v0.30.2 Resources order', () => {
  it('moves a held row within its own list only: a collection as one row, its skills among themselves', async () => {
    const { fixture, orders } = mock()
    const user = userEvent.setup()
    render(<App />)
    const asd = await skills().findByRole('button', { name: 'asd' })
    const list = asd.closest('.resource-list') as HTMLElement
    const collection = skills().getByRole('button', { name: /^mattpocock\/skills/ })
    expect(names(list)).toEqual(['eli5', 'mattpocock/skills', 'asd'])
    fireEvent.pointerDown(asd, { clientX: 10, clientY: 10 })
    await hold()
    expect(asd.closest('[data-sort-key]')).toHaveClass('lifted')
    fireEvent.pointerMove(collection, { clientX: 10, clientY: 4 })
    fireEvent.pointerUp(collection)
    fireEvent.click(collection)  // the release opens nothing
    expect(names(list)).toEqual(['eli5', 'asd', 'mattpocock/skills'])
    expect(orders).toEqual([{ name: 'skill', keys: [id('eli5'), id('asd'), id('tdd'), id('grill-me'), id('write-a-prd')] }])
    expect(collection).toHaveAttribute('aria-expanded', 'false')
    await user.click(collection)
    const panel = document.getElementById(collection.getAttribute('aria-controls')!)!
    const prd = within(panel).getByRole('button', { name: 'write-a-prd' })
    fireEvent.pointerDown(prd, { clientX: 30, clientY: 40 })
    await hold()
    fireEvent.pointerMove(skills().getByRole('button', { name: 'eli5' }), { clientX: 30, clientY: 2 })  // outside its collection: no move
    expect(names(panel)).toEqual(['tdd', 'grill-me', 'write-a-prd'])
    fireEvent.pointerMove(within(panel).getByRole('button', { name: 'tdd' }), { clientX: 30, clientY: 20 })
    fireEvent.pointerUp(prd)
    fireEvent.click(prd)
    expect(names(panel)).toEqual(['write-a-prd', 'tdd', 'grill-me'])
    expect(names(list)).toEqual(['eli5', 'asd', 'mattpocock/skills'])
    expect(orders[1]).toEqual({ name: 'skill', keys: [id('eli5'), id('asd'), id('write-a-prd'), id('tdd'), id('grill-me')] })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(fixture.state.skills.map(item => item.name)).toEqual(SKILLS.map(item => item.name))  // display only: Superme's list keeps its order
    expect(fixture.mutations()).toEqual([])
  })

  it('orders the endpoints of a connection among themselves without writing the connection', async () => {
    const cloudflare = connection({ id: '9a7b6c5d-4e3f-4a2b-8c1d-0e9f8a7b6c13', name: 'Cloudflare', base_url: 'https://api.cloudflare.test/client/v4', tested: true, enabled: true,
      status: 'ready', last_test_at: '2026-11-06T09:00:00+00:00', endpoints: [endpoint({ name: 'qwen3', gateway_name: 'cloudflare_qwen3' }),
        endpoint({ name: 'bge', gateway_name: 'cloudflare_bge', capability: 'rerank' }), endpoint({ name: 'llama', gateway_name: 'cloudflare_llama', capability: 'generate' })] })
    const fixture = mockApi({ connections: [cloudflare, connection()], credentials: [credential()] }), orders = withOrder(fixture.fetchMock)
    const user = userEvent.setup()
    render(<App />)
    const toggle = await screen.findByRole('button', { name: 'Show endpoints of Cloudflare' })
    await user.click(toggle)
    const panel = document.getElementById(toggle.getAttribute('aria-controls')!)!
    const keys = () => [...panel.querySelectorAll(':scope > [data-sort-key]')].map(row => row.getAttribute('data-sort-key'))
    const llama = within(panel).getByText('llama').closest('button')!
    fireEvent.pointerDown(llama, { clientX: 30, clientY: 60 })
    await hold()
    fireEvent.pointerMove(screen.getByRole('button', { name: 'Cloudflare' }), { clientX: 30, clientY: 2 })  // the connection's own row: no move
    expect(keys()).toEqual(['qwen3', 'bge', 'llama'])
    fireEvent.pointerMove(within(panel).getByText('qwen3'), { clientX: 30, clientY: 20 })
    fireEvent.pointerUp(llama)
    fireEvent.click(llama)
    expect(keys()).toEqual(['llama', 'qwen3', 'bge'])
    expect(orders).toEqual([{ name: `endpoints:${cloudflare.id}`, keys: ['llama', 'qwen3', 'bge'] }])
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(fixture.mutations()).toEqual([])  // the connection's endpoints, which Agents see, keep their order
  })

  it('keeps a click and a press that moves at once as they were, and orders nothing while searching', async () => {
    const { orders } = mock()
    const user = userEvent.setup()
    render(<App />)
    const eli5 = await skills().findByRole('button', { name: 'eli5' })
    fireEvent.pointerDown(eli5, { clientX: 10, clientY: 10 })
    fireEvent.pointerMove(eli5, { clientX: 40, clientY: 10 })
    await hold()
    expect(eli5.closest('[data-sort-key]')).not.toHaveClass('lifted')
    fireEvent.pointerUp(eli5)
    await user.type(screen.getByRole('searchbox', { name: 'Search resources' }), 'e')
    const found = skills().getByRole('button', { name: 'eli5' })
    fireEvent.pointerDown(found, { clientX: 10, clientY: 10 })
    await hold()
    expect(found.closest('[data-sort-key]')).not.toHaveClass('lifted')
    fireEvent.pointerUp(found)
    await user.click(found)
    expect(await screen.findByRole('dialog', { name: 'eli5' })).toBeVisible()
    expect(orders).toEqual([])
  })
})
