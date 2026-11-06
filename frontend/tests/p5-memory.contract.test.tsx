import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import App from '../src/App'
import { formScope, navigate } from './contract-helpers'
import { dto, expectNoContractViolations, expectNoServerText, memoryRoot, mockMemory } from './p5-memory-fixture'

type User = ReturnType<typeof userEvent.setup>
beforeEach(() => window.history.replaceState({}, '', '/memory'))
afterEach(expectNoContractViolations)
function list() { return within(screen.getByRole('complementary', { name: 'Memory list' })) }
function editor() { return within(screen.getByRole('article', { name: 'Memory editor' })) }
const field = (name: RegExp) => screen.getByRole('textbox', { name })
async function fill(user: User, values: Array<[RegExp, string]>) {
  for (const [name, value] of values) { await user.clear(field(name)); await user.type(field(name), value) }
}
const approach = '开始新功能前先明确范围与验收条件，再动手实现。'

describe('P5 frozen memory user flow with strict HTTP/DTO fixtures', () => {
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
    await fill(user, [[/^Title$/, '先写验收条件'], [/^Scope$/, 'Superme'], [/^Approach$/, approach], [/^Outcome/, '返工明显减少。'], [/^Tags/, '流程, 验收，流程']])
    await user.click(screen.getByRole('checkbox', { name: 'Verified' }))
    expect(editor().getByText('Unsaved changes', { exact: true })).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Save' }))
    const row = await list().findByRole('button', { name: /先写验收条件/ })
    expect(row).toHaveTextContent('Superme')
    expect(row).toHaveTextContent('流程, 验收')
    expect(row).toHaveTextContent('Verified')
    expect(fixture.mutations()).toEqual([{ method: 'POST', path: memoryRoot, query: {}, body: { title: '先写验收条件', approach, outcome: '返工明显减少。', scope: 'Superme', tags: ['流程', '验收'], verified: true } }])
    expect(editor().getByText('User', { exact: true })).toBeVisible()
    expect(editor().getByText('Saved', { exact: true })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
    await user.type(field(/^Title$/), '（已修订）')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await list().findByRole('button', { name: /先写验收条件（已修订）/ })
    const id = fixture.state.entries[0].id
    expect(fixture.mutations()[1]).toEqual({ method: 'PATCH', path: `${memoryRoot}/${id}`, query: {}, body: { expected_version: 1, title: '先写验收条件（已修订）' } })
    await user.click(screen.getByRole('button', { name: /^Pin / }))
    expect(await screen.findByRole('button', { name: /^Unpin / })).toBeVisible()
    expect(fixture.mutations()[2]).toEqual({ method: 'PATCH', path: `${memoryRoot}/${id}`, query: {}, body: { expected_version: 2, pinned: true } })
    expect(list().getByLabelText('Pinned')).toBeInTheDocument()
    await user.click(list().getByRole('button', { name: 'Pinned' }))
    expect(list().getAllByRole('button', { name: /先写验收条件/ })).toHaveLength(1)
    expect(fixture.state.entries[0]).toMatchObject({ version: 3, pinned: true, title: '先写验收条件（已修订）', tags: ['流程', '验收'], verified: true, source_client: 'user' })
  })

  it('searches with q and scope, hides suppressed entries by default, suppresses one, and lists them only with suppressed=true', async () => {
    const fixture = mockMemory({ entries: [dto(), dto({ id: 'b2', title: '阅读先列问题', approach: '阅读资料前先整理关键问题。', scope: '个人', tags: ['阅读'], suppressed: true }), dto({ id: 'c3', title: '沟通先给结论', approach: '先给结论，再补充解释。', scope: '个人', tags: [], verified: false })] })
    const user = userEvent.setup()
    render(<App />)
    await list().findByRole('button', { name: /先写验收条件/ })
    expect(list().getByRole('button', { name: /沟通先给结论/ })).toBeVisible()
    expect(list().queryByRole('button', { name: /阅读先列问题/ })).not.toBeInTheDocument()
    await user.type(screen.getByRole('searchbox', { name: 'Search memories' }), '结论')
    await user.type(screen.getByLabelText('Scope filter'), '个人')
    await waitFor(() => expect(fixture.lists().at(-1)!.query).toEqual({ q: '结论', scope: '个人' }))
    await waitFor(() => expect(list().queryByRole('button', { name: /先写验收条件/ })).not.toBeInTheDocument())
    await user.click(list().getByRole('button', { name: /沟通先给结论/ }))
    await user.click(screen.getByRole('button', { name: 'Suppress 沟通先给结论' }))
    await waitFor(() => expect(list().queryByRole('button', { name: /沟通先给结论/ })).not.toBeInTheDocument())
    expect(fixture.mutations()).toEqual([{ method: 'PATCH', path: `${memoryRoot}/c3`, query: {}, body: { expected_version: 1, suppressed: true } }])
    expect(list().getByText('No memories found', { exact: true })).toBeVisible()
    await user.clear(screen.getByRole('searchbox', { name: 'Search memories' }))
    await user.clear(screen.getByLabelText('Scope filter'))
    await list().findByRole('button', { name: /先写验收条件/ })
    await user.click(list().getByRole('button', { name: 'Suppressed' }))
    await list().findByRole('button', { name: /阅读先列问题/ })
    expect(list().getByRole('button', { name: /沟通先给结论/ })).toBeVisible()
    expect(list().queryByRole('button', { name: /先写验收条件/ })).not.toBeInTheDocument()
    expect(fixture.lists().at(-1)!.query).toEqual({ suppressed: 'true' })
    await user.click(list().getByRole('button', { name: /沟通先给结论/ }))
    expect(screen.getByRole('button', { name: 'Unsuppress 沟通先给结论' })).toBeVisible()
    expect(fixture.state.entries.map((entry) => entry.suppressed)).toEqual([false, true, true])
  })

  it('shows the fixed 409 texts for a duplicate and a stale version while keeping the typed input, then saves with the reread version', async () => {
    const fixture = mockMemory({ entries: [dto()] })
    const user = userEvent.setup()
    render(<App />)
    await list().findByRole('button', { name: /先写验收条件/ })
    await user.click(screen.getByRole('button', { name: 'New memory' }))
    await fill(user, [[/^Title$/, '先写验收条件'], [/^Scope$/, 'Superme'], [/^Approach$/, approach], [/^Outcome/, '返工明显减少。']])
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('A memory with the same content already exists.', { exact: true })).toBeVisible()
    expect(field(/^Title$/)).toHaveValue('先写验收条件')
    expect(field(/^Title$/)).toHaveAttribute('aria-invalid', 'true')
    expect(field(/^Approach$/)).toHaveValue(approach)
    expectNoServerText()
    expect(fixture.state.entries).toHaveLength(1)
    await user.click(list().getByRole('button', { name: /先写验收条件/ }))
    fixture.state.conflict = true
    await user.type(field(/^Title$/), '（第二版）')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('This memory was updated elsewhere. Refresh and retry.', { exact: true })).toBeVisible()
    expect(field(/^Title$/)).toHaveValue('先写验收条件（第二版）')
    expectNoServerText()
    await waitFor(() => expect(fixture.lists().length).toBeGreaterThan(1))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await list().findByRole('button', { name: /先写验收条件（第二版）/ })
    expect(fixture.mutations().map((call) => `${call.method} ${call.body!.expected_version ?? '-'}`)).toEqual(['POST -', 'PATCH 1', 'PATCH 2'])
    expect(fixture.state.entries[0]).toMatchObject({ version: 3, title: '先写验收条件（第二版）' })
  })

  it('deletes an entry only after confirmation and sends nothing on cancel', async () => {
    const fixture = mockMemory({ entries: [dto({ pinned: true })] })
    const user = userEvent.setup()
    render(<App />)
    await user.click(await list().findByRole('button', { name: /先写验收条件/ }))
    expect(editor().getByRole('heading', { name: '先写验收条件' })).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Delete 先写验收条件' }))
    expect(formScope().getByText(/This cannot be undone/)).toBeVisible()
    await user.click(formScope().getByRole('button', { name: 'Cancel' }))
    expect(fixture.mutations()).toHaveLength(0)
    expect(list().getByRole('button', { name: /先写验收条件/ })).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Delete 先写验收条件' }))
    await user.click(formScope().getByRole('button', { name: 'Confirm delete' }))
    await waitFor(() => expect(list().queryByRole('button', { name: /先写验收条件/ })).not.toBeInTheDocument())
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
    expect(screen.getByText(/Only an explicit recall call by an Agent reads memory; a suppressed memory is hidden from Agents but stays visible under "Suppressed"/)).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'New memory' }))
    expect(screen.getByText(/Only an explicit recall call by an Agent reads memory/)).toBeVisible()
    expect(screen.queryByText('Sample memory', { exact: true })).not.toBeInTheDocument()
    expect(screen.queryByText(/sample/i)).not.toBeInTheDocument()  // P10: the topbar sample badge is gone
    await navigate(user, 'Settings')
    expect(screen.queryByText(/sample/i)).not.toBeInTheDocument()  // P10: the sample reset section is gone
    expect(fixture.mutations()).toHaveLength(0)
  })
})
