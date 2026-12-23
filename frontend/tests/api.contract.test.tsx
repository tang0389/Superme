import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import App from '../src/App'
import { formScope, navigate } from './contract-helpers'
import { connectionsRoot, credential, credentialId, credentialsRoot, dto, expectNoContractViolations, mockApi } from './api-fixture'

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
  await user.type(screen.getByRole('textbox', { name: 'Connection name' }), name)
  await user.type(screen.getByRole('textbox', { name: 'Service address' }), 'https://api.example.test/v1')
  await user.selectOptions(screen.getByRole('combobox', { name: 'Authentication' }), auth)
  if (auth === 'header') await user.type(screen.getByRole('textbox', { name: 'Authentication header name' }), 'X-API-Key')
  await user.selectOptions(screen.getByRole('combobox', { name: 'Credential' }), 'new')
  await user.type(screen.getByRole('textbox', { name: 'Credential name' }), 'Embedding key')
  const secret = screen.getByLabelText('Secret')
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

describe('API gateway and credential user flow with strict HTTP/DTO fixtures', () => {
  it('registers a connection with a new credential and endpoint, tests the endpoint, enables it, and never leaks the secret', async () => {
    const fixture = mockApi()
    const user = userEvent.setup()
    render(<App />)
    await waitFor(() => expect(fixture.state.calls.some((call) => call.path === connectionsRoot)).toBe(true))
    expect(api().queryByText('Sample', { exact: true })).not.toBeInTheDocument()
    expect(api().queryAllByRole('switch')).toHaveLength(0)
    await user.click(api().getByRole('button', { name: 'Add API' }))
    expect(screen.getByRole('combobox', { name: 'Resource type' })).toHaveValue('API')
    await fillConnection(user, 'Embedding service', 'bearer')
    await user.click(screen.getByRole('button', { name: 'Add endpoint' }))
    const group = within(screen.getByRole('group', { name: 'Endpoint 1' }))
    await user.type(group.getByRole('textbox', { name: 'Name' }), 'embed')
    await user.selectOptions(group.getByRole('combobox', { name: 'Method' }), 'POST')
    await user.type(group.getByRole('textbox', { name: 'Path' }), '/embeddings')
    await user.selectOptions(group.getByRole('combobox', { name: 'Capability' }), 'embed')
    await user.click(group.getByRole('textbox', { name: 'Sample request JSON' }))
    await user.paste('{"input": "hello"}')
    await user.click(screen.getByRole('button', { name: 'Save connection' }))
    expect(await api().findByRole('switch', { name: 'Enable Embedding service' })).toBeDisabled()
    expect(fixture.mutations().map((call) => `${call.method} ${call.path}`)).toEqual([`POST ${credentialsRoot}`, `POST ${connectionsRoot}`])
    expect(fixture.mutations()[0].body).toEqual({ name: 'Embedding key', secret: SECRET })
    expect(fixture.mutations()[1].body).toEqual({ name: 'Embedding service', description: '', base_url: 'https://api.example.test/v1', auth: { type: 'bearer', credential_id: fixture.state.credentials[0].id }, headers: {},
      endpoints: [{ name: 'embed', method: 'POST', path: '/embeddings', description: '', capability: 'embed', input_schema: null, sample: { input: 'hello' }, enabled: true }] })
    expect(fixture.state.connections[0].tested).toBe(false)
    secretOnlyInCredentialPost(fixture)
    await openConnection(user, 'Embedding service')
    expect(formScope().getByText('Forwards on demand')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Test embed' }))
    expect(await screen.findByText(/^Passed/)).toBeVisible()
    expect(fixture.state.connections[0].tested).toBe(true)
    await closeDialog(user)
    await user.click(api().getByRole('switch', { name: 'Enable Embedding service' }))
    await waitFor(() => expect(api().getByRole('switch', { name: 'Enable Embedding service' })).toHaveAttribute('aria-checked', 'true'))
    expect(api().getByText('Enabled · 1 of 1 endpoints enabled', { exact: true })).toBeVisible()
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
    await user.click(screen.getByRole('button', { name: 'Add resource' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Resource type' }), 'API')
    await user.click(screen.getByRole('button', { name: 'Save connection' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/Enter /)
    expect(fixture.mutations()).toHaveLength(0)
    await fillConnection(user, 'Kept input', 'header')
    await user.click(screen.getByRole('button', { name: 'Save connection' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/invalid|failed|validation/)
    expect(screen.getByRole('textbox', { name: 'Connection name' })).toHaveValue('Kept input')
    expect(screen.getByRole('textbox', { name: 'Authentication header name' })).toHaveValue('X-API-Key')
    expect(fixture.state.credentials).toHaveLength(1)
    expect(screen.getByRole('combobox', { name: 'Credential' })).toHaveValue(fixture.state.credentials[0].id)
    expect(screen.getByText(/was created/)).toBeVisible()
    expect(screen.queryByLabelText('Secret')).not.toBeInTheDocument()
    expect(fixture.state.connections).toHaveLength(0)
    secretOnlyInCredentialPost(fixture)
    fixture.state.saveFailure = false
    await user.click(screen.getByRole('button', { name: 'Save connection' }))
    expect(await api().findByRole('switch', { name: 'Enable Kept input' })).toBeDisabled()
    expect(fixture.mutations().map((call) => `${call.method} ${call.path}`)).toEqual([`POST ${credentialsRoot}`, `POST ${connectionsRoot}`, `POST ${connectionsRoot}`])
    expect(fixture.mutations()[2].body!.auth).toEqual({ type: 'header', name: 'X-API-Key', credential_id: fixture.state.credentials[0].id })
    secretOnlyInCredentialPost(fixture)
  })

  it('shows only safe text for a failed endpoint test, keeps the switch disabled, and retests with the rereead version', async () => {
    const fixture = mockApi({ connections: [dto()], credentials: [credential()] })
    fixture.state.testFailure = true
    const user = userEvent.setup()
    render(<App />)
    expect(await api().findByRole('switch', { name: 'Enable Embedding service' })).toBeDisabled()
    await openConnection(user, 'Embedding service')
    await user.click(screen.getByRole('button', { name: 'Test embed' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(/Upstream returned an error status/)
    expect(alert).toHaveTextContent('401')
    expect(document.body.textContent).not.toContain('trace-9f8e7d6c')
    expect(fixture.state.connections[0].last_error?.code).toBe('upstream_status')
    await waitFor(() => expect(formScope().getByText('Test failed', { exact: true })).toBeVisible())
    await closeDialog(user)
    expect(api().getByRole('switch', { name: 'Enable Embedding service' })).toBeDisabled()
    fixture.state.testFailure = false
    await openConnection(user, 'Embedding service')
    expect(screen.getByRole('alert')).toHaveTextContent(/Upstream returned an error status/)
    await user.click(screen.getByRole('button', { name: 'Test embed' }))
    expect(await screen.findByText(/^Passed/)).toBeVisible()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(fixture.mutations().map((call) => call.body!.expected_version)).toEqual([1, 2])
  })

  it('deletes an unused credential from settings only after confirmation and explains an in-use credential', async () => {
    const spare = credential({ id: 'a1b2c3d4-0000-4000-8000-000000000099', name: 'Spare key' })
    const fixture = mockApi({ connections: [dto()], credentials: [credential(), spare] })
    const user = userEvent.setup()
    render(<App />)
    await navigate(user, 'Settings')
    expect(await screen.findByText('Spare key')).toBeVisible()
    expect(screen.queryByText(/Restores Skills, API/)).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Delete credential Spare key' }))
    expect(fixture.mutations()).toHaveLength(0)
    await user.click(screen.getByRole('button', { name: 'Confirm delete' }))
    await waitFor(() => expect(screen.queryByText('Spare key')).not.toBeInTheDocument())
    await user.click(screen.getByRole('button', { name: 'Delete credential Embedding key' }))
    await user.click(screen.getByRole('button', { name: 'Confirm delete' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/referenced/)
    expect(screen.getByText('Embedding key')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Delete credential Embedding key' })).toBeDisabled()
    expect(fixture.mutations().map((call) => `${call.method} ${call.path}`)).toEqual([`DELETE ${credentialsRoot}/${spare.id}`, `DELETE ${credentialsRoot}/${credentialId}`])
    expect(fixture.state.credentials.map((item) => item.id)).toEqual([credentialId])
  })

  it('sends only changed fields on edit, requires a retest after an address change, and deletes only on confirmation', async () => {
    const ready = dto({ tested: true, enabled: true, status: 'ready', last_test_at: '2026-10-27T12:00:00+00:00' })
    const fixture = mockApi({ connections: [ready], credentials: [credential()] })
    const user = userEvent.setup()
    render(<App />)
    expect(await api().findByRole('switch', { name: 'Enable Embedding service' })).toHaveAttribute('aria-checked', 'true')
    await openConnection(user, 'Embedding service')
    await user.click(screen.getByRole('button', { name: 'Edit connection' }))
    const address = screen.getByRole('textbox', { name: 'Service address' })
    await user.clear(address)
    await user.type(address, 'https://api.example.test/v2')
    await user.click(screen.getByRole('button', { name: 'Save connection' }))
    await waitFor(() => expect(fixture.state.connections[0].tested).toBe(false))
    expect(Object.keys(fixture.mutations()[0].body!).sort()).toEqual(['base_url', 'description', 'expected_version', 'name'])
    expect(screen.getByText(/test it again/)).toBeVisible()
    expect(fixture.state.connections[0].enabled).toBe(false)
    await closeDialog(user)
    expect(api().getByRole('switch', { name: 'Enable Embedding service' })).toBeDisabled()
    await openConnection(user, 'Embedding service')
    await user.click(screen.getByRole('button', { name: 'Delete connection' }))
    expect(fixture.mutations().filter((call) => call.method === 'DELETE')).toHaveLength(0)
    await user.click(formScope().getByRole('button', { name: 'Confirm delete' }))
    await waitFor(() => expect(api().queryByRole('switch', { name: 'Enable Embedding service' })).not.toBeInTheDocument())
    expect(fixture.mutations().map((call) => `${call.method} ${call.path}`)).toEqual([`PATCH ${connectionsRoot}/${ready.id}`, `DELETE ${connectionsRoot}/${ready.id}`])
    expect(fixture.state.credentials).toHaveLength(1)
  })

  it('asks before the saved credential goes to another host', async () => {
    const fixture = mockApi({ connections: [dto()], credentials: [credential()] })
    const user = userEvent.setup()
    render(<App />)
    await api().findByRole('switch', { name: 'Enable Embedding service' })
    await openConnection(user, 'Embedding service')
    await user.click(screen.getByRole('button', { name: 'Edit connection' }))
    const address = screen.getByRole('textbox', { name: 'Service address' })
    await user.clear(address)
    await user.type(address, 'https://other.example.test/v1')
    await user.click(screen.getByRole('button', { name: 'Save connection' }))
    expect(screen.getByRole('alert')).toHaveTextContent(/saved credential may be sent to the new address/)
    expect(fixture.mutations()).toHaveLength(0)
    await user.click(screen.getByRole('checkbox', { name: 'Send the saved credential to https://other.example.test' }))
    await user.click(screen.getByRole('button', { name: 'Save connection' }))
    await waitFor(() => expect(fixture.mutations()[0]?.body).toMatchObject({ base_url: 'https://other.example.test/v1', keep_secrets: true }))
  })

  it('distinguishes an API list failure from a real empty list and retries on request', async () => {
    const fixture = mockApi()
    fixture.state.listFailure = true
    const user = userEvent.setup()
    render(<App />)
    expect(await api().findByRole('alert')).toHaveTextContent(/failed|unavailable|not ready/)
    expect(api().queryAllByRole('switch')).toHaveLength(0)
    fixture.state.listFailure = false
    await user.click(api().getByRole('button', { name: /Retry/ }))
    await waitFor(() => expect(api().queryByRole('alert')).not.toBeInTheDocument())
    expect(api().getByText('No API connections yet', { exact: true })).toBeVisible()
    expect(screen.getByText(/MCP, API, Skills and Tools are saved to the local backend/)).toBeVisible()  // footnote
    expect(fixture.mutations()).toHaveLength(0)
  })
})
