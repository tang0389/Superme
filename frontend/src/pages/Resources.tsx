import { useEffect, useState } from 'react'
import { ArrowUpRight, BookOpen, Code2, Download, Folder, Globe2, Layers3, LoaderCircle, PenLine, Plus, RefreshCw, Search, Server, Sparkles, Wrench, type LucideIcon } from 'lucide-react'
import { EmptyState, Modal, SearchField } from '../components'
import { resourceKinds, type Resource, type ResourceKind } from '../data'
import { displayError, useMCPServers, type MCPServer } from '../api/mcp'
import MCPDetail, { MCPRow } from './MCPDetail'
import { MCPForm, MCPImportForm } from './MCPForms'

const icons: Record<Resource['icon'], LucideIcon> = { folder: Folder, globe: Globe2, pen: PenLine, book: BookOpen, sparkles: Sparkles, layers: Layers3, code: Code2, search: Search }
const groupIcons: Record<ResourceKind, LucideIcon> = { MCP: Server, Skills: Sparkles, API: Layers3, Tools: Wrench }

export default function ResourcesPage({ resources, onToggle }: { resources: Resource[]; onToggle: (id: string) => void }) {
  const servers = useMCPServers()
  const [search, setSearch] = useState('')
  const [kind, setKind] = useState<ResourceKind | '全部'>('全部')
  const [detailId, setDetailId] = useState<string | null>(null)
  const [selectedMCP, setSelectedMCP] = useState<{ id: string; name: string } | null>(null)
  const [adding, setAdding] = useState(false)
  const [importing, setImporting] = useState(false)
  const [notice, setNotice] = useState('')
  useEffect(() => {
    if (!notice) return
    const timer = setTimeout(() => setNotice(''), 3200)
    return () => clearTimeout(timer)
  }, [notice])
  function beginAdding() { setNotice(''); setAdding(true) }
  function beginImporting() { setNotice(''); setImporting(true) }
  function openMCP(server: MCPServer) { setNotice(''); setSelectedMCP({ id: server.id, name: server.name }) }
  const matches = (name: string) => name.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase())
  const filteredExamples = resources.filter(resource => resource.kind !== 'MCP' && matches(resource.name))
  const filteredMCP = (servers.data ?? []).filter(server => matches(server.name))
  const selected = resources.find(resource => resource.id === detailId && resource.kind !== 'MCP')
  function added(server: MCPServer) { setAdding(false); setSearch(''); setKind('全部'); setNotice(`“${server.name}”已保存，尚未测试连接。`) }
  return <section className="page resources-page" aria-labelledby="resources-title">
    <div className="page-heading"><div><h1 id="resources-title">资源库</h1><p>为你的 Agent 准备好能力。</p></div><div className="heading-actions"><button type="button" className="button" onClick={beginImporting}><Download size={15} />导入配置</button><button type="button" className="button primary" onClick={beginAdding}><Plus size={16} />添加资源</button></div></div>
    <div className="resource-toolbar"><SearchField value={search} onChange={setSearch} placeholder="搜索资源…" label="搜索资源" /><div className="filter-tabs" aria-label="资源类型">{(['全部', ...resourceKinds] as const).map(type => <button type="button" key={type} className={kind === type ? 'active' : ''} aria-pressed={kind === type} onClick={() => setKind(type)}>{type}</button>)}</div></div>
    {notice && <p className="resource-notice" role="status">{notice}</p>}
    <div className="resource-groups">{resourceKinds.filter(type => kind === '全部' || kind === type).map(type => {
      const GroupIcon = groupIcons[type]
      const items = filteredExamples.filter(resource => resource.kind === type)
      return <section key={type} className="resource-group" role="region" aria-label={type}>
        <div className="group-heading"><span><GroupIcon size={15} />{type}{type !== 'MCP' && <small className="example-label">示例</small>}</span><div className="group-heading-actions"><span className="group-count">{type === 'MCP' ? servers.isSuccess ? filteredMCP.length : '—' : items.length}</span><button type="button" className="icon-button" aria-label={`添加 ${type}`} title={type === 'MCP' ? '添加 MCP' : `${type} 添加 · 后续支持`} disabled={type !== 'MCP'} aria-describedby={type !== 'MCP' ? `later-${type}` : undefined} onClick={beginAdding}><Plus size={15} /></button></div></div>
        {type === 'MCP' ? <div className="resource-list">
          {servers.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />正在读取 MCP 服务…</div> : <>
            {servers.isError && <div className="mcp-load-error"><p role="alert">{displayError(servers.error)}</p>{servers.data && <p className="field-help">显示上次读取的数据，请刷新后再操作。</p>}<button type="button" className="button compact" disabled={servers.isFetching} onClick={() => { void servers.refetch() }}><RefreshCw size={13} className={servers.isFetching ? 'spin' : ''} />重试</button></div>}
            {filteredMCP.map(server => <MCPRow key={server.id} server={server} stale={servers.isError || servers.isFetching} onOpen={() => openMCP(server)} />)}
            {!servers.isError && !filteredMCP.length && <div className="mcp-empty"><EmptyState icon={search.trim() ? Search : Server} title={search.trim() ? '没有找到 MCP 服务' : '还没有 MCP 服务'} detail={search.trim() ? '试试其他名称，或清除搜索。' : '添加服务配置，准备好后再测试连接。'} />{!search.trim() && <button type="button" className="text-button" aria-label="添加首个 MCP 服务" onClick={beginAdding}>添加 MCP</button>}</div>}
          </>}
        </div> : <><div className="resource-list">{items.length ? items.map(resource => {
          const Icon = icons[resource.icon]
          return <div className="resource-row" key={resource.id}>
            <span className="resource-icon"><Icon size={21} strokeWidth={1.65} /></span>
            <button type="button" className="resource-name" aria-label={resource.name} onClick={() => setDetailId(resource.id)}><span>{resource.name}<ArrowUpRight className="row-open-icon" size={13} /></span><small>示例 · 未运行</small></button>
            <button type="button" role="switch" aria-checked={resource.enabled} aria-label={`启用 ${resource.name}`} className={`switch ${resource.enabled ? 'checked' : ''}`} onClick={() => onToggle(resource.id)}><span /></button>
          </div>
        }) : <EmptyState title="没有找到资源" detail="试试其他名称，或清除筛选。" icon={Search} />}</div><p className="group-help" id={`later-${type}`}>示例条目 · 添加将在后续支持</p></>}
      </section>
    })}</div>
    <div className="page-footnote"><span className="small-dot" />MCP 保存到本地后台，按需连接。其他分组开关仅改变示例选择。</div>
    <Modal open={adding} onOpenChange={setAdding} title="添加资源" description="保存 MCP 服务配置，不会连接、执行或自动安装。" className="mcp-dialog"><MCPForm key={adding ? 'adding' : 'closed'} onSaved={added} onCancel={() => setAdding(false)} /></Modal>
    <Modal open={importing} onOpenChange={setImporting} title="导入配置" description="粘贴 mcpServers JSON 配置；不会读取任何宿主客户端设置。" className="mcp-dialog"><MCPImportForm key={importing ? 'importing' : 'closed'} onSaved={() => { setImporting(false); setSearch(''); setKind('全部'); setNotice('服务配置已导入，全部为关闭状态，尚未测试连接。') }} onCancel={() => setImporting(false)} /></Modal>
    <Modal open={!!selectedMCP} onOpenChange={open => { if (!open) setSelectedMCP(null) }} title={selectedMCP?.name ?? 'MCP 服务'} description="管理此服务的连接与工具权限。" className="mcp-dialog">{selectedMCP && <MCPDetail key={selectedMCP.id} id={selectedMCP.id} onDeleted={() => { setSelectedMCP(null); setNotice('服务配置已删除。') }} onRenamed={server => setSelectedMCP({ id: server.id, name: server.name })} />}</Modal>
    <Modal open={!!selected} onOpenChange={open => { if (!open) setDetailId(null) }} title={selected?.name ?? '资源详情'} description={selected?.summary ?? ''}>
      {selected && <><div className="detail-facts"><div><span>类型</span><strong>{selected.kind} · 示例</strong></div><div><span>启用选择</span><strong>{selected.enabled ? '已启用' : '未启用'}</strong></div><div><span>运行状态</span><strong><span className="small-dot" />未运行</strong></div></div><p className="detail-copy">{selected.detail}</p><div className="inline-note">示例配置 · 刷新后重置</div></>}
    </Modal>
  </section>
}
