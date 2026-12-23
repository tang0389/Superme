import { useState, type FormEvent } from 'react'
import { useIsMutating, useMutation, useQueryClient } from '@tanstack/react-query'
import { LoaderCircle, Plus, RefreshCw, Save, X } from 'lucide-react'
import { MCPError, displayError, importSummary, mcpAPI, originOf, serverKeys, type MCPConfig, type MCPExtra, type MCPServer } from '../api/mcp'
import { useCredentials, type Credential } from '../api/api'

export interface ExtraRow { name: string; value: string; secret: boolean; stored: boolean; touched: boolean }
interface Fields { name: string; description: string; transport: MCPConfig['transport']; command: string; args: string; cwd: string; url: string; extras: ExtraRow[]
  sign: 'none' | 'headers' | 'oauth'; clientId: string; clientSecret: string; secretStored: boolean }  // how a remote server authenticates
// Env (stdio) or headers (HTTP), one row each. A secret row is sent once and kept in the macOS Keychain
// (the server answers {stored: true}); ${credential:NAME} names a credential from Settings.
const PLACEHOLDER = /^(.*)\$\{credential:([^}]+)\}$/
const SECRET_NAME = /key|token|secret|password|passwd|auth|cookie|credential/i
const AUTHORIZATION = /^authorization$/i  // a bare key here gets the usual "Bearer " scheme
const blankRow: ExtraRow = { name: '', value: '', secret: false, stored: false, touched: false }
export const rowsFor = (extras: Record<string, MCPExtra> | undefined, credentials: Credential[] = []): ExtraRow[] => Object.entries(extras ?? {}).map(([name, value]) =>
  typeof value === 'string' ? { ...blankRow, name, value } : 'stored' in value ? { ...blankRow, name, secret: true, stored: true } : 'secret' in value ? { ...blankRow, name, value: value.secret, secret: true } :
    { ...blankRow, name, value: `${value.prefix ?? ''}\${credential:${credentials.find(item => item.id === value.credential)?.name ?? value.credential}}` })
export function parseExtras(rows: ExtraRow[], header: boolean, credentials: Credential[]): Record<string, MCPExtra> | string {
  const result: Record<string, MCPExtra> = {}
  const seen = new Set<string>()
  for (const row of rows) {
    const name = row.name.trim()
    if (!name && !row.value && !row.stored) continue
    if (!name) return `Enter a name for each ${header ? 'header' : 'variable'}.`
    if (seen.has(name)) return `${name} is listed twice.`
    seen.add(name)
    let value = header ? row.value.trim() : row.value
    if (header && value && AUTHORIZATION.test(name) && !/\s/.test(value)) value = `Bearer ${value}`
    if (row.secret) {
      if (!value && !row.stored) return `Enter the secret value for ${name}.`
      result[name] = value ? { secret: value } : { stored: true }
      continue
    }
    const match = PLACEHOLDER.exec(value)
    if (!match) { result[name] = value; continue }
    const credential = credentials.find(item => item.name === match[2] || item.id === match[2])
    if (!credential) return `No stored credential is named ${match[2]}.`
    result[name] = match[1] ? { credential: credential.id, prefix: match[1] } : { credential: credential.id }
  }
  return result
}
export function ExtrasEditor({ rows, header, invalid, onChange }: { rows: ExtraRow[]; header: boolean; invalid: boolean; onChange: (rows: ExtraRow[]) => void }) {
  const noun = header ? 'header' : 'variable'
  const Noun = header ? 'Header' : 'Variable'
  const update = (index: number, patch: Partial<ExtraRow>) => onChange(rows.map((row, at) => at === index ? { ...row, ...patch } : row))
  return <fieldset className="extras-fieldset" aria-invalid={invalid} aria-describedby={invalid ? 'mcp-form-error' : undefined}>
    <legend>{header ? 'Headers' : 'Environment variables'} <span className="optional">optional</span></legend>
    {rows.map((row, index) => <div className="extra-row" key={index}>
      <input aria-label={`${Noun} ${index + 1} name`} value={row.name} placeholder={header ? 'Authorization' : 'API_KEY'} autoComplete="off" spellCheck={false}
        onChange={event => update(index, { name: event.target.value, ...(row.touched || row.stored ? {} : { secret: SECRET_NAME.test(event.target.value) }) })} />
      <input aria-label={`${Noun} ${index + 1} value`} type={row.secret ? 'password' : 'text'} value={row.value} placeholder={row.stored ? 'Saved in Keychain' : header && AUTHORIZATION.test(row.name.trim()) ? 'Paste the key' : 'value'}
        autoComplete={row.secret ? 'new-password' : 'off'} spellCheck={false} onChange={event => update(index, { value: event.target.value })} />
      <label className="extra-secret"><input type="checkbox" checked={row.secret} onChange={event => update(index, { secret: event.target.checked, touched: true, ...(event.target.checked ? {} : { stored: false }) })} />Secret</label>
      <button type="button" className="icon-button" aria-label={`Remove ${noun} ${index + 1}`} onClick={() => onChange(rows.filter((_, at) => at !== index))}><X size={14} /></button>
    </div>)}
    <button type="button" className="button compact extra-add" onClick={() => onChange([...rows, blankRow])}><Plus size={13} />Add {noun}</button>
    <p className="field-help">{`Secrets go to the Keychain.${header ? ' For Authorization, paste only the key.' : ''} \${credential:NAME} uses a saved credential.`}</p>
  </fieldset>
}
const httpOf = (server?: MCPServer) => server?.config.transport === 'streamable-http' ? server.config : undefined
const fieldsFor = (server?: MCPServer, credentials?: Credential[]): Fields => ({ sign: httpOf(server)?.auth ? 'oauth' : Object.keys(httpOf(server)?.headers ?? {}).length || !server ? 'headers' : 'none',
  clientId: httpOf(server)?.auth?.client_id ?? '', clientSecret: '', secretStored: !!httpOf(server)?.auth?.client_secret, name: server?.name ?? '', description: server?.description ?? '', transport: server?.config.transport ?? 'stdio', command: server?.config.transport === 'stdio' ? server.config.command : '', args: server?.config.transport === 'stdio' ? server.config.args.join('\n') : '', cwd: server?.config.transport === 'stdio' ? server.config.cwd ?? '' : '', url: server?.config.transport === 'streamable-http' ? server.config.url : '',
  extras: rowsFor(server?.config.transport === 'stdio' ? server.config.env : server?.config.transport === 'streamable-http' ? server.config.headers : undefined, credentials) })
function configFor(fields: Fields, original?: MCPConfig, credentials: Credential[] = []): MCPConfig {
  const parsed = parseExtras(fields.extras, fields.transport === 'streamable-http', credentials)
  const extras = typeof parsed === 'string' || !Object.keys(parsed).length ? undefined : parsed
  if (fields.transport === 'streamable-http') {
    const clientId = fields.clientId.trim()
    const secret = fields.clientSecret ? { secret: fields.clientSecret } : fields.secretStored ? { stored: true as const } : undefined
    const auth = fields.sign === 'oauth' ? { type: 'oauth' as const, ...(clientId ? { client_id: clientId, ...(secret ? { client_secret: secret } : {}) } : {}) } : undefined
    return { transport: 'streamable-http', url: original?.transport === 'streamable-http' && fields.url === original.url ? original.url : fields.url.trim(), ...(extras && fields.sign === 'headers' ? { headers: extras } : {}), ...(auth ? { auth } : {}) }
  }
  const previous = original?.transport === 'stdio' ? original : undefined
  // A multiline form cannot represent every structured argument. Preserve the
  // original array until this field changes, including empty/newline arguments.
  const args = previous && fields.args === previous.args.join('\n') ? previous.args : fields.args === '' ? [] : fields.args.split(/\r?\n/)
  const command = previous && fields.command === previous.command ? previous.command : fields.command.trim()
  const cwd = previous && fields.cwd === (previous.cwd ?? '') ? previous.cwd : fields.cwd.trim() || undefined
  return { transport: 'stdio', command, args, ...(cwd !== undefined ? { cwd } : {}), ...(extras ? { env: extras } : {}) }
}

// Whether a secret saved for one host would start going to another; mirrors carries_secrets in the backend.
function carriesSecrets(config: MCPConfig, original?: MCPConfig): boolean {
  if (!original || config.transport !== 'streamable-http') return false
  const origin = originOf(config.url)
  if (!origin || original.transport === 'streamable-http' && origin === originOf(original.url)) return false
  const before = original.transport === 'streamable-http' ? original.headers ?? {} : {}
  return Object.entries(config.headers ?? {}).some(([name, item]) => typeof item !== 'string' && ('stored' in item || JSON.stringify(item) === JSON.stringify(before[name])))
    || !!config.auth?.client_secret && 'stored' in config.auth.client_secret
}

export function MCPForm({ initial, onSaved, onCancel }: { initial?: MCPServer; onSaved: (server: MCPServer) => void; onCancel: () => void }) {
  const client = useQueryClient()
  const credentials = useCredentials().data ?? []
  const [fields, setFields] = useState(() => fieldsFor(initial, credentials))
  const [original, setOriginal] = useState(initial)
  const [validation, setValidation] = useState<{ field: 'name' | 'command' | 'url' | 'extras'; message: string } | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  const [refreshError, setRefreshError] = useState('')
  const [confirmedRetry, setConfirmedRetry] = useState(false)
  const [checkedList, setCheckedList] = useState<MCPServer[] | null>(null)
  const [confirmedFor, setConfirmedFor] = useState('')  // the new host the saved secrets may go to
  const origin = originOf(fields.url)
  const moved = carriesSecrets(configFor(fields, original?.config, credentials), original?.config)
  const savePending = useIsMutating({ mutationKey: initial ? ['mcp-edit', initial.id] : ['mcp-add'] }) > 0
  const save = useMutation({ mutationKey: initial ? ['mcp-edit', initial.id] : ['mcp-add'], mutationFn: async () => {
    const config = configFor(fields, original?.config, credentials)
    if (!original) return mcpAPI.add({ name: fields.name.trim(), description: fields.description, config })
    const changedConfig = JSON.stringify(config) !== JSON.stringify(configFor(fieldsFor(original, credentials), original.config, credentials))
    return mcpAPI.edit(original.id, { expected_version: original.version, name: fields.name.trim(), description: fields.description, ...(changedConfig ? { config } : {}), ...(moved ? { keep_secrets: true } : {}) })
  }, networkMode: 'always', retry: false, onSuccess: async server => {
    client.setQueryData(serverKeys.detail(server.id), server)
    await client.invalidateQueries({ queryKey: serverKeys.all })
    onSaved(server)
  }, onError: async error => {
    if (error instanceof MCPError && (error.status === 409 || error.uncertain)) {
      await client.invalidateQueries({ queryKey: serverKeys.all })
      if (original) await client.invalidateQueries({ queryKey: serverKeys.detail(original.id) })
    }
  } })
  const uncertain = save.error instanceof MCPError && save.error.uncertain
  const conflict = save.error instanceof MCPError && save.error.status === 409
  function change<K extends keyof Fields>(key: K, value: Fields[K]) { setFields(previous => ({ ...previous, [key]: value })); setValidation(null) }
  function submit(event: FormEvent) {
    event.preventDefault()
    if (savePending || (uncertain && !confirmedRetry) || conflict) return
    if (!fields.name.trim()) { setValidation({ field: 'name', message: 'Enter a server name.' }); return }
    if (fields.transport === 'stdio' && !fields.command.trim()) { setValidation({ field: 'command', message: 'Enter a launch command.' }); return }
    if (fields.transport === 'streamable-http' && !fields.url.trim()) { setValidation({ field: 'url', message: 'Enter a server address.' }); return }
    const extras = fields.transport === 'streamable-http' && fields.sign !== 'headers' ? {} : parseExtras(fields.extras, fields.transport === 'streamable-http', credentials)
    if (typeof extras === 'string') { setValidation({ field: 'extras', message: extras }); return }
    if (moved && confirmedFor !== origin) { setValidation({ field: 'url', message: 'Confirm that the saved secrets may be sent to the new address, or enter new ones.' }); return }
    setValidation(null); setConfirmedRetry(false); setCheckedList(null); save.mutate()
  }
  async function refresh() {
    setRefreshing(true); setRefreshError('')
    try {
      if (original) {
        const latest = await mcpAPI.get(original.id)
        client.setQueryData(serverKeys.detail(original.id), latest)
        setOriginal(latest); setFields(fieldsFor(latest, credentials)); save.reset()
      } else {
        const latest = await mcpAPI.list()
        client.setQueryData(serverKeys.all, latest); setCheckedList(latest)
      }
    } catch (error) { setRefreshError(displayError(error)) }
    finally { setRefreshing(false) }
  }
  return <form className="dialog-form mcp-form" onSubmit={submit} noValidate>
    <label htmlFor="mcp-name">Server name</label><input id="mcp-name" aria-invalid={validation?.field === 'name'} aria-describedby={validation?.field === 'name' ? 'mcp-form-error' : undefined} value={fields.name} onChange={event => change('name', event.target.value)} maxLength={80} autoComplete="off" />
    <label htmlFor="mcp-description">Description <span className="optional">optional</span></label><input id="mcp-description" value={fields.description} onChange={event => change('description', event.target.value)} autoComplete="off" />
    <label htmlFor="mcp-transport">Transport</label><select id="mcp-transport" value={fields.transport} onChange={event => change('transport', event.target.value as Fields['transport'])}><option value="stdio">stdio</option><option value="streamable-http">streamable-http</option></select>
    {fields.transport === 'stdio' ? <><label htmlFor="mcp-command">Launch command</label><input id="mcp-command" aria-invalid={validation?.field === 'command'} aria-describedby={validation?.field === 'command' ? 'mcp-form-error' : undefined} value={fields.command} onChange={event => change('command', event.target.value)} placeholder="An installed executable" autoComplete="off" spellCheck={false} /><p className="field-help">Use an installed command; npx and uvx are not supported, because Superme downloads nothing. For a virtual environment, enter the full path to its python.</p><label htmlFor="mcp-args">Arguments (one per line)</label><textarea id="mcp-args" rows={3} value={fields.args} onChange={event => change('args', event.target.value)} spellCheck={false} /><ExtrasEditor rows={fields.extras} header={false} invalid={validation?.field === 'extras'} onChange={rows => change('extras', rows)} /><details className="advanced-fields"><summary>Advanced options</summary><label htmlFor="mcp-cwd">Working directory <span className="optional">optional</span></label><input id="mcp-cwd" value={fields.cwd} onChange={event => change('cwd', event.target.value)} placeholder="Defaults to the workspace root" autoComplete="off" spellCheck={false} /></details></> : <><label htmlFor="mcp-url">Server address</label><input id="mcp-url" type="url" aria-invalid={validation?.field === 'url'} aria-describedby={validation?.field === 'url' ? 'mcp-form-error' : undefined} value={fields.url} onChange={event => change('url', event.target.value)} placeholder="http://127.0.0.1:<port>/mcp" autoComplete="off" spellCheck={false} /><p className="field-help">Streamable HTTP is supported; SSE is not.</p>
      <label htmlFor="mcp-sign">Authentication</label><select id="mcp-sign" value={fields.sign} onChange={event => change('sign', event.target.value as Fields['sign'])}><option value="none">None</option><option value="headers">Headers</option><option value="oauth">OAuth</option></select>
      {fields.sign === 'headers' && <ExtrasEditor rows={fields.extras} header={true} invalid={validation?.field === 'extras'} onChange={rows => change('extras', rows)} />}
      {fields.sign === 'oauth' && <><p className="field-help">Sign in from the server page after saving. Tokens stay in the Keychain.</p><details className="advanced-fields"><summary>Advanced</summary>
        <label htmlFor="mcp-client-id">Client ID <span className="optional">optional</span></label><input id="mcp-client-id" value={fields.clientId} onChange={event => change('clientId', event.target.value)} placeholder="Only if the service needs one" autoComplete="off" spellCheck={false} />
        <label htmlFor="mcp-client-secret">Client secret <span className="optional">optional</span></label><input id="mcp-client-secret" type="password" value={fields.clientSecret} onChange={event => change('clientSecret', event.target.value)} placeholder={fields.secretStored ? 'Saved in Keychain' : ''} autoComplete="new-password" spellCheck={false} disabled={!fields.clientId.trim()} />
      </details></>}</>}
    {moved && <label className="retry-confirm"><input type="checkbox" checked={confirmedFor === origin} onChange={event => { setConfirmedFor(event.target.checked ? origin : ''); setValidation(null) }} />Send the saved secrets to {origin}</label>}
    {initial && <p className="form-note">After a connection configuration change the switch and tool selection stay, but the server is not used until a new test succeeds; changing only the name or description keeps the test result.</p>}
    {(validation || save.isError) && <p id="mcp-form-error" className="field-error" role="alert">{validation?.message || displayError(save.error)}</p>}
    {(conflict || uncertain) && <div className="reconcile-box"><button type="button" className="button compact" disabled={refreshing} onClick={() => { void refresh() }}><RefreshCw size={13} className={refreshing ? 'spin' : ''} />{original ? 'Load latest configuration (replaces draft)' : 'Refresh server list'}</button>{checkedList && <><p className="field-help">Currently saved: {checkedList.length ? checkedList.map(server => server.name).join(', ') : 'no servers'}. Check whether this server is already included.</p><label className="retry-confirm"><input type="checkbox" checked={confirmedRetry} onChange={event => setConfirmedRetry(event.target.checked)} />Checked; resubmit anyway</label></>}{refreshError && <p className="field-error" role="alert">{refreshError}</p>}</div>}
    <div className="dialog-actions"><button type="button" className="button" onClick={onCancel}>Cancel</button><button type="submit" className="button primary" disabled={savePending || conflict || (uncertain && !confirmedRetry)}>{savePending ? <LoaderCircle size={15} className="spin" /> : <Save size={15} />}{savePending ? 'Saving…' : 'Save server'}</button></div>
  </form>
}

export function MCPImportForm({ onSaved, onCancel }: { onSaved: (summary: string) => void; onCancel: () => void }) {
  const client = useQueryClient()
  const [text, setText] = useState('')
  const [validation, setValidation] = useState('')
  const [checkedList, setCheckedList] = useState<MCPServer[] | null>(null)
  const [confirmedRetry, setConfirmedRetry] = useState(false)
  const [refreshError, setRefreshError] = useState('')
  const [refreshing, setRefreshing] = useState(false)
  const importPending = useIsMutating({ mutationKey: ['mcp-import'] }) > 0
  const importing = useMutation({ mutationKey: ['mcp-import'], mutationFn: (document: unknown) => mcpAPI.import(document), networkMode: 'always', retry: false, onSuccess: async result => { await client.invalidateQueries({ queryKey: serverKeys.all }); onSaved(importSummary(result)) } })
  const uncertain = importing.error instanceof MCPError && importing.error.uncertain
  function submit(event: FormEvent) {
    event.preventDefault()
    if (importPending || uncertain && !confirmedRetry) return
    let document: unknown
    try { document = JSON.parse(text) } catch { setValidation('Enter a valid JSON configuration.'); return }
    setValidation(''); setConfirmedRetry(false); setCheckedList(null); importing.mutate(document)
  }
  async function refresh() {
    setRefreshing(true); setRefreshError('')
    try { const latest = await mcpAPI.list(); client.setQueryData(serverKeys.all, latest); setCheckedList(latest) }
    catch (error) { setRefreshError(displayError(error)) }
    finally { setRefreshing(false) }
  }
  return <form className="dialog-form mcp-form" onSubmit={submit} noValidate><label htmlFor="mcp-import">MCP configuration</label><textarea id="mcp-import" aria-invalid={!!validation} aria-describedby={validation ? 'mcp-import-error' : undefined} rows={10} value={text} onChange={event => { setText(event.target.value); setValidation('') }} placeholder={'{\n  "mcpServers": {\n    "server-name": { "command": "python", "args": [] }\n  }\n}'} spellCheck={false} /><p className="field-help">Validated as a batch and saved together as disabled; nothing is executed. stdio and Streamable HTTP are supported, with env and headers; values under names such as API_KEY, *_TOKEN or Authorization are saved to the macOS Keychain. SSE, npx and uvx are not supported.</p>{(validation || importing.isError) && <p id="mcp-import-error" role="alert" className="field-error">{validation || displayError(importing.error)}</p>}{uncertain && <div className="reconcile-box"><button type="button" className="button compact" disabled={refreshing} onClick={() => { void refresh() }}><RefreshCw size={13} />Refresh server list</button>{checkedList && <><p className="field-help">Currently saved: {checkedList.length ? checkedList.map(server => server.name).join(', ') : 'no servers'}.</p><label className="retry-confirm"><input type="checkbox" checked={confirmedRetry} onChange={event => setConfirmedRetry(event.target.checked)} />Checked; resubmit anyway</label></>}{refreshError && <p className="field-error" role="alert">{refreshError}</p>}</div>}<div className="dialog-actions"><button type="button" className="button" onClick={onCancel}>Cancel</button><button type="submit" className="button primary" disabled={importPending || uncertain && !confirmedRetry}>{importPending && <LoaderCircle size={15} className="spin" />}{importPending ? 'Importing…' : 'Import servers'}</button></div></form>
}
