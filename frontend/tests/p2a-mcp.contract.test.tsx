import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import App from '../src/App'
import { entry, formScope, navigate } from './contract-helpers'
import { discovery, dto, expectNoContractViolations, mockMcp, root } from './p2a-mcp-fixture'

beforeEach(() => window.history.replaceState({}, '', '/'))
afterEach(expectNoContractViolations)
function mcp() { return within(screen.getByRole('region', { name: 'MCP' })) }
async function openServer(user: ReturnType<typeof userEvent.setup>, name: string) {
  const actions = ['button', 'link'].flatMap((role) => screen.queryAllByRole(role, { name }))
  expect(actions).toHaveLength(1)
  await user.click(actions[0])
}
async function addHttp(user: ReturnType<typeof userEvent.setup>, name = '我的 HTTP MCP') {
  await user.click(screen.getByRole('button', { name: '添加 MCP' }))
  await user.type(screen.getByRole('textbox', { name: '服务名称' }), name)
  await user.selectOptions(screen.getByRole('combobox', { name: '连接方式' }), 'streamable-http')
  await user.type(screen.getByRole('textbox', { name: '服务地址' }), 'http://127.0.0.1:9876/mcp')
  await user.click(screen.getByRole('button', { name: '保存服务' }))
  await waitFor(() => expect(mcp().getByRole('switch', { name: `启用 ${name}` })).toBeVisible())
}

describe('P2a frozen real MCP user flow with strict HTTP/DTO fixtures', () => {
  it('loads a real empty MCP group and adds, tests, selects, enables, disables and reloads persisted service', async () => {
    const api = mockMcp()
    const user = userEvent.setup()
    const view = render(<App />)
    await waitFor(() => expect(api.state.calls.some((call) => call.path === root)).toBe(true))
    expect(mcp().queryAllByRole('switch')).toHaveLength(0)
    for (const name of ['资源库', '资料库', '记忆', '接入', '设置'] as const) expect(entry(name)).toBeVisible()
    await addHttp(user)
    expect(api.mutations().map((call) => call.path)).toEqual([root])
    expect(api.state.items[0].tested).toBe(false)
    expect(mcp().getByRole('switch', { name: '启用 我的 HTTP MCP' })).toBeDisabled()
    await openServer(user, '我的 HTTP MCP')
    expect(formScope().getByText('按需连接')).toBeVisible()
    await user.click(screen.getByRole('button', { name: '测试连接' }))
    const checkbox = await screen.findByRole('checkbox', { name: '暴露 echo' })
    expect(checkbox).not.toBeChecked()
    await user.click(checkbox)
    expect(api.state.items[0].tools[0].selected).toBe(false)
    await user.click(screen.getByRole('button', { name: '保存工具选择' }))
    await waitFor(() => expect(api.state.items[0].tools[0].selected).toBe(true))
    if (screen.queryByRole('dialog')) await user.keyboard('{Escape}')
    await user.click(mcp().getByRole('switch', { name: '启用 我的 HTTP MCP' }))
    await waitFor(() => expect(mcp().getByRole('switch', { name: '启用 我的 HTTP MCP' })).toHaveAttribute('aria-checked', 'true'))
    expect(mcp().getByText('已启用', { exact: true })).toBeVisible()
    await user.click(mcp().getByRole('switch', { name: '启用 我的 HTTP MCP' }))
    await waitFor(() => expect(api.state.items[0].enabled).toBe(false))
    view.unmount()
    render(<App />)
    expect(await mcp().findByRole('switch', { name: '启用 我的 HTTP MCP' })).toHaveAttribute('aria-checked', 'false')
    expect(api.state.items[0].tools[0].selected).toBe(true)
    expect(api.mutations().map((call) => call.method)).toEqual(['POST', 'POST', 'PUT', 'PUT', 'PUT'])
    expect(api.state.calls.every((call) => !call.path.endsWith('/mcp'))).toBe(true)
  })

  it('keeps save errors and user input visible and does not claim a successful connection', async () => {
    const api = mockMcp()
    api.state.saveFailure = true
    const user = userEvent.setup()
    render(<App />)
    await user.click(screen.getByRole('button', { name: '添加资源' }))
    await user.type(screen.getByRole('textbox', { name: '服务名称' }), '输入保留')
    await user.type(screen.getByRole('textbox', { name: '启动命令' }), 'python')
    await user.type(screen.getByRole('textbox', { name: '命令参数（每行一个参数）' }), '/project/fixture.py\n--offline')
    await user.click(screen.getByRole('button', { name: '保存服务' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/无效|失败|校验/)
    expect(screen.getByRole('textbox', { name: '服务名称' })).toHaveValue('输入保留')
    expect(screen.getByRole('textbox', { name: '启动命令' })).toHaveValue('python')
    expect(api.mutations()).toHaveLength(1)
    expect(api.state.items).toHaveLength(0)
  })

  it('distinguishes list failure from a successful empty list and retries on request', async () => {
    const api = mockMcp()
    api.state.listFailure = true
    const user = userEvent.setup()
    render(<App />)
    expect(await mcp().findByRole('alert')).toHaveTextContent(/失败|不可用|未就绪/)
    expect(mcp().queryAllByRole('switch')).toHaveLength(0)
    api.state.listFailure = false
    await user.click(mcp().getByRole('button', { name: /重试/ }))
    await waitFor(() => expect(mcp().queryByRole('alert')).not.toBeInTheDocument())
    expect(api.mutations()).toHaveLength(0)
  })

  it('handles offline without hiding example Library/Memory or invoking MCP', async () => {
    const api = mockMcp()
    api.state.offline = true
    const user = userEvent.setup()
    render(<App />)
    expect(await mcp().findByRole('alert')).toBeVisible()
    await navigate(user, '资料库')
    await user.click(screen.getByRole('button', { name: '添加资料' }))
    expect(screen.getByRole('textbox', { name: '资料标题' })).toBeEnabled()
    await user.keyboard('{Escape}')
    await navigate(user, '记忆')
    expect(screen.getAllByText('示例数据', { exact: true }).length).toBeGreaterThan(0)
    expect(api.mutations()).toHaveLength(0)
  })

  it('disables duplicate test while pending, then discovers tools and permits other page navigation', async () => {
    const api = mockMcp([dto()])
    let release!: () => void
    api.state.testGate = new Promise<void>((resolve) => { release = resolve })
    const user = userEvent.setup()
    render(<App />)
    await mcp().findByRole('switch', { name: '启用 独立 HTTP 服务' })
    await openServer(user, '独立 HTTP 服务')
    await user.click(screen.getByRole('button', { name: '测试连接' }))
    expect(screen.getByRole('button', { name: /测试/ })).toBeDisabled()
    expect(api.mutations().filter((call) => call.path.endsWith('/test'))).toHaveLength(1)
    await act(async () => { release() })
    expect(await screen.findByRole('checkbox', { name: '暴露 echo' })).not.toBeChecked()
    if (screen.queryByRole('dialog')) await user.keyboard('{Escape}')
    await navigate(user, '资料库')
    expect(screen.getByRole('button', { name: '添加资料' })).toBeEnabled()
  })

  it('rereads the incremented version after recorded test failure before retrying', async () => {
    const api = mockMcp([dto()])
    api.state.testFailure = true
    const user = userEvent.setup()
    render(<App />)
    await mcp().findByRole('switch', { name: '启用 独立 HTTP 服务' })
    await openServer(user, '独立 HTTP 服务')
    await user.click(screen.getByRole('button', { name: '测试连接' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/失败/)
    await waitFor(() => expect(api.state.calls.filter((call) => call.method === 'GET' && (call.path === root || call.path.includes(dto().id))).length).toBeGreaterThan(1))
    api.state.testFailure = false
    await user.click(screen.getByRole('button', { name: '测试连接' }))
    expect(await screen.findByRole('checkbox', { name: '暴露 echo' })).toBeVisible()
    expect(api.mutations().filter((call) => call.path.endsWith('/test')).map((call) => call.body!.expected_version)).toEqual([1, 2])
  })

  it('restores a failed switch using backend truth and shows a CAS conflict before rereading', async () => {
    const ready = dto({ tested: true, status: 'stopped', last_test_at: '2026-10-26T12:00:00Z',
      tools: discovery().map((tool) => ({ ...tool, selected: true })) })
    const api = mockMcp([ready])
    api.state.enableFailure = true
    const user = userEvent.setup()
    render(<App />)
    const toggle = await mcp().findByRole('switch', { name: '启用 独立 HTTP 服务' })
    await user.click(toggle)
    expect(await screen.findByRole('alert')).toHaveTextContent(/不可用|失败|未能确认/)
    expect(toggle).toHaveAttribute('aria-checked', 'false')
    api.state.enableFailure = false
    const reconcile = screen.queryByRole('button', { name: '刷新服务状态' })
    if (reconcile) await user.click(reconcile)
    await waitFor(() => expect(toggle).toBeEnabled())
    api.state.conflict = true
    await user.click(toggle)
    expect(await screen.findByText('配置已更新，请刷新后重试', { exact: true })).toBeVisible()
    await waitFor(() => expect(api.state.calls.filter((call) => call.method === 'GET' && (call.path === root || call.path.includes(ready.id))).length).toBeGreaterThan(1))
    expect(api.state.items[0].enabled).toBe(false)
  })

  it('imports multiple disabled services and rejects an invalid batch without partial additions', async () => {
    const api = mockMcp()
    const user = userEvent.setup()
    render(<App />)
    await user.click(screen.getByRole('button', { name: '导入配置' }))
    const field = screen.getByRole('textbox', { name: 'MCP 配置' })
    await user.click(field)
    await user.paste(JSON.stringify({ mcpServers: { good: { command: 'python' }, bad: { command: 'python', env: {} } } }))
    await user.click(screen.getByRole('button', { name: '导入服务' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/不支持|失败|无效|校验/)
    expect(api.state.items).toHaveLength(0)
    await user.clear(field)
    await user.click(field)
    await user.paste(JSON.stringify({ mcpServers: { first: { command: 'python', args: ['fixture.py'] }, second: { type: 'http', url: 'http://127.0.0.1:9876/mcp' } } }))
    await user.click(screen.getByRole('button', { name: '导入服务' }))
    await waitFor(() => expect(api.state.items).toHaveLength(2))
    expect(api.state.items.every((item) => !item.enabled && !item.tested)).toBe(true)
    expect(api.mutations().every((call) => call.path === '/backend/api/v1/mcp/import')).toBe(true)
  })

  it('edits config to require retest, deletes only on confirmation and keeps reset isolated from real MCP', async () => {
    const ready = dto({ tested: true, enabled: true, status: 'ready', tools: discovery().map((tool) => ({ ...tool, selected: true })) })
    const api = mockMcp([ready])
    const user = userEvent.setup()
    render(<App />)
    await mcp().findByRole('switch', { name: '启用 独立 HTTP 服务' })
    await navigate(user, '设置')
    await user.click(screen.getByRole('button', { name: '重置示例数据' }))
    expect(api.mutations()).toHaveLength(0)
    await navigate(user, '资源库')
    await openServer(user, '独立 HTTP 服务')
    await user.click(screen.getByRole('button', { name: '编辑配置' }))
    const address = screen.getByRole('textbox', { name: '服务地址' })
    await user.clear(address)
    await user.type(address, 'http://127.0.0.1:9877/mcp')
    await user.click(screen.getByRole('button', { name: '保存服务' }))
    await waitFor(() => expect(api.state.items[0].tested).toBe(false))
    expect(screen.getByText(/重新测试/)).toBeVisible()
    expect(api.state.items[0].enabled).toBe(false)
    if (screen.queryByRole('dialog')) await user.keyboard('{Escape}')
    await openServer(user, '独立 HTTP 服务')
    await user.click(screen.getByRole('button', { name: '删除服务' }))
    expect(api.mutations().filter((call) => call.method === 'DELETE')).toHaveLength(0)
    await user.click(formScope().getByRole('button', { name: '确认删除' }))
    await waitFor(() => expect(mcp().queryByRole('switch', { name: '启用 独立 HTTP 服务' })).not.toBeInTheDocument())
    expect(api.mutations().map((call) => call.method)).toEqual(['PATCH', 'DELETE'])
  })

  it('returns focus to the add control when Escape closes the scrollable dialog', async () => {
    mockMcp()
    const user = userEvent.setup()
    render(<App />)
    const trigger = screen.getByRole('button', { name: '添加 MCP' })
    await user.click(trigger)
    expect(screen.getByRole('dialog')).toBeVisible()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
  })
})
