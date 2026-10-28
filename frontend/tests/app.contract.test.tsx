import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import App from '../src/App'
import {
  accessibleName, contentEntries, entry, expectNonEmptyValidation,
  expectOnlyReadOnlyHealthRequests, expectPageSources, formScope, mockHealth, navigate, pages,
  readablePreview, storageSnapshot,
} from './contract-helpers'

let fetchMock: ReturnType<typeof mockHealth>
let localBefore: ReturnType<typeof storageSnapshot>
let sessionBefore: ReturnType<typeof storageSnapshot>

beforeEach(() => {
  window.history.replaceState({}, '', '/')
  fetchMock = mockHealth()
  localBefore = storageSnapshot(localStorage)
  sessionBefore = storageSnapshot(sessionStorage)
})

afterEach(() => {
  expectOnlyReadOnlyHealthRequests(fetchMock)
})

function expectNoSamplePersistence() {
  expect(storageSnapshot(localStorage)).toEqual(localBefore)
  expect(storageSnapshot(sessionStorage)).toEqual(sessionBefore)
}

describe('P1a frozen user behavior contract', () => {
  it('opens the resource library by default and exposes five keyboard-operable pages with the sample label', async () => {
    const user = userEvent.setup()
    render(<App />)
    for (const name of pages) expect(entry(name)).toBeVisible()
    expectPageSources('Resources')
    expect(within(screen.getByRole('region', { name: 'MCP' })).queryAllByRole('switch')).toHaveLength(0)
    for (const category of ['Tools']) {
      const group = screen.getByRole('region', { name: category })
      const switches = within(group).getAllByRole('switch')
      expect(switches.length).toBeGreaterThanOrEqual(2)
      for (const control of switches) expect(control).toHaveAccessibleName(/^Enable\s+\S/)
    }
    expect(screen.queryByRole('link', { name: /^(Overview|Activity)$/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^(Overview|Activity)$/ })).not.toBeInTheDocument()

    entry('Library').focus()
    await user.keyboard('{Enter}')
    expect(screen.getByRole('button', { name: 'Add item' })).toBeVisible()
    for (const name of ['Memory', 'Clients', 'Settings', 'Resources'] as const) await navigate(user, name)
    for (const button of screen.getAllByRole('button')) expect(button).not.toHaveAccessibleName('')
  })

  it('toggles an accessible resource switch in memory and restores it with reset', async () => {
    const user = userEvent.setup()
    render(<App />)
    const control = screen.getAllByRole('switch', { name: /^Enable / })[0]
    const name = accessibleName(control)
    const initial = control.getAttribute('aria-checked')
    expect(['true', 'false']).toContain(initial)
    await user.click(control)
    expect(screen.getByRole('switch', { name })).toHaveAttribute('aria-checked', String(initial !== 'true'))
    await navigate(user, 'Library')
    await navigate(user, 'Resources')
    expect(screen.getByRole('switch', { name })).toHaveAttribute('aria-checked', String(initial !== 'true'))
    expectNoSamplePersistence()
    await navigate(user, 'Settings')
    await user.click(screen.getByRole('button', { name: 'Reset sample data' }))
    await navigate(user, 'Resources')
    expect(screen.getByRole('switch', { name })).toHaveAttribute('aria-checked', initial!)
  })

  it('searches resource names, shows an empty state, and recovers when cleared', async () => {
    const user = userEvent.setup()
    render(<App />)
    const switches = screen.getAllByRole('switch', { name: /^Enable / })
    const resourceName = accessibleName(switches[0]).replace(/^Enable\s+/, '')
    const search = screen.getByLabelText('Search resources')
    await user.type(search, resourceName)
    expect(screen.getByRole('switch', { name: `Enable ${resourceName}` })).toBeVisible()
    for (const control of screen.getAllByRole('switch')) {
      expect(accessibleName(control).toLocaleLowerCase()).toContain(resourceName.toLocaleLowerCase())
    }
    await user.clear(search)
    await user.type(search, 'p1a-no-resource-6ed847a2')
    expect(screen.queryAllByRole('switch')).toHaveLength(0)
    expect(screen.getAllByText(/No .*found|No matches|Nothing found|No match/).length).toBeGreaterThan(0)
    await user.clear(search)
    expect(screen.getAllByRole('switch')).toHaveLength(switches.length)
  })

  it('opens resource details on demand and closes them by button and Escape with focus return', async () => {
    const user = userEvent.setup()
    render(<App />)
    const resourceName = accessibleName(screen.getAllByRole('switch')[0]).replace(/^Enable\s+/, '')
    const title = screen.getByRole('button', { name: resourceName })
    await user.click(title)
    let close = screen.getByRole('button', { name: /Close/ })
    expect(close).toBeVisible()
    await user.click(close)
    expect(screen.queryByRole('button', { name: /Close/ })).not.toBeInTheDocument()
    expect(title).toHaveFocus()
    await user.click(title)
    close = screen.getByRole('button', { name: /Close/ })
    expect(close).toBeVisible()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('button', { name: /Close/ })).not.toBeInTheDocument()
    expect(title).toHaveFocus()
  })

  it('selects a Library example and exposes a readable preview', async () => {
    const user = userEvent.setup()
    render(<App />)
    await navigate(user, 'Library')
    const examples = contentEntries()
    expect(examples.length).toBeGreaterThan(0)
    await user.click(examples[0])
    const preview = readablePreview()
    expect(preview).toBeVisible()
    expect(preview.textContent?.trim().length).toBeGreaterThan(10)
  })

  it('rejects an empty Library title, adds a memory-only example, previews it, and resets it', async () => {
    const user = userEvent.setup()
    render(<App />)
    await navigate(user, 'Library')
    await user.click(screen.getByRole('button', { name: 'Add item' }))
    const scope = formScope()
    const title = scope.getByRole('textbox', { name: 'Item title' }) as HTMLInputElement
    const submitCandidates = scope.getAllByRole('button', { name: /^(Add(?: sample)?(?: item| entry)?|Confirm add|Save)$/ })
    const submit = submitCandidates.at(-1)!
    expect(scope.getAllByText(/sample/).length).toBeGreaterThan(0)
    await user.clear(title)
    await user.click(submit)
    expectNonEmptyValidation(title, submit)
    await user.type(title, '   ')
    await user.click(submit)
    expectNonEmptyValidation(title, submit)
    await user.clear(title)
    await user.type(title, 'P1a 独立资料条目 6ed847a2')
    const body = scope.queryByRole('textbox', { name: /Body|Content|Summary/ })
    if (body) await user.type(body, '这是通过界面添加的内存示例预览正文。')
    await user.click(submit)
    const added = await screen.findAllByText('P1a 独立资料条目 6ed847a2', { exact: true })
    await user.click(added[0])
    expect(readablePreview()).toHaveTextContent('P1a 独立资料条目 6ed847a2')
    expectNoSamplePersistence()
    await navigate(user, 'Settings')
    await user.click(screen.getByRole('button', { name: 'Reset sample data' }))
    await navigate(user, 'Library')
    expect(screen.queryByText('P1a 独立资料条目 6ed847a2', { exact: true })).not.toBeInTheDocument()
  })

  it('offers the system, light, and dark appearance choices', async () => {
    const user = userEvent.setup()
    render(<App />)
    await navigate(user, 'Settings')
    for (const name of ['Light', 'Dark', 'System']) {
      const radio = screen.queryByRole('radio', { name })
      const button = screen.queryByRole('button', { name })
      if (radio) {
        await user.click(radio)
        expect(radio).toBeChecked()
      } else if (button) {
        await user.click(button)
        expect(button).toHaveAttribute('aria-pressed', 'true')
      } else {
        const select = screen.getByRole('combobox', { name: /Appearance|Theme/ })
        const option = screen.getByRole('option', { name }) as HTMLOptionElement
        await user.selectOptions(select, option)
        expect(option.selected).toBe(true)
      }
    }
  })
})
