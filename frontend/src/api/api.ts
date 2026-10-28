import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { MCPError } from './mcp'
import { authHeaders, tokenRequired } from './token'

export interface Credential { id: string; name: string; created_at: string; updated_at: string }
export type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
export type Capability = 'generate' | 'decide' | 'embed' | 'rerank' | 'search' | 'other'
export type Auth = { type: 'none' } | { type: 'bearer'; credential_id: string } | { type: 'header'; name: string; credential_id: string }
export interface Endpoint { name: string; gateway_name: string; method: Method; path: string; description: string; capability: Capability | null; input_schema: Record<string, unknown> | null; sample: Record<string, unknown> | null; enabled: boolean }
export type EndpointInput = Omit<Endpoint, 'gateway_name'>
export interface APIConnection {
  id: string
  type: 'api'
  name: string
  description: string
  enabled: boolean
  capabilities: string[]
  credential_ref: null
  version: number
  status: 'unconfigured' | 'stopped' | 'ready' | 'failed'
  created_at: string
  updated_at: string
  base_url: string
  auth: Auth
  headers: Record<string, string>
  endpoints: Endpoint[]
  tested: boolean
  last_test_at: string | null
  last_error: { code: string; message: string } | null
}
export type NewConnection = { name: string; description: string; base_url: string; auth: Auth; headers: Record<string, string>; endpoints: EndpointInput[] }
export type EditConnection = { expected_version: number; name?: string; description?: string; base_url?: string; auth?: Auth; headers?: Record<string, string>; endpoints?: EndpointInput[] }
/** Same shape as MCPError so displayError and the P2a dialogs treat both alike. */
export class APIError extends MCPError {}

export const methods: Method[] = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE']
export const capabilities: Capability[] = ['generate', 'decide', 'embed', 'rerank', 'search', 'other']
export const connectionKeys = { all: ['api-connections'] as const, detail: (id: string) => ['api-connection', id] as const }
export const credentialKeys = { all: ['credentials'] as const }
export const isObject = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value)
const nullableString = (value: unknown) => value === null || typeof value === 'string'
const nullableObject = (value: unknown) => value === null || isObject(value)
const isAuth = (value: unknown): value is Auth => isObject(value) && (value.type === 'none' || (value.type === 'bearer' || value.type === 'header' && typeof value.name === 'string') && typeof value.credential_id === 'string')
const isEndpoint = (value: unknown): value is Endpoint => isObject(value) && typeof value.name === 'string' && typeof value.gateway_name === 'string' && methods.includes(value.method as Method) && typeof value.path === 'string' && typeof value.description === 'string' && (value.capability === null || capabilities.includes(value.capability as Capability)) && nullableObject(value.input_schema) && nullableObject(value.sample) && typeof value.enabled === 'boolean'
function isConnection(value: unknown): value is APIConnection {
  return isObject(value) && typeof value.id === 'string' && value.type === 'api' && typeof value.name === 'string' && typeof value.description === 'string' && typeof value.enabled === 'boolean' && Array.isArray(value.capabilities) && value.credential_ref === null && Number.isInteger(value.version) && Number(value.version) > 0 && ['unconfigured', 'stopped', 'ready', 'failed'].includes(String(value.status)) && typeof value.created_at === 'string' && typeof value.updated_at === 'string' && typeof value.base_url === 'string' && isAuth(value.auth) && isObject(value.headers) && Object.values(value.headers).every(item => typeof item === 'string') && Array.isArray(value.endpoints) && value.endpoints.every(isEndpoint) && typeof value.tested === 'boolean' && nullableString(value.last_test_at) && (value.last_error === null || isObject(value.last_error) && typeof value.last_error.code === 'string' && typeof value.last_error.message === 'string')
}
// A credential entry never carries the secret; a response that does is refused before it can reach the cache.
const isCredential = (value: unknown): value is Credential => isObject(value) && typeof value.id === 'string' && typeof value.name === 'string' && typeof value.created_at === 'string' && typeof value.updated_at === 'string' && !('secret' in value)
function reader<T>(check: (value: unknown) => value is T) {
  const one = (value: unknown): T => { if (!check(value)) throw new Error('invalid_response'); return value }
  const many = (value: unknown): T[] => { if (!isObject(value) || !Array.isArray(value.items) || !value.items.every(check)) throw new Error('invalid_response'); return value.items }
  return { one, many }
}
const connection = reader(isConnection)
const credential = reader(isCredential)

const codeText: Record<string, string> = {
  version_conflict: '配置已更新，请刷新后重试',
  credential_in_use: '该凭据正被 API 连接引用，请先修改或删除相关连接。',
  api_not_tested: '请先测试端点，并至少暴露一个端点。',
  credential_store_unavailable: '系统钥匙串不可用，凭据未保存。',
  upstream_status: '上游返回错误状态，请检查服务地址、认证与示例请求。',
  upstream_redirect: '服务地址发生重定向，请填写最终地址。',
  upstream_too_large: '上游响应过大，无法缓冲。',
  upstream_timeout: '端点测试超时，请检查服务地址后重试。',
  credential_missing: '凭据不可用，请重新保存凭据后再测试。',
}
export function safeTestError(error: { code: string; message: string } | null): string {
  if (!error) return ''
  const status = error.code === 'upstream_status' ? /\b[1-5]\d\d\b/.exec(error.message)?.[0] : undefined
  return (codeText[error.code] ?? '最近一次端点测试失败，请检查配置后重试。') + (status ? `（HTTP ${status}）` : '')
}
function errorMessage(status: number, code: string, testing: boolean): string {
  if (status === 401) return tokenRequired
  if (codeText[code]) return codeText[code]
  if (status === 409) return codeText.version_conflict
  if (status === 404) return '记录已不存在，请刷新列表。'
  if (status === 422) return testing ? '该端点没有示例请求，请先编辑连接补充。' : '配置未通过校验，请检查名称、服务地址、认证、请求头与端点字段。'
  if (status === 502 && testing) return '端点测试失败，请检查配置后重试。'
  if (status === 503) return '后台尚未就绪，请稍后重试。'
  return '请求失败，请稍后重试。'
}
async function request<T>(path: string, parse: (value: unknown) => T, method = 'GET', body?: unknown, testing = false): Promise<T> {
  const writing = method !== 'GET'
  const controller = new AbortController()
  let timer: ReturnType<typeof setTimeout> | undefined
  const work = async () => {
    let response: Response
    try {
      response = await fetch(`/backend/api/v1${path}`, { method, body: body === undefined ? undefined : JSON.stringify(body), headers: body === undefined ? authHeaders() : { ...authHeaders(), 'Content-Type': 'application/json' }, credentials: 'omit', cache: 'no-store', signal: controller.signal })
    } catch { throw new APIError(writing ? '请求中断，操作结果未知。请刷新列表核对后再重试。' : '无法读取后台数据，请确认后台已启动后重试。', 0, writing) }
    if (!response.ok) {
      let code = '', message = ''
      try { const payload: unknown = await response.json(); if (isObject(payload) && isObject(payload.error)) { if (typeof payload.error.code === 'string') code = payload.error.code; if (typeof payload.error.message === 'string') message = payload.error.message } } catch { /* never render untrusted error text */ }
      const definite = (testing && [502, 504].includes(response.status)) || code === 'credential_store_unavailable'
      const uncertain = writing && response.status >= 500 && !definite
      throw new APIError(uncertain ? '后台未能确认操作结果。请刷新列表核对后再重试。' : testing && definite ? safeTestError({ code, message }) : errorMessage(response.status, code, testing), response.status, uncertain)
    }
    try { return parse(response.status === 204 ? null : await response.json()) }
    catch { throw new APIError(writing ? '后台响应无法确认，操作结果未知。请刷新列表核对后再重试。' : '后台响应格式不正确，请重试。', response.status, writing) }
  }
  try {
    return await Promise.race([work(), new Promise<never>((_, reject) => {
      timer = setTimeout(() => { controller.abort(); reject(new APIError(writing ? '请求超时，操作结果未知。请刷新列表核对后再重试。' : '读取超时，请重试。', 0, writing)) }, testing ? 35000 : 10000)
    })])
  } finally { if (timer !== undefined) clearTimeout(timer) }
}

const encode = encodeURIComponent
export const credentialsAPI = {
  list: () => request('/credentials', credential.many),
  add: (body: { name: string; secret: string }) => request('/credentials', credential.one, 'POST', body),
  edit: (id: string, body: { name?: string; secret?: string }) => request(`/credentials/${encode(id)}`, credential.one, 'PUT', body),
  remove: (id: string) => request(`/credentials/${encode(id)}`, () => undefined, 'DELETE'),
}
export const connectionsAPI = {
  list: () => request('/api/connections', connection.many),
  get: (id: string) => request(`/api/connections/${encode(id)}`, connection.one),
  add: (body: NewConnection) => request('/api/connections', connection.one, 'POST', body),
  edit: (id: string, body: EditConnection) => request(`/api/connections/${encode(id)}`, connection.one, 'PATCH', body),
  test: (id: string, version: number, endpoint: string) => request(`/api/connections/${encode(id)}/test`, connection.one, 'POST', { expected_version: version, endpoint }, true),
  enabled: (id: string, version: number, enabled: boolean) => request(`/api/connections/${encode(id)}/enabled`, connection.one, 'PUT', { expected_version: version, enabled }),
  remove: (id: string, version: number) => request(`/api/connections/${encode(id)}?expected_version=${version}`, () => undefined, 'DELETE'),
}
export const connectionStatus = (item: APIConnection) => ({ unconfigured: '待测试', failed: '测试失败', ready: '已启用', stopped: '已关闭' })[item.status]
export const disabledReason = (item: APIConnection) => !item.tested ? '请先测试端点' : !item.endpoints.some(endpoint => endpoint.enabled) ? '请先至少暴露一个端点' : ''
export const authLabel = (auth: Auth) => auth.type === 'none' ? '无认证' : auth.type === 'bearer' ? 'Bearer 令牌' : `请求头 ${auth.name}`
export function useConnections() {
  return useQuery({ queryKey: connectionKeys.all, queryFn: connectionsAPI.list, networkMode: 'always', retry: false, refetchOnMount: 'always' })
}
export function useCredentials() {
  return useQuery({ queryKey: credentialKeys.all, queryFn: credentialsAPI.list, networkMode: 'always', retry: false, refetchOnMount: 'always' })
}
export function useConnectionMutation<T>(id: string, action: (input: T) => Promise<APIConnection | void>, operation = 'update') {
  const client = useQueryClient()
  return useMutation({
    mutationKey: ['api-connection-operation', id, operation],
    mutationFn: action,
    networkMode: 'always',
    retry: false,
    onSuccess: item => {
      if (item) {
        client.setQueryData(connectionKeys.detail(id), item)
        client.setQueryData<APIConnection[]>(connectionKeys.all, old => old?.map(entry => entry.id === id ? item : entry))
      } else {
        client.removeQueries({ queryKey: connectionKeys.detail(id) })
        client.setQueryData<APIConnection[]>(connectionKeys.all, old => old?.filter(entry => entry.id !== id))
      }
    },
    onSettled: async () => {
      await Promise.all([client.invalidateQueries({ queryKey: connectionKeys.all }), client.invalidateQueries({ queryKey: connectionKeys.detail(id) })])
    },
  })
}
