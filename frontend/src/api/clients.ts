import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { isObject } from './api'
import { MCPError } from './mcp'
import { authHeaders, tokenRequired } from './token'

export interface Client {
  name: string
  version: string | null
  first_seen: string
  last_seen: string
  calls: number
  enabled: boolean
}
export type Snippets = Record<'codex_toml' | 'codex_command' | 'claude_code_command' | 'claude_code_mcp_json', string>
export interface Onboarding { mcp_url: string; version: string; node_required: boolean; skills: string[]; snippets: Snippets }
/** Same shape as MCPError so displayError treats every backend client alike. */
export class ClientError extends MCPError {}

export const clientKeys = { all: ['clients'] as const, onboarding: ['onboarding'] as const }
// P8b §4: the archives need the token like every API request, so the UI fetches them and saves the Blob under a fixed name.
export const exportFiles = { mcpb: { path: '/backend/api/v1/onboarding/claude-desktop.mcpb', filename: 'subergar.mcpb' }, chatgpt: { path: '/backend/api/v1/onboarding/chatgpt-plugin.zip', filename: 'subergar-chatgpt-plugin.zip' }, skills: { path: '/backend/api/v1/onboarding/skills.zip', filename: 'subergar-skills.zip' } }
export type ExportFile = keyof typeof exportFiles
const snippetKeys: Array<keyof Snippets> = ['codex_toml', 'codex_command', 'claude_code_command', 'claude_code_mcp_json']
const stringArray = (value: unknown): value is string[] => Array.isArray(value) && value.every(item => typeof item === 'string')
function isClient(value: unknown): value is Client {
  return isObject(value) && typeof value.name === 'string' && (value.version === null || typeof value.version === 'string') && typeof value.first_seen === 'string' && typeof value.last_seen === 'string' && Number.isInteger(value.calls) && Number(value.calls) >= 0 && typeof value.enabled === 'boolean'
}
function isOnboarding(value: unknown): value is Onboarding {
  return isObject(value) && typeof value.mcp_url === 'string' && typeof value.version === 'string' && typeof value.node_required === 'boolean' && stringArray(value.skills) && isObject(value.snippets) && snippetKeys.every(key => typeof (value.snippets as Record<string, unknown>)[key] === 'string')
}
const one = (value: unknown): Client => { if (!isClient(value)) throw new Error('invalid_response'); return value }
const many = (value: unknown): Client[] => { if (!isObject(value) || !Array.isArray(value.items) || !value.items.every(isClient)) throw new Error('invalid_response'); return value.items }
const guide = (value: unknown): Onboarding => { if (!isOnboarding(value)) throw new Error('invalid_response'); return value }

// Fixed texts: a refusal body is never rendered, the status alone picks the message.
function errorMessage(status: number): string {
  if (status === 401) return tokenRequired
  if (status === 404) return '客户端记录已不存在，请刷新。'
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
      response = await fetch(`/backend/api/v1${path}`, { method, body: body === undefined ? undefined : JSON.stringify(body), headers: body === undefined ? authHeaders() : { ...authHeaders(), 'Content-Type': 'application/json' }, credentials: 'omit', cache: 'no-store', signal: controller.signal })
    } catch { throw new ClientError(writing ? '请求中断，操作结果未知。请刷新列表核对后再重试。' : '无法读取后台数据，请确认后台已启动后重试。', 0, writing) }
    if (!response.ok) {
      const uncertain = writing && response.status >= 500
      throw new ClientError(uncertain ? '后台未能确认操作结果。请刷新列表核对后再重试。' : errorMessage(response.status), response.status, uncertain)
    }
    try { return parse(response.status === 204 ? null : await response.json()) }
    catch { throw new ClientError(writing ? '后台响应无法确认，操作结果未知。请刷新列表核对后再重试。' : '后台响应格式不正确，请重试。', response.status, writing) }
  }
  try {
    return await Promise.race([work(), new Promise<never>((_, reject) => {
      timer = setTimeout(() => { controller.abort(); reject(new ClientError(writing ? '请求超时，操作结果未知。请刷新列表核对后再重试。' : '读取超时，请重试。', 0, writing)) }, 10000)
    })])
  } finally { if (timer !== undefined) clearTimeout(timer) }
}
async function download(file: ExportFile): Promise<Blob> {
  let response: Response
  try { response = await fetch(exportFiles[file].path, { headers: authHeaders(), credentials: 'omit', cache: 'no-store' }) } catch { throw new ClientError('无法读取后台数据，请确认后台已启动后重试。') }
  if (!response.ok) throw new ClientError(errorMessage(response.status), response.status)
  try { return await response.blob() } catch { throw new ClientError('后台响应格式不正确，请重试。', response.status) }
}

// Contract §2: the self-reported name is the key and travels URL-encoded in the path.
const encode = encodeURIComponent
export const clientsAPI = {
  list: () => request('/clients', many),
  enabled: (name: string, enabled: boolean) => request(`/clients/${encode(name)}/enabled`, one, 'PUT', { enabled }),
  remove: (name: string) => request(`/clients/${encode(name)}`, () => undefined, 'DELETE'),
  onboarding: () => request('/onboarding', guide),
  download,
}
export function useClients() {
  return useQuery({ queryKey: clientKeys.all, queryFn: clientsAPI.list, networkMode: 'always', retry: false, refetchOnMount: 'always' })
}
export function useOnboarding() {
  return useQuery({ queryKey: clientKeys.onboarding, queryFn: clientsAPI.onboarding, networkMode: 'always', retry: false, refetchOnMount: 'always' })
}
export function useClientMutation<T>(name: string, action: (input: T) => Promise<Client | void>, operation = 'update') {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: ['client-operation', name, operation],
    mutationFn: action,
    networkMode: 'always',
    retry: false,
    onSuccess: item => { queryClient.setQueryData<Client[]>(clientKeys.all, old => item ? old?.map(entry => entry.name === name ? item : entry) : old?.filter(entry => entry.name !== name)) },
    onSettled: async () => { await queryClient.invalidateQueries({ queryKey: clientKeys.all }) },
  })
}
