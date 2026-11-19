import { useState, type ReactNode } from 'react'
import { useIsMutating } from '@tanstack/react-query'
import { Check, LoaderCircle, PenLine, RefreshCw, Trash2, X } from 'lucide-react'
import { EmptyState, Modal, ResourceIcon } from '../components'
import { displayError } from '../api/mcp'
import { ToolError, fileName, toolErrorText, toolStatus, toolsAPI, useToolMutation, useTools, type Tool } from '../api/tools'
import { ToolForm } from './ToolForms'

// Turning a Tool on needs a passed test; turning it off never does.
const lockReason = (tool: Tool) => tool.enabled || tool.tested ? '' : 'Test the tool first'

// The list row and the detail each show the switch, its lock reason and its saving / error line.
function ToolSwitch({ tool, stale, children }: { tool: Tool; stale: boolean; children: ReactNode }) {
  const toggle = useToolMutation(tool.id, (enabled: boolean) => toolsAPI.enabled(tool.id, tool.version, enabled), 'enabled')
  const reason = lockReason(tool)
  return <div className="mcp-row-wrap"><div className="resource-row">{children}<button type="button" role="switch" aria-checked={tool.enabled} aria-label={`Enable ${tool.name}`} title={reason || undefined} disabled={!!reason || toggle.isPending || stale} className={`switch ${tool.enabled ? 'checked' : ''}`} onClick={() => toggle.mutate(!tool.enabled)}><span /></button></div>
    {toggle.isPending && <p className="row-help" role="status">Saving switch…</p>}{toggle.isError && <p className="row-error" role="alert">{displayError(toggle.error)}</p>}</div>
}

export function ToolRow({ tool, onOpen, stale }: { tool: Tool; onOpen: () => void; stale: boolean }) {
  return <ToolSwitch tool={tool} stale={stale}><span className="row-disclosure" aria-hidden="true" /><button type="button" className="resource-icon-open" tabIndex={-1} aria-hidden="true" onClick={onOpen}><ResourceIcon name={tool.name} /></button><button type="button" className="resource-name" aria-label={tool.name} onClick={onOpen}><span>{tool.name}</span><small>{toolStatus(tool)}</small></button></ToolSwitch>
}

export default function ToolDetail({ id, onDeleted, onRenamed }: { id: string; onDeleted: () => void; onRenamed: (tool: Tool) => void }) {
  const query = useTools()  // the list carries the whole Tool, so the detail reads (and refreshes) the list
  const [editing, setEditing] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [notice, setNotice] = useState('')
  const testing = useToolMutation(id, (version: number) => toolsAPI.test(id, version), 'test')
  const testPending = useIsMutating({ mutationKey: ['tool-operation', id, 'test'] }) > 0
  const removal = useToolMutation(id, (version: number) => toolsAPI.remove(id, version), 'remove')
  const tool = query.data?.find(item => item.id === id)
  const stale = query.isError || [testing.error, removal.error].some(error => error instanceof ToolError && error.uncertain)
  if (query.isPending) return <div className="mcp-loading" role="status"><LoaderCircle size={18} className="spin" />Loading tool…</div>
  if (!tool) return <div className="mcp-load-error"><p role="alert">{query.isError ? displayError(query.error) : 'This tool no longer exists. Refresh the list.'}</p><button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={14} />Retry</button></div>
  const result = tool.tool
  async function remove() {
    try { await removal.mutateAsync(tool!.version); setDeleting(false); onDeleted() } catch { /* confirmation stays open on failure */ }
  }
  return <>
    {query.isError && <p className="field-error" role="alert">Tool refresh failed; showing the last loaded data. {displayError(query.error)}</p>}
    <div className="detail-facts"><div><span>Status</span><strong>{toolStatus(tool)}</strong></div><div><span>Function</span><strong>{tool.config.function}() in {fileName(tool.config.file)}</strong></div><div><span>File</span><strong>{tool.config.file}</strong></div><div><span>Run policy</span><strong>One process per call</strong></div></div>
    <ToolSwitch tool={tool} stale={stale || testPending}><span className="resource-name"><span>Expose to Agents</span><small>Agents see this tool while it is on.</small></span></ToolSwitch>
    <p className="detail-copy">{tool.description || result?.description || `Runs ${tool.config.function}() from ${fileName(tool.config.file)}.`}</p>
    <div className="mcp-detail-actions"><button type="button" className="button primary" disabled={testPending || removal.isPending || stale} onClick={() => { setNotice(''); testing.mutate(tool.version) }}>{testPending ? <LoaderCircle size={15} className="spin" /> : <RefreshCw size={15} />}{testPending ? 'Testing…' : 'Test'}</button><button type="button" className="button" disabled={removal.isPending} onClick={() => setEditing(true)}><PenLine size={14} />Edit tool</button><button type="button" className="button subtle-danger" disabled={removal.isPending} onClick={() => setDeleting(true)}><Trash2 size={14} />Delete tool</button></div>
    {testing.isError ? <p className="endpoint-result failed" role="alert"><X size={13} />{displayError(testing.error)}</p> : tool.last_error ? <p className="endpoint-result failed" role="alert"><X size={13} />Last error: {toolErrorText(tool.last_error.code)}</p>
      : tool.tested && result && <p className="endpoint-result ok" role="status"><Check size={13} />Test passed with {result.interpreter.path} (Python {result.interpreter.version}).</p>}
    {stale && <button type="button" className="button compact" disabled={query.isFetching} onClick={() => { testing.reset(); removal.reset(); void query.refetch() }}><RefreshCw size={13} className={query.isFetching ? 'spin' : ''} />Refresh tool state</button>}
    <section className="mcp-tools" aria-labelledby="tool-schema-title"><div className="tools-heading"><h3 id="tool-schema-title">Parameters</h3>{result && <span>Gateway name {result.gateway_name}</span>}</div>
      {result ? <pre className="diagnostic-result" tabIndex={0} aria-labelledby="tool-schema-title">{JSON.stringify(result.input_schema, null, 2)}</pre> : <EmptyState title="Parameters appear after a test" detail="A test imports the file with its interpreter and reads the function's signature." />}
    </section>
    {notice && <p role="status" className="mcp-notice">{notice}</p>}
    <Modal open={editing} onOpenChange={setEditing} title="Edit tool" description="Changes to the file, function or advanced options are tested on save." className="mcp-dialog"><ToolForm key={editing ? `edit-${id}` : 'closed'} initial={tool} onSaved={saved => { setEditing(false); setNotice(saved.last_error ? 'Tool saved; the test failed.' : 'Tool saved.'); onRenamed(saved) }} onCancel={() => setEditing(false)} /></Modal>
    <Modal open={deleting} onOpenChange={setDeleting} title="Delete tool?" description={`This deletes "${tool.name}" and its saved secrets. The .py file is not touched.`}><p className="form-note">Agents stop seeing this tool right away.</p>{removal.isError && <p role="alert" className="field-error">{displayError(removal.error)}</p>}<div className="dialog-actions"><button type="button" className="button" onClick={() => setDeleting(false)}>Cancel</button><button type="button" className="button danger" disabled={removal.isPending || stale || testPending} onClick={() => { void remove() }}>{removal.isPending && <LoaderCircle size={14} className="spin" />}Confirm delete</button></div></Modal>
  </>
}
