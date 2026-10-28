import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { authHeaders, tokenRequired } from './token'

export type MCPConfig = { transport: 'stdio'; command: string; args: string[]; cwd?: string } | { transport: 'streamable-http'; url: string }
export interface MCPTool {
  name: string
  gateway_name: string
  description: string | null
  input_schema: Record<string, unknown>
  output_schema: Record<string, unknown> | null
  selected: boolean
}
export interface MCPServer {
  id: string
  type: 'mcp'
  name: string
  description: string
  enabled: boolean
  capabilities: string[]
  credential_ref: null
  version: number
  status: 'unconfigured' | 'stopped' | 'ready' | 'failed'
  created_at: string
  updated_at: string
  config: MCPConfig
  tested: boolean
  last_test_at: string | null
  last_error: { code: string; message: string } | null
  tools: MCPTool[]
}
export type NewMCPServer = { name: string; description?: string; config: MCPConfig }
export type EditMCPServer = { expected_version: number; name?: string; description?: string; config?: MCPConfig }
export class MCPError extends Error {
  constructor(message: string, public status = 0, public uncertain = false) { super(message) }
}

const base = '/backend/api/v1/mcp'
export const serverKeys = { all: ['mcp-servers'] as const, detail: (id: string) => ['mcp-server', id] as const }
const object = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value)
const stringArray = (value: unknown): value is string[] => Array.isArray(value) && value.every(item => typeof item === 'string')
const nullableString = (value: unknown) => value === null || typeof value === 'string'
function isConfig(value: unknown): value is MCPConfig {
  return object(value) && (value.transport === 'stdio' ? typeof value.command === 'string' && stringArray(value.args) && (value.cwd === undefined || typeof value.cwd === 'string') : value.transport === 'streamable-http' && typeof value.url === 'string')
}
function isServer(value: unknown): value is MCPServer {
  return object(value) && typeof value.id === 'string' && value.type === 'mcp' && typeof value.name === 'string' && typeof value.description === 'string' && typeof value.enabled === 'boolean' && stringArray(value.capabilities) && value.credential_ref === null && Number.isInteger(value.version) && Number(value.version) > 0 && ['unconfigured', 'stopped', 'ready', 'failed'].includes(String(value.status)) && typeof value.created_at === 'string' && typeof value.updated_at === 'string' && isConfig(value.config) && typeof value.tested === 'boolean' && nullableString(value.last_test_at) && (value.last_error === null || object(value.last_error) && typeof value.last_error.code === 'string' && typeof value.last_error.message === 'string') && Array.isArray(value.tools) && value.tools.every(tool => object(tool) && typeof tool.name === 'string' && typeof tool.gateway_name === 'string' && nullableString(tool.description) && object(tool.input_schema) && (tool.output_schema === null || object(tool.output_schema)) && typeof tool.selected === 'boolean')
}
function readServer(value: unknown): MCPServer {
  if (!isServer(value)) throw new Error('invalid_response')
  return value
}
function readItems(value: unknown): MCPServer[] {
  if (!object(value) || !Array.isArray(value.items) || !value.items.every(isServer)) throw new Error('invalid_response')
  return value.items
}
export function safeTestError(code?: string): string {
  switch (code) {
    case 'unsupported_launcher': return '请使用已安装的 MCP 命令或项目内脚本。'
    case 'upstream_auth_required': return '该服务需要认证，当前阶段支持无需认证的服务。'
    case 'upstream_redirect': return '服务地址发生重定向，请填写最终 MCP 地址。'
    default: return '最近一次连接测试失败，请检查配置后重试。'
  }
}
function errorMessage(status: number, testing: boolean, code: string): string {
  if (['unsupported_launcher', 'upstream_auth_required', 'upstream_redirect'].includes(code)) return safeTestError(code)
  if (status === 409) return '配置已更新，请刷新后重试'
  if (status === 404) return '服务已不存在，请刷新服务列表。'
  if (status === 422) return '配置未通过校验，请检查名称、连接信息和支持的字段。'
  if (status === 401) return tokenRequired
  if (status === 403) return '连接被拒绝，请检查访问权限。本阶段不支持认证连接。'
  if (status === 502 && testing) return '连接测试失败，请检查配置后重试。'
  if (status === 504 && testing) return '连接测试超时，请检查配置后重试。'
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
      response = await fetch(`${base}${path}`, { method, body: body === undefined ? undefined : JSON.stringify(body), headers: body === undefined ? authHeaders() : { ...authHeaders(), 'Content-Type': 'application/json' }, credentials: 'omit', cache: 'no-store', signal: controller.signal })
    } catch { throw new MCPError(writing ? '请求中断，操作结果未知。请刷新服务列表核对后再重试。' : '无法读取 MCP 服务，请确认后台已启动后重试。', 0, writing) }
    if (!response.ok) {
      let code = ''
      try { const payload: unknown = await response.json(); if (object(payload) && object(payload.error) && typeof payload.error.code === 'string') code = payload.error.code } catch { /* never render untrusted error text */ }
      const uncertain = writing && response.status >= 500 && !(testing && [502, 504].includes(response.status))
      throw new MCPError(uncertain ? '后台未能确认操作结果。请刷新服务列表核对后再重试。' : errorMessage(response.status, testing, code), response.status, uncertain)
    }
    try { return parse(response.status === 204 ? null : await response.json()) }
    catch { throw new MCPError(writing ? '后台响应无法确认，操作结果未知。请刷新服务列表核对后再重试。' : 'MCP 服务响应格式不正确，请重试。', response.status, writing) }
  }
  try {
    return await Promise.race([work(), new Promise<never>((_, reject) => {
      timer = setTimeout(() => { controller.abort(); reject(new MCPError(writing ? '请求超时，操作结果未知。请刷新服务列表核对后再重试。' : '读取 MCP 服务超时，请重试。', 0, writing)) }, testing ? 17000 : 10000)
    })])
  } finally { if (timer !== undefined) clearTimeout(timer) }
}

export const mcpAPI = {
  list: () => request('/servers', readItems),
  get: (id: string) => request(`/servers/${encodeURIComponent(id)}`, readServer),
  add: (body: NewMCPServer) => request('/servers', readServer, 'POST', body),
  import: (document: unknown) => request('/import', readItems, 'POST', { document }),
  edit: (id: string, body: EditMCPServer) => request(`/servers/${encodeURIComponent(id)}`, readServer, 'PATCH', body),
  test: (id: string, version: number) => request(`/servers/${encodeURIComponent(id)}/test`, readServer, 'POST', { expected_version: version }, true),
  tools: (id: string, version: number, selected_tools: string[]) => request(`/servers/${encodeURIComponent(id)}/tools`, readServer, 'PUT', { expected_version: version, selected_tools }),
  enabled: (id: string, version: number, enabled: boolean) => request(`/servers/${encodeURIComponent(id)}/enabled`, readServer, 'PUT', { expected_version: version, enabled }),
  remove: (id: string, version: number) => request(`/servers/${encodeURIComponent(id)}?expected_version=${version}`, () => undefined, 'DELETE'),
}
export const displayError = (error: unknown) => error instanceof MCPError ? error.message : '操作失败，请重试。'
export function serverStatus(server: MCPServer): string {
  return server.status === 'failed' || server.last_error ? '连接失败' : !server.tested ? '待测试' : server.enabled ? '已启用' : '已关闭'
}
export function disabledReason(server: MCPServer): string {
  return !server.tested ? '请先测试连接' : !server.tools.some(tool => tool.selected) ? '请先选择并保存至少一个工具' : ''
}
export function useMCPServers() {
  return useQuery({ queryKey: serverKeys.all, queryFn: mcpAPI.list, networkMode: 'always', retry: false, refetchOnMount: 'always' })
}
export function useServerMutation<T>(id: string, action: (input: T) => Promise<MCPServer | void>, operation = 'update') {
  const client = useQueryClient()
  return useMutation({
    mutationKey: ['mcp-server-operation', id, operation],
    mutationFn: action,
    networkMode: 'always',
    retry: false,
    onSuccess: server => {
      if (server) {
        client.setQueryData(serverKeys.detail(id), server)
        client.setQueryData<MCPServer[]>(serverKeys.all, old => old?.map(item => item.id === id ? server : item))
      } else {
        client.removeQueries({ queryKey: serverKeys.detail(id) })
        client.setQueryData<MCPServer[]>(serverKeys.all, old => old?.filter(item => item.id !== id))
      }
    },
    onSettled: async () => {
      await Promise.all([client.invalidateQueries({ queryKey: serverKeys.all }), client.invalidateQueries({ queryKey: serverKeys.detail(id) })])
    },
  })
}
