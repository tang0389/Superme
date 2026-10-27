import { useState } from 'react'
import { useIsMutating, useQuery, useQueryClient } from '@tanstack/react-query'
import { LoaderCircle, PenLine, RefreshCw, Trash2 } from 'lucide-react'
import { EmptyState, Modal } from '../components'
import { APIError, authLabel, connectionKeys, connectionStatus, connectionsAPI, disabledReason, safeTestError, useConnectionMutation, type APIConnection } from '../api/api'
import { displayError } from '../api/mcp'
import { APIForm } from './APIForms'

export function APIRow({ connection, onOpen, stale }: { connection: APIConnection; onOpen: () => void; stale: boolean }) {
  const toggle = useConnectionMutation(connection.id, (enabled: boolean) => connectionsAPI.enabled(connection.id, connection.version, enabled))
  const client = useQueryClient()
  const [refreshError, setRefreshError] = useState('')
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
  return <div className="mcp-row-wrap"><div className="resource-row"><span className="resource-icon"><span className="mcp-monogram">A</span></span><button type="button" className="resource-name" aria-label={connection.name} onClick={onOpen}><span>{connection.name}</span><small>{connectionStatus(connection)}</small></button><button type="button" role="switch" aria-checked={connection.enabled} aria-label={`启用 ${connection.name}`} aria-describedby={reason ? `api-enable-${connection.id}` : undefined} title={reason || undefined} disabled={!!reason || toggle.isPending || stale || uncertain} className={`switch ${connection.enabled ? 'checked' : ''}`} onClick={() => toggle.mutate(!connection.enabled)}><span /></button></div>{reason && <p id={`api-enable-${connection.id}`} className="row-help">{reason}</p>}{toggle.isPending && <p className="row-help" role="status">正在保存开关…</p>}{toggle.isError && <div className="row-error"><p role="alert">{displayError(toggle.error)}</p>{uncertain && <button type="button" className="text-button" onClick={() => { void refresh() }}>刷新连接状态</button>}</div>}{refreshError && <p className="row-error" role="alert">{refreshError}</p>}</div>
}

export default function APIDetail({ id, onDeleted, onRenamed }: { id: string; onDeleted: () => void; onRenamed: (item: APIConnection) => void }) {
  const query = useQuery({ queryKey: connectionKeys.detail(id), queryFn: () => connectionsAPI.get(id), networkMode: 'always', retry: false, refetchOnMount: 'always' })
  const [editing, setEditing] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [notice, setNotice] = useState('')
  const testing = useConnectionMutation(id, (input: { version: number; endpoint: string }) => connectionsAPI.test(id, input.version, input.endpoint), 'test')
  const testPending = useIsMutating({ mutationKey: ['api-connection-operation', id, 'test'] }) > 0
  const removal = useConnectionMutation(id, (version: number) => connectionsAPI.remove(id, version))
  const connection = query.data
  const uncertain = [testing.error, removal.error].some(error => error instanceof APIError && error.uncertain)
  const stale = query.isError || uncertain
  if (query.isPending) return <div className="mcp-loading" role="status"><LoaderCircle size={18} className="spin" />正在读取连接…</div>
  if (!connection) return <div className="mcp-load-error"><p role="alert">{displayError(query.error)}</p><button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={14} />重试</button></div>
  async function test(endpoint: string) {
    setNotice('')
    try { await testing.mutateAsync({ version: connection!.version, endpoint }); setNotice(`端点“${endpoint}”测试通过，现在可以启用连接。`) } catch { /* safe error is rendered below */ }
  }
  async function remove() {
    try { await removal.mutateAsync(connection!.version); setDeleting(false); onDeleted() } catch { /* confirmation stays open on failure */ }
  }
  return <>
    {query.isError && <p className="field-error" role="alert">连接刷新失败；显示的是上次读取的数据。{displayError(query.error)}</p>}
    <div className="detail-facts"><div><span>状态</span><strong>{connectionStatus(connection)}</strong></div><div><span>服务地址</span><strong>{connection.base_url}</strong></div><div><span>认证方式</span><strong>{authLabel(connection.auth)}</strong></div><div><span>转发策略</span><strong>按需转发</strong></div></div>
    <p className="detail-copy">{connection.description || '只在测试或 Agent 调用时向该服务转发请求；Hub 只注入凭据，不解析协议，不常驻连接。'}</p>
    <div className="mcp-detail-actions"><button type="button" className="button" disabled={removal.isPending} onClick={() => setEditing(true)}><PenLine size={14} />编辑连接</button><button type="button" className="button subtle-danger" disabled={removal.isPending} onClick={() => setDeleting(true)}><Trash2 size={14} />删除连接</button></div>
    {testing.isError && <p role="alert" className="field-error">{displayError(testing.error)}</p>}
    {connection.last_error && !testing.isError && <p className="field-error" role="alert">{safeTestError(connection.last_error)}</p>}
    {stale && <button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={13} className={query.isFetching ? 'spin' : ''} />刷新连接状态</button>}
    <section className="mcp-tools" aria-labelledby="api-endpoints-title"><div className="tools-heading"><h3 id="api-endpoints-title">端点</h3><span>{connection.endpoints.length} 个端点</span></div><p className="field-help">用示例请求测试任一端点后即可启用连接；只有已暴露的端点会成为网关工具。</p>
      {connection.endpoints.length ? <div className="tool-list">{connection.endpoints.map(endpoint => <div className="tool-option endpoint-item" key={endpoint.name}><span><strong>{endpoint.name}</strong><small>{endpoint.method} {endpoint.path}{endpoint.capability ? ` · ${endpoint.capability}` : ''}{endpoint.enabled ? '' : ' · 未暴露'}{endpoint.sample ? '' : ' · 无示例请求'}{endpoint.description ? `\n${endpoint.description}` : ''}</small></span><button type="button" className="button compact" aria-label={`测试 ${endpoint.name}`} disabled={testPending || removal.isPending || stale || !endpoint.sample} onClick={() => { void test(endpoint.name) }}>{testPending ? <LoaderCircle size={13} className="spin" /> : <RefreshCw size={13} />}测试</button></div>)}</div> : <EmptyState title="此连接没有端点" detail="编辑连接以添加端点。" />}
    </section>
    {notice && <p role="status" className="mcp-notice">{notice}</p>}
    <Modal open={editing} onOpenChange={setEditing} title="编辑连接" description="修改服务地址、认证或请求头后需重新测试。保存不会联网。" className="mcp-dialog"><APIForm key={editing ? `edit-${id}` : 'closed'} initial={connection} onSaved={saved => { setEditing(false); setNotice('连接已保存；服务地址、认证或请求头如有变更，请重新测试。'); onRenamed(saved) }} onCancel={() => setEditing(false)} /></Modal>
    <Modal open={deleting} onOpenChange={setDeleting} title="删除连接？" description={`确认删除“${connection.name}”及其全部端点。不会删除凭据。`}><p className="form-note">删除后将拒绝该连接的新工具调用。</p>{removal.isError && <p role="alert" className="field-error">{displayError(removal.error)}</p>}{uncertain && <button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}>刷新连接状态</button>}<div className="dialog-actions"><button type="button" className="button" onClick={() => setDeleting(false)}>取消</button><button type="button" className="button danger" disabled={removal.isPending || stale || testPending} onClick={() => { void remove() }}>{removal.isPending && <LoaderCircle size={14} className="spin" />}确认删除</button></div></Modal>
  </>
}
