/** P8c contract §3/§4: every page and one detail render without a CJK character; the navigation and the Clients empty state are the frozen literals. */
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it } from 'vitest'
import App from '../src/App'
import { accessibleName, serveEmptyLibrary } from './contract-helpers'
import { dto, expectNoContractViolations, mockMcp, root } from './p2a-mcp-fixture'

afterEach(expectNoContractViolations)
// §4: CJK Unified Ideographs, Hiragana + Katakana, full-width ASCII punctuation.
const CJK = /[一-鿿぀-ヿ！-｠]/
const SERVER = 'Fixture HTTP server'
const ROUTES: Array<[string, string]> = [['/', root], ['/library', '/backend/api/v1/library/folders'], ['/memory', '/backend/api/v1/memory/entries'], ['/connections', '/backend/api/v1/onboarding'], ['/settings', '/backend/api/v1/credentials']]

function expectEnglish(label: string) {
  const text = document.body.textContent ?? ''
  expect(text.trim().length, `${label} rendered text`).toBeGreaterThan(0)
  expect(text.split(/\s+/).filter((fragment) => CJK.test(fragment)), `${label}: CJK fragments in document.body.textContent`).toEqual([])
}

function expectNavigation() {
  // §2/§3: the rail lists Resources / Library / Memory / Clients in order and Settings sits below them; each name is one entry.
  expect(within(screen.getByRole('navigation')).getAllByRole('link').map(accessibleName)).toEqual(['Resources', 'Library', 'Memory', 'Clients'])
  for (const name of ['Resources', 'Library', 'Memory', 'Clients', 'Settings']) {
    expect(['link', 'button', 'tab'].flatMap((role) => screen.queryAllByRole(role, { name })), `one navigation entry named ${name}`).toHaveLength(1)
  }
}

describe('P8c English-only UI', () => {
  it('renders every page and a server detail without CJK text, with the frozen navigation and empty-state literals', async () => {
    const api = mockMcp([dto({ name: SERVER })])
    serveEmptyLibrary(api)
    const user = userEvent.setup()
    for (const [route, awaited] of ROUTES) {
      const before = api.state.calls.length
      window.history.replaceState({}, '', route)
      const view = render(<App />)
      await waitFor(() => expect(api.state.calls.slice(before).some((call) => call.path === awaited)).toBe(true))
      await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)) })
      expectNavigation()
      if (route === '/') {
        expect(await within(screen.getByRole('region', { name: 'MCP' })).findByRole('switch', { name: new RegExp(SERVER) })).toBeVisible()
        expectEnglish(route)
        const actions = ['button', 'link'].flatMap((role) => screen.queryAllByRole(role, { name: SERVER }))
        expect(actions, 'one action opens the server detail').toHaveLength(1)
        await user.click(actions[0])
        const detail = await screen.findByRole('dialog')
        expect(within(detail).getAllByText(new RegExp(SERVER)).length).toBeGreaterThan(0)
        expectEnglish(`${route} server detail`)
        await user.keyboard('{Escape}')
      } else if (route === '/connections') {
        expect(await screen.findByText('No client has connected yet.', { exact: true })).toBeVisible()
        expectEnglish(route)
      } else {
        expectEnglish(route)
      }
      view.unmount()
    }
    expect(api.mutations()).toEqual([])
  })
})
