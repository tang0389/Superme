import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import App from '../src/App'
import { entry, expectClean, mockMemory, ranking, root, topic } from './memory-topics-fixture'

// Memory page: Memories / Topics views, Unfiled filter, Details and Topics sections, topic editing and deletion, a Retrieval
// window without the graph layer. the fixture answers a refusal it does not expect with a recorded violation.
const lock = entry(1, 'Open Qdrant from one process', { details: [{ kind: 'version', subject: 'qdrant-client', version: '1.12.0' }, { kind: 'identifier', value: 'arXiv:2401.00001' }] })
const proxy = entry(2, 'Old proxy settings')
const loose = entry(3, 'Loose note nobody filed')
const local = () => topic(1, 'Qdrant local mode', { description: 'How the local store behaves.', summary: `Open once (${lock.id}).`, version: 3, refs: [lock.id, proxy.id] })
let fixture: ReturnType<typeof mockMemory>
beforeEach(() => window.history.replaceState({}, '', '/memory'))
afterEach(() => expectClean(fixture.state))
const view = (name: string) => screen.queryByRole('tab', { name }) ?? screen.queryByRole('radio', { name }) ?? screen.getByRole('button', { name })
const list = () => within(screen.getByRole('complementary', { name: /list/i }))
async function openTopics(user: ReturnType<typeof userEvent.setup>) {
  await screen.findByRole('complementary', { name: /list/i })
  await user.click(view('Topics'))
}

describe('Memory page: topics, details and the Unfiled filter ', () => {
  it('edits a topic with its version, shows the citation refusal, removes a reference and jumps to an entry', async () => {
    fixture = mockMemory({ entries: [lock, proxy, loose], topics: [local()] })
    const user = userEvent.setup()
    render(<App />)
    await openTopics(user)
    const row = await list().findByRole('button', { name: /Qdrant local mode/ })
    expect(row).toHaveTextContent('How the local store behaves.')
    expect(row).toHaveTextContent('2')
    await user.click(row)
    expect(await screen.findByLabelText(/^Title/)).toHaveValue('Qdrant local mode')
    expect(screen.getByLabelText(/^Summary/)).toHaveValue(`Open once (${lock.id}).`)
    await user.clear(screen.getByLabelText(/^Title/))
    await user.type(screen.getByLabelText(/^Title/), 'Qdrant path mode')
    await user.clear(screen.getByLabelText(/^Summary/))
    await user.type(screen.getByLabelText(/^Summary/), `Cite (${loose.id}).`)
    await user.click(screen.getByRole('button', { name: /^Save/ }))
    expect(await screen.findByText(/does not reference/)).toBeVisible()  // the backend's citation text
    expect(fixture.state.topics[0].version).toBe(3)
    await user.clear(screen.getByLabelText(/^Summary/))
    await user.type(screen.getByLabelText(/^Summary/), `Cite (${lock.id}).`)
    await user.click(screen.getByRole('button', { name: /^Save/ }))
    await waitFor(() => expect(fixture.state.topics[0].version).toBe(4))
    expect(fixture.writes().map((call) => call.body)).toEqual([
      expect.objectContaining({ expected_version: 3, title: 'Qdrant path mode', summary: `Cite (${loose.id}).` }),
      expect.objectContaining({ expected_version: 3, title: 'Qdrant path mode', summary: `Cite (${lock.id}).` })])
    await user.click(await screen.findByRole('button', { name: /Remove.*Old proxy settings/ }))
    await waitFor(() => expect(fixture.writes().at(-1)).toMatchObject({ method: 'PATCH', path: `${root}/topics/${local().id}`, body: { expected_version: 4, remove: [proxy.id] } }))
    await user.click(await screen.findByRole('button', { name: /^Open Qdrant from one process/ }))
    await waitFor(() => expect(screen.getByDisplayValue('Open Qdrant from one process')).toBeVisible())  // the entry, in the Memories view
  })

  it('keeps a draft that an agent has overtaken and saves nothing over the agent\'s text', async () => {
    fixture = mockMemory({ entries: [lock, proxy, loose], topics: [local()] })
    fixture.state.conflicts = true
    const user = userEvent.setup()
    render(<App />)
    await openTopics(user)
    await user.click(await list().findByRole('button', { name: /Qdrant local mode/ }))
    await user.type(await screen.findByLabelText(/^Title/), ' (mine)')
    await user.click(await screen.findByRole('button', { name: /Remove.*Old proxy settings/ }))  // the user's own change: the draft follows it
    await screen.findByText(/^Removed "Old proxy settings"/)
    Object.assign(fixture.state.topics[0], { summary: `The agent wrote this (${lock.id}).`, version: 5 })
    await user.click(screen.getByRole('button', { name: /^Save/ }))
    expect(await screen.findByText('This topic was updated elsewhere. Refresh and retry.')).toBeVisible()
    await waitFor(() => expect(screen.getByRole('button', { name: /^Save/ })).toBeDisabled())
    expect(screen.getByLabelText(/^Title/)).toHaveValue('Qdrant local mode (mine)')
    expect(fixture.writes().map((call) => call.body)).toEqual([{ expected_version: 3, remove: [proxy.id] }, { expected_version: 4, title: 'Qdrant local mode (mine)' }])
    expect(fixture.state.topics[0]).toMatchObject({ title: 'Qdrant local mode', version: 5 })
    await user.click(screen.getByRole('button', { name: 'Load latest (replaces draft)' }))
    await waitFor(() => expect(screen.getByLabelText(/^Summary/)).toHaveValue(`The agent wrote this (${lock.id}).`))
    expect(screen.getByLabelText(/^Title/)).toHaveValue('Qdrant local mode')
  })

  it('creates a topic with New topic and deletes one after confirmation, leaving entries alone', async () => {
    fixture = mockMemory({ entries: [lock, proxy], topics: [local()] })
    const user = userEvent.setup()
    render(<App />)
    await openTopics(user)
    await user.click(await screen.findByRole('button', { name: /^New topic/ }))
    await user.type(await screen.findByLabelText(/^Title/), 'Release checklist')
    await user.type(screen.getByLabelText(/^Description/), 'What to check before a release.')
    await user.click(screen.getByRole('button', { name: /^(Create|Save)/ }))
    await waitFor(() => expect(fixture.writes()).toEqual([expect.objectContaining({ method: 'POST', path: `${root}/topics`,
      body: expect.objectContaining({ title: 'Release checklist', description: 'What to check before a release.' }) })]))
    await user.click(await list().findByRole('button', { name: /Qdrant local mode/ }))
    // Adapted after reading MemoryTopics.tsx: the trash button is named "Delete <title>" with the tooltip "Delete topic".
    await user.click(await screen.findByRole('button', { name: 'Delete Qdrant local mode' }))
    expect(fixture.writes()).toHaveLength(1)  // nothing is deleted before the confirmation
    const confirm = within(await waitFor(() => screen.queryByRole('alertdialog') ?? screen.getByRole('dialog')))
    await user.click(confirm.getByRole('button', { name: /^Delete/ }))
    await waitFor(() => expect(fixture.writes().at(-1)).toEqual({ method: 'DELETE', path: `${root}/topics/${local().id}`, query: { expected_version: '3' }, body: null }))
    await waitFor(() => expect(list().queryByRole('button', { name: /Qdrant local mode/ })).toBeNull())
    expect(fixture.writes().every((call) => call.path.startsWith(`${root}/topics`))).toBe(true)
  })

  it('deletes one detail with a PATCH of the rest, links the entry topics, has no graph sections, and filters Unfiled', async () => {
    fixture = mockMemory({ entries: [lock, proxy, loose], topics: [local()] })
    const user = userEvent.setup()
    render(<App />)
    await user.click(await list().findByRole('button', { name: /Open Qdrant from one process/ }))
    const details = within(await screen.findByRole('region', { name: /^Details/ }))
    expect(details.getByText(/qdrant-client/)).toBeVisible()
    expect(details.getByText(/arXiv:2401\.00001/)).toBeVisible()
    expect(screen.queryAllByText(/Entities|Relationships/)).toEqual([])
    await user.click(details.getAllByRole('button', { name: /remove|delete/i })[0])
    await waitFor(() => expect(fixture.writes()).toEqual([{ method: 'PATCH', path: `${root}/entries/${lock.id}`, query: {},
      body: { expected_version: 1, details: [{ kind: 'identifier', value: 'arXiv:2401.00001' }] } }]))
    await user.click(within(screen.getByRole('region', { name: /^Topics/ })).getByRole('button', { name: /Qdrant local mode/ }))
    expect(await screen.findByLabelText(/^Title/)).toHaveValue('Qdrant local mode')  // the Topics view, with that topic open
    await user.click(view('Memories'))
    await user.click(await list().findByRole('button', { name: /^Unfiled$/ }))
    await waitFor(() => expect(fixture.lists().at(-1)?.query).toMatchObject({ unfiled: 'true' }))
    expect(await list().findByRole('button', { name: /Loose note nobody filed/ })).toBeVisible()
    expect(list().queryByRole('button', { name: /Open Qdrant from one process/ })).toBeNull()
  })

  it('shows a Retrieval window without the Knowledge graph and saves the seven ranking fields', async () => {
    fixture = mockMemory({ entries: [lock] })
    const user = userEvent.setup()
    render(<App />)
    await user.click(await screen.findByRole('button', { name: /^Retrieval$/ }))
    const dialog = within(await screen.findByRole('dialog', { name: /Retrieval/ }))
    expect(dialog.getByRole('region', { name: 'Keyword search' })).toBeVisible()
    expect(dialog.queryAllByText(/Knowledge graph|entit|relationship/i)).toEqual([])
    expect(dialog.queryByRole('switch', { name: /graph/i })).toBeNull()
    for (const label of ['Graph weight', 'Max depth', 'Entity match threshold']) expect(dialog.queryByRole('spinbutton', { name: new RegExp(`^${label}`) })).toBeNull()
    const topK = dialog.getByRole('spinbutton', { name: /^Top K/ })
    await user.clear(topK)
    await user.type(topK, '8')
    const save = dialog.queryByRole('button', { name: /^(Save|Apply)( ranking)?$/i })
    if (save) await user.click(save)
    else await user.tab()
    await waitFor(() => expect(fixture.writes()).toEqual([{ method: 'PUT', path: `${root}/retrieval/ranking`, query: {}, body: { expected_version: 1, ...ranking, top_k: 8 } }]))
  })
})
