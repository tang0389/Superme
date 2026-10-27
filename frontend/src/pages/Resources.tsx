import { useEffect, useState } from 'react'
import { ArrowUpRight, BookOpen, Code2, Download, Folder, Globe2, Layers3, LoaderCircle, PenLine, Plus, RefreshCw, Search, Server, Sparkles, Wrench, type LucideIcon } from 'lucide-react'
import { EmptyState, Modal, SearchField } from '../components'
import { resourceKinds, type Resource, type ResourceKind } from '../data'
import { displayError, useMCPServers, type MCPServer } from '../api/mcp'
import { useConnections, type APIConnection } from '../api/api'
import { useSkills, type Skill } from '../api/skills'
import MCPDetail, { MCPRow } from './MCPDetail'
import { MCPForm, MCPImportForm } from './MCPForms'
import APIDetail, { APIRow } from './APIDetail'
import { APIForm } from './APIForms'
import SkillDetail, { SkillRow } from './SkillDetail'
import { SkillForm } from './SkillForms'

const icons: Record<Resource['icon'], LucideIcon> = { folder: Folder, globe: Globe2, pen: PenLine, book: BookOpen, sparkles: Sparkles, layers: Layers3, code: Code2, search: Search }
const groupIcons: Record<ResourceKind, LucideIcon> = { MCP: Server, Skills: Sparkles, API: Layers3, Tools: Wrench }
type LiveKind = 'MCP' | 'API' | 'Skills'
const liveLabel: Record<LiveKind, string> = { MCP: 'MCP 服务', API: 'API 连接', Skills: 'Skill' }
const addLabel: Record<LiveKind, string> = { MCP: 'MCP', API: 'API', Skills: 'Skill' }
const emptyHint: Record<LiveKind, string> = { MCP: '添加服务配置，准备好后再测试连接。', API: '登记连接与端点，准备好后再测试。', Skills: '导入本地技能目录；启用后随接入导出。' }
const isLive = (type: ResourceKind): type is LiveKind => type !== 'Tools'

export default function ResourcesPage({ resources, onToggle }: { resources: Resource[]; onToggle: (id: string) => void }) {
  const servers = useMCPServers()
  const connections = useConnections()
  const skills = useSkills()
  const [search, setSearch] = useState('')
  const [kind, setKind] = useState<ResourceKind | '全部'>('全部')
  const [detailId, setDetailId] = useState<string | null>(null)
  const [selectedMCP, setSelectedMCP] = useState<{ id: string; name: string } | null>(null)
  const [selectedAPI, setSelectedAPI] = useState<{ id: string; name: string } | null>(null)
  const [selectedSkill, setSelectedSkill] = useState<{ id: string; name: string } | null>(null)
  const [adding, setAdding] = useState<LiveKind | null>(null)
  const [importing, setImporting] = useState(false)
  const [notice, setNotice] = useState('')
  useEffect(() => {
    if (!notice) return
    const timer = setTimeout(() => setNotice(''), 3200)
    return () => clearTimeout(timer)
  }, [notice])
  function beginAdding(type: LiveKind) { setNotice(''); setAdding(type) }
  function beginImporting() { setNotice(''); setImporting(true) }
  function openMCP(server: MCPServer) { setNotice(''); setSelectedMCP({ id: server.id, name: server.name }) }
  function openAPI(connection: APIConnection) { setNotice(''); setSelectedAPI({ id: connection.id, name: connection.name }) }
  function openSkill(skill: Skill) { setNotice(''); setSelectedSkill({ id: skill.id, name: skill.name }) }
  const matches = (name: string) => name.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase())
  const filteredExamples = resources.filter(resource => !isLive(resource.kind) && matches(resource.name))
  const filteredMCP = (servers.data ?? []).filter(server => matches(server.name))
  const filteredAPI = (connections.data ?? []).filter(connection => matches(connection.name))
  const filteredSkills = (skills.data ?? []).filter(skill => matches(skill.name))
  const live = { MCP: { query: servers, count: filteredMCP.length }, API: { query: connections, count: filteredAPI.length }, Skills: { query: skills, count: filteredSkills.length } }
  const selected = resources.find(resource => resource.id === detailId && resource.kind !== 'MCP')
  function added(name: string, hint: string) { setAdding(null); setSearch(''); setKind('全部'); setNotice(`“${name}”已保存，${hint}`) }
  function liveList(type: LiveKind) {
    const query = live[type].query
    const rows = type === 'MCP' ? filteredMCP.map(server => <MCPRow key={server.id} server={server} stale={servers.isError || servers.isFetching} onOpen={() => openMCP(server)} />) : type === 'API' ? filteredAPI.map(connection => <APIRow key={connection.id} connection={connection} stale={connections.isError || connections.isFetching} onOpen={() => openAPI(connection)} />) : filteredSkills.map(skill => <SkillRow key={skill.id} skill={skill} stale={skills.isError || skills.isFetching} onOpen={() => openSkill(skill)} />)
    return <div className="resource-list">{query.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />正在读取 {liveLabel[type]}…</div> : <>
      {query.isError && <div className="mcp-load-error"><p role="alert">{displayError(query.error)}</p>{query.data && <p className="field-help">显示上次读取的数据，请刷新后再操作。</p>}<button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={13} className={query.isFetching ? 'spin' : ''} />重试</button></div>}
      {rows}
      {!query.isError && !rows.length && <div className="mcp-empty"><EmptyState icon={search.trim() ? Search : groupIcons[type]} title={search.trim() ? `没有找到 ${liveLabel[type]}` : `还没有 ${liveLabel[type]}`} detail={search.trim() ? '试试其他名称，或清除搜索。' : emptyHint[type]} />{!search.trim() && <button type="button" className="text-button" aria-label={`添加首个 ${liveLabel[type]}`} onClick={() => beginAdding(type)}>添加 {addLabel[type]}</button>}</div>}
    </>}</div>
  }
  return <section className="page resources-page" aria-labelledby="resources-title">
    <div className="page-heading"><div><h1 id="resources-title">资源库</h1><p>为你的 Agent 准备好能力。</p></div><div className="heading-actions"><button type="button" className="button" onClick={beginImporting}><Download size={15} />导入配置</button><button type="button" className="button primary" onClick={() => beginAdding('MCP')}><Plus size={16} />添加资源</button></div></div>
    <div className="resource-toolbar"><SearchField value={search} onChange={setSearch} placeholder="搜索资源…" label="搜索资源" /><div className="filter-tabs" aria-label="资源类型">{(['全部', ...resourceKinds] as const).map(type => <button type="button" key={type} className={kind === type ? 'active' : ''} aria-pressed={kind === type} onClick={() => setKind(type)}>{type}</button>)}</div></div>
    {notice && <p className="resource-notice" role="status">{notice}</p>}
    <div className="resource-groups">{resourceKinds.filter(type => kind === '全部' || kind === type).map(type => {
      const GroupIcon = groupIcons[type]
      const items = filteredExamples.filter(resource => resource.kind === type)
      return <section key={type} className="resource-group" role="region" aria-label={type}>
        <div className="group-heading"><span><GroupIcon size={15} />{type}{!isLive(type) && <small className="example-label">示例</small>}</span><div className="group-heading-actions"><span className="group-count">{isLive(type) ? live[type].query.isSuccess ? live[type].count : '—' : items.length}</span><button type="button" className="icon-button" aria-label={`添加 ${isLive(type) ? addLabel[type] : type}`} title={isLive(type) ? `添加 ${addLabel[type]}` : `${type} 添加 · 后续支持`} disabled={!isLive(type)} aria-describedby={!isLive(type) ? `later-${type}` : undefined} onClick={() => { if (isLive(type)) beginAdding(type) }}><Plus size={15} /></button></div></div>
        {isLive(type) ? liveList(type) : <><div className="resource-list">{items.length ? items.map(resource => {
          const Icon = icons[resource.icon]
          return <div className="resource-row" key={resource.id}>
            <span className="resource-icon"><Icon size={21} strokeWidth={1.65} /></span>
            <button type="button" className="resource-name" aria-label={resource.name} onClick={() => setDetailId(resource.id)}><span>{resource.name}<ArrowUpRight className="row-open-icon" size={13} /></span><small>示例 · 未运行</small></button>
            <button type="button" role="switch" aria-checked={resource.enabled} aria-label={`启用 ${resource.name}`} className={`switch ${resource.enabled ? 'checked' : ''}`} onClick={() => onToggle(resource.id)}><span /></button>
          </div>
        }) : <EmptyState title="没有找到资源" detail="试试其他名称，或清除筛选。" icon={Search} />}</div><p className="group-help" id={`later-${type}`}>示例条目 · 添加将在后续支持</p></>}
      </section>
    })}</div>
    <div className="page-footnote"><span className="small-dot" />MCP、API 与 Skills 保存到本地后台，按需连接、转发或随接入导出；Tools 为示例，开关仅改变示例选择。</div>
    <Modal open={!!adding} onOpenChange={open => { if (!open) setAdding(null) }} title="添加资源" description={adding === 'API' ? '登记 API 连接与端点，不会联网、调用模型或消耗额度。' : adding === 'Skills' ? '把技能目录复制到本地后台，不会修改原目录，也不会让客户端立即加载。' : '保存 MCP 服务配置，不会连接、执行或自动安装。'} className="mcp-dialog">
      <div className="dialog-form mcp-form resource-type-field"><label htmlFor="resource-type">资源类型</label><select id="resource-type" value={adding ?? 'MCP'} onChange={event => setAdding(event.target.value as LiveKind)}><option value="MCP">MCP</option><option value="API">API</option><option value="Skills">Skill</option><option disabled>Tools · 后续支持</option></select></div>
      {adding === 'API' ? <APIForm key="adding-api" onSaved={connection => added(connection.name, '尚未测试端点。')} onCancel={() => setAdding(null)} /> : adding === 'Skills' ? <SkillForm key="adding-skill" onSaved={skill => added(skill.name, '尚未启用。')} onCancel={() => setAdding(null)} /> : <MCPForm key="adding-mcp" onSaved={server => added(server.name, '尚未测试连接。')} onCancel={() => setAdding(null)} />}
    </Modal>
    <Modal open={importing} onOpenChange={setImporting} title="导入配置" description="粘贴 mcpServers JSON 配置；不会读取任何宿主客户端设置。" className="mcp-dialog"><MCPImportForm key={importing ? 'importing' : 'closed'} onSaved={() => { setImporting(false); setSearch(''); setKind('全部'); setNotice('服务配置已导入，全部为关闭状态，尚未测试连接。') }} onCancel={() => setImporting(false)} /></Modal>
    <Modal open={!!selectedMCP} onOpenChange={open => { if (!open) setSelectedMCP(null) }} title={selectedMCP?.name ?? 'MCP 服务'} description="管理此服务的连接与工具权限。" className="mcp-dialog">{selectedMCP && <MCPDetail key={selectedMCP.id} id={selectedMCP.id} onDeleted={() => { setSelectedMCP(null); setNotice('服务配置已删除。') }} onRenamed={server => setSelectedMCP({ id: server.id, name: server.name })} />}</Modal>
    <Modal open={!!selectedAPI} onOpenChange={open => { if (!open) setSelectedAPI(null) }} title={selectedAPI?.name ?? 'API 连接'} description="管理此连接的端点、测试与启用。" className="mcp-dialog">{selectedAPI && <APIDetail key={selectedAPI.id} id={selectedAPI.id} onDeleted={() => { setSelectedAPI(null); setNotice('连接已删除。') }} onRenamed={connection => setSelectedAPI({ id: connection.id, name: connection.name })} />}</Modal>
    <Modal open={!!selectedSkill} onOpenChange={open => { if (!open) setSelectedSkill(null) }} title={selectedSkill?.name ?? '技能'} description="查看本地副本，可重新导入或删除。" className="mcp-dialog">{selectedSkill && <SkillDetail key={selectedSkill.id} id={selectedSkill.id} onDeleted={() => { setSelectedSkill(null); setNotice('技能已删除。') }} />}</Modal>
    <Modal open={!!selected} onOpenChange={open => { if (!open) setDetailId(null) }} title={selected?.name ?? '资源详情'} description={selected?.summary ?? ''}>
      {selected && <><div className="detail-facts"><div><span>类型</span><strong>{selected.kind} · 示例</strong></div><div><span>启用选择</span><strong>{selected.enabled ? '已启用' : '未启用'}</strong></div><div><span>运行状态</span><strong><span className="small-dot" />未运行</strong></div></div><p className="detail-copy">{selected.detail}</p><div className="inline-note">示例配置 · 刷新后重置</div></>}
    </Modal>
  </section>
}
