import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import App from '../src/App'
import { libraryRoot } from './p6-library-fixture'
import { expectNoViolations, folder, mockSettings } from './p17-library-fixture'

beforeEach(() => window.history.replaceState({}, '', '/library'))
afterEach(expectNoViolations)
const browser = () => within(screen.getByRole('complementary', { name: 'Library browser' }))
const pattern = (name: string) => new RegExp(`^${name.replace('.', '\\.')}`)
const row = (name: string) => browser().findByRole('button', { name: pattern(name) })
const marked = (name: string) => within(browser().getByRole('button', { name: pattern(name) })).queryByLabelText('Hidden from Agents') !== null
const eye = () => screen.getByRole('button', { name: 'Hidden from Agents' })

describe('P17 Library folder settings and the Hidden from Agents eye (contract §5, §6 item 6)', () => {
  it('opens settings from the Folders row without entering the folder, saves one PATCH, and removes the folder only from that dialog', async () => {
    const fixture = mockSettings(folder(['outputs'], ['outputs/run1'], 3))
    const url = `${libraryRoot}/folders/${fixture.state.folders[0].id}`
    const user = userEvent.setup()
    render(<App />)
    await user.click(await screen.findByRole('button', { name: 'Settings for Docs' }))
    const dialog = within(await screen.findByRole('dialog', { name: 'Folder settings' }))
    expect(fixture.state.calls.filter((call) => call.path.endsWith('/entries'))).toEqual([])
    expect(dialog.getByLabelText(/^Name/)).toHaveValue('Docs')
    expect(dialog.getByLabelText(/^Description/)).toHaveValue('Team notes')
    for (const path of ['outputs', 'outputs/run1']) {
      expect(dialog.getByText(path, { exact: true })).toBeVisible()
      expect(dialog.getByRole('button', { name: `Remove ${path}` })).toBeVisible()
    }
    await user.clear(dialog.getByLabelText(/^Name/))
    await user.type(dialog.getByLabelText(/^Name/), 'Shelf')
    await user.clear(dialog.getByLabelText(/^Description/))
    await user.type(dialog.getByLabelText(/^Description/), 'Experiment runs')
    await user.click(dialog.getByRole('button', { name: 'Remove outputs/run1' }))
    expect(dialog.queryByText('outputs/run1', { exact: true })).toBeNull()
    expect(fixture.writes()).toEqual([])
    await user.click(dialog.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(fixture.writes()).toEqual([{ method: 'PATCH', path: url, query: {}, body: { expected_version: 3, name: 'Shelf', description: 'Experiment runs', excluded: ['outputs'], included: [] } }])
    await user.click(await screen.findByRole('button', { name: 'Settings for Shelf' }))
    const again = within(await screen.findByRole('dialog', { name: 'Folder settings' }))
    expect(again.getByLabelText(/^Name/)).toHaveValue('Shelf')
    expect(again.getByText('outputs', { exact: true })).toBeVisible()
    await user.click(again.getByRole('button', { name: 'Remove folder' }))
    expect(fixture.writes()).toHaveLength(1)
    // Adapted after reading Library.tsx: P6's confirmation (title "Remove this folder?") confirms with its own "Remove folder" button.
    await user.click(within(await screen.findByRole('dialog', { name: 'Remove this folder?' })).getByRole('button', { name: 'Remove folder' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(fixture.writes().at(-1)).toEqual({ method: 'DELETE', path: url, query: { expected_version: '4' }, body: null })
    expect(await browser().findByText('No folders yet', { exact: true })).toBeVisible()
  })

  it('v0.21.1: Cancel in the Remove folder confirmation returns to Folder settings with the unsaved edits', async () => {
    const fixture = mockSettings(folder(['outputs'], []))
    const user = userEvent.setup()
    render(<App />)
    await user.click(await screen.findByRole('button', { name: 'Settings for Docs' }))
    const dialog = within(await screen.findByRole('dialog', { name: 'Folder settings' }))
    await user.clear(dialog.getByLabelText(/^Name/))
    await user.type(dialog.getByLabelText(/^Name/), 'Shelf')
    await user.click(dialog.getByRole('button', { name: 'Remove folder' }))
    await user.click(within(await screen.findByRole('dialog', { name: 'Remove this folder?' })).getByRole('button', { name: 'Cancel' }))
    expect(within(await screen.findByRole('dialog', { name: 'Folder settings' })).getByLabelText(/^Name/)).toHaveValue('Shelf')
    expect(fixture.writes()).toEqual([])
  })

  it('toggles the eye in the subfolder and file bars with aria-pressed and the PUT body, and marks rows hidden from Agents', async () => {
    const fixture = mockSettings(folder(['outputs'], ['outputs/run1']))
    const user = userEvent.setup()
    render(<App />)
    await user.click(await row('Docs'))
    expect(await row('outputs')).toBeVisible()
    expect(screen.queryByRole('button', { name: /^Settings for/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /remove|delete/i })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Hidden from Agents' })).toBeNull()
    expect(['outputs', 'notes.md'].map(marked)).toEqual([false, false])
    await user.click(await row('outputs'))
    await waitFor(() => expect(eye()).toHaveAttribute('aria-pressed', 'false'))
    expect(eye()).toHaveAttribute('title', 'Visible to Agents')
    await waitFor(() => expect(['run1', 'run2'].map(marked)).toEqual([false, true]))
    await user.click(eye())
    await waitFor(() => expect(eye()).toHaveAttribute('aria-pressed', 'true'))
    expect(eye()).toHaveAttribute('title', 'Hidden from Agents')
    await waitFor(() => expect(['run1', 'run2'].map(marked)).toEqual([true, true]))
    await user.click(await row('run2'))
    await user.click(await row('a.txt'))
    await waitFor(() => expect(eye()).toHaveAttribute('aria-pressed', 'true'))
    const bar = [screen.getByRole('button', { name: 'Copy path' }), eye(), screen.getByRole('button', { name: 'Focus mode' })]
    expect(bar.slice(1).every((button, index) => bar[index].compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true)
    await user.click(eye())
    await waitFor(() => expect(eye()).toHaveAttribute('aria-pressed', 'false'))
    expect(fixture.writes().map((call) => [call.method, call.path.slice(call.path.lastIndexOf('/')), call.body])).toEqual([
      ['PUT', '/hidden', { expected_version: 1, path: 'outputs', hidden: true }],
      ['PUT', '/hidden', { expected_version: 2, path: 'outputs/run2/a.txt', hidden: false }]])
  })
})
