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
    if (!fields.name.trim()) { setValidation({ field: 'name', message: '请输入服务名称。' }); return }
    if (fields.transport === 'stdio' && !fields.command.trim()) { setValidation({ field: 'command', message: '请输入启动命令。' }); return }
    if (fields.transport === 'streamable-http' && !fields.url.trim()) { setValidation({ field: 'url', message: '请输入服务地址。' }); return }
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
    {!initial && <><label htmlFor="mcp-resource-type">资源类型</label><select id="mcp-resource-type" defaultValue="MCP"><option>MCP</option><option disabled>Skills · 后续支持</option><option disabled>API · 后续支持</option><option disabled>Tools · 后续支持</option></select></>}
    <label htmlFor="mcp-name">服务名称</label><input id="mcp-name" aria-invalid={validation?.field === 'name'} aria-describedby={validation?.field === 'name' ? 'mcp-form-error' : undefined} value={fields.name} onChange={event => change('name', event.target.value)} maxLength={80} autoComplete="off" />
    <label htmlFor="mcp-description">服务描述 <span className="optional">可选</span></label><input id="mcp-description" value={fields.description} onChange={event => change('description', event.target.value)} autoComplete="off" />
    <label htmlFor="mcp-transport">连接方式</label><select id="mcp-transport" value={fields.transport} onChange={event => change('transport', event.target.value as Fields['transport'])}><option value="stdio">stdio</option><option value="streamable-http">streamable-http</option></select>
    {fields.transport === 'stdio' ? <><label htmlFor="mcp-command">启动命令</label><input id="mcp-command" aria-invalid={validation?.field === 'command'} aria-describedby={validation?.field === 'command' ? 'mcp-form-error' : undefined} value={fields.command} onChange={event => change('command', event.target.value)} placeholder="已安装的可执行文件" autoComplete="off" spellCheck={false} /><p className="field-help">请使用已安装的 MCP 命令或项目内脚本，不会自动下载或安装。</p><label htmlFor="mcp-args">命令参数（每行一个参数）</label><textarea id="mcp-args" rows={3} value={fields.args} onChange={event => change('args', event.target.value)} spellCheck={false} /><details className="advanced-fields"><summary>高级选项</summary><label htmlFor="mcp-cwd">工作目录 <span className="optional">可选</span></label><input id="mcp-cwd" value={fields.cwd} onChange={event => change('cwd', event.target.value)} placeholder="默认使用工作区根目录" autoComplete="off" spellCheck={false} /></details></> : <><label htmlFor="mcp-url">服务地址</label><input id="mcp-url" type="url" aria-invalid={validation?.field === 'url'} aria-describedby={validation?.field === 'url' ? 'mcp-form-error' : undefined} value={fields.url} onChange={event => change('url', event.target.value)} placeholder="http://127.0.0.1:端口/mcp" autoComplete="off" spellCheck={false} /><p className="field-help">支持 Streamable HTTP；本阶段不支持认证或 SSE。</p></>}
    {initial && <p className="form-note">连接配置变更后，服务将关闭并清空工具，需要重新测试；仅修改名称或描述不影响测试结果。</p>}
    {(validation || save.isError) && <p id="mcp-form-error" className="field-error" role="alert">{validation?.message || displayError(save.error)}</p>}
    {(conflict || uncertain) && <div className="reconcile-box"><button type="button" className="button compact" disabled={refreshing} onClick={() => { void refresh() }}><RefreshCw size={13} className={refreshing ? 'spin' : ''} />{original ? '载入最新配置（替换草稿）' : '刷新服务列表'}</button>{checkedList && <><p className="field-help">当前已保存：{checkedList.length ? checkedList.map(server => server.name).join('、') : '暂无服务'}。请核对是否已包含本次服务。</p><label className="retry-confirm"><input type="checkbox" checked={confirmedRetry} onChange={event => setConfirmedRetry(event.target.checked)} />已核对，仍需重新提交</label></>}{refreshError && <p className="field-error" role="alert">{refreshError}</p>}</div>}
    <div className="dialog-actions"><button type="button" className="button" onClick={onCancel}>取消</button><button type="submit" className="button primary" disabled={savePending || conflict || (uncertain && !confirmedRetry)}>{savePending ? <LoaderCircle size={15} className="spin" /> : <Save size={15} />}{savePending ? '保存中…' : '保存服务'}</button></div>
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
    try { document = JSON.parse(text) } catch { setValidation('请输入有效的 JSON 配置。'); return }
    setValidation(''); setConfirmedRetry(false); setCheckedList(null); importing.mutate(document)
  }
  async function refresh() {
    setRefreshing(true); setRefreshError('')
    try { const latest = await mcpAPI.list(); client.setQueryData(serverKeys.all, latest); setCheckedList(latest) }
    catch (error) { setRefreshError(displayError(error)) }
    finally { setRefreshing(false) }
  }
  return <form className="dialog-form mcp-form" onSubmit={submit} noValidate><label htmlFor="mcp-import">MCP 配置</label><textarea id="mcp-import" aria-invalid={!!validation} aria-describedby={validation ? 'mcp-import-error' : undefined} rows={10} value={text} onChange={event => { setText(event.target.value); setValidation('') }} placeholder={'{\n  "mcpServers": {\n    "服务名称": { "command": "python", "args": [] }\n  }\n}'} spellCheck={false} /><p className="field-help">批量校验后一起保存为关闭状态，不会执行。支持 stdio 与 Streamable HTTP；不支持 env、headers、SSE 或认证字段。</p>{(validation || importing.isError) && <p id="mcp-import-error" role="alert" className="field-error">{validation || displayError(importing.error)}</p>}{uncertain && <div className="reconcile-box"><button type="button" className="button compact" disabled={refreshing} onClick={() => { void refresh() }}><RefreshCw size={13} />刷新服务列表</button>{checkedList && <><p className="field-help">当前已保存：{checkedList.length ? checkedList.map(server => server.name).join('、') : '暂无服务'}。</p><label className="retry-confirm"><input type="checkbox" checked={confirmedRetry} onChange={event => setConfirmedRetry(event.target.checked)} />已核对，仍需重新提交</label></>}{refreshError && <p className="field-error" role="alert">{refreshError}</p>}</div>}<div className="dialog-actions"><button type="button" className="button" onClick={onCancel}>取消</button><button type="submit" className="button primary" disabled={importPending || uncertain && !confirmedRetry}>{importPending && <LoaderCircle size={15} className="spin" />}{importPending ? '导入中…' : '导入服务'}</button></div></form>
}
