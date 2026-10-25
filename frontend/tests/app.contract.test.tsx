import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import {
  accessibleName, contentEntries, entry, expectNonEmptyValidation,
  expectOnlyReadOnlyHealthRequests, formScope, mockHealth, navigate, pages,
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
    expect(screen.getAllByText('示例数据', { exact: true }).length).toBeGreaterThan(0)
    for (const category of ['MCP', 'Skills', 'API', 'Tools']) {
      const group = screen.getByRole('region', { name: category, exact: true })
      const switches = within(group).getAllByRole('switch')
      expect(switches.length).toBeGreaterThanOrEqual(2)
      for (const control of switches) expect(control).toHaveAccessibleName(/^启用\s+\S/)
    }
    expect(screen.queryByRole('link', { name: /^(概览|活动)$/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^(概览|活动)$/ })).not.toBeInTheDocument()

    entry('Library').focus()
    await user.keyboard('{Enter}')
    expect(screen.getByRole('button', { name: '添加资料', exact: true })).toBeVisible()
    for (const name of ['Memory', '接入', '设置', '资源库'] as const) await navigate(user, name)
    for (const button of screen.getAllByRole('button')) expect(button).not.toHaveAccessibleName('')
  })

  it('toggles an accessible resource switch in memory and restores it with reset', async () => {
    const user = userEvent.setup()
    render(<App />)
    const control = screen.getAllByRole('switch', { name: /^启用 / })[0]
    const name = accessibleName(control)
    const initial = control.getAttribute('aria-checked')
    expect(['true', 'false']).toContain(initial)
    await user.click(control)
    expect(screen.getByRole('switch', { name, exact: true })).toHaveAttribute('aria-checked', String(initial !== 'true'))
    await navigate(user, 'Library')
    await navigate(user, '资源库')
    expect(screen.getByRole('switch', { name, exact: true })).toHaveAttribute('aria-checked', String(initial !== 'true'))
    expectNoSamplePersistence()
    await navigate(user, '设置')
    await user.click(screen.getByRole('button', { name: '重置示例数据', exact: true }))
    await navigate(user, '资源库')
    expect(screen.getByRole('switch', { name, exact: true })).toHaveAttribute('aria-checked', initial!)
  })

  it('searches resource names, shows an empty state, and recovers when cleared', async () => {
    const user = userEvent.setup()
    render(<App />)
    const switches = screen.getAllByRole('switch', { name: /^启用 / })
    const resourceName = accessibleName(switches[0]).replace(/^启用\s+/, '')
    const search = screen.getByRole('textbox', { name: '搜索资源', exact: true })
    await user.type(search, resourceName)
    expect(screen.getByRole('switch', { name: `启用 ${resourceName}`, exact: true })).toBeVisible()
    for (const control of screen.getAllByRole('switch')) {
      expect(accessibleName(control).toLocaleLowerCase()).toContain(resourceName.toLocaleLowerCase())
    }
    await user.clear(search)
    await user.type(search, 'p1a-no-resource-6ed847a2')
    expect(screen.queryAllByRole('switch')).toHaveLength(0)
    expect(screen.getAllByText(/没有(?:找到|匹配)|暂无|未找到|无匹配/).length).toBeGreaterThan(0)
    await user.clear(search)
    expect(screen.getAllByRole('switch')).toHaveLength(switches.length)
  })

  it('opens resource details on demand and closes them by button and Escape with focus return', async () => {
    const user = userEvent.setup()
    render(<App />)
    const resourceName = accessibleName(screen.getAllByRole('switch')[0]).replace(/^启用\s+/, '')
    const title = screen.getByRole('button', { name: resourceName, exact: true })
    await user.click(title)
    let close = screen.getByRole('button', { name: /关闭/ })
    expect(close).toBeVisible()
    await user.click(close)
    expect(screen.queryByRole('button', { name: /关闭/ })).not.toBeInTheDocument()
    expect(title).toHaveFocus()
    await user.click(title)
    close = screen.getByRole('button', { name: /关闭/ })
    expect(close).toBeVisible()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('button', { name: /关闭/ })).not.toBeInTheDocument()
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
    await user.click(screen.getByRole('button', { name: '添加资料', exact: true }))
    const scope = formScope()
    const title = scope.getByRole('textbox', { name: '资料标题', exact: true }) as HTMLInputElement
    const submitCandidates = scope.getAllByRole('button', { name: /^(添加(?:示例)?(?:资料|条目)?|确认添加|保存)$/ })
    const submit = submitCandidates.at(-1)!
    expect(scope.getAllByText(/示例/).length).toBeGreaterThan(0)
    await user.clear(title)
    await user.click(submit)
    expectNonEmptyValidation(title, submit)
    await user.type(title, '   ')
    await user.click(submit)
    expectNonEmptyValidation(title, submit)
    await user.clear(title)
    await user.type(title, 'P1a 独立资料条目 6ed847a2')
    const body = scope.queryByRole('textbox', { name: /正文|内容|摘要/ })
    if (body) await user.type(body, '这是通过界面添加的内存示例预览正文。')
    await user.click(submit)
    const added = await screen.findAllByText('P1a 独立资料条目 6ed847a2', { exact: true })
    await user.click(added[0])
    expect(readablePreview()).toHaveTextContent('P1a 独立资料条目 6ed847a2')
    expectNoSamplePersistence()
    await navigate(user, '设置')
    await user.click(screen.getByRole('button', { name: '重置示例数据', exact: true }))
    await navigate(user, 'Library')
    expect(screen.queryByText('P1a 独立资料条目 6ed847a2', { exact: true })).not.toBeInTheDocument()
  })

  it('validates Memory text, saves explicitly, and resets edited text', async () => {
    const user = userEvent.setup()
    render(<App />)
    await navigate(user, 'Memory')
    const examples = contentEntries()
    expect(examples.length).toBeGreaterThan(0)
    await user.click(examples[0])
    let body = screen.getByRole('textbox', { name: '记忆正文', exact: true }) as HTMLTextAreaElement
    const original = body.value
    expect(original.trim()).not.toBe('')
    const save = screen.getByRole('button', { name: '保存', exact: true })
    await user.clear(body)
    await user.click(save)
    expectNoSamplePersistence()
    expectNonEmptyValidation(body, save)
    await user.type(body, '   ')
    await user.click(save)
    expectNonEmptyValidation(body, save)
    await user.clear(body)
    await user.type(body, 'P1a 独立保存的非空记忆正文 6ed847a2。')
    await user.click(save)
    expectNoSamplePersistence()
    await navigate(user, 'Library')
    await navigate(user, 'Memory')
    body = screen.getByRole('textbox', { name: '记忆正文', exact: true }) as HTMLTextAreaElement
    expect(body).toHaveValue('P1a 独立保存的非空记忆正文 6ed847a2。')
    await navigate(user, '设置')
    await user.click(screen.getByRole('button', { name: '重置示例数据', exact: true }))
    await navigate(user, 'Memory')
    expect(screen.getByRole('textbox', { name: '记忆正文', exact: true })).toHaveValue(original)
  })

  it('pins and unpins a Memory example, and requires confirmation before deleting it', async () => {
    const user = userEvent.setup()
    // Native confirm is a browser boundary. DOM confirmations are exercised directly.
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    render(<App />)
    await navigate(user, 'Memory')
    const examples = contentEntries()
    expect(examples.length).toBeGreaterThan(0)
    await user.click(examples[0])
    const body = screen.getByRole('textbox', { name: '记忆正文', exact: true }) as HTMLTextAreaElement
    const original = body.value
    const pin = screen.getByRole('button', { name: /^(?:取消)?固定/ })
    const wasPinned = accessibleName(pin).startsWith('取消')
    await user.click(pin)
    expect(screen.getByRole('button', { name: wasPinned ? /^固定/ : /^取消固定/ })).toBeVisible()
    await user.click(screen.getByRole('button', { name: wasPinned ? /^固定/ : /^取消固定/ }))
    expect(screen.getByRole('button', { name: wasPinned ? /^取消固定/ : /^固定/ })).toBeVisible()
    const deleteButton = () => screen.getByRole('button', { name: /^删除/ })
    await user.click(deleteButton())
    if (!confirm.mock.calls.length) {
      const scope = formScope()
      expect(scope.getAllByText(/删除/).length).toBeGreaterThan(0)
      await user.click(scope.getByRole('button', { name: /取消/ }))
    }
    expect(screen.getByRole('textbox', { name: '记忆正文', exact: true })).toHaveValue(original)
    expect(contentEntries()).toHaveLength(examples.length)
    confirm.mockReturnValue(true)
    const callsBefore = confirm.mock.calls.length
    await user.click(deleteButton())
    if (confirm.mock.calls.length === callsBefore) {
      await user.click(formScope().getByRole('button', { name: /^(确认删除|删除(?:此)?(?:记忆)?)$/ }))
    }
    await waitFor(() => expect(contentEntries()).toHaveLength(examples.length - 1))
    const remainingBody = screen.queryByRole('textbox', { name: '记忆正文', exact: true })
    if (remainingBody) expect(remainingBody).not.toHaveValue(original)
    expectNoSamplePersistence()
  })

  it('shows all clients as pending verification and disables installation or connection', async () => {
    const user = userEvent.setup()
    render(<App />)
    await navigate(user, '接入')
    for (const name of ['ChatGPT', 'Claude Code', 'Codex']) {
      expect(screen.getByText(name, { exact: true })).toBeVisible()
    }
    expect(screen.getAllByText('待验证', { exact: true })).toHaveLength(3)
    const connectionActions = screen.getAllByRole('button', { name: /安装|连接/ })
      .filter((button) => !/诊断/.test(accessibleName(button)))
    expect(connectionActions.length).toBeGreaterThanOrEqual(3)
    for (const action of connectionActions) expect(action).toBeDisabled()
    expect(screen.getAllByText(/待.*实机|实机.*验收/).length).toBeGreaterThan(0)
  })

  it('offers the system, light, and dark appearance choices', async () => {
    const user = userEvent.setup()
    render(<App />)
    await navigate(user, '设置')
    for (const name of ['浅色', '深色', '跟随系统']) {
      const radio = screen.queryByRole('radio', { name, exact: true })
      const button = screen.queryByRole('button', { name, exact: true })
      if (radio) {
        await user.click(radio)
        expect(radio).toBeChecked()
      } else if (button) {
        await user.click(button)
        expect(button).toHaveAttribute('aria-pressed', 'true')
      } else {
        const select = screen.getByRole('combobox', { name: /外观|主题/ })
        const option = screen.getByRole('option', { name, exact: true }) as HTMLOptionElement
        await user.selectOptions(select, option)
        expect(option.selected).toBe(true)
      }
    }
  })
})
