import { useState, type FormEvent } from 'react'
import { useIsMutating, useMutation, useQueryClient } from '@tanstack/react-query'
import { LoaderCircle, RefreshCw, Save } from 'lucide-react'
import { MCPError, displayError, mcpAPI, serverKeys, type MCPConfig, type MCPServer } from '../api/mcp'

interface Fields { name: string; description: string; transport: MCPConfig['transport']; command: string; args: string; cwd: string; url: string }
const fieldsFor = (server?: MCPServer): Fields => ({ name: server?.name ?? '', description: server?.description ?? '', transport: server?.config.transport ?? 'stdio', command: server?.config.transport === 'stdio' ? server.config.command : '', args: server?.config.transport === 'stdio' ? server.config.args.join('\n') : '', cwd: server?.config.transport === 'stdio' ? server.config.cwd ?? '' : '', url: server?.config.transport === 'streamable-http' ? server.config.url : '' })
function configFor(fields: Fields, original?: MCPConfig): MCPConfig {
  if (fields.transport === 'streamable-http') return { transport: 'streamable-http', url: original?.transport === 'streamable-http' && fields.url === original.url ? original.url : fields.url.trim() }
  const previous = original?.transport === 'stdio' ? original : undefined
  // A multiline form cannot represent every structured argument. Preserve the
  // original array until this field changes, including empty/newline arguments.
  const args = previous && fields.args === previous.args.join('\n') ? previous.args : fields.args === '' ? [] : fields.args.split(/\r?\n/)
  const command = previous && fields.command === previous.command ? previous.command : fields.command.trim()
  const cwd = previous && fields.cwd === (previous.cwd ?? '') ? previous.cwd : fields.cwd.trim() || undefined
  return { transport: 'stdio', command, args, ...(cwd !== undefined ? { cwd } : {}) }
}

export function MCPForm({ initial, onSaved, onCancel }: { initial?: MCPServer; onSaved: (server: MCPServer) => void; onCancel: () => void }) {
  const client = useQueryClient()
  const [fields, setFields] = useState(() => fieldsFor(initial))
  const [original, setOriginal] = useState(initial)
  const [validation, setValidation] = useState<{ field: 'name' | 'command' | 'url'; message: string } | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  const [refreshError, setRefreshError] = useState('')
  const [confirmedRetry, setConfirmedRetry] = useState(false)
  const [checkedList, setCheckedList] = useState<MCPServer[] | null>(null)
  const savePending = useIsMutating({ mutationKey: initial ? ['mcp-edit', initial.id] : ['mcp-add'] }) > 0
  const save = useMutation({ mutationKey: initial ? ['mcp-edit', initial.id] : ['mcp-add'], mutationFn: async () => {
    const config = configFor(fields, original?.config)
    if (!original) return mcpAPI.add({ name: fields.name.trim(), description: fields.description, config })
    const changedConfig = JSON.stringify(config) !== JSON.stringify(configFor(fieldsFor(original), original.config))
    return mcpAPI.edit(original.id, { expected_version: original.version, name: fields.name.trim(), description: fields.description, ...(changedConfig ? { config } : {}) })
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
    setValidation(null); setConfirmedRetry(false); setCheckedList(null); save.mutate()
  }
  async function refresh() {
    setRefreshing(true); setRefreshError('')
    try {
      if (original) {
        const latest = await mcpAPI.get(original.id)
        client.setQueryData(serverKeys.detail(original.id), latest)
        setOriginal(latest); setFields(fieldsFor(latest)); save.reset()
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
    {fields.transport === 'stdio' ? <><label htmlFor="mcp-command">Launch command</label><input id="mcp-command" aria-invalid={validation?.field === 'command'} aria-describedby={validation?.field === 'command' ? 'mcp-form-error' : undefined} value={fields.command} onChange={event => change('command', event.target.value)} placeholder="An installed executable" autoComplete="off" spellCheck={false} /><p className="field-help">Use an installed MCP command or a script inside the project; nothing is downloaded or installed.</p><label htmlFor="mcp-args">Arguments (one per line)</label><textarea id="mcp-args" rows={3} value={fields.args} onChange={event => change('args', event.target.value)} spellCheck={false} /><details className="advanced-fields"><summary>Advanced options</summary><label htmlFor="mcp-cwd">Working directory <span className="optional">optional</span></label><input id="mcp-cwd" value={fields.cwd} onChange={event => change('cwd', event.target.value)} placeholder="Defaults to the workspace root" autoComplete="off" spellCheck={false} /></details></> : <><label htmlFor="mcp-url">Server address</label><input id="mcp-url" type="url" aria-invalid={validation?.field === 'url'} aria-describedby={validation?.field === 'url' ? 'mcp-form-error' : undefined} value={fields.url} onChange={event => change('url', event.target.value)} placeholder="http://127.0.0.1:<port>/mcp" autoComplete="off" spellCheck={false} /><p className="field-help">Streamable HTTP is supported; authentication and SSE are not at this stage.</p></>}
    {initial && <p className="form-note">After a connection configuration change the server is disabled, its tools are cleared and a new test is required; changing only the name or description keeps the test result.</p>}
    {(validation || save.isError) && <p id="mcp-form-error" className="field-error" role="alert">{validation?.message || displayError(save.error)}</p>}
    {(conflict || uncertain) && <div className="reconcile-box"><button type="button" className="button compact" disabled={refreshing} onClick={() => { void refresh() }}><RefreshCw size={13} className={refreshing ? 'spin' : ''} />{original ? 'Load latest configuration (replaces draft)' : 'Refresh server list'}</button>{checkedList && <><p className="field-help">Currently saved: {checkedList.length ? checkedList.map(server => server.name).join(', ') : 'no servers'}. Check whether this server is already included.</p><label className="retry-confirm"><input type="checkbox" checked={confirmedRetry} onChange={event => setConfirmedRetry(event.target.checked)} />Checked; resubmit anyway</label></>}{refreshError && <p className="field-error" role="alert">{refreshError}</p>}</div>}
    <div className="dialog-actions"><button type="button" className="button" onClick={onCancel}>Cancel</button><button type="submit" className="button primary" disabled={savePending || conflict || (uncertain && !confirmedRetry)}>{savePending ? <LoaderCircle size={15} className="spin" /> : <Save size={15} />}{savePending ? 'Saving…' : 'Save server'}</button></div>
  </form>
}

export function MCPImportForm({ onSaved, onCancel }: { onSaved: () => void; onCancel: () => void }) {
  const client = useQueryClient()
  const [text, setText] = useState('')
  const [validation, setValidation] = useState('')
  const [checkedList, setCheckedList] = useState<MCPServer[] | null>(null)
  const [confirmedRetry, setConfirmedRetry] = useState(false)
  const [refreshError, setRefreshError] = useState('')
  const [refreshing, setRefreshing] = useState(false)
  const importPending = useIsMutating({ mutationKey: ['mcp-import'] }) > 0
  const importing = useMutation({ mutationKey: ['mcp-import'], mutationFn: (document: unknown) => mcpAPI.import(document), networkMode: 'always', retry: false, onSuccess: async () => { await client.invalidateQueries({ queryKey: serverKeys.all }); onSaved() } })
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
  return <form className="dialog-form mcp-form" onSubmit={submit} noValidate><label htmlFor="mcp-import">MCP configuration</label><textarea id="mcp-import" aria-invalid={!!validation} aria-describedby={validation ? 'mcp-import-error' : undefined} rows={10} value={text} onChange={event => { setText(event.target.value); setValidation('') }} placeholder={'{\n  "mcpServers": {\n    "server-name": { "command": "python", "args": [] }\n  }\n}'} spellCheck={false} /><p className="field-help">Validated as a batch and saved together as disabled; nothing is executed. stdio and Streamable HTTP are supported; env, headers, SSE and authentication fields are not.</p>{(validation || importing.isError) && <p id="mcp-import-error" role="alert" className="field-error">{validation || displayError(importing.error)}</p>}{uncertain && <div className="reconcile-box"><button type="button" className="button compact" disabled={refreshing} onClick={() => { void refresh() }}><RefreshCw size={13} />Refresh server list</button>{checkedList && <><p className="field-help">Currently saved: {checkedList.length ? checkedList.map(server => server.name).join(', ') : 'no servers'}.</p><label className="retry-confirm"><input type="checkbox" checked={confirmedRetry} onChange={event => setConfirmedRetry(event.target.checked)} />Checked; resubmit anyway</label></>}{refreshError && <p className="field-error" role="alert">{refreshError}</p>}</div>}<div className="dialog-actions"><button type="button" className="button" onClick={onCancel}>Cancel</button><button type="submit" className="button primary" disabled={importPending || uncertain && !confirmedRetry}>{importPending && <LoaderCircle size={15} className="spin" />}{importPending ? 'Importing…' : 'Import servers'}</button></div></form>
}
