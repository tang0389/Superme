import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import App from '../src/App'
import { N, P, blank, browser, button, graph, mockAll, side, state, svg, wiki, writes } from './p20c-fixture'

// P20c contract §2 over a strict fetch fixture (jsdom protocol simulation): the Graph keeps the map on the right with no Map / Details switch
// and no Papers group; the Details icon button opens the node's details as a dialog whose papers expand, delete and open their file; Files has
// Show in graph next to Copy path, greyed without a paper record, opening one bordered, collapsible section per node with a locate button.
beforeEach(() => { window.history.replaceState({}, '', '/library'); mockAll() })
afterEach(() => expect(state.violations, 'The UI must only send P20c contract requests').toEqual([]))
const dialog = async () => within(await screen.findByRole('dialog'))
const details = () => screen.findByRole('button', { name: 'Details' })  // the map bar re-renders while the map loads

describe('P20c node details dialog and Show in graph (contract §2)', () => {
  it('keeps the map, opens details from the icon button, expands, deletes and follows papers, and switches nodes inside the dialog', async () => {
    const user = userEvent.setup()
    render(<App />)
    await user.click(await screen.findByRole('button', { name: 'Graph' }))
    expect(await side().findByRole('button', { name: /^Techniques/ })).toBeVisible()
    expect(blank()).toBe(true)
    expect(side().queryByRole('button', { name: /^Papers/ })).toBeNull()
    await user.type(side().getByRole('searchbox', { name: 'Search graph' }), 'entropy')
    expect(await side().findByRole('button', { name: /^Entropy collapse/ })).toBeVisible()
    expect(side().queryByRole('button', { name: /^The Entropy Mechanism/ })).toBeNull()  // the search answers a paper too; only nodes are listed
    await user.click(side().getByRole('button', { name: 'Clear search' }))
    await user.click(await side().findByRole('button', { name: /^Techniques/ }))
    await user.click(await side().findByRole('button', { name: /^DAPO/ }))
    await waitFor(() => expect(svg()).toHaveAccessibleName('Map around DAPO'))
    expect(screen.queryByRole('button', { name: 'Map' })).toBeNull()  // P20 showed the switch for a selected node
    await user.click(await details())
    let box = await dialog()
    expect(box.getByRole('heading', { name: 'DAPO' })).toBeVisible()
    const papers = () => within(box.getByRole('region', { name: 'Papers' })).getAllByRole('listitem')
    expect(papers().map(item => item.textContent)).toEqual([expect.stringMatching(/DAPO: An Open-Source.*Proposes/), expect.stringMatching(/The Entropy Mechanism.*Source/)])
    const solves = within(box.getByRole('table', { name: 'Relations' })).getAllByRole('row').find(row => /Entropy collapse/.test(row.textContent ?? ''))!
    expect([/The Entropy Mechanism of RL for Reasoning LMs/.test(solves.textContent!), /2025/.test(solves.textContent!), /Ganqu Cui|NeurIPS/.test(solves.textContent!)]).toEqual([true, true, false])
    await user.click(within(papers()[0]).getByRole('button', { name: `Details of ${P.dapo.title}` }))
    expect(papers()[0].textContent).toMatch(/Qiying Yu.*Zheng Zhang/)
    for (const text of [/2025/, /Venue\s*arXiv/, /arxiv:2503\.14476/, /Updated.*by claude-code/]) expect(papers()[0].textContent).toMatch(text)  // adapted: a locale time, no <time>
    await user.click(box.getByRole('button', { name: 'Wiki / rl/dapo.md #Clip-Higher' }))  // an evidence location: Files at its anchor, dialog closed
    expect(await within(await screen.findByRole('article', { name: 'Reader' })).findByRole('heading', { name: 'dapo.md' })).toBeVisible()
    await waitFor(() => expect(state.scrolled).toContain('Clip-Higher'))
    expect(screen.queryByRole('dialog')).toBeNull()
    await user.click(button('Graph'))
    await user.click(await details())
    box = await dialog()
    await user.click(within(papers()[0]).getByRole('button', { name: `Details of ${P.dapo.title}` }))
    await user.click(box.getByRole('button', { name: 'Wiki / papers/dapo.pdf p. 2' }))  // a paper location: the PDF at its page
    expect(await screen.findByTitle('dapo.pdf')).toHaveAttribute('src', 'blob:superme/p20c#page=2')
    expect(screen.queryByRole('dialog')).toBeNull()
    await user.click(button('Graph'))
    await user.click(await details())
    box = await dialog()
    await user.click(within(box.getByRole('table', { name: 'Relations' })).getByRole('button', { name: N.entropy.name }))
    expect(await box.findByRole('heading', { name: 'Entropy collapse' })).toBeVisible()
    await waitFor(() => expect(svg()).toHaveAccessibleName('Map around Entropy collapse'))
    expect(papers().map(item => item.textContent)).toEqual([expect.stringMatching(/DAPO: An Open-Source.*Source/), expect.stringMatching(/The Entropy Mechanism.*Source/)])
    await user.click(within(papers()[0]).getByRole('button', { name: `Details of ${P.dapo.title}` }))
    expect(within(papers()[0]).queryByRole('button', { name: /^Remove / })).toBeNull()  // supervisor (user 2026-11-16): a Source paper goes with its relation
    await user.click(within(box.getByRole('table', { name: 'Relations' })).getAllByRole('button', { name: N.dapo.name })[0])
    expect(await box.findByRole('heading', { name: N.dapo.name })).toBeVisible()
    await user.click(within(papers()[0]).getByRole('button', { name: `Details of ${P.dapo.title}` }))
    await user.click(box.getByRole('button', { name: `Remove ${P.dapo.title} from ${N.dapo.name}` }))  // supervisor: no paper-record delete, only off this node
    expect(screen.getByRole('dialog', { name: 'Remove this paper from the node?' })).toHaveTextContent(/the file stays in the Library/)
    await user.click(screen.getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(papers().map(item => item.textContent)).toEqual([expect.stringMatching(/The Entropy Mechanism/)]))
    expect(writes()).toEqual([`DELETE ${graph}/attachments/a-1`])
  })

  it('greys Show in graph without a paper record, and opens one collapsible section per node whose locate button selects it on the map', async () => {
    const user = userEvent.setup()
    render(<App />)
    for (const row of ['Wiki', 'rl', 'grpo.md']) await user.click(await browser().findByRole('button', { name: new RegExp(`^${row.replace('.', '\\.')}${row === 'Wiki' ? '.' : ''}`) }))  // supervisor (P24): the folder row, not the Wiki tab
    await waitFor(() => expect(button('Show in graph')).toBeDisabled())
    await user.click(button('Back'))
    await user.click(button('Back'))
    for (const row of ['papers', 'dapo.pdf']) await user.click(await browser().findByRole('button', { name: new RegExp(`^${row.replace('.', '\\.')}`) }))
    await waitFor(() => expect(button('Show in graph')).toBeEnabled())
    expect(button('Copy path').compareDocumentPosition(button('Show in graph')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(state.calls.filter(call => call.path === `${graph}/papers`).map(call => call.query)).toEqual(expect.arrayContaining([
      { folder: wiki.id, path: 'rl/grpo.md' }, { folder: wiki.id, path: 'papers/dapo.pdf' }]))
    await user.click(button('Show in graph'))
    const box = await dialog()
    const sections = () => [N.dapo.name, N.entropy.name].map(name => box.getByRole('region', { name }))  // adapted: a section is named by its node
    await waitFor(() => expect(sections().map(section => section.firstElementChild?.textContent)).toEqual([expect.stringMatching(/Technique.*DAPO.*Proposes/), expect.stringMatching(/Problem.*Entropy collapse.*Source/)]))
    expect(sections()[0].compareDocumentPosition(sections()[1]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect([box.getByRole('button', { name: 'Collapse DAPO' }), box.getByRole('button', { name: 'Expand Entropy collapse' })].map(b => b.getAttribute('aria-expanded'))).toEqual(['true', 'false'])
    expect([await box.findByText('DAPO described.'), box.queryByText('Entropy collapse described.')].map(Boolean)).toEqual([true, false])
    await user.click(box.getByRole('button', { name: 'Expand Entropy collapse' }))
    expect(await box.findByText('Entropy collapse described.')).toBeVisible()
    await user.click(box.getByRole('button', { name: 'Collapse Entropy collapse' }))
    expect(box.queryByText('Entropy collapse described.')).toBeNull()
    await user.click(box.getByRole('button', { name: `Show ${N.dapo.name} on the map` }))
    await waitFor(() => expect(svg()).toHaveAccessibleName('Map around DAPO'))
    expect(screen.queryByRole('dialog')).toBeNull()
    await user.click(button('Back'))  // the locate was a history step: back to the PDF
    expect(await screen.findByTitle('dapo.pdf')).toBeVisible()
    expect(writes()).toEqual([])
  })
})
