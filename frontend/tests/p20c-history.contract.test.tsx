import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import App from '../src/App'
import { entry } from './contract-helpers'
import { E, N, blank, browser, button, mockAll, side, state, svg, writes } from './p20c-fixture'

// P20c contract §4 over a strict fetch fixture (jsdom protocol simulation): Back and Forward (‹ ›) in the top bar and Cmd+[ / Cmd+] walk the
// places visited (pages, Library folder, directory, file, Files / Graph, the selected Graph node, the selected Memory entry), restore each one,
// drop the forward steps on a new place, keep at most 50 steps, and show an empty page, not an error, for an item deleted meanwhile.
beforeEach(() => { window.history.replaceState({}, '', '/library'); mockAll() })
afterEach(() => expect([state.violations, writes()]).toEqual([[], []]))
const memoryList = () => within(screen.getByRole('complementary', { name: 'Memory list' }))
// supervisor (P24): the Wiki tab shares the fixture folder's name; a folder row's name goes on with its path
const row = async (name: string) => browser().findByRole('button', { name: new RegExp(`^${name.replace('.', '\\.')}${name === 'Wiki' ? '.' : ''}`) })
const shown = (title: string) => screen.queryByDisplayValue(title) !== null
const enabled = () => [button('Back'), button('Forward')].map(b => !(b as HTMLButtonElement).disabled)
async function pick(user: ReturnType<typeof userEvent.setup>, name: string) {
  await user.click(await side().findByRole('button', { name: /^Techniques/ }))
  await user.click(await side().findByRole('button', { name: new RegExp(`^${name}`) }))
  await waitFor(() => expect(svg()).toHaveAccessibleName(`Map around ${name}`))
}

describe('P20c Back and Forward (contract §4)', () => {
  it('walks back through Graph node, Files and file, directory, folder and the Memory entry, forward again, and a new place drops Forward', async () => {
    const user = userEvent.setup()
    render(<App />)
    expect(await waitFor(() => enabled())).toEqual([false, false])
    await user.click(entry('Memory'))
    await user.click(await memoryList().findByRole('button', { name: new RegExp(E[0].title) }))
    expect(await screen.findByDisplayValue(E[0].title)).toBeVisible()
    await user.click(entry('Library'))
    for (const name of ['Wiki', 'rl', 'dapo.md']) await user.click(await row(name))
    expect(await within(await screen.findByRole('article', { name: 'Reader' })).findByRole('heading', { name: 'dapo.md' })).toBeVisible()
    await user.click(button('Graph'))
    await pick(user, N.dapo.name)
    expect(enabled()).toEqual([true, false])
    const back = async () => user.click(button('Back'))
    await back()
    await waitFor(() => expect(blank()).toBe(true))
    await back()
    expect(await within(await screen.findByRole('article', { name: 'Reader' })).findByRole('heading', { name: 'dapo.md' })).toBeVisible()
    await back()
    expect(await within(screen.getByRole('article', { name: 'Reader' })).findByRole('heading', { name: 'rl' })).toBeVisible()  // adapted: the pane shows the directory
    expect(await row('grpo.md')).toBeVisible()
    await back()
    expect(await row('papers')).toBeVisible()
    await back()
    await waitFor(() => expect(browser().queryByRole('button', { name: /^papers/ })).toBeNull())
    expect(await row('Wiki')).toBeVisible()
    await back()
    await waitFor(() => expect(shown(E[0].title)).toBe(true))
    await back()
    await waitFor(() => expect(shown(E[0].title)).toBe(false))
    expect(memoryList().getByRole('button', { name: new RegExp(E[0].title) })).toBeVisible()
    await back()
    expect(await row('Wiki')).toBeVisible()
    expect(enabled()).toEqual([false, true])
    await user.click(button('Forward'))
    await user.click(button('Forward'))
    await waitFor(() => expect(shown(E[0].title)).toBe(true))
    expect(enabled()).toEqual([true, true])
    await user.click(entry('Clients'))
    expect(enabled()).toEqual([true, false])
    await back()
    await waitFor(() => expect(shown(E[0].title)).toBe(true))
  })

  it('answers Cmd+[ and Cmd+], shows an empty page for a deleted node or entry, and keeps at most 50 steps', async () => {
    const user = userEvent.setup()
    render(<App />)
    await user.click(await screen.findByRole('button', { name: 'Graph' }))
    await pick(user, N.grpo.name)
    await user.click(entry('Memory'))
    await user.click(await memoryList().findByRole('button', { name: new RegExp(E[1].title) }))
    expect(await screen.findByDisplayValue(E[1].title)).toBeVisible()
    await user.click(entry('Clients'))
    state.gone = new Set([N.grpo.id, E[1].id])  // deleted elsewhere meanwhile
    const quiet = () => expect([screen.queryAllByRole('alert'), screen.queryAllByText(/not found|failed|error/i)]).toEqual([[], []])
    const asked = () => state.calls.filter(call => call.path.endsWith(E[1].id)).length, before = asked()
    await user.keyboard('{Meta>}[[{/Meta}')
    await waitFor(() => expect([asked() > before, !!memoryList().queryByRole('button', { name: new RegExp(E[0].title) }), shown(E[1].title)]).toEqual([true, true, false]))
    expect(memoryList().queryByRole('button', { name: new RegExp(E[1].title) })).toBeNull()  // the restored entry was asked for, answered 404, and the loaded list lacks it
    quiet()
    await user.keyboard('{Meta>}[[{/Meta}')
    await user.keyboard('{Meta>}[[{/Meta}')
    await waitFor(() => expect(blank()).toBe(true))
    quiet()
    await user.keyboard('{Meta>}]{/Meta}')
    expect(await screen.findByRole('complementary', { name: 'Memory list' })).toBeVisible()
    for (let n = 0; n < 60; n += 1) await user.click(entry(n % 2 ? 'Clients' : 'Resources'))
    let steps = 0
    while (enabled()[0]) { await user.click(button('Back')); steps += 1 }
    expect(steps === 49 || steps === 50).toBe(true)  // 50 places or 50 steps back: the reading is recorded in docs/reports/P20C_TESTS.md
    expect(screen.queryByRole('complementary', { name: 'Memory list' })).toBeNull()  // the oldest places were dropped
  }, 60000)
})
