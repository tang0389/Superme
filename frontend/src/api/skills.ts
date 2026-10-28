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
  imported_at: string
}
/** Same shape as MCPError so displayError treats all three resource clients alike. */
export class SkillError extends MCPError {}

export const skillKeys = { all: ['skills'] as const, detail: (id: string) => ['skill', id] as const, content: (id: string) => ['skill', id, 'content'] as const }
const count = (value: unknown) => Number.isInteger(value) && Number(value) >= 0
function isSkill(value: unknown): value is Skill {
  return isObject(value) && typeof value.id === 'string' && value.type === 'skill' && typeof value.name === 'string' && typeof value.description === 'string' && typeof value.enabled === 'boolean' && Array.isArray(value.capabilities) && value.credential_ref === null && Number.isInteger(value.version) && Number(value.version) > 0 && ['ready', 'stopped'].includes(String(value.status)) && typeof value.created_at === 'string' && typeof value.updated_at === 'string' && typeof value.skill_name === 'string' && typeof value.source_path === 'string' && isObject(value.frontmatter) && count(value.file_count) && count(value.byte_count) && typeof value.imported_at === 'string'
}
const one = (value: unknown): Skill => { if (!isSkill(value)) throw new Error('invalid_response'); return value }
const many = (value: unknown): Skill[] => { if (!isObject(value) || !Array.isArray(value.items) || !value.items.every(isSkill)) throw new Error('invalid_response'); return value.items }
const text = (value: unknown): string => { if (!isObject(value) || typeof value.skill_md !== 'string') throw new Error('invalid_response'); return value.skill_md }

// Fixed texts per contract §5: the backend never echoes the path or SKILL.md, and the UI never renders its message.
const codeText: Record<string, string> = {
  path_not_found: '路径不存在或不是目录',
  skill_invalid: 'SKILL.md 头部无效（需要 name 与 description，且 name 等于目录名）',
  skill_too_large: '技能目录超过体量上限',
  skill_exists: '同名技能已存在',
  version_conflict: '配置已更新，请刷新后重试',
}
function errorMessage(status: number, code: string): string {
  if (status === 401) return tokenRequired
  if (codeText[code]) return codeText[code]
  if (status === 409) return codeText.version_conflict
  if (status === 404) return '技能已不存在，请刷新列表。'
  if (status === 422) return '请求未通过校验，请检查技能目录路径。'
  if (status === 503) return '后台尚未就绪，请稍后重试。'
  return '请求失败，请稍后重试。'
}
async function request<T>(path: string, parse: (value: unknown) => T, method = 'GET', body?: unknown): Promise<T> {
  const writing = method !== 'GET'
  const controller = new AbortController()
  let timer: ReturnType<typeof setTimeout> | undefined
  const work = async () => {
    let response: Response
    try {
      response = await fetch(`/backend/api/v1/skills${path}`, { method, body: body === undefined ? undefined : JSON.stringify(body), headers: body === undefined ? authHeaders() : { ...authHeaders(), 'Content-Type': 'application/json' }, credentials: 'omit', cache: 'no-store', signal: controller.signal })
    } catch { throw new SkillError(writing ? '请求中断，操作结果未知。请刷新列表核对后再重试。' : '无法读取后台数据，请确认后台已启动后重试。', 0, writing) }
    if (!response.ok) {
      let code = ''
      try { const payload: unknown = await response.json(); if (isObject(payload) && isObject(payload.error) && typeof payload.error.code === 'string') code = payload.error.code } catch { /* never render untrusted error text */ }
      const uncertain = writing && response.status >= 500
      throw new SkillError(uncertain ? '后台未能确认操作结果。请刷新列表核对后再重试。' : errorMessage(response.status, code), response.status, uncertain)
    }
    try { return parse(response.status === 204 ? null : await response.json()) }
    catch { throw new SkillError(writing ? '后台响应无法确认，操作结果未知。请刷新列表核对后再重试。' : '后台响应格式不正确，请重试。', response.status, writing) }
  }
  try {
    // Imports copy a directory in the backend thread pool, so writes get the connection-test budget rather than the read budget.
    return await Promise.race([work(), new Promise<never>((_, reject) => {
      timer = setTimeout(() => { controller.abort(); reject(new SkillError(writing ? '请求超时，操作结果未知。请刷新列表核对后再重试。' : '读取超时，请重试。', 0, writing)) }, writing ? 35000 : 10000)
    })])
  } finally { if (timer !== undefined) clearTimeout(timer) }
}

const encode = encodeURIComponent
export const skillsAPI = {
  list: () => request('', many),
  get: (id: string) => request(`/${encode(id)}`, one),
  content: (id: string) => request(`/${encode(id)}/content`, text),
  add: (path: string) => request('', one, 'POST', { path }),
  reimport: (id: string, version: number) => request(`/${encode(id)}/reimport`, one, 'POST', { expected_version: version }),
  enabled: (id: string, version: number, enabled: boolean) => request(`/${encode(id)}/enabled`, one, 'PUT', { expected_version: version, enabled }),
  remove: (id: string, version: number) => request(`/${encode(id)}?expected_version=${version}`, () => undefined, 'DELETE'),
}
export const skillStatus = (skill: Skill) => skill.status === 'ready' ? '已启用' : '已关闭'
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
