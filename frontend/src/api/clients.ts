import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { isObject } from './api'
import { MCPError } from './mcp'
import { authHeaders, tokenRequired } from './token'

/** What a client was installed from; each export carries an access token of its own. */
export const exportKinds = { 'claude-desktop': 'Claude Desktop extension', 'claude-code': 'Claude Code command', 'claude-code-project': 'Claude Code project file', chatgpt: 'ChatGPT plugin', codex: 'Codex config snippet', generic: 'connection details' } as const
export type ExportKind = keyof typeof exportKinds
export interface Client {
  id: string
  /** Reported by the client itself: a label, not proof of who it is */
  name: string
  /** null: installed before clients had tokens of their own, so it cannot connect until it is set up again */
  export: ExportKind | null
  version: string | null
  first_seen: string
  last_seen: string
  calls: number
  enabled: boolean
  /** A new client waiting for the user's Allow or Don't allow */
  pending: boolean
  /** Made a request in the last 30 minutes and has not ended its session */
  online: boolean
}
export type Snippets = Record<'codex_toml' | 'codex_command' | 'claude_code_command' | 'claude_code_mcp_json' | 'generic_http' | 'claude_code_skills_commands' | 'codex_skills_command', string>
/** skills_folder is the folder Superme keeps current with the enabled skills (read by Claude Code, Codex and ChatGPT). */
export interface Onboarding { mcp_url: string; version: string; node_required: boolean; skills_folder: string; skills: string[]; snippets: Snippets }
/** Same shape as MCPError so displayError treats every backend client alike. */
export class ClientError extends MCPError {}

// One call through /mcp; tool names and outcomes only, never arguments or results.
export interface ClientCall { time: string; tool: string | null; status: 'ok' | 'error' | 'refused' | 'unavailable'; duration_ms: number | null }
const activity = (value: unknown): ClientCall[] => {
  const items = isObject(value) && Array.isArray(value.items) ? value.items : null
  if (!items || !items.every(item => isObject(item) && typeof item.time === 'string' && (item.tool === null || typeof item.tool === 'string')
    && ['ok', 'error', 'refused', 'unavailable'].includes(item.status as string) && (item.duration_ms === null || typeof item.duration_ms === 'number'))) {
    throw new ClientError('The backend returned an unexpected response.')
  }
  return items as ClientCall[]
}

export const clientKeys = { all: ['clients'] as const, onboarding: ['onboarding'] as const }
// The archives need the token like every API request, so the UI fetches them and saves the Blob under a fixed name.
export const exportFiles = { mcpb: { path: '/backend/api/v1/onboarding/exports/claude-desktop', filename: 'superme.mcpb' }, chatgpt: { path: '/backend/api/v1/onboarding/exports/chatgpt', filename: 'superme-chatgpt-plugin.zip' }, skills: { path: '/backend/api/v1/onboarding/skills.zip', filename: 'superme-skills.zip' }, backup: { path: '/backend/api/v1/backup', filename: 'superme-backup.zip' } }
export type ExportFile = keyof typeof exportFiles
const snippetKeys: Array<keyof Snippets> = ['codex_toml', 'codex_command', 'claude_code_command', 'claude_code_mcp_json', 'generic_http', 'claude_code_skills_commands', 'codex_skills_command']
const stringArray = (value: unknown): value is string[] => Array.isArray(value) && value.every(item => typeof item === 'string')
function isClient(value: unknown): value is Client {
  return isObject(value) && typeof value.id === 'string' && (value.export === null || typeof value.export === 'string' && value.export in exportKinds) && typeof value.name === 'string' && (value.version === null || typeof value.version === 'string') && typeof value.first_seen === 'string' && typeof value.last_seen === 'string' && Number.isInteger(value.calls) && Number(value.calls) >= 0 && typeof value.enabled === 'boolean' && typeof value.online === 'boolean' && typeof value.pending === 'boolean'
}
function isOnboarding(value: unknown): value is Onboarding {
  return isObject(value) && typeof value.mcp_url === 'string' && typeof value.version === 'string' && typeof value.node_required === 'boolean' && typeof value.skills_folder === 'string' && stringArray(value.skills) && isObject(value.snippets) && snippetKeys.every(key => typeof (value.snippets as Record<string, unknown>)[key] === 'string')
}
const one = (value: unknown): Client => { if (!isClient(value)) throw new Error('invalid_response'); return value }
const many = (value: unknown): Client[] => { if (!isObject(value) || !Array.isArray(value.items) || !value.items.every(isClient)) throw new Error('invalid_response'); return value.items }
const guide = (value: unknown): Onboarding => { if (!isOnboarding(value)) throw new Error('invalid_response'); return value }

// Fixed texts: a refusal body is never rendered, the status alone picks the message.
function errorMessage(status: number): string {
  if (status === 401) return tokenRequired
  if (status === 404) return 'This client record no longer exists. Refresh.'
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
      response = await fetch(`/backend/api/v1${path}`, { method, body: body === undefined ? undefined : JSON.stringify(body), headers: body === undefined ? authHeaders() : { ...authHeaders(), 'Content-Type': 'application/json' }, credentials: 'omit', cache: 'no-store', signal: controller.signal })
    } catch { throw new ClientError(writing ? 'Request interrupted; the outcome is unknown. Refresh the list to check before retrying.' : 'Could not read backend data. Make sure the backend is running and retry.', 0, writing) }
    if (!response.ok) {
      const uncertain = writing && response.status >= 500
      throw new ClientError(uncertain ? 'The backend did not confirm the outcome. Refresh the list to check before retrying.' : errorMessage(response.status), response.status, uncertain)
    }
    try { return parse(response.status === 204 ? null : await response.json()) }
    catch { throw new ClientError(writing ? 'The backend response could not be verified; the outcome is unknown. Refresh the list to check before retrying.' : 'Backend response has an unexpected shape. Retry.', response.status, writing) }
  }
  try {
    return await Promise.race([work(), new Promise<never>((_, reject) => {
      timer = setTimeout(() => { controller.abort(); reject(new ClientError(writing ? 'Request timed out; the outcome is unknown. Refresh the list to check before retrying.' : 'Read timed out. Retry.', 0, writing)) }, 10000)
    })])
  } finally { if (timer !== undefined) clearTimeout(timer) }
}
/** The backup archive and the file name the backend chose for it (Content-Disposition). */
async function backup(modules?: readonly string[]): Promise<{ blob: Blob; filename: string }> {
  let response: Response
  const path = modules ? `${exportFiles.backup.path}?modules=${modules.join(',')}` : exportFiles.backup.path  // chosen modules
  try { response = await fetch(path, { headers: authHeaders(), credentials: 'omit', cache: 'no-store' }) } catch { throw new ClientError('Could not read backend data. Make sure the backend is running and retry.') }
  if (!response.ok) throw new ClientError(errorMessage(response.status), response.status)
  const filename = /filename="([^"]+)"/.exec(response.headers.get('Content-Disposition') ?? '')?.[1] ?? exportFiles.backup.filename
  try { return { blob: await response.blob(), filename } } catch { throw new ClientError('Backend response has an unexpected shape. Retry.', response.status) }
}

async function download(file: ExportFile): Promise<Blob> {
  let response: Response
  const method = file === 'mcpb' || file === 'chatgpt' ? 'POST' : 'GET'  // a POST makes a new access token for this download
  try { response = await fetch(exportFiles[file].path, { method, headers: authHeaders(), credentials: 'omit', cache: 'no-store' }) } catch { throw new ClientError('Could not read backend data. Make sure the backend is running and retry.') }
  if (!response.ok) throw new ClientError(errorMessage(response.status), response.status)
  try { return await response.blob() } catch { throw new ClientError('Backend response has an unexpected shape. Retry.', response.status) }
}

const exported = (value: unknown): string => { if (!isObject(value) || typeof value.text !== 'string') throw new Error('invalid_response'); return value.text }
export const clientsAPI = {
  list: () => request('/clients', many),
  enabled: (id: string, enabled: boolean) => request(`/clients/${id}/enabled`, one, 'PUT', { enabled }),
  remove: (id: string) => request(`/clients/${id}`, () => undefined, 'DELETE'),
  activity: (id: string) => request(`/clients/${id}/activity`, activity),
  /** The text of a copied export, with an access token made for it. */
  export: (kind: ExportKind) => request(`/onboarding/exports/${kind}`, exported, 'POST'),
  onboarding: () => request('/onboarding', guide),
  download,
  backup,
}
export function useClients() {
  return useQuery({ queryKey: clientKeys.all, queryFn: clientsAPI.list, networkMode: 'always', retry: false, refetchOnMount: 'always' })
}
export function useOnboarding() {
  return useQuery({ queryKey: clientKeys.onboarding, queryFn: clientsAPI.onboarding, networkMode: 'always', retry: false, refetchOnMount: 'always' })
}
export function useClientMutation<T>(id: string, action: (input: T) => Promise<Client | void>, operation = 'update') {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: ['client-operation', id, operation],
    mutationFn: action,
    networkMode: 'always',
    retry: false,
    onSuccess: item => { queryClient.setQueryData<Client[]>(clientKeys.all, old => item ? old?.map(entry => entry.id === id ? item : entry) : old?.filter(entry => entry.id !== id)) },
    onSettled: async () => { await queryClient.invalidateQueries({ queryKey: clientKeys.all }) },
  })
}
