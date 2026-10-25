import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { onlineManager } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import {
  contentEntries, expectOnlyReadOnlyHealthRequests, formScope, healthResponse,
  mockHealth, navigate, storageSnapshot,
} from './contract-helpers'

let fetchMock: ReturnType<typeof mockHealth>

beforeEach(() => {
  window.history.replaceState({}, '', '/')
  fetchMock = mockHealth()
})

afterEach(() => expectOnlyReadOnlyHealthRequests(fetchMock))

function memoryBody(): HTMLTextAreaElement {
  return screen.getByRole('textbox', { name: '记忆正文' }) as HTMLTextAreaElement
}

async function selectMemory(user: ReturnType<typeof userEvent.setup>, index: number) {
  const examples = contentEntries()
  expect(examples.length).toBeGreaterThan(index)
  await user.click(examples[index])
  return memoryBody()
}

async function replaceBody(user: ReturnType<typeof userEvent.setup>, text: string) {
  await user.clear(memoryBody())
  await user.type(memoryBody(), text)
}

describe('P1a review additions frozen from contract 58e390c', () => {
  it('queries local health while initially offline and never claims connected before a successful response', async () => {
    const previousOnline = onlineManager.isOnline()
    let resolveHealth!: (response: Response) => void
    const deferred = new Promise<Response>((resolve) => { resolveHealth = resolve })
    fetchMock.mockImplementation(() => deferred)
    onlineManager.setOnline(false)
    const view = render(<App />)
    try {
      expect(screen.queryByText('后台已连接', { exact: true })).not.toBeInTheDocument()
      await waitFor(() => expect(fetchMock).toHaveBeenCalled())
      expect(screen.queryByText('后台已连接', { exact: true })).not.toBeInTheDocument()
      await act(async () => {
        resolveHealth(healthResponse({ status: 'ok', instance_id: 'p1a-offline-loopback-instance' }))
      })
      expect(await screen.findByText('后台已连接', { exact: true })).toBeVisible()
      expect(document.body.textContent).not.toContain('p1a-offline-loopback-instance')
    } finally {
      // Release the deferred boundary before cleanup, including an assertion failure.
      await act(async () => {
        resolveHealth(healthResponse({ status: 'ok', instance_id: 'p1a-offline-loopback-instance' }))
      })
      view.unmount()
      onlineManager.setOnline(previousOnline)
    }
  })

  it('retains separate unsaved Memory drafts across items and pages, saves one without discarding another, and resets both', async () => {
    const user = userEvent.setup()
    const localBefore = storageSnapshot(localStorage)
    const sessionBefore = storageSnapshot(sessionStorage)
    render(<App />)
    await navigate(user, 'Memory')
    const firstOriginal = (await selectMemory(user, 0)).value
    const secondOriginal = (await selectMemory(user, 1)).value
    await selectMemory(user, 0)
    await replaceBody(user, 'P1a 第一条未保存草稿 d078ac2。')
    await selectMemory(user, 1)
    await replaceBody(user, 'P1a 第二条未保存草稿 d078ac2。')
    await selectMemory(user, 0)
    expect(memoryBody()).toHaveValue('P1a 第一条未保存草稿 d078ac2。')
    await navigate(user, 'Library')
    await navigate(user, 'Memory')
    await selectMemory(user, 0)
    expect(memoryBody()).toHaveValue('P1a 第一条未保存草稿 d078ac2。')
    await user.click(screen.getByRole('button', { name: '保存' }))
    await selectMemory(user, 1)
    expect(memoryBody()).toHaveValue('P1a 第二条未保存草稿 d078ac2。')
    await navigate(user, '资源库')
    await navigate(user, 'Memory')
    await selectMemory(user, 0)
    expect(memoryBody()).toHaveValue('P1a 第一条未保存草稿 d078ac2。')
    await selectMemory(user, 1)
    expect(memoryBody()).toHaveValue('P1a 第二条未保存草稿 d078ac2。')
    expect(storageSnapshot(localStorage)).toEqual(localBefore)
    expect(storageSnapshot(sessionStorage)).toEqual(sessionBefore)
    await navigate(user, '设置')
    await user.click(screen.getByRole('button', { name: '重置示例数据' }))
    await navigate(user, 'Memory')
    expect(await selectMemory(user, 0)).toHaveValue(firstOriginal)
    expect(await selectMemory(user, 1)).toHaveValue(secondOriginal)
  })

  it('deletes a drafted Memory only after confirmation, retains another draft, and resets without resurrecting deleted drafts', async () => {
    const user = userEvent.setup()
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
    render(<App />)
    await navigate(user, 'Memory')
    const originalCount = contentEntries().length
    const firstOriginal = (await selectMemory(user, 0)).value
    const secondOriginal = (await selectMemory(user, 1)).value
    await replaceBody(user, 'P1a 删除其他条目后保留的草稿 d078ac2。')
    await selectMemory(user, 0)
    await replaceBody(user, 'P1a 将删除的草稿 d078ac2。')
    await user.click(screen.getByRole('button', { name: /^删除/ }))
    if (!confirm.mock.calls.length) {
      await user.click(formScope().getByRole('button', { name: /^(确认删除|删除(?:此)?(?:记忆)?)$/ }))
    }
    await waitFor(() => expect(contentEntries()).toHaveLength(originalCount - 1))
    expect(await selectMemory(user, 0)).toHaveValue('P1a 删除其他条目后保留的草稿 d078ac2。')
    await navigate(user, '设置')
    await user.click(screen.getByRole('button', { name: '重置示例数据' }))
    await navigate(user, 'Memory')
    expect(contentEntries()).toHaveLength(originalCount)
    expect(await selectMemory(user, 0)).toHaveValue(firstOriginal)
    expect(await selectMemory(user, 1)).toHaveValue(secondOriginal)
  })
})
