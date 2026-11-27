import { useRef, useState, type MouseEvent } from 'react'
import { useIsMutating, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, LoaderCircle, PenLine, RefreshCw, Save, Trash2 } from 'lucide-react'
import { EmptyState, Modal, ResourceIcon } from '../components'
import { MCPError, disabledReason, displayError, mcpAPI, openSignIn, serverKeys, serverStatus, safeTestError, useServerMutation, type MCPServer } from '../api/mcp'
import { MCPForm } from './MCPForms'

export function MCPRow({ server, onOpen, stale }: { server: MCPServer; onOpen: () => void; stale: boolean }) {
  const toggle = useServerMutation(server.id, (enabled: boolean) => mcpAPI.enabled(server.id, server.version, enabled))
  const client = useQueryClient()
  const [refreshError, setRefreshError] = useState('')
  const reason = server.enabled ? '' : disabledReason(server)
  const uncertain = toggle.error instanceof MCPError && toggle.error.uncertain
  async function refresh() {
    setRefreshError('')
    try {
      const latest = await mcpAPI.get(server.id)
      client.setQueryData(serverKeys.detail(server.id), latest)
      client.setQueryData<MCPServer[]>(serverKeys.all, old => old?.map(item => item.id === server.id ? latest : item))
      toggle.reset()
    } catch (error) { setRefreshError(displayError(error)) }
  }
  return <div className="mcp-row-wrap"><div className="resource-row"><span className="row-disclosure" aria-hidden="true" /><button type="button" className="resource-icon-open" tabIndex={-1} aria-hidden="true" onClick={onOpen}><ResourceIcon name={server.name} icon={server.icon} /></button><button type="button" className="resource-name" aria-label={server.name} onClick={onOpen}><span>{server.name}</span><small>{serverStatus(server)}</small></button><button type="button" role="switch" aria-checked={server.enabled} aria-label={`Enable ${server.name}`} aria-describedby={reason ? `mcp-enable-${server.id}` : undefined} title={reason || undefined} disabled={!!reason || toggle.isPending || stale || uncertain} className={`switch ${server.enabled ? 'checked' : ''}`} onClick={() => toggle.mutate(!server.enabled)}><span /></button></div>{reason && <p id={`mcp-enable-${server.id}`} className="row-help">{reason}</p>}{toggle.isPending && <p className="row-help" role="status">Saving switch…</p>}{toggle.isError && <div className="row-error"><p role="alert">{displayError(toggle.error)}</p>{uncertain && <button type="button" className="text-button" onClick={() => { void refresh() }}>Refresh server state</button>}</div>}{refreshError && <p className="row-error" role="alert">{refreshError}</p>}</div>
}

/** P22: sign-in of an OAuth server; the page opens in the system browser and the backend finishes on its own. */
function useSignIn(id: string) {
  const start = useServerMutation(id, async ({ version, tab }: { version: number; tab: Window | null }) => {
    try { openSignIn(await mcpAPI.signIn(id, version), tab) } catch (error) { tab?.close(); throw error }
    return mcpAPI.get(id)
  }, 'sign-in')
  const cancel = useServerMutation(id, async () => { await mcpAPI.cancelSignIn(id); return mcpAPI.get(id) }, 'sign-in')
  const signOut = useServerMutation(id, async (version: number) => { await mcpAPI.signOut(id, version); return mcpAPI.get(id) }, 'sign-in')
  return { start, cancel, signOut, busy: start.isPending || cancel.isPending || signOut.isPending, error: start.error ?? cancel.error ?? signOut.error }
}

export default function MCPDetail({ id, onDeleted, onRenamed }: { id: string; onDeleted: () => void; onRenamed: (server: MCPServer) => void }) {
  const query = useQuery({ queryKey: serverKeys.detail(id), queryFn: () => mcpAPI.get(id), networkMode: 'always', retry: false, refetchOnMount: 'always',
    refetchInterval: current => current.state.data?.oauth?.pending ? 2000 : false })
  const [editing, setEditing] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [draft, setDraft] = useState<{ version: number; names: string[] } | null>(null)
  // Tool descriptions show on hover in a top-layer popover (not clipped by the dialog); long ones scroll.
  const [tip, setTip] = useState<{ text: string; left: number; width: number; top?: number; bottom?: number } | null>(null)
  const hideTimer = useRef(0)
  function showTip(event: MouseEvent<HTMLElement>, text: string | null) {
    window.clearTimeout(hideTimer.current)
    if (!text) { setTip(null); return }
    const box = event.currentTarget.getBoundingClientRect()
    const below = window.innerHeight - box.bottom > 220
    setTip({ text, left: box.left + 24, width: Math.max(box.width - 24, 220), ...(below ? { top: box.bottom + 2 } : { bottom: window.innerHeight - box.top + 2 }) })
  }
  const hideTip = () => { window.clearTimeout(hideTimer.current); hideTimer.current = window.setTimeout(() => setTip(null), 150) }
  const [notice, setNotice] = useState('')
  const [refreshError, setRefreshError] = useState('')
  const testing = useServerMutation(id, (version: number) => mcpAPI.test(id, version), 'test')
  const testPending = useIsMutating({ mutationKey: ['mcp-server-operation', id, 'test'] }) > 0
  const selection = useServerMutation(id, (input: { version: number; names: string[] }) => mcpAPI.tools(id, input.version, input.names))
  const removal = useServerMutation(id, (version: number) => mcpAPI.remove(id, version))
  const signing = useSignIn(id)
  const server = query.data
  const uncertain = [testing.error, selection.error, removal.error].some(error => error instanceof MCPError && error.uncertain)
  const busy = testPending || selection.isPending || removal.isPending
  const stale = query.isError || uncertain
  async function refresh() {
    setRefreshError('')
    const result = await query.refetch()
    if (result.isError) { setRefreshError(displayError(result.error)); return }
    testing.reset(); selection.reset(); removal.reset()
  }
  if (query.isPending) return <div className="mcp-loading" role="status"><LoaderCircle size={18} className="spin" />Loading server…</div>
  if (!server) return <div className="mcp-load-error"><p role="alert">{displayError(query.error)}</p><button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={14} />Retry</button></div>
  const names = draft?.names ?? server.tools.filter(tool => tool.selected).map(tool => tool.name)
  const oauth = server.config.transport === 'streamable-http' && server.config.auth ? server.oauth ?? { signed_in: false, pending: false, client: null } : null
  const signBusy = signing.busy || busy || stale
  function choose(name: string, checked: boolean) {
    setNotice('')
    setDraft(previous => {
      const current = previous ?? { version: server!.version, names: server!.tools.filter(tool => tool.selected).map(tool => tool.name) }
      return { version: current.version, names: checked ? [...current.names.filter(item => item !== name), name] : current.names.filter(item => item !== name) }
    })
  }
  function chooseAll(checked: boolean) {
    setNotice('')
    setDraft(previous => ({ version: previous?.version ?? server!.version, names: checked ? server!.tools.map(tool => tool.name) : [] }))
  }
  async function test() {
    setNotice('')
    try { await testing.mutateAsync(server!.version); setNotice('Connection test passed. Review the tool selection and save it explicitly.') } catch { /* safe error is rendered below */ }
  }
  async function saveTools() {
    if (!draft) return
    setNotice('')
    try { await selection.mutateAsync(draft); setDraft(null); setNotice('Tool selection saved.') } catch { /* preserve the local draft */ }
  }
  async function remove() {
    try { await removal.mutateAsync(server!.version); setDeleting(false); onDeleted() } catch { /* confirmation stays open on failure */ }
  }
  return <>
    {query.isError && <p className="field-error" role="alert">Server refresh failed; showing the last loaded data. {displayError(query.error)}</p>}
    <div className="detail-facts"><div><span>Status</span><strong>{serverStatus(server)}{oauth && <>{' · '}<span className={`sign-state ${oauth.pending ? 'wait' : oauth.signed_in ? 'ok' : 'warn'}`}>{oauth.pending ? 'Waiting for sign-in…' : oauth.signed_in ? 'Signed in' : 'Not signed in'}</span><button type="button" className="text-button fact-action" disabled={signBusy} onClick={() => oauth.pending ? signing.cancel.mutate(undefined) : oauth.signed_in ? signing.signOut.mutate(server.version) : signing.start.mutate({ version: server.version, tab: window.supermeWindow ? null : window.open('', '_blank') })}>{oauth.pending ? 'Cancel sign-in' : oauth.signed_in ? 'Sign out' : 'Sign in'}</button></>}</strong></div><div><span>Transport</span><strong>{server.config.transport}</strong></div><div><span>Connection policy</span><strong>Connects on demand</strong></div></div>
    <p className="detail-copy">{server.description || 'Connects only for a connection test or a tool call and disconnects afterwards.'}{server.description && <><br />Connects only for a test or a call and disconnects afterwards.</>}</p>
    <div className="mcp-detail-actions"><button type="button" className="button primary" disabled={testPending || selection.isPending || removal.isPending || stale} onClick={() => { void test() }}>{testPending ? <LoaderCircle size={15} className="spin" /> : <RefreshCw size={15} />}{testPending ? 'Testing…' : 'Test connection'}</button><button type="button" className="button" disabled={removal.isPending} onClick={() => setEditing(true)}><PenLine size={14} />Edit configuration</button><button type="button" className="button subtle-danger" disabled={removal.isPending} onClick={() => setDeleting(true)}><Trash2 size={14} />Delete server</button></div>
    {signing.error && <p role="alert" className="field-error">{displayError(signing.error)}</p>}
    {testing.isError && <p role="alert" className="field-error">{displayError(testing.error)}</p>}
    {server.last_error && !testing.isError && <p className="field-error" role="alert">{server.last_error.code.startsWith('oauth_') ? server.last_error.message : safeTestError(server.last_error.code)}</p>}
    {(stale || uncertain) && <button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void refresh() }}><RefreshCw size={13} className={query.isFetching ? 'spin' : ''} />Refresh server state</button>}
    {refreshError && <p role="alert" className="field-error">{refreshError}</p>}
    <section className="mcp-tools" aria-labelledby="mcp-tools-title"><div className="tools-heading"><h3 id="mcp-tools-title">Tool selection</h3><span>{server.tools.length > 0 ? `${names.length} of ${server.tools.length} selected` : '0 tools'}{server.tools.length > 0 &&<button type="button" className="text-button select-all" disabled={selection.isPending || removal.isPending} onClick={() => chooseAll(names.length !== server.tools.length)}>{names.length === server.tools.length ? 'Clear all' : 'Select all'}</button>}</span></div><p className="field-help">Only the saved selection is exposed to Agents. The first successful test selects every tool and switches the server on; tools found by later tests start unselected.</p>
      {server.tools.length ? <div className="tool-list" onScroll={() => setTip(null)}>{server.tools.map(tool => <label className="tool-option" key={tool.name} onMouseEnter={event => showTip(event, tool.description)} onMouseLeave={hideTip}><input type="checkbox" aria-label={`Expose ${tool.name}`} checked={names.includes(tool.name)} onChange={event => choose(tool.name, event.target.checked)} disabled={selection.isPending || removal.isPending} /><span><strong>{tool.name}</strong></span></label>)}</div> : <EmptyState title={server.tested ? 'This server has no tools' : 'Tools appear after a test'} detail={server.tested ? 'Test again, or edit the connection configuration.' : 'Saving a server does not connect to it.'} />}
      {tip && <div className="tool-tip" role="tooltip" popover="manual" ref={node => { try { node?.showPopover() } catch { /* already open, or no popover support */ } }} style={{ left: tip.left, width: tip.width, top: tip.top, bottom: tip.bottom }} onMouseEnter={() => window.clearTimeout(hideTimer.current)} onMouseLeave={hideTip}>{tip.text}</div>}
      {selection.isError && <p role="alert" className="field-error">{displayError(selection.error)}</p>}
      {draft && draft.version !== server.version && <p className="field-help">The backend version has changed. Your tool draft is kept; reload and review the selection.</p>}
      {draft && <button type="button" className="text-button" disabled={busy} onClick={() => { setDraft(null); selection.reset(); setNotice('Loaded the tool selection saved by the backend.') }}>Reload tool selection (replaces draft)</button>}
      <div className="editor-save-row"><span className={`save-state ${draft ? 'unsaved' : ''}`}>{draft ? <><span className="small-dot" />Unsaved selection</> : <><Check size={13} />As saved by the backend</>}</span><button type="button" className="button" disabled={!draft || busy || stale || !server.tested || draft.version !== server.version} onClick={() => { void saveTools() }}>{selection.isPending ? <LoaderCircle size={14} className="spin" /> : <Save size={14} />}Save tool selection</button></div>
      {!server.tested && <p className="field-help">Test the connection before selecting tools.</p>}
    </section>
    {notice && <p role="status" className="mcp-notice">{notice}</p>}
    <Modal open={editing} onOpenChange={setEditing} title="Edit configuration" description="A saved connection configuration needs a new test. Saving neither connects nor executes." className="mcp-dialog"><MCPForm key={editing ? `edit-${id}` : 'closed'} initial={server} onSaved={saved => { setEditing(false); setNotice('Server saved; if the connection configuration changed, test it again.'); onRenamed(saved) }} onCancel={() => setEditing(false)} /></Modal>
    <Modal open={deleting} onOpenChange={setDeleting} title="Delete server?" description={`This deletes the configuration and tool selection of "${server.name}". No program is uninstalled and no third-party file is deleted.`}><p className="form-note">New tool calls to this server are refused after deletion.</p>{removal.isError && <p role="alert" className="field-error">{displayError(removal.error)}</p>}{uncertain && <button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void refresh() }}>Refresh server state</button>}<div className="dialog-actions"><button type="button" className="button" onClick={() => setDeleting(false)}>Cancel</button><button type="button" className="button danger" disabled={removal.isPending || stale || testPending || selection.isPending} onClick={() => { void remove() }}>{removal.isPending && <LoaderCircle size={14} className="spin" />}Confirm delete</button></div></Modal>
  </>
}
