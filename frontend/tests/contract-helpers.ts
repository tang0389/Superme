import { computeAccessibleName } from 'dom-accessibility-api'
import { screen, within } from '@testing-library/react'
import type { UserEvent } from '@testing-library/user-event'
import { expect, vi } from 'vitest'

export const pages = ['Resources', 'Library', 'Memory', 'Clients', 'Settings'] as const
export type PageName = (typeof pages)[number]

export function entry(name: PageName): HTMLElement {
  const candidates = ['link', 'button', 'tab'].flatMap((role) =>
    screen.queryAllByRole(role, { name }),
  )
  expect(candidates, `one accessible navigation entry for ${name}`).toHaveLength(1)
  return candidates[0]
}

export async function navigate(user: UserEvent, name: PageName) {
  await user.click(entry(name))
  expectPageSources(name)
}

export function expectPageSources(name: PageName) {
  const main = within(screen.getByRole('main'))
  if (name === 'Resources') {
    for (const category of ['API', 'Skills', 'Tools']) {  // P10: Tools are a real group; nothing is a sample
      expect(within(main.getByRole('region', { name: category })).queryByText('Sample', { exact: true })).not.toBeInTheDocument()
    }
    expect(main.getByText(/MCP.*local backend/)).toBeVisible()
  } else if (name === 'Library') {
    expect(main.getByRole('button', { name: 'Add folder' })).toBeVisible()  // P6: real folders replace the sample library
    expect(main.queryByText('Sample library', { exact: true })).not.toBeInTheDocument()
  } else if (name === 'Memory') {
    expect(main.getByRole('complementary', { name: 'Memory list' })).toBeVisible()
    expect(main.queryByText('Sample memory', { exact: true })).not.toBeInTheDocument()
  } else if (name === 'Clients') {
    expect(main.getByRole('region', { name: 'Connected clients' })).toBeVisible()
    expect(main.getByRole('region', { name: 'Client exports' })).toBeVisible()
    expect(main.queryByText('Pending verification', { exact: true })).not.toBeInTheDocument()
  } else {
    expect(main.getByRole('heading', { name: 'Data' })).toBeVisible()
    expect(main.queryByRole('button', { name: 'Reset sample data' })).not.toBeInTheDocument()  // P10: no sample data remains
  }
}

export function accessibleName(element: Element): string {
  return computeAccessibleName(element)
}

export function healthResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as Response
}

export const mcpUrl = 'http://127.0.0.1:8766/mcp'
// P7 contract §3: the onboarding document, with the five snippets (P9 adds generic_http) spelled from mcp_url exactly as frozen.
// P16 adds skills_folder and the two one-time skills snippets.
export const skillsFolder = '/Users/me/Superme data/clients'
export const onboarding = (skills: string[] = []) => ({ mcp_url: mcpUrl, version: '0.1.0', node_required: true, skills_folder: skillsFolder, skills, snippets: {
  codex_toml: `[mcp_servers.superme]\nurl = "${mcpUrl}"`, codex_command: `codex mcp add superme --url ${mcpUrl}`,
  claude_code_command: `claude mcp add --transport http --scope user superme ${mcpUrl}`, claude_code_mcp_json: `{"mcpServers":{"superme":{"type":"http","url":"${mcpUrl}"}}}`,
  generic_http: `URL: ${mcpUrl}\nTransport: Streamable HTTP`,
  claude_code_skills_commands: `claude plugin marketplace add '${skillsFolder}'\nclaude plugin install superme@superme-local`,
  codex_skills_command: `mkdir -p ~/.agents/skills && ln -sfn '${skillsFolder}/plugin/skills' ~/.agents/skills/superme` } })

// P10: the Tools group is a real list; two tested Tools give the P1a page tests rows, switches and a detail to open.
export const toolItems = ['Markdown Formatter', 'Citation Helper'].map((name, index) => ({ id: `7c1f0e2a-0000-4000-8000-00000000000${index + 1}`, type: 'tool', name, description: '',
  enabled: index === 0, capabilities: [], credential_ref: null, version: 1, status: index === 0 ? 'ready' : 'stopped', created_at: '2026-11-05T00:00:00Z', updated_at: '2026-11-05T00:00:00Z',
  config: { file: '/fixture/tools.py', function: `tool_${index + 1}` }, tested: true, last_test_at: '2026-11-05T00:00:00Z', last_error: null,
  tool: { gateway_name: `tool_${index + 1}`, description: '', input_schema: { type: 'object', properties: {} }, interpreter: { path: '/fixture/python', version: '3.12.0' } } }))
const toolPaths = ['/backend/api/v1/tools', ...toolItems.map((item) => `/backend/api/v1/tools/${item.id}`)]

export function mockHealth(body: unknown = { status: 'ok', instance_id: 'p1a-test-instance' }) {
  const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(healthResponse(body))
  const mcpRequests: Array<[RequestInfo | URL, RequestInit | undefined]> = []
  const apiRequests: Array<[RequestInfo | URL, RequestInit | undefined]> = []
  vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
    const request = typeof input === 'object' && 'url' in input ? input : undefined
    const url = new URL(request?.url ?? String(input), window.location.href)
    if (url.pathname === '/backend/api/v1/mcp/servers') {
      mcpRequests.push([input, init])
      return Promise.resolve(healthResponse({ items: [] }))
    }
    if (toolPaths.includes(url.pathname)) {
      apiRequests.push([input, init])
      return Promise.resolve(healthResponse(toolItems.find((item) => url.pathname.endsWith(item.id)) ?? { items: toolItems }))
    }
    if (['/backend/api/v1/api/connections', '/backend/api/v1/credentials', '/backend/api/v1/skills', '/backend/api/v1/memory/entries', '/backend/api/v1/clients', '/backend/api/v1/onboarding', '/backend/api/v1/library/folders'].includes(url.pathname)) {
      apiRequests.push([input, init])
      return Promise.resolve(healthResponse(url.pathname.endsWith('/onboarding') ? onboarding() : { items: [] }))
    }
    if (url.pathname === '/backend/api/v1/resource-order') return Promise.resolve(healthResponse({ lists: {} }))  // v0.30.2: the Resources display order
    return fetchMock(input, init)
  })
  return Object.assign(fetchMock, { mcpRequests, apiRequests })
}

type RecordingFixture = { state: { offline: boolean; calls: Array<{ method: string; path: string; body: Record<string, unknown> | null }> }; fetchMock: typeof fetch }
// P6: the Library page reads GET /backend/api/v1/library/folders; strict fixtures answer it with an empty list (or the offline failure).
export function serveEmptyLibrary(api: RecordingFixture) {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = typeof input === 'object' && 'url' in input ? input : undefined
    const url = new URL(request?.url ?? String(input), window.location.href)
    const method = (init?.method ?? request?.method ?? 'GET').toUpperCase()
    if (url.pathname !== '/backend/api/v1/library/folders' || method !== 'GET') return api.fetchMock(input, init)
    api.state.calls.push({ method, path: url.pathname, body: null })
    if (api.state.offline) throw new TypeError('Controlled offline fixture')
    return healthResponse({ items: [] })
  })
}

export function expectOnlyReadOnlyHealthRequests(fetchMock: ReturnType<typeof mockHealth>) {
  expect(fetchMock).toHaveBeenCalled()
  for (const [input, init] of fetchMock.mock.calls) {
    const request = typeof input === 'object' && 'url' in input ? input : undefined
    const rawUrl = request?.url ?? String(input)
    const url = new URL(rawUrl, window.location.href)
    expect(url.origin).toBe(window.location.origin)
    expect(url.pathname + url.search).toBe('/backend/health')
    expect((init?.method ?? request?.method ?? 'GET').toUpperCase()).toBe('GET')
    expect(init?.body ?? null).toBeNull()
  }
  for (const [input, init] of fetchMock.mcpRequests) {
    const request = typeof input === 'object' && 'url' in input ? input : undefined
    const url = new URL(request?.url ?? String(input), window.location.href)
    expect(url.origin).toBe(window.location.origin)
    expect(url.pathname + url.search).toBe('/backend/api/v1/mcp/servers')
    expect((init?.method ?? request?.method ?? 'GET').toUpperCase()).toBe('GET')
    expect(init?.body ?? null).toBeNull()
  }
  for (const [input, init] of fetchMock.apiRequests) {
    const request = typeof input === 'object' && 'url' in input ? input : undefined
    const url = new URL(request?.url ?? String(input), window.location.href)
    expect(url.origin).toBe(window.location.origin)
    expect(['/backend/api/v1/api/connections', '/backend/api/v1/credentials', '/backend/api/v1/skills', '/backend/api/v1/memory/entries', '/backend/api/v1/clients', '/backend/api/v1/onboarding', '/backend/api/v1/library/folders', ...toolPaths]).toContain(url.pathname + url.search)
    expect((init?.method ?? request?.method ?? 'GET').toUpperCase()).toBe('GET')
    expect(init?.body ?? null).toBeNull()
  }
}

export function storageSnapshot(storage: Storage): Record<string, string | null> {
  return Object.fromEntries(
    Array.from({ length: storage.length }, (_, index) => storage.key(index)!)
      .sort()
      .map((key) => [key, storage.getItem(key)]),
  )
}

export function formScope() {
  const dialogs = [...screen.queryAllByRole('dialog'), ...screen.queryAllByRole('alertdialog')]
  return within(dialogs.at(-1) ?? screen.queryByRole('main') ?? document.body)
}

export function expectNonEmptyValidation(
  field: HTMLInputElement | HTMLTextAreaElement,
  submit: HTMLElement,
) {
  const visibleError = screen.queryAllByText(/cannot be empty|must not be empty|Enter |required|at least .*(?:characters|content)|non-empty/)
    .some((element) => element.textContent?.trim())
  const disabled = submit.hasAttribute('disabled') || submit.getAttribute('aria-disabled') === 'true'
  expect(disabled || !field.checkValidity() || field.getAttribute('aria-invalid') === 'true' || visibleError)
    .toBe(true)
}

// Discovery uses public accessibility roles, not sample names or CSS/React structure.
// A report distinguishes an unsupported accessible list convention from a product bug.
export function contentEntries(): HTMLElement[] {
  const root = screen.queryByRole('main') ?? document.body
  const scope = within(root)
  const options = scope.queryAllByRole('option')
  if (options.length) return options
  const listButtons = scope.queryAllByRole('listitem').flatMap((item) =>
    within(item).queryAllByRole('button'),
  )
  const controls = listButtons.length ? listButtons : scope.queryAllByRole('button')
  return controls.filter((control) => {
    const name = accessibleName(control).trim()
    return name && !pages.includes(name as PageName) &&
      !/^(Add|Save|Pin|Unpin|Delete|Cancel|Close|Connect|Retry|Reimport|Reload|Reset|All|Pinned|System|Light|Dark|Install|Enable)\b/.test(name)
  })
}

export function readablePreview(): HTMLElement {
  const regions = screen.queryAllByRole('region', { name: /preview|reading/ })
  const articles = screen.queryAllByRole('article')
  const candidates = regions.length ? regions : articles
  expect(candidates.length, 'a readable preview exposed as an article or named reading/preview region')
    .toBeGreaterThan(0)
  return candidates.at(-1)!
}
