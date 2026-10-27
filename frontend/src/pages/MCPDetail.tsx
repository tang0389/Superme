import { useState } from 'react'
import { useIsMutating, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, LoaderCircle, PenLine, RefreshCw, Save, Trash2 } from 'lucide-react'
import { EmptyState, Modal } from '../components'
import { MCPError, disabledReason, displayError, mcpAPI, serverKeys, serverStatus, safeTestError, useServerMutation, type MCPServer } from '../api/mcp'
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
  return <div className="mcp-row-wrap"><div className="resource-row"><span className="resource-icon"><span className="mcp-monogram">M</span></span><button type="button" className="resource-name" aria-label={server.name} onClick={onOpen}><span>{server.name}</span><small>{serverStatus(server)}</small></button><button type="button" role="switch" aria-checked={server.enabled} aria-label={`启用 ${server.name}`} aria-describedby={reason ? `mcp-enable-${server.id}` : undefined} title={reason || undefined} disabled={!!reason || toggle.isPending || stale || uncertain} className={`switch ${server.enabled ? 'checked' : ''}`} onClick={() => toggle.mutate(!server.enabled)}><span /></button></div>{reason && <p id={`mcp-enable-${server.id}`} className="row-help">{reason}</p>}{toggle.isPending && <p className="row-help" role="status">正在保存开关…</p>}{toggle.isError && <div className="row-error"><p role="alert">{displayError(toggle.error)}</p>{uncertain && <button type="button" className="text-button" onClick={() => { void refresh() }}>刷新服务状态</button>}</div>}{refreshError && <p className="row-error" role="alert">{refreshError}</p>}</div>
}

export default function MCPDetail({ id, onDeleted, onRenamed }: { id: string; onDeleted: () => void; onRenamed: (server: MCPServer) => void }) {
  const query = useQuery({ queryKey: serverKeys.detail(id), queryFn: () => mcpAPI.get(id), networkMode: 'always', retry: false, refetchOnMount: 'always' })
  const [editing, setEditing] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [draft, setDraft] = useState<{ version: number; names: string[] } | null>(null)
  const [notice, setNotice] = useState('')
  const [refreshError, setRefreshError] = useState('')
  const testing = useServerMutation(id, (version: number) => mcpAPI.test(id, version), 'test')
  const testPending = useIsMutating({ mutationKey: ['mcp-server-operation', id, 'test'] }) > 0
  const selection = useServerMutation(id, (input: { version: number; names: string[] }) => mcpAPI.tools(id, input.version, input.names))
  const removal = useServerMutation(id, (version: number) => mcpAPI.remove(id, version))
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
  if (query.isPending) return <div className="mcp-loading" role="status"><LoaderCircle size={18} className="spin" />正在读取服务…</div>
  if (!server) return <div className="mcp-load-error"><p role="alert">{displayError(query.error)}</p><button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={14} />重试</button></div>
  const names = draft?.names ?? server.tools.filter(tool => tool.selected).map(tool => tool.name)
  function choose(name: string, checked: boolean) {
    setNotice('')
    setDraft(previous => {
      const current = previous ?? { version: server!.version, names: server!.tools.filter(tool => tool.selected).map(tool => tool.name) }
      return { version: current.version, names: checked ? [...current.names.filter(item => item !== name), name] : current.names.filter(item => item !== name) }
    })
  }
  async function test() {
    setNotice('')
    try { await testing.mutateAsync(server!.version); setNotice('连接测试通过。请核对工具选择并显式保存。') } catch { /* safe error is rendered below */ }
  }
  async function saveTools() {
    if (!draft) return
    setNotice('')
    try { await selection.mutateAsync(draft); setDraft(null); setNotice('工具选择已保存。') } catch { /* preserve the local draft */ }
  }
  async function remove() {
    try { await removal.mutateAsync(server!.version); setDeleting(false); onDeleted() } catch { /* confirmation stays open on failure */ }
  }
  return <>
    {query.isError && <p className="field-error" role="alert">服务刷新失败；显示的是上次读取的数据。{displayError(query.error)}</p>}
    <div className="detail-facts"><div><span>状态</span><strong>{serverStatus(server)}</strong></div><div><span>连接方式</span><strong>{server.config.transport}</strong></div><div><span>连接策略</span><strong>按需连接</strong></div></div>
    <p className="detail-copy">{server.description || '只在测试连接或工具调用时建立连接，操作结束后关闭。'}{server.description && <><br />只在测试或调用时连接，操作结束后关闭。</>}</p>
    <div className="mcp-detail-actions"><button type="button" className="button primary" disabled={testPending || selection.isPending || removal.isPending || stale} onClick={() => { void test() }}>{testPending ? <LoaderCircle size={15} className="spin" /> : <RefreshCw size={15} />}{testPending ? '测试中…' : '测试连接'}</button><button type="button" className="button" disabled={removal.isPending} onClick={() => setEditing(true)}><PenLine size={14} />编辑配置</button><button type="button" className="button subtle-danger" disabled={removal.isPending} onClick={() => setDeleting(true)}><Trash2 size={14} />删除服务</button></div>
    {testing.isError && <p role="alert" className="field-error">{displayError(testing.error)}</p>}
    {server.last_error && !testing.isError && <p className="field-error" role="alert">{safeTestError(server.last_error.code)}</p>}
    {(stale || uncertain) && <button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void refresh() }}><RefreshCw size={13} className={query.isFetching ? 'spin' : ''} />刷新服务状态</button>}
    {refreshError && <p role="alert" className="field-error">{refreshError}</p>}
    <section className="mcp-tools" aria-labelledby="mcp-tools-title"><div className="tools-heading"><h3 id="mcp-tools-title">工具选择</h3><span>{server.tools.length} 个工具</span></div><p className="field-help">只向 Agent 暴露已保存的选择。首次发现的工具默认关闭。</p>
      {server.tools.length ? <div className="tool-list">{server.tools.map(tool => <label className="tool-option" key={tool.name}><input type="checkbox" aria-label={`暴露 ${tool.name}`} checked={names.includes(tool.name)} onChange={event => choose(tool.name, event.target.checked)} disabled={selection.isPending || removal.isPending} /><span><strong>{tool.name}</strong>{tool.description && <small>{tool.description}</small>}</span></label>)}</div> : <EmptyState title={server.tested ? '此服务没有可用工具' : '测试后显示工具'} detail={server.tested ? '可重新测试，或编辑连接配置。' : '保存服务不会自动连接。'} />}
      {selection.isError && <p role="alert" className="field-error">{displayError(selection.error)}</p>}
      {draft && draft.version !== server.version && <p className="field-help">后台版本已变化。当前工具草稿已保留，请重新载入后核对选择。</p>}
      {draft && <button type="button" className="text-button" disabled={busy} onClick={() => { setDraft(null); selection.reset(); setNotice('已载入后台保存的工具选择。') }}>重新载入工具选择（替换草稿）</button>}
      <div className="editor-save-row"><span className={`save-state ${draft ? 'unsaved' : ''}`}>{draft ? <><span className="small-dot" />未保存的选择</> : <><Check size={13} />以后台保存为准</>}</span><button type="button" className="button" disabled={!draft || busy || stale || !server.tested || draft.version !== server.version} onClick={() => { void saveTools() }}>{selection.isPending ? <LoaderCircle size={14} className="spin" /> : <Save size={14} />}保存工具选择</button></div>
      {!server.tested && <p className="field-help">请先测试连接，再选择工具。</p>}
    </section>
    {notice && <p role="status" className="mcp-notice">{notice}</p>}
    <Modal open={editing} onOpenChange={setEditing} title="编辑配置" description="保存连接配置后需重新测试。保存不会连接或执行。" className="mcp-dialog"><MCPForm key={editing ? `edit-${id}` : 'closed'} initial={server} onSaved={saved => { setEditing(false); setNotice('服务已保存；连接配置如有变更，请重新测试。'); onRenamed(saved) }} onCancel={() => setEditing(false)} /></Modal>
    <Modal open={deleting} onOpenChange={setDeleting} title="删除服务？" description={`确认删除“${server.name}”的服务配置及工具选择。不会卸载程序或删除第三方文件。`}><p className="form-note">删除后将拒绝该服务的新工具调用。</p>{removal.isError && <p role="alert" className="field-error">{displayError(removal.error)}</p>}{uncertain && <button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void refresh() }}>刷新服务状态</button>}<div className="dialog-actions"><button type="button" className="button" onClick={() => setDeleting(false)}>取消</button><button type="button" className="button danger" disabled={removal.isPending || stale || testPending || selection.isPending} onClick={() => { void remove() }}>{removal.isPending && <LoaderCircle size={14} className="spin" />}确认删除</button></div></Modal>
  </>
}
