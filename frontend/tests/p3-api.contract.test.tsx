import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import App from '../src/App'
import { formScope, navigate } from './contract-helpers'
import { connectionsRoot, credential, credentialId, credentialsRoot, dto, expectNoContractViolations, mockApi } from './p3-api-fixture'

type User = ReturnType<typeof userEvent.setup>
const SECRET = 'sk-p3-secret-6f1c2b9e-never-rendered'
beforeEach(() => window.history.replaceState({}, '', '/'))
afterEach(expectNoContractViolations)
function api() { return within(screen.getByRole('region', { name: 'API' })) }
async function openConnection(user: User, name: string) {
  const actions = screen.getAllByRole('button', { name })
  expect(actions).toHaveLength(1)
  await user.click(actions[0])
}
async function closeDialog(user: User) { if (screen.queryByRole('dialog')) await user.keyboard('{Escape}') }
async function fillConnection(user: User, name: string, auth: 'bearer' | 'header') {
  await user.type(screen.getByRole('textbox', { name: '连接名称' }), name)
  await user.type(screen.getByRole('textbox', { name: '服务地址' }), 'https://api.example.test/v1')
  await user.selectOptions(screen.getByRole('combobox', { name: '认证方式' }), auth)
  if (auth === 'header') await user.type(screen.getByRole('textbox', { name: '认证请求头名称' }), 'X-API-Key')
  await user.selectOptions(screen.getByRole('combobox', { name: '凭据' }), 'new')
  await user.type(screen.getByRole('textbox', { name: '凭据名称' }), '嵌入服务密钥')
  const secret = screen.getByLabelText('密钥')
  expect(secret).toHaveAttribute('type', 'password')
  await user.type(secret, SECRET)
}
function secretOnlyInCredentialPost(fixture: ReturnType<typeof mockApi>) {
  for (const call of fixture.state.calls) {
    if (call.method === 'POST' && call.path === credentialsRoot) continue
    expect(JSON.stringify(call)).not.toContain(SECRET)
  }
  expect(document.body.innerHTML).not.toContain(SECRET)
}

describe('P3 frozen API gateway and credential user flow with strict HTTP/DTO fixtures', () => {
  it('registers a connection with a new credential and endpoint, tests the endpoint, enables it, and never leaks the secret', async () => {
    const fixture = mockApi()
    const user = userEvent.setup()
    render(<App />)
    await waitFor(() => expect(fixture.state.calls.some((call) => call.path === connectionsRoot)).toBe(true))
    expect(api().queryByText('示例', { exact: true })).not.toBeInTheDocument()
    expect(api().queryAllByRole('switch')).toHaveLength(0)
    await user.click(api().getByRole('button', { name: '添加 API' }))
    expect(screen.getByRole('combobox', { name: '资源类型' })).toHaveValue('API')
    await fillConnection(user, '嵌入服务', 'bearer')
    await user.click(screen.getByRole('button', { name: '添加端点' }))
    const group = within(screen.getByRole('group', { name: '端点 1' }))
    await user.type(group.getByRole('textbox', { name: '名称' }), 'embed')
    await user.selectOptions(group.getByRole('combobox', { name: '方法' }), 'POST')
    await user.type(group.getByRole('textbox', { name: '路径' }), '/embeddings')
    await user.selectOptions(group.getByRole('combobox', { name: '能力标签' }), 'embed')
    await user.click(group.getByRole('textbox', { name: '示例请求 JSON' }))
    await user.paste('{"input": "hello"}')
    await user.click(screen.getByRole('button', { name: '保存连接' }))
    expect(await api().findByRole('switch', { name: '启用 嵌入服务' })).toBeDisabled()
    expect(fixture.mutations().map((call) => `${call.method} ${call.path}`)).toEqual([`POST ${credentialsRoot}`, `POST ${connectionsRoot}`])
    expect(fixture.mutations()[0].body).toEqual({ name: '嵌入服务密钥', secret: SECRET })
    expect(fixture.mutations()[1].body).toEqual({ name: '嵌入服务', description: '', base_url: 'https://api.example.test/v1', auth: { type: 'bearer', credential_id: fixture.state.credentials[0].id }, headers: {},
      endpoints: [{ name: 'embed', method: 'POST', path: '/embeddings', description: '', capability: 'embed', input_schema: null, sample: { input: 'hello' }, enabled: true }] })
    expect(fixture.state.connections[0].tested).toBe(false)
    secretOnlyInCredentialPost(fixture)
    await openConnection(user, '嵌入服务')
    expect(formScope().getByText('按需转发')).toBeVisible()
    await user.click(screen.getByRole('button', { name: '测试 embed' }))
    expect(await screen.findByText(/测试通过/)).toBeVisible()
    expect(fixture.state.connections[0].tested).toBe(true)
    await closeDialog(user)
    await user.click(api().getByRole('switch', { name: '启用 嵌入服务' }))
    await waitFor(() => expect(api().getByRole('switch', { name: '启用 嵌入服务' })).toHaveAttribute('aria-checked', 'true'))
    expect(api().getByText('已启用', { exact: true })).toBeVisible()
    const id = fixture.state.connections[0].id
    expect(fixture.mutations().map((call) => `${call.method} ${call.path}`)).toEqual([`POST ${credentialsRoot}`, `POST ${connectionsRoot}`, `POST ${connectionsRoot}/${id}/test`, `PUT ${connectionsRoot}/${id}/enabled`])
    expect(fixture.mutations().slice(2).map((call) => call.body!.expected_version)).toEqual([1, 2])
    secretOnlyInCredentialPost(fixture)
  })

  it('keeps input after a rejected save, shows the created credential as selected, and never claims a connection', async () => {
    const fixture = mockApi()
    fixture.state.saveFailure = true
    const user = userEvent.setup()
    render(<App />)
    await user.click(screen.getByRole('button', { name: '添加资源' }))
    await user.selectOptions(screen.getByRole('combobox', { name: '资源类型' }), 'API')
    await user.click(screen.getByRole('button', { name: '保存连接' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/请输入/)
    expect(fixture.mutations()).toHaveLength(0)
    await fillConnection(user, '输入保留', 'header')
    await user.click(screen.getByRole('button', { name: '保存连接' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/无效|失败|校验/)
    expect(screen.getByRole('textbox', { name: '连接名称' })).toHaveValue('输入保留')
    expect(screen.getByRole('textbox', { name: '认证请求头名称' })).toHaveValue('X-API-Key')
    expect(fixture.state.credentials).toHaveLength(1)
    expect(screen.getByRole('combobox', { name: '凭据' })).toHaveValue(fixture.state.credentials[0].id)
    expect(screen.getByText(/已创建/)).toBeVisible()
    expect(screen.queryByLabelText('密钥')).not.toBeInTheDocument()
    expect(fixture.state.connections).toHaveLength(0)
    secretOnlyInCredentialPost(fixture)
    fixture.state.saveFailure = false
    await user.click(screen.getByRole('button', { name: '保存连接' }))
    expect(await api().findByRole('switch', { name: '启用 输入保留' })).toBeDisabled()
    expect(fixture.mutations().map((call) => `${call.method} ${call.path}`)).toEqual([`POST ${credentialsRoot}`, `POST ${connectionsRoot}`, `POST ${connectionsRoot}`])
    expect(fixture.mutations()[2].body!.auth).toEqual({ type: 'header', name: 'X-API-Key', credential_id: fixture.state.credentials[0].id })
    secretOnlyInCredentialPost(fixture)
  })

  it('shows only safe text for a failed endpoint test, keeps the switch disabled, and retests with the rereead version', async () => {
    const fixture = mockApi({ connections: [dto()], credentials: [credential()] })
    fixture.state.testFailure = true
    const user = userEvent.setup()
    render(<App />)
    expect(await api().findByRole('switch', { name: '启用 嵌入服务' })).toBeDisabled()
    await openConnection(user, '嵌入服务')
    await user.click(screen.getByRole('button', { name: '测试 embed' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(/上游返回错误状态/)
    expect(alert).toHaveTextContent('401')
    expect(document.body.textContent).not.toContain('trace-9f8e7d6c')
    expect(fixture.state.connections[0].last_error?.code).toBe('upstream_status')
    await waitFor(() => expect(formScope().getByText('测试失败', { exact: true })).toBeVisible())
    await closeDialog(user)
    expect(api().getByRole('switch', { name: '启用 嵌入服务' })).toBeDisabled()
    fixture.state.testFailure = false
    await openConnection(user, '嵌入服务')
    expect(screen.getByRole('alert')).toHaveTextContent(/上游返回错误状态/)
    await user.click(screen.getByRole('button', { name: '测试 embed' }))
    expect(await screen.findByText(/测试通过/)).toBeVisible()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(fixture.mutations().map((call) => call.body!.expected_version)).toEqual([1, 2])
  })

  it('deletes an unused credential from settings only after confirmation and explains an in-use credential', async () => {
    const spare = credential({ id: 'a1b2c3d4-0000-4000-8000-000000000099', name: '备用密钥' })
    const fixture = mockApi({ connections: [dto()], credentials: [credential(), spare] })
    const user = userEvent.setup()
    render(<App />)
    await navigate(user, '设置')
    expect(await screen.findByText('备用密钥')).toBeVisible()
    expect(screen.queryByText(/恢复 Skills、API/)).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '删除凭据 备用密钥' }))
    expect(fixture.mutations()).toHaveLength(0)
    await user.click(screen.getByRole('button', { name: '确认删除' }))
    await waitFor(() => expect(screen.queryByText('备用密钥')).not.toBeInTheDocument())
    await user.click(screen.getByRole('button', { name: '删除凭据 嵌入服务密钥' }))
    await user.click(screen.getByRole('button', { name: '确认删除' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/引用/)
    expect(screen.getByText('嵌入服务密钥')).toBeVisible()
    expect(screen.getByRole('button', { name: '删除凭据 嵌入服务密钥' })).toBeDisabled()
    expect(fixture.mutations().map((call) => `${call.method} ${call.path}`)).toEqual([`DELETE ${credentialsRoot}/${spare.id}`, `DELETE ${credentialsRoot}/${credentialId}`])
    expect(fixture.state.credentials.map((item) => item.id)).toEqual([credentialId])
  })

  it('sends only changed fields on edit, requires a retest after an address change, and deletes only on confirmation', async () => {
    const ready = dto({ tested: true, enabled: true, status: 'ready', last_test_at: '2026-10-27T12:00:00+00:00' })
    const fixture = mockApi({ connections: [ready], credentials: [credential()] })
    const user = userEvent.setup()
    render(<App />)
    expect(await api().findByRole('switch', { name: '启用 嵌入服务' })).toHaveAttribute('aria-checked', 'true')
    await openConnection(user, '嵌入服务')
    await user.click(screen.getByRole('button', { name: '编辑连接' }))
    const address = screen.getByRole('textbox', { name: '服务地址' })
    await user.clear(address)
    await user.type(address, 'https://api.example.test/v2')
    await user.click(screen.getByRole('button', { name: '保存连接' }))
    await waitFor(() => expect(fixture.state.connections[0].tested).toBe(false))
    expect(Object.keys(fixture.mutations()[0].body!).sort()).toEqual(['base_url', 'description', 'expected_version', 'name'])
    expect(screen.getByText(/重新测试/)).toBeVisible()
    expect(fixture.state.connections[0].enabled).toBe(false)
    await closeDialog(user)
    expect(api().getByRole('switch', { name: '启用 嵌入服务' })).toBeDisabled()
    await openConnection(user, '嵌入服务')
    await user.click(screen.getByRole('button', { name: '删除连接' }))
    expect(fixture.mutations().filter((call) => call.method === 'DELETE')).toHaveLength(0)
    await user.click(formScope().getByRole('button', { name: '确认删除' }))
    await waitFor(() => expect(api().queryByRole('switch', { name: '启用 嵌入服务' })).not.toBeInTheDocument())
    expect(fixture.mutations().map((call) => `${call.method} ${call.path}`)).toEqual([`PATCH ${connectionsRoot}/${ready.id}`, `DELETE ${connectionsRoot}/${ready.id}`])
    expect(fixture.state.credentials).toHaveLength(1)
  })

  it('distinguishes an API list failure from a real empty list and retries on request', async () => {
    const fixture = mockApi()
    fixture.state.listFailure = true
    const user = userEvent.setup()
    render(<App />)
    expect(await api().findByRole('alert')).toHaveTextContent(/失败|不可用|未就绪/)
    expect(api().queryAllByRole('switch')).toHaveLength(0)
    fixture.state.listFailure = false
    await user.click(api().getByRole('button', { name: /重试/ }))
    await waitFor(() => expect(api().queryByRole('alert')).not.toBeInTheDocument())
    expect(api().getByText('还没有 API 连接', { exact: true })).toBeVisible()
    expect(screen.getByText(/MCP、API 与 Skills 保存到本地后台/)).toBeVisible()
    expect(fixture.mutations()).toHaveLength(0)
  })
})
