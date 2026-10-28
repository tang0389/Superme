import { useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Check, Copy, Download, LoaderCircle, Plug, RefreshCw, Trash2 } from 'lucide-react'
import { EmptyState } from '../components'
import { ClientError, clientKeys, clientsAPI, exportFiles, useClientMutation, useClients, useOnboarding, type Client, type ExportFile, type Onboarding } from '../api/clients'
import { displayError } from '../api/mcp'

// Contract §4: every export is a download or a snippet plus 2–4 steps; the software never writes a client's configuration.
const downloads: Array<{ title: string; label: string; file: ExportFile; steps: string[] }> = [
  { title: 'Claude Desktop 扩展', label: '.mcpb', file: 'mcpb', steps: ['下载 .mcpb 文件', '双击 .mcpb，在 Claude Desktop 中确认安装', '需要 Node 18+（Claude Desktop 自带）'] },
  { title: 'ChatGPT 本地插件', label: 'zip', file: 'chatgpt', steps: ['下载 zip', '解压到用户主目录 ~（得到 .agents/plugins/marketplace.json 与 .codex/plugins/subergar/；已有 marketplace.json 则合并 plugins 条目）', '重启 ChatGPT 桌面端后在本地市场安装', '需要本机 Node 18+'] },
  { title: 'Skills', label: 'zip', file: 'skills', steps: ['下载 zip', '解压并复制到 ~/.claude/skills/ 或 ~/.codex/skills/'] },
]
const snippets = (guide: Onboarding) => [
  { title: 'Codex 片段', text: `${guide.snippets.codex_toml}\n\n${guide.snippets.codex_command}`, steps: ['把 TOML 片段加入 ~/.codex/config.toml', '或在终端运行 codex mcp add 命令（二选一）', '重新打开 Codex 后即可使用'] },
  { title: 'Claude Code', text: `${guide.snippets.claude_code_command}\n\n${guide.snippets.claude_code_mcp_json}`, steps: ['在终端运行 claude mcp add 命令', '或把 JSON 放入项目根目录的 .mcp.json（二选一）', '重新打开 Claude Code 后即可使用'] },
]
const Steps = ({ steps }: { steps: string[] }) => <ol className="export-steps">{steps.map(step => <li key={step}>{step}</li>)}</ol>

// P8b: the archive travels with the token, so the button fetches it and hands the browser a Blob under the fixed filename.
function Archive({ title, label, file, steps }: (typeof downloads)[number]) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function save() {
    setBusy(true); setError('')
    try {
      const url = URL.createObjectURL(await clientsAPI.download(file))
      const anchor = Object.assign(document.createElement('a'), { href: url, download: exportFiles[file].filename })
      document.body.append(anchor); anchor.click(); anchor.remove()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (failure) { setError(displayError(failure)) }
    setBusy(false)
  }
  return <div className="export-item"><div className="tools-heading"><h3>{title}</h3><button type="button" className="button compact" aria-label={`下载 ${title}（${label}）`} disabled={busy} onClick={() => { void save() }}>{busy ? <LoaderCircle size={13} className="spin" /> : <Download size={13} />}下载 {label}</button></div>{error && <p className="field-error" role="alert">{error}</p>}<Steps steps={steps} /></div>
}

function Snippet({ title, text, steps }: { title: string; text: string; steps: string[] }) {
  const block = useRef<HTMLPreElement>(null)
  const [state, setState] = useState<'' | 'copied' | 'selected'>('')
  async function copy() {
    try { await navigator.clipboard.writeText(text); setState('copied'); return } catch { /* no clipboard API or permission: select the block so ⌘C works */ }
    const range = document.createRange(); range.selectNodeContents(block.current!)
    const selection = window.getSelection(); selection?.removeAllRanges(); selection?.addRange(range)
    setState('selected')
  }
  return <div className="export-item"><div className="tools-heading"><h3>{title}</h3><button type="button" className="button compact" aria-label={`复制 ${title}`} onClick={() => { void copy() }}>{state === 'copied' ? <Check size={13} /> : <Copy size={13} />}{state === 'copied' ? '已复制' : '复制'}</button></div><pre ref={block} className="diagnostic-result" tabIndex={0} aria-label={title}>{text}</pre>{state === 'selected' && <p className="field-help" role="status">无法访问剪贴板，已选中文本，请按 ⌘C 复制。</p>}<Steps steps={steps} /></div>
}

function ClientRow({ client }: { client: Client }) {
  const queryClient = useQueryClient()
  const [confirming, setConfirming] = useState(false)
  const toggle = useClientMutation(client.name, (enabled: boolean) => clientsAPI.enabled(client.name, enabled))
  const removal = useClientMutation(client.name, () => clientsAPI.remove(client.name), 'forget')
  const error = toggle.error ?? removal.error
  const uncertain = error instanceof ClientError && error.uncertain
  const busy = toggle.isPending || removal.isPending
  return <div className="mcp-row-wrap"><div className="client-row">
    <span className="client-icon"><Plug size={21} strokeWidth={1.5} /></span>
    <div className="client-name"><h3>{client.name}</h3><p>{client.version ?? '未知版本'} · 最近连接 {new Date(client.last_seen).toLocaleString()} · 调用 {client.calls} 次</p></div>
    {confirming ? <div className="editor-actions"><button type="button" className="button compact" disabled={busy} onClick={() => setConfirming(false)}>取消</button><button type="button" className="button compact danger" aria-label={`确认忘记 ${client.name}`} disabled={busy || uncertain} onClick={() => removal.mutate()}>{removal.isPending ? <LoaderCircle size={13} className="spin" /> : <Trash2 size={13} />}确认忘记</button></div> : <button type="button" className="button compact" aria-label={`忘记 ${client.name}`} disabled={busy} onClick={() => { removal.reset(); setConfirming(true) }}><Trash2 size={13} />忘记</button>}
    <button type="button" role="switch" aria-checked={client.enabled} aria-label={`启用 ${client.name}`} disabled={busy || uncertain} className={`switch ${client.enabled ? 'checked' : ''}`} onClick={() => toggle.mutate(!client.enabled)}><span /></button>
  </div>
  {confirming && <p className="row-help">忘记只删除这条记录与调用数；该客户端再次连接会重新登记并默认启用。</p>}
  {toggle.isPending && <p className="row-help" role="status">正在保存开关…</p>}
  {error && <div className="row-error"><p role="alert">{displayError(error)}</p>{uncertain && <button type="button" className="text-button" onClick={() => { toggle.reset(); removal.reset(); void queryClient.invalidateQueries({ queryKey: clientKeys.all }) }}>刷新客户端列表</button>}</div>}
  </div>
}

export default function ConnectionsPage() {
  const clients = useClients()
  const guide = useOnboarding()
  const retry = (query: { isFetching: boolean; refetch: () => unknown }) => <button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={13} className={query.isFetching ? 'spin' : ''} />重试</button>
  return <section className="page connections-page" aria-labelledby="connections-title">
    <div className="page-heading"><div><h1 id="connections-title">接入</h1><p>让熟悉的 Agent 共用一个工作区。</p></div><Plug className="heading-decoration" size={23} strokeWidth={1.4} /></div>
    <section className="settings-section" aria-labelledby="clients-title"><h2 id="clients-title">已连接的客户端</h2><p className="setting-description">按客户端自报名称识别；关闭后该客户端看不到也调不到工具。</p>
      {clients.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />正在读取客户端…</div> : clients.isError ? <div className="mcp-load-error"><p role="alert">{displayError(clients.error)}</p>{retry(clients)}</div> : clients.data.length ? <div className="client-list">{clients.data.map(client => <ClientRow key={client.name} client={client} />)}</div> : <EmptyState title="还没有客户端连接过" detail="装好下方任一导出并连接一次，客户端就会出现在这里。" icon={Plug} />}
    </section>
    <section className="settings-section" aria-labelledby="export-title"><h2 id="export-title">导出接入</h2><p className="setting-description">软件不会写入任何客户端配置，只提供下载与步骤。</p>
      {guide.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />正在读取导出信息…</div> : guide.isError ? <div className="mcp-load-error"><p role="alert">{displayError(guide.error)}</p>{retry(guide)}</div> : <>
        <div className="detail-facts"><div><span>本机 MCP 地址</span><strong>{guide.data.mcp_url}</strong></div><div><span>随导出附带</span><strong>已启用技能 {guide.data.skills.length} 个</strong></div><div><span>导出版本</span><strong>{guide.data.version}</strong></div></div>
        <div className="export-grid">
          {downloads.map(item => <Archive key={item.file} {...item} />)}
          {snippets(guide.data).map(item => <Snippet key={item.title} {...item} />)}
        </div>
      </>}
    </section>
  </section>
}
