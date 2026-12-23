import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { authHeaders, tokenRequired } from './token'

/** An env / header value is plain text or a stored credential (optionally after fixed text such as "Bearer "). */
export type MCPExtra = string | { credential: string; prefix?: string } | { secret: string } | { stored: true }  // secret: write-only, kept in the Keychain
/** OAuth sign-in; client_id / client_secret only for a client the user registered with the service. */
export type MCPAuth = { type: 'oauth'; client_id?: string; client_secret?: { secret: string } | { stored: true } | { credential: string } }
export type MCPConfig = { transport: 'stdio'; command: string; args: string[]; cwd?: string; env?: Record<string, MCPExtra> } | { transport: 'streamable-http'; url: string; headers?: Record<string, MCPExtra>; auth?: MCPAuth }
export interface MCPOAuth { signed_in: boolean; pending: boolean; client: 'registered' | 'provided' | null }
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
  icon?: string | null  // the server's own logo from its last test, when it offers one
  oauth?: MCPOAuth | null  // null unless the server signs in with OAuth
}
export type NewMCPServer = { name: string; description?: string; config: MCPConfig }
export type EditMCPServer = { expected_version: number; name?: string; description?: string; config?: MCPConfig; keep_secrets?: boolean }
export class MCPError extends Error {
  constructor(message: string, public status = 0, public uncertain = false) { super(message) }
}

const base = '/backend/api/v1/mcp'
export const serverKeys = { all: ['mcp-servers'] as const, detail: (id: string) => ['mcp-server', id] as const }
const object = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value)
const stringArray = (value: unknown): value is string[] => Array.isArray(value) && value.every(item => typeof item === 'string')
const nullableString = (value: unknown) => value === null || typeof value === 'string'
const isExtras = (value: unknown) => value === undefined || (object(value) && Object.values(value).every(item => typeof item === 'string' || (object(item) && (item.stored === true || typeof item.credential === 'string' && (item.prefix === undefined || typeof item.prefix === 'string')))))
function isConfig(value: unknown): value is MCPConfig {
  return object(value) && (value.transport === 'stdio' ? typeof value.command === 'string' && stringArray(value.args) && (value.cwd === undefined || typeof value.cwd === 'string') && isExtras(value.env) : value.transport === 'streamable-http' && typeof value.url === 'string' && isExtras(value.headers))
}
function isServer(value: unknown): value is MCPServer {
  return object(value) && typeof value.id === 'string' && value.type === 'mcp' && typeof value.name === 'string' && typeof value.description === 'string' && typeof value.enabled === 'boolean' && stringArray(value.capabilities) && value.credential_ref === null && Number.isInteger(value.version) && Number(value.version) > 0 && ['unconfigured', 'stopped', 'ready', 'failed'].includes(String(value.status)) && typeof value.created_at === 'string' && typeof value.updated_at === 'string' && isConfig(value.config) && (value.icon === undefined || value.icon === null || typeof value.icon === 'string') && (value.oauth === undefined || value.oauth === null || object(value.oauth) && typeof value.oauth.signed_in === 'boolean' && typeof value.oauth.pending === 'boolean') && typeof value.tested === 'boolean' && nullableString(value.last_test_at) && (value.last_error === null || object(value.last_error) && typeof value.last_error.code === 'string' && typeof value.last_error.message === 'string') && Array.isArray(value.tools) && value.tools.every(tool => object(tool) && typeof tool.name === 'string' && typeof tool.gateway_name === 'string' && nullableString(tool.description) && object(tool.input_schema) && (tool.output_schema === null || object(tool.output_schema)) && typeof tool.selected === 'boolean')
}
function readServer(value: unknown): MCPServer {
  if (!isServer(value)) throw new Error('invalid_response')
  return value
}
function readItems(value: unknown): MCPServer[] {
  if (!object(value) || !Array.isArray(value.items) || !value.items.every(isServer)) throw new Error('invalid_response')
  return value.items
}
const installer = 'Superme does not download MCP servers when it starts them. Install this one first (npm install -g or uv tool install), then enter the installed command.'
/** Scheme, host and port of an address; '' while it is not one. */
export function originOf(url: string): string { try { return new URL(url.trim()).origin } catch { return '' } }
export const confirmSecrets = 'The address has a new host. Confirm that the saved secrets may be sent there, or enter new ones.'
export type MCPImport = { items: MCPServer[]; skipped: Array<{ name: string; code: string }> }
function readImport(value: unknown): MCPImport {
  const items = readItems(value)
  const skipped = (value as { skipped?: unknown }).skipped
  if (!Array.isArray(skipped) || !skipped.every(item => object(item) && typeof item.name === 'string' && typeof item.code === 'string')) throw new Error('invalid_response')
  return { items, skipped }
}
export function importSummary({ items, skipped }: MCPImport): string {
  const added = `Imported ${items.length} server${items.length === 1 ? '' : 's'}, off until you test them.`
  return skipped.length ? `${added} Not imported: ${skipped.map(item => item.name).join(', ')}. ${installer}` : added
}
export function safeTestError(code?: string): string {
  switch (code) {
    case 'secret_confirm_required': return confirmSecrets
    case 'installer_not_supported':
    case 'unsupported_launcher': return installer
    case 'upstream_auth_required': return 'The server rejected the request as unauthorized. Check the key in its headers or environment variables.'
    case 'upstream_command_missing': return 'The launch command was not found. Install the MCP first, then enter the full path to its executable.'
    case 'upstream_redirect': return 'The server address redirects. Enter the final MCP address.'
    case 'upstream_no_tools': return 'The server listed no tools. Check its configuration and test again.'
    case 'oauth_sign_in_required': return 'Sign in to this MCP server again.'
    case 'oauth_client_required': return 'This server needs a client ID. Add one under Advanced.'
    case 'oauth_discovery_failed': return "The server's sign-in could not be prepared. Check the address and retry."
    case 'oauth_metadata_invalid': return "The server's sign-in address is not secure."
    case 'oauth_token_failed': return 'Sign-in failed. Try again.'
    case 'oauth_denied': return 'Sign-in was declined or failed. Try again.'
    default: return 'The last connection test failed. Check the configuration and retry.'
  }
}
function errorMessage(status: number, testing: boolean, code: string): string {
  if (['secret_confirm_required', 'installer_not_supported', 'unsupported_launcher', 'upstream_auth_required', 'upstream_command_missing', 'upstream_redirect', 'upstream_no_tools'].includes(code) || code.startsWith('oauth_')) return safeTestError(code)
  if (status === 409) return 'Configuration has changed. Refresh and retry.'
  if (status === 404) return 'This server no longer exists. Refresh the server list.'
  if (status === 422) return 'Configuration failed validation. Check the name, connection details and supported fields.'
  if (status === 401) return tokenRequired
  if (status === 403) return 'Connection refused. Check access permissions; authenticated connections are not supported at this stage.'
  if (status === 502 && testing) return 'Connection test failed. Check the configuration and retry.'
  if (status === 504 && testing) return 'Connection test timed out. Check the configuration and retry.'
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
      response = await fetch(`${base}${path}`, { method, body: body === undefined ? undefined : JSON.stringify(body), headers: body === undefined ? authHeaders() : { ...authHeaders(), 'Content-Type': 'application/json' }, credentials: 'omit', cache: 'no-store', signal: controller.signal })
    } catch { throw new MCPError(writing ? 'Request interrupted; the outcome is unknown. Refresh the server list to check before retrying.' : 'Could not read MCP servers. Make sure the backend is running and retry.', 0, writing) }
    if (!response.ok) {
      let code = ''
      try { const payload: unknown = await response.json(); if (object(payload) && object(payload.error) && typeof payload.error.code === 'string') code = payload.error.code } catch { /* never render untrusted error text */ }
      const uncertain = writing && response.status >= 500 && !(testing && [502, 504].includes(response.status))
      throw new MCPError(uncertain ? 'The backend did not confirm the outcome. Refresh the server list to check before retrying.' : errorMessage(response.status, testing, code), response.status, uncertain)
    }
    try { return parse(response.status === 204 ? null : await response.json()) }
    catch { throw new MCPError(writing ? 'The backend response could not be verified; the outcome is unknown. Refresh the server list to check before retrying.' : 'MCP server response has an unexpected shape. Retry.', response.status, writing) }
  }
  try {
    return await Promise.race([work(), new Promise<never>((_, reject) => {
      timer = setTimeout(() => { controller.abort(); reject(new MCPError(writing ? 'Request timed out; the outcome is unknown. Refresh the server list to check before retrying.' : 'Reading MCP servers timed out. Retry.', 0, writing)) }, testing ? 17000 : 10000)
    })])
  } finally { if (timer !== undefined) clearTimeout(timer) }
}

export const mcpAPI = {
  list: () => request('/servers', readItems),
  get: (id: string) => request(`/servers/${encodeURIComponent(id)}`, readServer),
  add: (body: NewMCPServer) => request('/servers', readServer, 'POST', body),
  import: (document: unknown) => request('/import', readImport, 'POST', { document }),
  edit: (id: string, body: EditMCPServer) => request(`/servers/${encodeURIComponent(id)}`, readServer, 'PATCH', body),
  test: (id: string, version: number) => request(`/servers/${encodeURIComponent(id)}/test`, readServer, 'POST', { expected_version: version }, true),
  tools: (id: string, version: number, selected_tools: string[]) => request(`/servers/${encodeURIComponent(id)}/tools`, readServer, 'PUT', { expected_version: version, selected_tools }),
  enabled: (id: string, version: number, enabled: boolean) => request(`/servers/${encodeURIComponent(id)}/enabled`, readServer, 'PUT', { expected_version: version, enabled }),
  remove: (id: string, version: number) => request(`/servers/${encodeURIComponent(id)}?expected_version=${version}`, () => undefined, 'DELETE'),
  signIn: (id: string, version: number) => request(`/servers/${encodeURIComponent(id)}/oauth/start`, readAuthorization, 'POST', { expected_version: version }, true),
  cancelSignIn: (id: string) => request(`/servers/${encodeURIComponent(id)}/oauth/pending`, () => undefined, 'DELETE'),
  signOut: (id: string, version: number) => request(`/servers/${encodeURIComponent(id)}/oauth?expected_version=${version}`, () => undefined, 'DELETE'),
}
function readAuthorization(value: unknown): string {
  if (!object(value) || typeof value.authorization_url !== 'string' || !value.authorization_url.startsWith('https://')) throw new Error('invalid_response')
  return value.authorization_url
}
/** The sign-in page opens in the system browser (the window hands it to macOS; a browser tab otherwise). */
export function openSignIn(url: string, tab: Window | null) {
  if (window.supermeWindow) { tab?.close(); window.location.href = `superme-window://open-url?url=${encodeURIComponent(url)}`; return }
  if (tab) { tab.opener = null; tab.location.href = url } else window.open(url, '_blank', 'noopener,noreferrer')
}
export const displayError = (error: unknown) => error instanceof MCPError ? error.message : 'Operation failed. Retry.'
export function serverStatus(server: MCPServer): string {
  return server.status === 'failed' || server.last_error ? 'Connection failed' : !server.tested ? 'Not tested' : server.enabled ? 'Enabled' : 'Disabled'
}
export function disabledReason(server: MCPServer): string {
  return !server.tested ? 'Test the connection first' : !server.tools.some(tool => tool.selected) ? 'Select and save at least one tool first' : ''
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
