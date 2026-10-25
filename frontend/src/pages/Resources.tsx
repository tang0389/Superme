import { useState } from 'react'
import { ArrowUpRight, BookOpen, Code2, Folder, Globe2, Layers3, PenLine, Search, Server, Sparkles, Wrench, type LucideIcon } from 'lucide-react'
import { EmptyState, Modal, SearchField } from '../components'
import { resourceKinds, type Resource, type ResourceKind } from '../data'

const icons: Record<Resource['icon'], LucideIcon> = { folder: Folder, globe: Globe2, pen: PenLine, book: BookOpen, sparkles: Sparkles, layers: Layers3, code: Code2, search: Search }
const groupIcons: Record<ResourceKind, LucideIcon> = { MCP: Server, Skills: Sparkles, API: Layers3, Tools: Wrench }

export default function ResourcesPage({ resources, onToggle }: { resources: Resource[]; onToggle: (id: string) => void }) {
  const [search, setSearch] = useState('')
  const [kind, setKind] = useState<ResourceKind | '全部'>('全部')
  const [detailId, setDetailId] = useState<string | null>(null)
  const filtered = resources.filter(resource => resource.name.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()) && (kind === '全部' || resource.kind === kind))
  const selected = resources.find(resource => resource.id === detailId)
  return <section className="page resources-page" aria-labelledby="resources-title">
    <div className="page-heading"><div><h1 id="resources-title">资源库</h1><p>为你的 Agent 准备好能力。</p></div><span className="quiet-label">本次预览</span></div>
    <div className="resource-toolbar"><SearchField value={search} onChange={setSearch} placeholder="搜索资源…" label="搜索资源" /><div className="filter-tabs" aria-label="资源类型">{(['全部', ...resourceKinds] as const).map(type => <button type="button" key={type} className={kind === type ? 'active' : ''} aria-pressed={kind === type} onClick={() => setKind(type)}>{type}</button>)}</div></div>
    {filtered.length === 0 ? <EmptyState title="没有找到资源" detail="试试其他名称，或清除筛选。" icon={Search} /> : <div className="resource-groups">{resourceKinds.filter(type => kind === '全部' || kind === type).map(type => {
      const items = filtered.filter(resource => resource.kind === type)
      const GroupIcon = groupIcons[type]
      return items.length > 0 && <section key={type} className="resource-group" role="region" aria-label={type}>
        <div className="group-heading"><span><GroupIcon size={15} />{type}</span><span className="group-count">{items.length}</span></div>
        <div className="resource-list">{items.map(resource => {
          const Icon = icons[resource.icon]
          return <div className="resource-row" key={resource.id}>
            <span className="resource-icon"><Icon size={21} strokeWidth={1.65} /></span>
            <button type="button" className="resource-name" aria-label={resource.name} onClick={() => setDetailId(resource.id)}><span>{resource.name}<ArrowUpRight className="row-open-icon" size={13} /></span><small>未运行</small></button>
            <button type="button" role="switch" aria-checked={resource.enabled} aria-label={`启用 ${resource.name}`} className={`switch ${resource.enabled ? 'checked' : ''}`} onClick={() => onToggle(resource.id)}><span /></button>
          </div>
        })}</div>
      </section>
    })}</div>}
    <div className="page-footnote"><span className="small-dot" />开关仅改变示例选择，不会启动服务。</div>
    <Modal open={!!selected} onOpenChange={open => { if (!open) setDetailId(null) }} title={selected?.name ?? '资源详情'} description={selected?.summary ?? ''}>
      {selected && <><div className="detail-facts"><div><span>类型</span><strong>{selected.kind}</strong></div><div><span>启用选择</span><strong>{selected.enabled ? '已启用' : '未启用'}</strong></div><div><span>运行状态</span><strong><span className="small-dot" />未运行</strong></div></div><p className="detail-copy">{selected.detail}</p><div className="inline-note">示例配置 · 刷新后重置</div></>}
    </Modal>
  </section>
}
