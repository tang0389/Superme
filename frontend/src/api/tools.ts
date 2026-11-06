import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { isObject } from './api'
import { MCPError, type MCPExtra } from './mcp'
import { authHeaders, tokenRequired } from './token'

// P10: a Tool is one user-written Python function, run once per call; the schema comes from its signature at test time.
export interface ToolConfig { file: string; function: string; interpreter?: string; cwd?: string; env?: Record<string, MCPExtra> }
export interface Tool {
  id: string
  type: 'tool'
  name: string
  description: string
  enabled: boolean
  capabilities: string[]
  credential_ref: null
  version: number
  status: 'unconfigured' | 'stopped' | 'ready' | 'failed'
  created_at: string
  updated_at: string
  config: ToolConfig
  tested: boolean
  last_test_at: string | null
  last_error: { code: string; message: string } | null
  tool: null | { gateway_name: string; description: string; input_schema: Record<string, unknown>; interpreter: { path: string; version: string } }
}
export type NewTool = { name: string; description?: string; config: ToolConfig }
export interface ToolFunction { name: string; doc: string }
export type EditTool = { expected_version: number; name?: string; description?: string; config?: ToolConfig }
export class ToolError extends MCPError {}

export const toolKeys = { all: ['tools'] as const }
const optionalString = (value: unknown) => value === undefined || typeof value === 'string'
const isConfig = (value: unknown): value is ToolConfig => isObject(value) && typeof value.file === 'string' && typeof value.function === 'string' && optionalString(value.interpreter) && optionalString(value.cwd) && (value.env === undefined || isObject(value.env))
const isResult = (value: unknown) => value === null || isObject(value) && typeof value.gateway_name === 'string' && typeof value.description === 'string' && isObject(value.input_schema) && isObject(value.interpreter) && typeof value.interpreter.path === 'string' && typeof value.interpreter.version === 'string'
function isTool(value: unknown): value is Tool {
  return isObject(value) && typeof value.id === 'string' && value.type === 'tool' && typeof value.name === 'string' && typeof value.description === 'string' && typeof value.enabled === 'boolean' && Array.isArray(value.capabilities) && value.credential_ref === null && Number.isInteger(value.version) && Number(value.version) > 0 && ['unconfigured', 'stopped', 'ready', 'failed'].includes(String(value.status)) && typeof value.created_at === 'string' && typeof value.updated_at === 'string' && isConfig(value.config) && typeof value.tested === 'boolean' && (value.last_test_at === null || typeof value.last_test_at === 'string') && (value.last_error === null || isObject(value.last_error) && typeof value.last_error.code === 'string') && isResult(value.tool)
}
const one = (value: unknown): Tool => { if (!isTool(value)) throw new Error('invalid_response'); return value }
const functions = (value: unknown): ToolFunction[] => { if (!isObject(value) || !Array.isArray(value.functions) || !value.functions.every(item => isObject(item) && typeof item.name === 'string' && typeof item.doc === 'string')) throw new Error('invalid_response'); return value.functions as ToolFunction[] }
const many = (value: unknown): Tool[] => { if (!isObject(value) || !Array.isArray(value.items) || !value.items.every(isTool)) throw new Error('invalid_response'); return value.items }

// Fixed texts per error code: the backend message is never rendered.
const codeText: Record<string, string> = {
  tool_file_missing: 'The .py file was not found. Check the file path.',
  tool_function_missing: 'The file has no function with this name. Check the function name.',
  tool_interpreter_unavailable: 'The interpreter could not be started or is older than Python 3.9. Check the interpreter path.',
  tool_import_failed: 'The file could not be imported. Run it once in a terminal to see the error.',
  tool_unsupported_signature: 'The function takes *args or positional-only parameters, which are not supported.',
  tool_timeout: 'The test timed out after 30 seconds.',
  tool_not_tested: 'Test the tool first.',
  version_conflict: 'Configuration has changed. Refresh and retry.',
  credential_store_unavailable: 'The system keychain is unavailable; the secret was not saved.',
}
export const toolErrorText = (code?: string) => (code && codeText[code]) || 'The last test failed. Check the configuration and retry.'
function errorMessage(status: number, code: string, testing: boolean): string {
  if (status === 401) return tokenRequired
  if (codeText[code]) return codeText[code]
  if (status === 409) return codeText.version_conflict
  if (status === 404) return 'This tool no longer exists. Refresh the list.'
  if (status === 422) return 'Configuration failed validation. Check the name, file, function, interpreter and environment variables.'
  if (testing && [502, 504].includes(status)) return toolErrorText()
  if (status === 503) return 'Backend is not ready yet. Try again later.'
  return 'Request failed. Try again later.'
}
async function request<T>(path: string, parse: (value: unknown) => T, method = 'GET', body?: unknown, testing = false): Promise<T> {
  const writing = method !== 'GET'
  const controller = new AbortController()
  let timer: ReturnType<typeof setTimeout> | undefined
  const work = async () => {
    let response: Response
    try {
      response = await fetch(`/backend/api/v1/tools${path}`, { method, body: body === undefined ? undefined : JSON.stringify(body), headers: body === undefined ? authHeaders() : { ...authHeaders(), 'Content-Type': 'application/json' }, credentials: 'omit', cache: 'no-store', signal: controller.signal })
    } catch { throw new ToolError(writing ? 'Request interrupted; the outcome is unknown. Refresh the list to check before retrying.' : 'Could not read backend data. Make sure the backend is running and retry.', 0, writing) }
    if (!response.ok) {
      let code = ''
      try { const payload: unknown = await response.json(); if (isObject(payload) && isObject(payload.error) && typeof payload.error.code === 'string') code = payload.error.code } catch { /* never render untrusted error text */ }
      const uncertain = writing && response.status >= 500 && !codeText[code] && !(testing && [502, 504].includes(response.status))
      throw new ToolError(uncertain ? 'The backend did not confirm the outcome. Refresh the list to check before retrying.' : errorMessage(response.status, code, testing), response.status, uncertain)
    }
    try { return parse(response.status === 204 ? null : await response.json()) }
    catch { throw new ToolError(writing ? 'The backend response could not be verified; the outcome is unknown. Refresh the list to check before retrying.' : 'Backend response has an unexpected shape. Retry.', response.status, writing) }
  }
  try {
    return await Promise.race([work(), new Promise<never>((_, reject) => {
      timer = setTimeout(() => { controller.abort(); reject(new ToolError(writing ? 'Request timed out; the outcome is unknown. Refresh the list to check before retrying.' : 'Read timed out. Retry.', 0, writing)) }, testing ? 35000 : 10000)
    })])
  } finally { if (timer !== undefined) clearTimeout(timer) }
}

const encode = encodeURIComponent
export const toolsAPI = {
  list: () => request('', many),
  functions: (file: string) => request('/functions', functions, 'POST', { file }),  // read without running the file
  add: (body: NewTool) => request('', one, 'POST', body),
  edit: (id: string, body: EditTool) => request(`/${encode(id)}`, one, 'PATCH', body),
  test: (id: string, version: number) => request(`/${encode(id)}/test`, one, 'POST', { expected_version: version }, true),
  enabled: (id: string, version: number, enabled: boolean) => request(`/${encode(id)}/enabled`, one, 'PUT', { expected_version: version, enabled }),
  remove: (id: string, version: number) => request(`/${encode(id)}?expected_version=${version}`, () => undefined, 'DELETE'),
}
export const toolStatus = (tool: Tool) => tool.last_error ? 'Test failed' : !tool.tested ? 'Not tested' : tool.enabled ? 'Enabled' : 'Disabled'
export const fileName = (path: string) => path.split('/').pop() || path
export function useTools() {
  return useQuery({ queryKey: toolKeys.all, queryFn: toolsAPI.list, networkMode: 'always', retry: false, refetchOnMount: 'always' })
}
export function useToolMutation<T>(id: string, action: (input: T) => Promise<Tool | void>, operation = 'update') {
  const client = useQueryClient()
  return useMutation({
    mutationKey: ['tool-operation', id, operation],
    mutationFn: action,
    networkMode: 'always',
    retry: false,
    onSuccess: tool => client.setQueryData<Tool[]>(toolKeys.all, old => tool ? old?.map(item => item.id === id ? tool : item) : old?.filter(item => item.id !== id)),
    // A failed test leaves last_error on the stored Tool, so the list (which the detail reads) refetches either way.
    onSettled: () => client.invalidateQueries({ queryKey: toolKeys.all }),
  })
}
