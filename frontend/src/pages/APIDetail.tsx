import { Fragment, useState } from 'react'
import { useIsMutating, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, ChevronRight, LoaderCircle, PenLine, RefreshCw, Trash2, X } from 'lucide-react'
import { EmptyState, Modal, ResourceIcon, siteIcon } from '../components'
import { APIError, authLabel, connectionKeys, connectionStatus, connectionsAPI, disabledReason, safeTestError, useConnectionMutation, type APIConnection, type TestResult } from '../api/api'
import { displayError } from '../api/mcp'
import { APIForm } from './APIForms'

// v0.30.2: endpointList lays out the folded endpoint rows (the Resources page shows them in the user's display order).
export function APIRow({ connection, onOpen, onOpenEndpoint, endpointList, stale }: { connection: APIConnection; onOpen: () => void; onOpenEndpoint?: (name: string) => void; endpointList?: (rows: { key: string; node: React.ReactNode }[]) => React.ReactNode; stale: boolean }) {
  const toggle = useConnectionMutation(connection.id, (enabled: boolean) => connectionsAPI.enabled(connection.id, connection.version, enabled))
  const client = useQueryClient()
  const [refreshError, setRefreshError] = useState('')
  const [open, setOpen] = useState(false)  // P9: a connection with several endpoints folds them under its row
  // P9 (user 2026-11-03): each folded endpoint has its own "expose to Agents" switch; only that flag changes, so no retest.
  const exposure = useConnectionMutation(connection.id, (name: string) => connectionsAPI.edit(connection.id, { expected_version: connection.version,
    endpoints: connection.endpoints.map(({ gateway_name: _, ...endpoint }) => endpoint.name === name ? { ...endpoint, enabled: !endpoint.enabled } : endpoint) }), 'exposure')
  const reason = connection.enabled ? '' : disabledReason(connection)
  const uncertain = toggle.error instanceof APIError && toggle.error.uncertain
  async function refresh() {
    setRefreshError('')
    try {
      const latest = await connectionsAPI.get(connection.id)
      client.setQueryData(connectionKeys.detail(connection.id), latest)
      client.setQueryData<APIConnection[]>(connectionKeys.all, old => old?.map(item => item.id === connection.id ? latest : item))
      toggle.reset()
    } catch (error) { setRefreshError(displayError(error)) }
  }
  const grouped = connection.endpoints.length > 0  // user 2026-11-26: one endpoint expands too
  const exposed = connection.endpoints.filter(endpoint => endpoint.enabled).length
  const panel = `api-endpoints-${connection.id}`
  // P13 (user 2026-11-06): the name opens the connection; the left chevron and the count line expand its endpoints.
  return <div className="mcp-row-wrap"><div className="resource-row">
    {grouped ? <button type="button" className="row-disclosure" aria-expanded={open} aria-controls={panel} aria-label={`Show endpoints of ${connection.name}`} onClick={() => setOpen(!open)}><ChevronRight className={`collection-chevron ${open ? 'open' : ''}`} size={14} /></button> : <span className="row-disclosure" aria-hidden="true" />}
    <button type="button" className="resource-icon-open" tabIndex={-1} aria-hidden="true" onClick={onOpen}><ResourceIcon name={connection.name} icon={siteIcon(connection.base_url)} /></button>
    {grouped ? <div className="resource-name resource-split"><button type="button" className="resource-open" aria-label={connection.name} onClick={onOpen}><span>{connection.name}</span></button><button type="button" className="resource-count" aria-expanded={open} aria-controls={panel} onClick={() => setOpen(!open)}><small>{connectionStatus(connection)} · {exposed} of {connection.endpoints.length} endpoints enabled</small></button></div>
      : <button type="button" className="resource-name" aria-label={connection.name} onClick={onOpen}><span>{connection.name}</span><small>{connectionStatus(connection)}</small></button>}
    <button type="button" role="switch" aria-checked={connection.enabled} aria-label={`Enable ${connection.name}`} aria-describedby={reason ? `api-enable-${connection.id}` : undefined} title={reason || undefined} disabled={!!reason || toggle.isPending || stale || uncertain} className={`switch ${connection.enabled ? 'checked' : ''}`} onClick={() => toggle.mutate(!connection.enabled)}><span /></button></div>
    {grouped && open && <div className="endpoint-rows" id={panel}>{(endpointList ?? (rows => rows.map(row => <Fragment key={row.key}>{row.node}</Fragment>)))(connection.endpoints.map(endpoint => ({ key: endpoint.name, node: <div className="endpoint-row"><button type="button" className="endpoint-open" onClick={() => (onOpenEndpoint ? onOpenEndpoint(endpoint.name) : onOpen())}><strong>{endpoint.name}</strong><small>{endpoint.capability ?? `${endpoint.method} ${endpoint.path}`}</small></button><button type="button" role="switch" aria-checked={endpoint.enabled} aria-label={`Expose ${endpoint.name} to Agents`} disabled={exposure.isPending || stale} className={`switch ${endpoint.enabled ? 'checked' : ''}`} onClick={() => exposure.mutate(endpoint.name)}><span /></button></div> })))}</div>}
    {reason && <p id={`api-enable-${connection.id}`} className="row-help">{reason}</p>}{toggle.isPending && <p className="row-help" role="status">Saving switch…</p>}{toggle.isError && <div className="row-error"><p role="alert">{displayError(toggle.error)}</p>{uncertain && <button type="button" className="text-button" onClick={() => { void refresh() }}>Refresh connection state</button>}</div>}{refreshError && <p className="row-error" role="alert">{refreshError}</p>}</div>
}

export default function APIDetail({ id, onDeleted, onRenamed }: { id: string; onDeleted: () => void; onRenamed: (item: APIConnection) => void }) {
  const query = useQuery({ queryKey: connectionKeys.detail(id), queryFn: () => connectionsAPI.get(id), networkMode: 'always', retry: false, refetchOnMount: 'always' })
  const [editing, setEditing] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [notice, setNotice] = useState('')
  // P9 (user 2026-11-03): each endpoint shows its own spinner and its own last test result.
  const [running, setRunning] = useState<string | null>(null)
  const [results, setResults] = useState<Record<string, { ok: boolean; text: string; body?: string; truncated?: boolean }>>({})
  const testing = useConnectionMutation(id, (input: { version: number; endpoint: string }) => connectionsAPI.test(id, input.version, input.endpoint), 'test')
  const testPending = useIsMutating({ mutationKey: ['api-connection-operation', id, 'test'] }) > 0
  const removal = useConnectionMutation(id, (version: number) => connectionsAPI.remove(id, version))
  const connection = query.data
  const uncertain = [testing.error, removal.error].some(error => error instanceof APIError && error.uncertain)
  const stale = query.isError || uncertain
  if (query.isPending) return <div className="mcp-loading" role="status"><LoaderCircle size={18} className="spin" />Loading connection…</div>
  if (!connection) return <div className="mcp-load-error"><p role="alert">{displayError(query.error)}</p><button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={14} />Retry</button></div>
  async function test(endpoint: string) {
    setNotice(''); setRunning(endpoint)
    try {
      const result = (await testing.mutateAsync({ version: connection!.version, endpoint }) as { test_result?: TestResult } | undefined)?.test_result
      setResults(previous => ({ ...previous, [endpoint]: { ok: true, text: result ? `Passed · HTTP ${result.status} · ${(result.duration_ms / 1000).toFixed(1)} s` : 'Passed', body: result?.body, truncated: result?.truncated } }))
    } catch (error) { setResults(previous => ({ ...previous, [endpoint]: { ok: false, text: displayError(error) } })) }
    finally { setRunning(null) }
  }
  async function remove() {
    try { await removal.mutateAsync(connection!.version); setDeleting(false); onDeleted() } catch { /* confirmation stays open on failure */ }
  }
  return <>
    {query.isError && <p className="field-error" role="alert">Connection refresh failed; showing the last loaded data. {displayError(query.error)}</p>}
    <div className="detail-facts"><div><span>Status</span><strong>{connectionStatus(connection)}</strong></div><div><span>Service address</span><strong>{connection.base_url}</strong></div><div><span>Authentication</span><strong>{authLabel(connection.auth)}</strong></div><div><span>Forwarding policy</span><strong>Forwards on demand</strong></div></div>
    <p className="detail-copy">{connection.description || 'Requests are forwarded to this service only during a test or an Agent call; the hub injects credentials, does not parse the protocol and keeps no standing connection.'}</p>
    <div className="mcp-detail-actions"><button type="button" className="button" disabled={removal.isPending} onClick={() => setEditing(true)}><PenLine size={14} />Edit connection</button><button type="button" className="button subtle-danger" disabled={removal.isPending} onClick={() => setDeleting(true)}><Trash2 size={14} />Delete connection</button></div>
    {connection.last_error && !testing.isError && <p className="field-error" role="alert">{safeTestError(connection.last_error)}</p>}
    {stale && <button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={13} className={query.isFetching ? 'spin' : ''} />Refresh connection state</button>}
    <section className="mcp-tools" aria-labelledby="api-endpoints-title"><div className="tools-heading"><h3 id="api-endpoints-title">Endpoints</h3><span>{connection.endpoints.length} endpoints</span></div><p className="field-help">Test any endpoint with its sample request to enable the connection; only exposed endpoints become gateway tools.</p>
      {connection.endpoints.length ? <div className="tool-list">{connection.endpoints.map(endpoint => <div className="tool-option endpoint-item" key={endpoint.name}><span><strong>{endpoint.name}</strong><small>{endpoint.method} {endpoint.path}{endpoint.capability ? ` · ${endpoint.capability}` : ''}{endpoint.enabled ? '' : ' · not exposed'}{endpoint.sample ? '' : ' · no sample request'}{endpoint.description ? `\n${endpoint.description}` : ''}</small></span><button type="button" className="button compact" aria-label={`Test ${endpoint.name}`} disabled={testPending || removal.isPending || stale || !endpoint.sample} onClick={() => { void test(endpoint.name) }}>{running === endpoint.name ? <LoaderCircle size={13} className="spin" /> : <RefreshCw size={13} />}Test</button>{results[endpoint.name] && <div className={`endpoint-result ${results[endpoint.name].ok ? 'ok' : 'failed'}`} role={results[endpoint.name].ok ? 'status' : 'alert'}>{results[endpoint.name].ok ? <Check size={13} /> : <X size={13} />}{results[endpoint.name].text}{results[endpoint.name].body !== undefined && <details><summary>Response{results[endpoint.name].truncated ? ' (first 4 KB)' : ''}</summary><pre>{results[endpoint.name].body}</pre></details>}</div>}</div>)}</div> : <EmptyState title="This connection has no endpoints" detail="Edit the connection to add endpoints." />}
    </section>
    {notice && <p role="status" className="mcp-notice">{notice}</p>}
    <Modal open={editing} onOpenChange={setEditing} title="Edit connection" description="Changing the address, authentication or headers requires a new test. Saving does not go online." className="mcp-dialog"><APIForm key={editing ? `edit-${id}` : 'closed'} initial={connection} onSaved={saved => { setEditing(false); setNotice('Connection saved; if the address, authentication or headers changed, test it again.'); onRenamed(saved) }} onCancel={() => setEditing(false)} /></Modal>
    <Modal open={deleting} onOpenChange={setDeleting} title="Delete connection?" description={`This deletes "${connection.name}" and all of its endpoints. Credentials are kept.`}><p className="form-note">New tool calls to this connection are refused after deletion.</p>{removal.isError && <p role="alert" className="field-error">{displayError(removal.error)}</p>}{uncertain && <button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}>Refresh connection state</button>}<div className="dialog-actions"><button type="button" className="button" onClick={() => setDeleting(false)}>Cancel</button><button type="button" className="button danger" disabled={removal.isPending || stale || testPending} onClick={() => { void remove() }}>{removal.isPending && <LoaderCircle size={14} className="spin" />}Confirm delete</button></div></Modal>
  </>
}
