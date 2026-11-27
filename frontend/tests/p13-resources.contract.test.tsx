import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import App from '../src/App'
import { credential, dto as connection, endpoint, expectNoContractViolations as apiClean, mockApi } from './p3-api-fixture'
import { dto as skill, expectNoContractViolations as skillsClean, mockSkills, type Skill } from './p4-skills-fixture'

// P13 contract §3: a multi-endpoint API name enters its detail; the left ">" (aria-expanded, aria-controls, "Show endpoints of <name>")
// and the "N of M endpoints enabled" line expand. A skill collection still expands from its name and count, with the same left ">".
// Rows without children have no ">". Strict P3 / P4 fixtures: any request outside the frozen contracts fails the test.
beforeEach(() => window.history.replaceState({}, '', '/'))
afterEach(() => { apiClean(); skillsClean() })
const api = () => within(screen.getByRole('region', { name: 'API' }))
const skills = () => within(screen.getByRole('region', { name: 'Skills' }))
const before = (first: Node, second: Node) => Boolean(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING)
function disclosure(button: HTMLElement, expanded: boolean, children: string[]) {
  expect(button).toHaveAttribute('aria-expanded', String(expanded))
  const id = button.getAttribute('aria-controls')
  expect(id).toBeTruthy()
  if (expanded) for (const name of children) expect(within(document.getElementById(id!)!).getByText(name)).toBeVisible()
}
const cloudflare = connection({ id: '9a7b6c5d-4e3f-4a2b-8c1d-0e9f8a7b6c13', name: 'Cloudflare', base_url: 'https://api.cloudflare.test/client/v4',
  tested: true, enabled: true, status: 'ready', last_test_at: '2026-11-06T09:00:00+00:00', endpoints: [
    endpoint({ name: 'qwen3', gateway_name: 'cloudflare_qwen3' }), endpoint({ name: 'bge', gateway_name: 'cloudflare_bge', capability: 'rerank' }),
    endpoint({ name: 'llama', gateway_name: 'cloudflare_llama', capability: 'generate', enabled: false })] })
const ENDPOINTS = ['qwen3', 'bge', 'llama']
const grouped = (index: number, name: string, enabled: boolean): Skill => Object.assign(skill({ id: `7f3e2d1c-0b9a-4c8d-9e7f-6a5b4c3d2e1${index}`, name,
  skill_name: name, enabled, status: enabled ? 'ready' : 'stopped', source_path: `/Users/me/skills/collection/${name}`,
  frontmatter: { name, description: `${name} skill` }, description: `${name} skill` }), { collection: 'mattpocock/skills' })
const MEMBERS = ['tdd', 'grill-me', 'write-a-prd']

describe('P13 Resources rows: entering and expanding are separate targets', () => {
  it('opens a multi-endpoint API from its name and expands its endpoints only from the left ">" or the "N of M endpoints enabled" line', async () => {
    const fixture = mockApi({ connections: [cloudflare, connection()], credentials: [credential()] })
    const user = userEvent.setup()
    render(<App />)
    const toggle = await api().findByRole('button', { name: 'Show endpoints of Cloudflare' })
    const names = api().getAllByRole('button', { name: 'Cloudflare' })
    expect(names).toHaveLength(1)
    expect(before(toggle, names[0])).toBe(true)  // the ">" sits in the leftmost column
    expect(api().getByRole('button', { name: /^Show endpoints of 嵌入服务$/ })).toBeInTheDocument()  // one endpoint expands too (user 2026-11-26)
    const collapsed = api().getAllByRole('switch').length
    disclosure(toggle, false, ENDPOINTS)
    for (const target of [toggle, api().getByRole('button', { name: /2 of 3 endpoints enabled/ })]) {
      await user.click(target)
      disclosure(toggle, true, ENDPOINTS)
      expect(api().getAllByRole('switch')).toHaveLength(collapsed + 3)  // each endpoint keeps its own switch
      await user.click(target)
      disclosure(toggle, false, ENDPOINTS)
    }
    await user.click(names[0])
    expect(await screen.findByRole('button', { name: 'Edit connection' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Test qwen3' })).toBeVisible()
    const left = screen.queryByRole('button', { name: 'Show endpoints of Cloudflare' })
    if (left) expect(left).toHaveAttribute('aria-expanded', 'false')  // the name entered the detail; it did not expand
    expect(fixture.mutations()).toEqual([])
  })

  it('opens Edit connection at the endpoint clicked in the expanded list (user 2026-11-06)', async () => {
    const fixture = mockApi({ connections: [cloudflare, connection()], credentials: [credential()] })
    const user = userEvent.setup()
    render(<App />)
    await user.click(await api().findByRole('button', { name: 'Show endpoints of Cloudflare' }))
    await user.click(api().getByRole('button', { name: /^bge/ }))
    const form = await screen.findByRole('dialog', { name: 'Edit connection' })
    const names = within(form).getAllByLabelText('Name')
    expect(names.map(input => (input as HTMLInputElement).value)).toEqual(ENDPOINTS)  // the whole connection, not one endpoint
    await waitFor(() => expect(document.activeElement).toBe(names[1]))
    expect(names[1].closest('fieldset')).toHaveClass('focused')
    expect(names[0].closest('fieldset')).not.toHaveClass('focused')
    expect(fixture.mutations()).toEqual([])
  })

  it('keeps a skill collection expanding from its name and its "N of M enabled" line, with the same left ">"; single skills have none', async () => {
    const fixture = mockSkills({ skills: [grouped(1, 'tdd', true), grouped(2, 'grill-me', false), grouped(3, 'write-a-prd', false),
      Object.assign(skill(), { collection: null })] })
    const user = userEvent.setup()
    render(<App />)
    const toggle = await skills().findByRole('button', { name: 'Show skills in mattpocock/skills' })
    const label = skills().getByText('mattpocock/skills', { exact: true })
    expect(before(toggle, label)).toBe(true)
    expect(skills().queryByRole('button', { name: /^Show .+pdf-tools$/ })).not.toBeInTheDocument()
    expect(skills().queryByRole('switch', { name: 'Enable grill-me' })).not.toBeInTheDocument()
    disclosure(toggle, false, MEMBERS)
    for (const target of [toggle, label, skills().getByText(/1 of 3 enabled/)]) {
      await user.click(target)
      disclosure(toggle, true, MEMBERS)
      expect(skills().getByRole('switch', { name: 'Enable grill-me' })).toBeVisible()
      await user.click(target)
      disclosure(toggle, false, MEMBERS)
    }
    await user.type(screen.getByLabelText('Search resources'), 'grill')
    await waitFor(() => expect(skills().getByRole('switch', { name: 'Enable grill-me' })).toBeVisible())  // a matching group still opens
    expect(fixture.mutations()).toEqual([])
  })
})
