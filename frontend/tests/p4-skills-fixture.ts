/** Frozen P4 skills contract (docs/P4_TASK_CONTRACT.md §2–§4). Unexpected calls fail. */
import { expect, vi } from 'vitest'
import { onboarding } from './contract-helpers'
import { failure, reply, type Recorded } from './p2a-mcp-fixture'

export type Skill = {
  id: string; type: 'skill'; name: string; description: string; enabled: boolean
  capabilities: never[]; credential_ref: null; version: number; status: 'ready' | 'stopped'
  created_at: string; updated_at: string; skill_name: string; source_path: string
  frontmatter: Record<string, unknown>; file_count: number; byte_count: number; imported_at: string
}
/** A source directory as the backend would read it; the string forms stand for the §2 refusals. */
export type Directory = { name: string; description: string; skill_md: string; file_count: number; byte_count: number }
export type Source = Directory | 'invalid' | 'too_large'
export const skillsRoot = '/backend/api/v1/skills'
export const sourcePath = '/Users/me/skills/pdf-tools'
const timestamp = '2026-10-27T12:00:00+00:00'
const NAME = /^[a-z0-9]+(?:-[a-z0-9]+)*$/
const SENTINEL = 'trace-4d5e6f7a'
export function source(overrides: Partial<Directory> = {}): Directory {
  const name = overrides.name ?? 'pdf-tools', description = overrides.description ?? '处理 PDF 的技能'
  return { name, description, skill_md: `---\nname: ${name}\ndescription: ${description}\n---\n\n# ${name}\n\n使用 scripts/extract.py 抽取文本。\n`, file_count: 3, byte_count: 2048, ...overrides }
}
export function dto(overrides: Partial<Skill> = {}): Skill {
  return { id: '7f3e2d1c-0b9a-4c8d-9e7f-6a5b4c3d2e01', type: 'skill', name: 'pdf-tools', description: '处理 PDF 的技能', enabled: false,
    capabilities: [], credential_ref: null, version: 1, status: 'stopped', created_at: timestamp, updated_at: timestamp,
    skill_name: 'pdf-tools', source_path: sourcePath, frontmatter: { name: 'pdf-tools', description: '处理 PDF 的技能' },
    file_count: 3, byte_count: 2048, imported_at: timestamp, ...overrides }
}
let contractViolations: unknown[] = []
export function expectNoContractViolations() {
  expect(contractViolations, 'The UI must only send frozen contract requests').toEqual([])
}
export function expectNoServerText() {
  expect(document.body.textContent, 'backend refusal messages are never rendered').not.toContain(SENTINEL)
}
export function mockSkills(initial: { skills?: Skill[]; sources?: Record<string, Source> } = {}) {
  contractViolations = []
  const state = {
    skills: structuredClone(initial.skills ?? []), sources: structuredClone(initial.sources ?? {}), content: {} as Record<string, string>,
    calls: [] as Recorded[], listFailure: false, contentFailure: false, conflict: false,
  }
  for (const skill of state.skills) { const dir = state.sources[skill.source_path]; if (typeof dir === 'object') state.content[skill.id] = dir.skill_md }
  let counter = 0
  const nextId = () => `b4c3d2e1-0000-4000-8000-${String(++counter).padStart(12, '0')}`
  // §2: a refusal carries only its code; the message is a sentinel the UI must never render, and the path is never echoed.
  const refuse = (status: number, code: string) => failure(status, code, `refused ${SENTINEL} ${code}`)
  function check(dir: Source | undefined): string | null {
    if (!dir) return 'path_not_found'
    if (typeof dir === 'string') return dir === 'invalid' ? 'skill_invalid' : 'skill_too_large'
    return NAME.test(dir.name) && dir.name.length <= 64 && dir.description.trim() && dir.description.length <= 1024 ? null : 'skill_invalid'
  }
  const copy = (dir: Directory, base: Skill): Skill => ({ ...base, name: dir.name, skill_name: dir.name, description: dir.description.slice(0, 500),
    frontmatter: { name: dir.name, description: dir.description }, file_count: dir.file_count, byte_count: dir.byte_count, imported_at: timestamp })
  function save(next: Skill) {
    state.skills = state.skills.map((item) => item.id === next.id ? next : item)
    return reply(next)
  }
  const handle: typeof fetch = async (input, init) => {
    const request = typeof input === 'object' && 'url' in input ? input : undefined
    const url = new URL(request?.url ?? String(input), window.location.href)
    expect(url.origin).toBe(window.location.origin)
    const method = (init?.method ?? request?.method ?? 'GET').toUpperCase()
    const rawBody = init?.body ?? (request ? await request.clone().text() : null)
    const body = rawBody ? JSON.parse(String(rawBody)) as Record<string, unknown> : null
    const path = url.pathname
    if (path === '/backend/api/v1/icons') return new Response(null, { status: 404 })  // v0.30.1: resource icons come from the image cache
    if (path === '/backend/api/v1/resource-order') return new Response(JSON.stringify({ lists: {} }), { status: 200, headers: { 'Content-Type': 'application/json' } })  // v0.30.2: the page's display order
    state.calls.push({ method, path, body })
    if (path === '/backend/health' && method === 'GET') return reply({ status: 'ok', instance_id: 'p4-independent-ui' })
    // The P2a / P3 groups, the settings credential list, the P5 memory list and the P7 client list are real read-only lists; they stay empty here.
    if (method === 'GET' && ['/backend/api/v1/tools', '/backend/api/v1/mcp/servers', '/backend/api/v1/api/connections', '/backend/api/v1/credentials', '/backend/api/v1/memory/entries', '/backend/api/v1/clients'].includes(path)) return reply({ items: [] })
    if (path === '/backend/api/v1/onboarding' && method === 'GET') return reply(onboarding())
    if (path === skillsRoot && method === 'GET') return state.listFailure ? failure(503, 'not_ready', '后台暂不可用') : reply({ items: state.skills })
    if (path === skillsRoot && method === 'POST') {
      expect(Object.keys(body ?? {})).toEqual(['path'])
      expect(body!.path).toMatch(/^\/\S/)
      const dir = state.sources[body!.path as string]
      const code = check(dir)
      if (code) return refuse(422, code)
      if (state.skills.some((item) => item.skill_name === (dir as Directory).name)) return refuse(409, 'skill_exists')
      const item = copy(dir as Directory, dto({ id: nextId(), source_path: body!.path as string, enabled: false, status: 'stopped' }))
      state.skills.push(item)
      state.content[item.id] = (dir as Directory).skill_md
      return reply(item, 201)
    }
    const match = path.match(/^\/backend\/api\/v1\/skills\/([^/]+)(?:\/(content|reimport|enabled))?$/)
    if (!match) throw new Error(`Unexpected contract request ${method} ${path}`)
    const item = state.skills.find((candidate) => candidate.id === match[1])
    if (!item) return failure(404, 'not_found', '技能不存在')
    if (method === 'GET' && !match[2]) return reply(item)
    if (method === 'GET' && match[2] === 'content') return state.contentFailure ? failure(503, 'not_ready', '后台暂不可用') : reply({ skill_md: state.content[item.id] })
    const expected = method === 'DELETE' ? Number(url.searchParams.get('expected_version')) : body?.expected_version
    expect(Number.isInteger(expected)).toBe(true)
    if (state.conflict) {
      state.conflict = false
      save({ ...item, version: item.version + 1 })
      return failure(409, 'version_conflict', 'Resource was modified')
    }
    if (expected !== item.version) return failure(409, 'version_conflict', 'Resource was modified')
    if (method === 'POST' && match[2] === 'reimport') {
      expect(Object.keys(body!)).toEqual(['expected_version'])
      const dir = state.sources[item.source_path]
      const code = check(dir) ?? ((dir as Directory).name === item.skill_name ? null : 'skill_invalid')
      if (code) return refuse(422, code)
      state.content[item.id] = (dir as Directory).skill_md
      return save(copy(dir as Directory, { ...item, version: item.version + 1 }))
    }
    if (method === 'PUT' && match[2] === 'enabled') {
      expect(Object.keys(body!).sort()).toEqual(['enabled', 'expected_version'])
      expect(typeof body!.enabled).toBe('boolean')
      return save({ ...item, version: item.version + 1, enabled: body!.enabled as boolean, status: body!.enabled ? 'ready' : 'stopped' })
    }
    if (method === 'DELETE' && !match[2]) {
      expect(body).toBeNull()
      state.skills = state.skills.filter((candidate) => candidate.id !== item.id)
      delete state.content[item.id]
      return reply(null, 204)
    }
    throw new Error(`Unexpected contract method ${method} ${path}`)
  }
  const fetchMock = vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
    try {
      return await handle(input, init)
    } catch (error) {
      contractViolations.push(error)
      throw error
    }
  })
  vi.stubGlobal('fetch', fetchMock)
  return { state, fetchMock, mutations: () => state.calls.filter((call) => call.method !== 'GET') }
}
