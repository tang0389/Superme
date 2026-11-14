import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { isObject } from './api'
import { MCPError } from './mcp'
import { authHeaders, tokenRequired } from './token'

export interface Skill {
  id: string
  type: 'skill'
  name: string
  description: string
  enabled: boolean
  capabilities: string[]
  credential_ref: null
  version: number
  status: 'ready' | 'stopped'
  created_at: string
  updated_at: string
  skill_name: string
  source_path: string
  frontmatter: Record<string, unknown>
  file_count: number
  byte_count: number
  icon?: string | null  // P9: the publisher's logo, when a GitHub organization publishes it
  collection?: string | null  // P9: the folder or owner/repo of a batch import; the list groups by it
  origin?: string | null  // v0.24.1: the GitHub address Reimport pulls again; null for a local folder
  commit?: string | null  // the GitHub commit last downloaded, when known
  imported_at: string
}
/** Same shape as MCPError so displayError treats all three resource clients alike. */
export class SkillError extends MCPError {}

export const skillKeys = { all: ['skills'] as const, detail: (id: string) => ['skill', id] as const, content: (id: string) => ['skill', id, 'content'] as const }
const count = (value: unknown) => Number.isInteger(value) && Number(value) >= 0
function isSkill(value: unknown): value is Skill {
  return isObject(value) && typeof value.id === 'string' && value.type === 'skill' && typeof value.name === 'string' && typeof value.description === 'string' && typeof value.enabled === 'boolean' && Array.isArray(value.capabilities) && value.credential_ref === null && Number.isInteger(value.version) && (value.icon === undefined || value.icon === null || typeof value.icon === 'string') && (value.collection === undefined || value.collection === null || typeof value.collection === 'string') && (value.origin === undefined || value.origin === null || typeof value.origin === 'string') && (value.commit === undefined || value.commit === null || typeof value.commit === 'string') && Number(value.version) > 0 && ['ready', 'stopped'].includes(String(value.status)) && typeof value.created_at === 'string' && typeof value.updated_at === 'string' && typeof value.skill_name === 'string' && typeof value.source_path === 'string' && isObject(value.frontmatter) && count(value.file_count) && count(value.byte_count) && typeof value.imported_at === 'string'
}
const one = (value: unknown): Skill => { if (!isSkill(value)) throw new Error('invalid_response'); return value }
export type FolderImport = { items: Skill[]; updated: Skill[]; skipped: Array<{ path: string; code: string; message: string }> }
const oneOrBatch = (value: unknown): Skill | FolderImport => isSkill(value) ? value : batch(value)  // P9: a folder without SKILL.md imports every skill inside
const batch = (value: unknown): FolderImport => { if (!isObject(value) || !Array.isArray(value.skipped) || !value.skipped.every(item => isObject(item) && typeof item.path === 'string' && typeof item.code === 'string')) throw new Error('invalid_response'); return { items: many(value), updated: Array.isArray(value.updated) && value.updated.every(isSkill) ? value.updated : [], skipped: value.skipped as FolderImport['skipped'] } }
const many = (value: unknown): Skill[] => { if (!isObject(value) || !Array.isArray(value.items) || !value.items.every(isSkill)) throw new Error('invalid_response'); return value.items }
const text = (value: unknown): string => { if (!isObject(value) || typeof value.skill_md !== 'string') throw new Error('invalid_response'); return value.skill_md }

// Fixed texts per contract §5: the backend never echoes the path or SKILL.md, and the UI never renders its message.
const codeText: Record<string, string> = {
  path_not_found: 'Path does not exist or is not a directory.',
  skill_invalid: 'No valid SKILL.md found. Its frontmatter needs a name (lowercase letters, digits and single hyphens, at most 64) and a description (at most 1024 characters).',
  skill_too_large: 'The skill directory exceeds the size limit.',
  skill_exists: 'A skill with this name already exists.',
  skill_download_failed: 'The repository could not be downloaded from GitHub. Check the address and the network.',
  version_conflict: 'Configuration has changed. Refresh and retry.',
}
function errorMessage(status: number, code: string): string {
  if (status === 401) return tokenRequired
  if (codeText[code]) return codeText[code]
  if (status === 409) return codeText.version_conflict
  if (status === 404) return 'This skill no longer exists. Refresh the list.'
  if (status === 422) return 'Request failed validation. Check the skill directory path.'
  if (status === 503) return 'Backend is not ready yet. Try again later.'
  return 'Request failed. Try again later.'
}
async function request<T>(path: string, parse: (value: unknown) => T, method = 'GET', body?: unknown): Promise<T> {
  const writing = method !== 'GET'
  const controller = new AbortController()
  let timer: ReturnType<typeof setTimeout> | undefined
  const work = async () => {
    let response: Response
    try {
      response = await fetch(`/backend/api/v1/skills${path}`, { method, body: body === undefined ? undefined : JSON.stringify(body), headers: body === undefined ? authHeaders() : { ...authHeaders(), 'Content-Type': 'application/json' }, credentials: 'omit', cache: 'no-store', signal: controller.signal })
    } catch { throw new SkillError(writing ? 'Request interrupted; the outcome is unknown. Refresh the list to check before retrying.' : 'Could not read backend data. Make sure the backend is running and retry.', 0, writing) }
    if (!response.ok) {
      let code = ''
      try { const payload: unknown = await response.json(); if (isObject(payload) && isObject(payload.error) && typeof payload.error.code === 'string') code = payload.error.code } catch { /* never render untrusted error text */ }
      const uncertain = writing && response.status >= 500
      throw new SkillError(uncertain ? 'The backend did not confirm the outcome. Refresh the list to check before retrying.' : errorMessage(response.status, code), response.status, uncertain)
    }
    try { return parse(response.status === 204 ? null : await response.json()) }
    catch { throw new SkillError(writing ? 'The backend response could not be verified; the outcome is unknown. Refresh the list to check before retrying.' : 'Backend response has an unexpected shape. Retry.', response.status, writing) }
  }
  try {
    // Imports copy a directory in the backend thread pool, so writes get the connection-test budget rather than the read budget.
    return await Promise.race([work(), new Promise<never>((_, reject) => {
      timer = setTimeout(() => { controller.abort(); reject(new SkillError(writing ? 'Request timed out; the outcome is unknown. Refresh the list to check before retrying.' : 'Read timed out. Retry.', 0, writing)) }, writing ? 35000 : 10000)
    })])
  } finally { if (timer !== undefined) clearTimeout(timer) }
}

const encode = encodeURIComponent
export const skillsAPI = {
  list: () => request('', many),
  get: (id: string) => request(`/${encode(id)}`, one),
  content: (id: string) => request(`/${encode(id)}/content`, text),
  add: (path: string) => request('', oneOrBatch, 'POST', { path }),
  reimport: (id: string, version: number) => request(`/${encode(id)}/reimport`, one, 'POST', { expected_version: version }),
  enabled: (id: string, version: number, enabled: boolean) => request(`/${encode(id)}/enabled`, one, 'PUT', { expected_version: version, enabled }),
  remove: (id: string, version: number) => request(`/${encode(id)}?expected_version=${version}`, () => undefined, 'DELETE'),
}
export const skillStatus = (skill: Skill) => skill.status === 'ready' ? 'Enabled' : 'Disabled'
export const formatBytes = (bytes: number) => bytes < 1024 ? `${bytes} B` : bytes < 1048576 ? `${(bytes / 1024).toFixed(1)} KiB` : `${(bytes / 1048576).toFixed(1)} MiB`
export function useSkills() {
  return useQuery({ queryKey: skillKeys.all, queryFn: skillsAPI.list, networkMode: 'always', retry: false, refetchOnMount: 'always' })
}
export function useSkillMutation<T>(id: string, action: (input: T) => Promise<Skill | void>, operation = 'update') {
  const client = useQueryClient()
  return useMutation({
    mutationKey: ['skill-operation', id, operation],
    mutationFn: action,
    networkMode: 'always',
    retry: false,
    onSuccess: skill => {
      if (skill) {
        client.setQueryData(skillKeys.detail(id), skill)
        client.setQueryData<Skill[]>(skillKeys.all, old => old?.map(item => item.id === id ? skill : item))
      } else {
        client.removeQueries({ queryKey: skillKeys.detail(id) })
        client.setQueryData<Skill[]>(skillKeys.all, old => old?.filter(item => item.id !== id))
      }
    },
    onSettled: async () => {
      await Promise.all([client.invalidateQueries({ queryKey: skillKeys.all }), client.invalidateQueries({ queryKey: skillKeys.detail(id) })])
    },
  })
}
