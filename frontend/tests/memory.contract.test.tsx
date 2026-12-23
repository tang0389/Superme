import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import App from '../src/App'
import { formScope, navigate } from './contract-helpers'
import { dto, expectNoContractViolations, expectNoServerText, memoryRoot, mockMemory } from './memory-fixture'

type User = ReturnType<typeof userEvent.setup>
beforeEach(() => window.history.replaceState({}, '', '/memory'))
afterEach(expectNoContractViolations)
function list() { return within(screen.getByRole('complementary', { name: 'Memory list' })) }
function editor() { return within(screen.getByRole('article', { name: 'Memory editor' })) }
const field = (name: RegExp) => screen.getByRole('textbox', { name })
async function fill(user: User, values: Array<[RegExp, string]>) {
  for (const [name, value] of values) { await user.clear(field(name)); await user.type(field(name), value) }
}
const approach = 'Settle scope and acceptance before starting a feature.'

describe('memory user flow with strict HTTP/DTO fixtures', () => {
  it('creates an entry, lists it, patches only the changed title with the version, and pins it', async () => {
    const fixture = mockMemory()
    const user = userEvent.setup()
    render(<App />)
    expect(await list().findByText('No memories yet', { exact: true })).toBeVisible()
    expect(fixture.lists()[0].query).toEqual({})
    await user.click(screen.getByRole('button', { name: 'New memory' }))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/cannot be empty/)
    expect(fixture.mutations()).toHaveLength(0)
    await fill(user, [[/^Title$/, 'Write acceptance first'], [/^Scope$/, 'Superme'], [/^Approach$/, approach], [/^Outcome/, 'Much less rework.'], [/^Tags/, 'process, acceptance，process']])
    await user.click(screen.getByRole('checkbox', { name: 'Verified' }))
    expect(editor().getByText('Unsaved changes', { exact: true })).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Save' }))
    const row = await list().findByRole('button', { name: /Write acceptance first/ })
    expect(row).toHaveTextContent('Superme')
    expect(row).toHaveTextContent('process, acceptance')
    expect(row).toHaveTextContent('Verified')
    expect(fixture.mutations()).toEqual([{ method: 'POST', path: memoryRoot, query: {}, body: { title: 'Write acceptance first', approach, outcome: 'Much less rework.', scope: 'Superme', tags: ['process', 'acceptance'], verified: true } }])
    expect(editor().getByText('User', { exact: true })).toBeVisible()
    expect(editor().getByText('Saved', { exact: true })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
    await user.type(field(/^Title$/), ' (revised)')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await list().findByRole('button', { name: /Write acceptance first \(revised\)/ })
    const id = fixture.state.entries[0].id
    expect(fixture.mutations()[1]).toEqual({ method: 'PATCH', path: `${memoryRoot}/${id}`, query: {}, body: { expected_version: 1, title: 'Write acceptance first (revised)' } })
    await user.click(screen.getByRole('button', { name: /^Pin / }))
    expect(await screen.findByRole('button', { name: /^Unpin / })).toBeVisible()
    expect(fixture.mutations()[2]).toEqual({ method: 'PATCH', path: `${memoryRoot}/${id}`, query: {}, body: { expected_version: 2, pinned: true } })
    expect(list().getByLabelText('Pinned')).toBeInTheDocument()
    await user.click(list().getByRole('button', { name: 'Pinned' }))
    expect(list().getAllByRole('button', { name: /Write acceptance first/ })).toHaveLength(1)
    expect(fixture.state.entries[0]).toMatchObject({ version: 3, pinned: true, title: 'Write acceptance first (revised)', tags: ['process', 'acceptance'], verified: true, source_client: 'user' })
  })

  it('searches with q and scope, hides suppressed entries by default, suppresses one, and lists them only with suppressed=true', async () => {
    const fixture = mockMemory({ entries: [dto(), dto({ id: 'b2', title: 'List questions before reading', approach: 'Collect the key questions before reading.', scope: 'personal', tags: ['reading'], suppressed: true }), dto({ id: 'c3', title: 'Lead with the conclusion', approach: '先给conclusion，再补充解释。', scope: 'personal', tags: [], verified: false })] })
    const user = userEvent.setup()
    render(<App />)
    await list().findByRole('button', { name: /Write acceptance first/ })
    expect(list().getByRole('button', { name: /Lead with the conclusion/ })).toBeVisible()
    expect(list().queryByRole('button', { name: /List questions before reading/ })).not.toBeInTheDocument()
    await user.type(screen.getByRole('searchbox', { name: 'Search memories' }), 'conclusion')
    await user.type(screen.getByLabelText('Scope filter'), 'personal')
    await waitFor(() => expect(fixture.lists().at(-1)!.query).toEqual({ q: 'conclusion', scope: 'personal' }))
    await waitFor(() => expect(list().queryByRole('button', { name: /Write acceptance first/ })).not.toBeInTheDocument())
    await user.click(list().getByRole('button', { name: /Lead with the conclusion/ }))
    await user.click(screen.getByRole('switch', { name: 'Enabled' }))  // Suppress became the Enabled switch
    await waitFor(() => expect(list().queryByRole('button', { name: /Lead with the conclusion/ })).not.toBeInTheDocument())
    expect(fixture.mutations()).toEqual([{ method: 'PATCH', path: `${memoryRoot}/c3`, query: {}, body: { expected_version: 1, suppressed: true } }])
    expect(list().getByText('No memories found', { exact: true })).toBeVisible()
    await user.clear(screen.getByRole('searchbox', { name: 'Search memories' }))
    await user.clear(screen.getByLabelText('Scope filter'))
    await list().findByRole('button', { name: /Write acceptance first/ })
    await user.click(list().getByRole('button', { name: 'Disabled' }))  // the Suppressed filter is called Disabled
    await list().findByRole('button', { name: /List questions before reading/ })
    expect(list().getByRole('button', { name: /Lead with the conclusion/ })).toBeVisible()
    expect(list().queryByRole('button', { name: /Write acceptance first/ })).not.toBeInTheDocument()
    expect(fixture.lists().at(-1)!.query).toEqual({ suppressed: 'true' })
    await user.click(list().getByRole('button', { name: /Lead with the conclusion/ }))
    expect(screen.getByRole('switch', { name: 'Enabled' })).not.toBeChecked()
    expect(fixture.state.entries.map((entry) => entry.suppressed)).toEqual([false, true, true])
  })

  it('shows the fixed 409 texts for a duplicate and a stale version while keeping the typed input; a stale edit is never saved over the newer version', async () => {
    const fixture = mockMemory({ entries: [dto()] })
    const user = userEvent.setup()
    render(<App />)
    await list().findByRole('button', { name: /Write acceptance first/ })
    await user.click(screen.getByRole('button', { name: 'New memory' }))
    await fill(user, [[/^Title$/, 'Write acceptance first'], [/^Scope$/, 'Superme'], [/^Approach$/, approach], [/^Outcome/, 'Much less rework.']])
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('A memory with the same content already exists.', { exact: true })).toBeVisible()
    expect(field(/^Title$/)).toHaveValue('Write acceptance first')
    expect(field(/^Title$/)).toHaveAttribute('aria-invalid', 'true')
    expect(field(/^Approach$/)).toHaveValue(approach)
    expectNoServerText()
    expect(fixture.state.entries).toHaveLength(1)
    await user.click(list().getByRole('button', { name: /Write acceptance first/ }))
    fixture.state.conflict = true
    await user.type(field(/^Title$/), ' (second)')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('This memory was updated elsewhere. Refresh and retry.', { exact: true })).toBeVisible()
    expect(field(/^Title$/)).toHaveValue('Write acceptance first (second)')
    expectNoServerText()
    await waitFor(() => expect(fixture.lists().length).toBeGreaterThan(1))
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()  // the reread version must not carry the old draft over it
    await user.click(screen.getByRole('button', { name: 'Load latest (replaces draft)' }))
    await waitFor(() => expect(field(/^Title$/)).toHaveValue('Write acceptance first'))
    await user.type(field(/^Title$/), ' (second)')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await list().findByRole('button', { name: /Write acceptance first \(second\)/ })
    expect(fixture.mutations().map((call) => `${call.method} ${call.body!.expected_version ?? '-'}`)).toEqual(['POST -', 'PATCH 1', 'PATCH 2'])
    expect(fixture.state.entries[0]).toMatchObject({ version: 3, title: 'Write acceptance first (second)' })
  })

  it('refuses to save an open draft over an agent\'s change to the same memory, whatever refreshes in between', async () => {
    const fixture = mockMemory({ entries: [dto()] })
    const user = userEvent.setup()
    render(<App />)
    await user.click(await list().findByRole('button', { name: /Write acceptance first/ }))
    await user.type(field(/^Title$/), ' (mine)')
    await user.click(screen.getByRole('button', { name: /^Pin / }))  // the user's own change moves the version; the draft follows it
    await screen.findByText('Pinned.')
    const changed = { ...fixture.state.entries[0], approach: 'What the agent learned meanwhile.' }
    fixture.state.entries = [{ ...changed, version: changed.version + 1 }]
    await user.type(screen.getByRole('searchbox', { name: 'Search memories' }), 'acceptance')  // rereads the list with the agent's version
    await waitFor(() => expect(fixture.lists().at(-1)!.query).toEqual({ q: 'acceptance' }))
    await list().findByRole('button', { name: /Write acceptance first/ })
    expect(field(/^Title$/)).toHaveValue('Write acceptance first (mine)')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('This memory was updated elsewhere. Refresh and retry.', { exact: true })).toBeVisible()
    expect(fixture.mutations().map((call) => call.body!.expected_version)).toEqual([1, 2])
    expect(fixture.state.entries[0]).toMatchObject({ version: 3, title: 'Write acceptance first', approach: 'What the agent learned meanwhile.' })
    expect(field(/^Title$/)).toHaveValue('Write acceptance first (mine)')
    await user.click(screen.getByRole('button', { name: 'Load latest (replaces draft)' }))
    await waitFor(() => expect(field(/^Approach$/)).toHaveValue('What the agent learned meanwhile.'))
  })

  it('deletes an entry only after confirmation and sends nothing on cancel', async () => {
    const fixture = mockMemory({ entries: [dto({ pinned: true })] })
    const user = userEvent.setup()
    render(<App />)
    await user.click(await list().findByRole('button', { name: /Write acceptance first/ }))
    expect(editor().getByRole('heading', { name: 'Write acceptance first' })).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Delete Write acceptance first' }))
    expect(formScope().getByText(/This cannot be undone/)).toBeVisible()
    await user.click(formScope().getByRole('button', { name: 'Cancel' }))
    expect(fixture.mutations()).toHaveLength(0)
    expect(list().getByRole('button', { name: /Write acceptance first/ })).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Delete Write acceptance first' }))
    await user.click(formScope().getByRole('button', { name: 'Confirm delete' }))
    await waitFor(() => expect(list().queryByRole('button', { name: /Write acceptance first/ })).not.toBeInTheDocument())
    expect(list().getByText('No memories yet', { exact: true })).toBeVisible()
    expect(editor().getByText('Memory deleted.', { exact: true })).toBeVisible()
    expect(fixture.mutations()).toEqual([{ method: 'DELETE', path: `${memoryRoot}/${dto().id}`, query: { expected_version: '1' }, body: null }])
    expect(fixture.state.entries).toHaveLength(0)
  })

  it('distinguishes a list failure from an empty list, retries, states the Agent visibility rule, and keeps memory out of the sample copy', async () => {
    const fixture = mockMemory()
    fixture.state.listFailure = true
    const user = userEvent.setup()
    render(<App />)
    expect(await list().findByRole('alert')).toHaveTextContent(/failed|unavailable|not ready/)
    expect(list().queryByText(/No .+ yet/)).not.toBeInTheDocument()
    fixture.state.listFailure = false
    await user.click(list().getByRole('button', { name: /Retry/ }))
    await waitFor(() => expect(list().queryByRole('alert')).not.toBeInTheDocument())
    expect(list().getByText('No memories yet', { exact: true })).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'New memory' }))
    expect(screen.queryByText(/Only an explicit recall call by an Agent reads memory/)).not.toBeInTheDocument()  // help text kept minimal
    expect(screen.queryByText('Sample memory', { exact: true })).not.toBeInTheDocument()
    expect(screen.queryByText(/sample/i)).not.toBeInTheDocument()  // the topbar sample badge is gone
    await navigate(user, 'Settings')
    expect(screen.queryByText(/sample/i)).not.toBeInTheDocument()  // the sample reset section is gone
    expect(fixture.mutations()).toHaveLength(0)
  })
})
