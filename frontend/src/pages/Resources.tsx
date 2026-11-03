import { useEffect, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ArrowUpRight, BookOpen, ChevronRight, Code2, Download, Folder, Globe2, Layers3, LoaderCircle, PenLine, Plus, RefreshCw, Search, Server, Sparkles, Wrench, type LucideIcon } from 'lucide-react'
import { EmptyState, Modal, ResourceIcon, SearchField } from '../components'
import { resourceKinds, type Resource, type ResourceKind } from '../data'
import { displayError, useMCPServers, type MCPServer } from '../api/mcp'
import { useConnections, type APIConnection } from '../api/api'
import { skillKeys, skillsAPI, useSkills, type Skill } from '../api/skills'
import MCPDetail, { MCPRow } from './MCPDetail'
import { MCPForm, MCPImportForm } from './MCPForms'
import APIDetail, { APIRow } from './APIDetail'
import { APIForm } from './APIForms'
import SkillDetail, { SkillRow } from './SkillDetail'
import { SkillForm } from './SkillForms'

const icons: Record<Resource['icon'], LucideIcon> = { folder: Folder, globe: Globe2, pen: PenLine, book: BookOpen, sparkles: Sparkles, layers: Layers3, code: Code2, search: Search }
const groupIcons: Record<ResourceKind, LucideIcon> = { MCP: Server, Skills: Sparkles, API: Layers3, Tools: Wrench }
type LiveKind = 'MCP' | 'API' | 'Skills'
const liveLabel: Record<LiveKind, string> = { MCP: 'MCP servers', API: 'API connections', Skills: 'Skills' }
const addLabel: Record<LiveKind, string> = { MCP: 'MCP', API: 'API', Skills: 'Skill' }
const emptyHint: Record<LiveKind, string> = { MCP: 'Add a server configuration and test the connection when ready.', API: 'Register a connection and its endpoints and test when ready.', Skills: 'Import a local skill directory; enabled skills ship with the client exports.' }
const isLive = (type: ResourceKind): type is LiveKind => type !== 'Tools'

export default function ResourcesPage({ resources, onToggle }: { resources: Resource[]; onToggle: (id: string) => void }) {
  const servers = useMCPServers()
  const connections = useConnections()
  const skills = useSkills()
  const [search, setSearch] = useState('')
  const [kind, setKind] = useState<ResourceKind | 'All'>('All')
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
  function added(name: string, hint: string) { setAdding(null); setSearch(''); setKind('All'); setNotice(`"${name}" saved. ${hint}`) }
  // P9: skills from one batch import (a folder or owner/repo) fold into one row; searching opens the groups.
  const client = useQueryClient()
  const [switchingGroup, setSwitchingGroup] = useState<string | null>(null)
  // P9 (user 2026-11-03): the group switch turns every skill of the batch on (or off when all are on).
  async function switchGroup(name: string, group: Skill[], enabled: boolean) {
    setSwitchingGroup(name); setNotice('')
    const outcomes = await Promise.allSettled(group.filter(skill => skill.enabled !== enabled).map(skill => skillsAPI.enabled(skill.id, skill.version, enabled)))
    await client.invalidateQueries({ queryKey: skillKeys.all })
    const failed = outcomes.filter(outcome => outcome.status === 'rejected').length
    if (failed) setNotice(`${failed} skill${failed === 1 ? '' : 's'} in ${name} could not be switched. Refresh and retry.`)
    setSwitchingGroup(null)
  }
  function skillRows() {
    const row = (skill: Skill) => <SkillRow key={skill.id} skill={skill} stale={skills.isError || skills.isFetching} onOpen={() => openSkill(skill)} />
    const groups = new Map<string, Skill[]>()
    for (const skill of filteredSkills) { const key = skill.collection ? `group:${skill.collection}` : `one:${skill.id}`; groups.set(key, [...(groups.get(key) ?? []), skill]) }
    return [...groups].map(([key, group]) => key.startsWith('one:') ? row(group[0]) : <details key={key} className="skill-collection" open={!!search.trim()}>
      <summary className="resource-row"><ResourceIcon name={group[0].collection!} icon={group[0].icon} /><span className="resource-name"><span>{group[0].collection}<ChevronRight className="collection-chevron" size={13} /></span><small>{group.filter(skill => skill.enabled).length} of {group.length} enabled</small></span>{(() => { const all = group.every(skill => skill.enabled), some = group.some(skill => skill.enabled)
        return <button type="button" role="switch" aria-checked={all ? true : some ? 'mixed' : false} aria-label={`Enable all skills in ${group[0].collection}`} title={all ? 'Turn all off' : 'Turn all on'} disabled={switchingGroup !== null || skills.isFetching} className={`switch ${all ? 'checked' : some ? 'mixed' : ''}`} onClick={event => { event.preventDefault(); event.stopPropagation(); void switchGroup(group[0].collection!, group, !all) }}><span /></button> })()}</summary>
      <div className="skill-collection-rows">{group.map(row)}</div></details>)
  }
  function liveList(type: LiveKind) {
    const query = live[type].query
    const rows = type === 'MCP' ? filteredMCP.map(server => <MCPRow key={server.id} server={server} stale={servers.isError || servers.isFetching} onOpen={() => openMCP(server)} />) : type === 'API' ? filteredAPI.map(connection => <APIRow key={connection.id} connection={connection} stale={connections.isError || connections.isFetching} onOpen={() => openAPI(connection)} />) : skillRows()
    return <div className="resource-list">{query.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading {liveLabel[type]}…</div> : <>
      {query.isError && <div className="mcp-load-error"><p role="alert">{displayError(query.error)}</p>{query.data && <p className="field-help">Showing the last loaded data. Refresh before making changes.</p>}<button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={13} className={query.isFetching ? 'spin' : ''} />Retry</button></div>}
      {rows}
      {!query.isError && !rows.length && <div className="mcp-empty"><EmptyState icon={search.trim() ? Search : groupIcons[type]} title={search.trim() ? `No ${liveLabel[type]} found` : `No ${liveLabel[type]} yet`} detail={search.trim() ? 'Try another name or clear the search.' : emptyHint[type]} />{!search.trim() && <button type="button" className="text-button" aria-label={`Add the first ${addLabel[type]}`} onClick={() => beginAdding(type)}>Add {addLabel[type]}</button>}</div>}
    </>}</div>
  }
  return <section className="page resources-page" aria-labelledby="resources-title">
    <div className="page-heading"><div><h1 id="resources-title">Resources</h1><p>Get capabilities ready for your Agents.</p></div><div className="heading-actions"><button type="button" className="button" onClick={beginImporting}><Download size={15} />Import configuration</button><button type="button" className="button primary" onClick={() => beginAdding('MCP')}><Plus size={16} />Add resource</button></div></div>
    <div className="resource-toolbar"><SearchField value={search} onChange={setSearch} placeholder="Search resources…" label="Search resources" /><div className="filter-tabs" aria-label="Resource type">{(['All', ...resourceKinds] as const).map(type => <button type="button" key={type} className={kind === type ? 'active' : ''} aria-pressed={kind === type} onClick={() => setKind(type)}>{type}</button>)}</div></div>
    {notice && <p className="resource-notice" role="status">{notice}</p>}
    <div className="resource-groups">{resourceKinds.filter(type => kind === 'All' || kind === type).map(type => {
      const GroupIcon = groupIcons[type]
      const items = filteredExamples.filter(resource => resource.kind === type)
      return <section key={type} className="resource-group" role="region" aria-label={type}>
        <div className="group-heading"><span><GroupIcon size={15} />{type}{!isLive(type) && <small className="example-label">Sample</small>}</span><div className="group-heading-actions"><span className="group-count">{isLive(type) ? live[type].query.isSuccess ? live[type].count : '—' : items.length}</span><button type="button" className="icon-button" aria-label={`Add ${isLive(type) ? addLabel[type] : type}`} title={isLive(type) ? `Add ${addLabel[type]}` : `${type} · adding comes later`} disabled={!isLive(type)} aria-describedby={!isLive(type) ? `later-${type}` : undefined} onClick={() => { if (isLive(type)) beginAdding(type) }}><Plus size={15} /></button></div></div>
        {isLive(type) ? liveList(type) : <><div className="resource-list">{items.length ? items.map(resource => {
          const Icon = icons[resource.icon]
          return <div className="resource-row" key={resource.id}>
            <span className="resource-icon"><Icon size={21} strokeWidth={1.65} /></span>
            <button type="button" className="resource-name" aria-label={resource.name} onClick={() => setDetailId(resource.id)}><span>{resource.name}<ArrowUpRight className="row-open-icon" size={13} /></span><small>Sample · not running</small></button>
            <button type="button" role="switch" aria-checked={resource.enabled} aria-label={`Enable ${resource.name}`} className={`switch ${resource.enabled ? 'checked' : ''}`} onClick={() => onToggle(resource.id)}><span /></button>
          </div>
        }) : <EmptyState title="No resources found" detail="Try another name or clear the filter." icon={Search} />}</div><p className="group-help" id={`later-${type}`}>Sample entries · adding comes later</p></>}
      </section>
    })}</div>
    <div className="page-footnote"><span className="small-dot" />MCP, API and Skills are saved to the local backend and connected, forwarded or exported to clients on demand; Tools are samples, and their switches only change the sample selection.</div>
    <Modal open={!!adding} onOpenChange={open => { if (!open) setAdding(null) }} title="Add resource" description={adding === 'API' ? 'Registers an API connection and its endpoints; nothing goes online, calls a model or spends quota.' : adding === 'Skills' ? 'Copies the skill directory to the local backend; the original directory is untouched and no client loads it immediately.' : 'Saves the MCP server configuration; nothing is connected, executed or installed.'} className="mcp-dialog">
      <div className="dialog-form mcp-form resource-type-field"><label htmlFor="resource-type">Resource type</label><select id="resource-type" value={adding ?? 'MCP'} onChange={event => setAdding(event.target.value as LiveKind)}><option value="MCP">MCP</option><option value="API">API</option><option value="Skills">Skill</option><option disabled>Tools · coming later</option></select></div>
      {adding === 'API' ? <APIForm key="adding-api" onSaved={connection => added(connection.name, 'Endpoints are not tested yet.')} onCancel={() => setAdding(null)} /> : adding === 'Skills' ? <SkillForm key="adding-skill" onSaved={skill => added(skill.name, skill.version > 1 ? 'Updated.' : 'Not enabled yet.')} onImported={summary => { setAdding(null); setSearch(''); setKind('All'); setNotice(summary) }} onCancel={() => setAdding(null)} /> : <MCPForm key="adding-mcp" onSaved={server => added(server.name, 'Connection is not tested yet.')} onCancel={() => setAdding(null)} />}
    </Modal>
    <Modal open={importing} onOpenChange={setImporting} title="Import configuration" description="Paste an mcpServers JSON configuration; no host client settings are read." className="mcp-dialog"><MCPImportForm key={importing ? 'importing' : 'closed'} onSaved={() => { setImporting(false); setSearch(''); setKind('All'); setNotice('Server configuration imported; all servers are disabled and untested.') }} onCancel={() => setImporting(false)} /></Modal>
    <Modal open={!!selectedMCP} onOpenChange={open => { if (!open) setSelectedMCP(null) }} title={selectedMCP?.name ?? 'MCP server'} description="Manage the connection and tool permissions of this server." className="mcp-dialog">{selectedMCP && <MCPDetail key={selectedMCP.id} id={selectedMCP.id} onDeleted={() => { setSelectedMCP(null); setNotice('Server configuration deleted.') }} onRenamed={server => setSelectedMCP({ id: server.id, name: server.name })} />}</Modal>
    <Modal open={!!selectedAPI} onOpenChange={open => { if (!open) setSelectedAPI(null) }} title={selectedAPI?.name ?? 'API connection'} description="Manage the endpoints, testing and enabling of this connection." className="mcp-dialog">{selectedAPI && <APIDetail key={selectedAPI.id} id={selectedAPI.id} onDeleted={() => { setSelectedAPI(null); setNotice('Connection deleted.') }} onRenamed={connection => setSelectedAPI({ id: connection.id, name: connection.name })} />}</Modal>
    <Modal open={!!selectedSkill} onOpenChange={open => { if (!open) setSelectedSkill(null) }} title={selectedSkill?.name ?? 'Skill'} description="View the local copy; reimport or delete it." className="mcp-dialog">{selectedSkill && <SkillDetail key={selectedSkill.id} id={selectedSkill.id} onDeleted={() => { setSelectedSkill(null); setNotice('Skill deleted.') }} />}</Modal>
    <Modal open={!!selected} onOpenChange={open => { if (!open) setDetailId(null) }} title={selected?.name ?? 'Resource details'} description={selected?.summary ?? ''}>
      {selected && <><div className="detail-facts"><div><span>Type</span><strong>{selected.kind} · sample</strong></div><div><span>Selection</span><strong>{selected.enabled ? 'Enabled' : 'Disabled'}</strong></div><div><span>Run state</span><strong><span className="small-dot" />Not running</strong></div></div><p className="detail-copy">{selected.detail}</p><div className="inline-note">Sample configuration · resets on refresh</div></>}
    </Modal>
  </section>
}
