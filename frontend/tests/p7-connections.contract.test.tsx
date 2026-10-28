import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import { mcpUrl, navigate, onboarding } from './contract-helpers'
import { clientsRoot, dto, expectNoContractViolations, expectNoServerText, mockClients, onboardingRoot } from './p7-clients-fixture'

beforeEach(() => window.history.replaceState({}, '', '/connections'))
afterEach(expectNoContractViolations)
const clients = () => within(screen.getByRole('region', { name: '已连接的客户端' }))
const exports = () => within(screen.getByRole('region', { name: '导出接入' }))
const control = () => clients().getByRole('switch', { name: '启用 Claude Code' })
const spaced = 'Claude Desktop/beta 2'

describe('P7 frozen connections page with strict HTTP/DTO fixtures', () => {
  it('lists clients newest first with version, last connection and calls, and the switch sends PUT enabled false then true', async () => {
    const fixture = mockClients({ clients: [dto(), dto({ name: 'Codex', version: null, calls: 0, last_seen: '2026-10-28T10:00:00+00:00', enabled: false })] })
    const user = userEvent.setup()
    render(<App />)
    expect(await clients().findByRole('switch', { name: '启用 Claude Code' })).toHaveAttribute('aria-checked', 'true')
    expect(clients().getAllByRole('heading', { level: 3 }).map((heading) => heading.textContent)).toEqual(['Codex', 'Claude Code'])
    expect(clients().getByText(`2.1.0 · 最近连接 ${new Date(dto().last_seen).toLocaleString()} · 调用 12 次`)).toBeVisible()
    expect(clients().getByText(/^未知版本 · 最近连接 .+ · 调用 0 次$/)).toBeVisible()
    expect(clients().getByRole('switch', { name: '启用 Codex' })).toHaveAttribute('aria-checked', 'false')
    expect(clients().getByText(/按客户端自报名称识别；关闭后该客户端看不到也调不到工具/)).toBeVisible()
    await user.click(control())
    await waitFor(() => { expect(control()).toHaveAttribute('aria-checked', 'false'); expect(control()).toBeEnabled() })
    await user.click(control())
    await waitFor(() => { expect(control()).toHaveAttribute('aria-checked', 'true'); expect(control()).toBeEnabled() })
    expect(fixture.mutations()).toEqual([{ method: 'PUT', path: `${clientsRoot}/Claude%20Code/enabled`, body: { enabled: false } }, { method: 'PUT', path: `${clientsRoot}/Claude%20Code/enabled`, body: { enabled: true } }])
    expect(fixture.state.clients.map((client) => client.enabled)).toEqual([true, false])
  })

  it('forgets a client only after the inline confirmation and sends DELETE with the URL-encoded name', async () => {
    const fixture = mockClients({ clients: [dto({ name: spaced })] })
    const user = userEvent.setup()
    render(<App />)
    await user.click(await clients().findByRole('button', { name: `忘记 ${spaced}` }))
    expect(clients().getByText(/再次连接会重新登记并默认启用/)).toBeVisible()
    await user.click(clients().getByRole('button', { name: '取消' }))
    expect(fixture.mutations()).toHaveLength(0)
    expect(clients().getByRole('switch', { name: `启用 ${spaced}` })).toBeVisible()
    await user.click(clients().getByRole('button', { name: `忘记 ${spaced}` }))
    await user.click(clients().getByRole('button', { name: `确认忘记 ${spaced}` }))
    expect(await clients().findByText('还没有客户端连接过', { exact: true })).toBeVisible()
    expect(fixture.mutations()).toEqual([{ method: 'DELETE', path: `${clientsRoot}/Claude%20Desktop%2Fbeta%202`, body: null }])
    expect(fixture.state.clients).toHaveLength(0)
  })

  it('shows the MCP address, the enabled skill count, three download anchors and two copyable snippets without fetching any archive', async () => {
    const fixture = mockClients({ skills: ['pdf-tools', 'notes'] })
    const user = userEvent.setup()
    render(<App />)
    expect(await exports().findByText(mcpUrl, { exact: true })).toBeVisible()
    expect(exports().getByText('已启用技能 2 个', { exact: true })).toBeVisible()
    expect(exports().getByText(/软件不会写入任何客户端配置，只提供下载与步骤/)).toBeVisible()
    for (const [name, file] of [['下载 Claude Desktop 扩展（.mcpb）', 'claude-desktop.mcpb'], ['下载 ChatGPT 本地插件（zip）', 'chatgpt-plugin.zip'], ['下载 Skills（zip）', 'skills.zip']]) {
      const link = exports().getByRole('link', { name })
      expect(link).toHaveAttribute('href', `${onboardingRoot}/${file}`)
      expect(link).toHaveAttribute('download')
    }
    for (const step of [/双击 \.mcpb/, /Node 18\+（Claude Desktop 自带）/, /解压到用户主目录 ~（得到 \.agents\/plugins\/marketplace\.json 与 \.codex\/plugins\/subergar\/；已有 marketplace\.json 则合并 plugins 条目）/, /本地市场安装/, /~\/\.claude\/skills\/ 或 ~\/\.codex\/skills\//, /~\/\.codex\/config\.toml/, /放入项目根目录的 \.mcp\.json/]) expect(exports().getByText(step)).toBeVisible()
    const guide = onboarding()
    const write = vi.spyOn(navigator.clipboard, 'writeText')
    await user.click(exports().getByRole('button', { name: '复制 Codex 片段' }))
    expect(write).toHaveBeenLastCalledWith(`${guide.snippets.codex_toml}\n\n${guide.snippets.codex_command}`)
    expect(await exports().findByText('已复制', { exact: true })).toBeVisible()
    await user.click(exports().getByRole('button', { name: '复制 Claude Code' }))
    expect(write).toHaveBeenLastCalledWith(`${guide.snippets.claude_code_command}\n\n${guide.snippets.claude_code_mcp_json}`)
    expect(fixture.exports()).toEqual([])
    expect(fixture.mutations()).toEqual([])
  })

  it('distinguishes a list failure from an empty list, retries, keeps the export region independent, and lists 接入 as real', async () => {
    const fixture = mockClients()
    fixture.state.listFailure = true
    const user = userEvent.setup()
    render(<App />)
    expect(await clients().findByRole('alert')).toHaveTextContent(/失败|不可用|未就绪/)
    expect(clients().queryByText(/还没有/)).not.toBeInTheDocument()
    expectNoServerText()
    expect(await exports().findByText(mcpUrl, { exact: true })).toBeVisible()
    expect(exports().getByText('已启用技能 0 个', { exact: true })).toBeVisible()
    fixture.state.listFailure = false
    await user.click(clients().getByRole('button', { name: /重试/ }))
    await waitFor(() => expect(clients().queryByRole('alert')).not.toBeInTheDocument())
    expect(clients().getByText('还没有客户端连接过', { exact: true })).toBeVisible()
    expect(screen.queryByText('待验证', { exact: true })).not.toBeInTheDocument()
    expect(screen.getByText(/MCP、API、Skills、记忆与接入/)).toBeVisible()
    await navigate(user, '设置')
    expect(screen.getByText(/Skills 与记忆由后台持久保存，接入页的客户端记录亦然/)).toBeVisible()
    expect(fixture.mutations()).toEqual([])
  })

  it('selects the snippet when the clipboard is unavailable, and an unconfirmed switch write shows the fixed text until the list is refreshed', async () => {
    const fixture = mockClients({ clients: [dto()] })
    const user = userEvent.setup()
    render(<App />)
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: undefined })
    await user.click(await exports().findByRole('button', { name: '复制 Claude Code' }))
    expect(await exports().findByRole('status')).toHaveTextContent(/已选中文本/)
    expect(window.getSelection()?.toString()).toContain(mcpUrl)
    fixture.state.writeFailure = true
    await user.click(await clients().findByRole('switch', { name: '启用 Claude Code' }))
    expect(await clients().findByRole('alert')).toHaveTextContent('后台未能确认操作结果。请刷新列表核对后再重试。')
    expectNoServerText()
    expect(control()).toBeDisabled()
    await user.click(clients().getByRole('button', { name: '刷新客户端列表' }))
    await waitFor(() => expect(control()).toBeEnabled())
    expect(control()).toHaveAttribute('aria-checked', 'true')
    expect(fixture.mutations()).toEqual([{ method: 'PUT', path: `${clientsRoot}/Claude%20Code/enabled`, body: { enabled: false } }])
  })
})
