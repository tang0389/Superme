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
export type EditConnection = { expected_version: number; name?: string; description?: string; base_url?: string; auth?: Auth; headers?: Record<string, string>; endpoints?: EndpointInput[]; keep_secrets?: boolean }
/** Same shape as MCPError so displayError and the MCP dialogs treat both alike. */
export class APIError extends MCPError {}

export const methods: Method[] = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE']
export type TestResult = { endpoint: string; status: number; duration_ms: number; body: string; truncated: boolean }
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
  secret_confirm_required: 'The address has a new host. Confirm that the saved credential may be sent there, or select another.',
  version_conflict: 'Configuration has changed. Refresh and retry.',
  credential_in_use: 'This credential is referenced by an API connection. Edit or delete that connection first.',
  api_not_tested: 'Test an endpoint first and expose at least one.',
  credential_store_unavailable: 'The system keychain is unavailable; the credential was not saved.',
  upstream_status: 'Upstream returned an error status. Check the address, authentication and sample request.',
  upstream_redirect: 'The service address redirects. Enter the final address.',
  upstream_too_large: 'The upstream response is too large to buffer.',
  upstream_timeout: 'Endpoint test timed out. Check the service address and retry.',
  credential_missing: 'The credential is unavailable. Save it again before testing.',
}
export function safeTestError(error: { code: string; message: string } | null): string {
  if (!error) return ''
  const status = error.code === 'upstream_status' ? /\b[1-5]\d\d\b/.exec(error.message)?.[0] : undefined
  const text = codeText[error.code] ?? 'The last endpoint test failed. Check the configuration and retry.'
  return status ? `${text.replace(/\.$/, '')} (HTTP ${status}).` : text
}
function errorMessage(status: number, code: string, testing: boolean): string {
  if (status === 401) return tokenRequired
  if (codeText[code]) return codeText[code]
  if (status === 409) return codeText.version_conflict
  if (status === 404) return 'This record no longer exists. Refresh the list.'
  if (status === 422) return testing ? 'This endpoint has no sample request. Edit the connection to add one.' : 'Configuration failed validation. Check the name, address, authentication, headers and endpoint fields.'
  if (status === 502 && testing) return 'Endpoint test failed. Check the configuration and retry.'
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
      response = await fetch(`/backend/api/v1${path}`, { method, body: body === undefined ? undefined : JSON.stringify(body), headers: body === undefined ? authHeaders() : { ...authHeaders(), 'Content-Type': 'application/json' }, credentials: 'omit', cache: 'no-store', signal: controller.signal })
    } catch { throw new APIError(writing ? 'Request interrupted; the outcome is unknown. Refresh the list to check before retrying.' : 'Could not read backend data. Make sure the backend is running and retry.', 0, writing) }
    if (!response.ok) {
      let code = '', message = ''
      try { const payload: unknown = await response.json(); if (isObject(payload) && isObject(payload.error)) { if (typeof payload.error.code === 'string') code = payload.error.code; if (typeof payload.error.message === 'string') message = payload.error.message } } catch { /* never render untrusted error text */ }
      const definite = (testing && [502, 504].includes(response.status)) || code === 'credential_store_unavailable'
      const uncertain = writing && response.status >= 500 && !definite
      throw new APIError(uncertain ? 'The backend did not confirm the outcome. Refresh the list to check before retrying.' : testing && definite ? safeTestError({ code, message }) : errorMessage(response.status, code, testing), response.status, uncertain)
    }
    try { return parse(response.status === 204 ? null : await response.json()) }
    catch { throw new APIError(writing ? 'The backend response could not be verified; the outcome is unknown. Refresh the list to check before retrying.' : 'Backend response has an unexpected shape. Retry.', response.status, writing) }
  }
  try {
    return await Promise.race([work(), new Promise<never>((_, reject) => {
      timer = setTimeout(() => { controller.abort(); reject(new APIError(writing ? 'Request timed out; the outcome is unknown. Refresh the list to check before retrying.' : 'Read timed out. Retry.', 0, writing)) }, testing ? 35000 : 10000)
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
  // A passed test also carries test_result (status, duration and the first 4 KiB of the answer).
  test: (id: string, version: number, endpoint: string): Promise<APIConnection & { test_result?: TestResult }> => request(`/api/connections/${encode(id)}/test`, connection.one, 'POST', { expected_version: version, endpoint }, true),
  enabled: (id: string, version: number, enabled: boolean) => request(`/api/connections/${encode(id)}/enabled`, connection.one, 'PUT', { expected_version: version, enabled }),
  remove: (id: string, version: number) => request(`/api/connections/${encode(id)}?expected_version=${version}`, () => undefined, 'DELETE'),
}
export const connectionStatus = (item: APIConnection) => ({ unconfigured: 'Not tested', failed: 'Test failed', ready: 'Enabled', stopped: 'Disabled' })[item.status]
export const disabledReason = (item: APIConnection) => !item.tested ? 'Test an endpoint first' : !item.endpoints.some(endpoint => endpoint.enabled) ? 'Expose at least one endpoint first' : ''
export const authLabel = (auth: Auth) => auth.type === 'none' ? 'No authentication' : auth.type === 'bearer' ? 'Bearer token' : `Header ${auth.name}`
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
