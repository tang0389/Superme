import { useEffect, useId, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ChevronRight, Download, Layers3, LoaderCircle, Plus, RefreshCw, Search, Server, Sparkles, Wrench, type LucideIcon } from 'lucide-react'
import { EmptyState, Modal, ResourceIcon, SearchField } from '../components'
import { resourceKinds, type ResourceKind } from '../data'
import { displayError, useMCPServers, type MCPServer } from '../api/mcp'
import { useConnections, type APIConnection } from '../api/api'
import { skillKeys, skillsAPI, useSkills, type Skill } from '../api/skills'
import MCPDetail, { MCPRow } from './MCPDetail'
import { MCPForm, MCPImportForm } from './MCPForms'
import APIDetail, { APIRow } from './APIDetail'
import { APIForm } from './APIForms'
import SkillDetail, { SkillRow } from './SkillDetail'
import { SkillForm } from './SkillForms'
import { useTools, type Tool } from '../api/tools'
import ToolDetail, { ToolRow } from './ToolDetail'
import { ToolForm } from './ToolForms'

const groupIcons: Record<ResourceKind, LucideIcon> = { MCP: Server, Skills: Sparkles, API: Layers3, Tools: Wrench }
const liveLabel: Record<ResourceKind, string> = { MCP: 'MCP servers', API: 'API connections', Skills: 'Skills', Tools: 'Tools' }
const addLabel: Record<ResourceKind, string> = { MCP: 'MCP', API: 'API', Skills: 'Skill', Tools: 'Tool' }
const emptyHint: Record<ResourceKind, string> = { MCP: 'Add a server configuration and test the connection when ready.', API: 'Register a connection and its endpoints and test when ready.', Skills: 'Import a local skill directory; enabled skills ship with the client exports.', Tools: 'Add a Python function from a .py file and test it when ready.' }

// P13 (user 2026-11-06): a skill collection has no page of its own, so its name expands it too; the chevron sits in the
// left column like the API rows' and is a real disclosure button.
function SkillCollection({ name, icon, forced, count, control, children }: { name: string; icon: Skill['icon']; forced: boolean; count: React.ReactNode; control: React.ReactNode; children: React.ReactNode }) {
  const [open, setOpen] = useState(false)
  const shown = open || forced
  const panel = useId()
  const toggle = () => setOpen(!shown)
  return <div className="skill-collection"><div className="resource-row">
    <button type="button" className="row-disclosure" aria-expanded={shown} aria-controls={panel} aria-label={`Show skills in ${name}`} onClick={toggle}><ChevronRight className={`collection-chevron ${shown ? 'open' : ''}`} size={14} /></button>
    <button type="button" className="resource-icon-open" tabIndex={-1} aria-hidden="true" onClick={toggle}><ResourceIcon name={name} icon={icon} /></button>
    <button type="button" className="resource-name" aria-expanded={shown} aria-controls={panel} onClick={toggle}><span>{name}</span>{count}</button>
    {control}</div>
    {shown && <div className="skill-collection-rows" id={panel}>{children}</div>}</div>
}

export default function ResourcesPage() {
  const servers = useMCPServers()
  const connections = useConnections()
  const skills = useSkills()
  const tools = useTools()
  const [search, setSearch] = useState('')
  const [kind, setKind] = useState<ResourceKind | 'All'>('All')
  const [selectedMCP, setSelectedMCP] = useState<{ id: string; name: string } | null>(null)
  const [selectedAPI, setSelectedAPI] = useState<{ id: string; name: string } | null>(null)
  const [editingEndpoint, setEditingEndpoint] = useState<{ connection: APIConnection; endpoint: string } | null>(null)  // P13: Edit connection at that endpoint
  const [selectedSkill, setSelectedSkill] = useState<{ id: string; name: string } | null>(null)
  const [selectedTool, setSelectedTool] = useState<{ id: string; name: string } | null>(null)
  const [adding, setAdding] = useState<ResourceKind | null>(null)
  const [importing, setImporting] = useState(false)
  const [notice, setNotice] = useState('')
  useEffect(() => {
    if (!notice) return
    const timer = setTimeout(() => setNotice(''), 3200)
    return () => clearTimeout(timer)
  }, [notice])
  function beginAdding(type: ResourceKind) { setNotice(''); setAdding(type) }
  function beginImporting() { setNotice(''); setImporting(true) }
  function openMCP(server: MCPServer) { setNotice(''); setSelectedMCP({ id: server.id, name: server.name }) }
  function openAPI(connection: APIConnection) { setNotice(''); setSelectedAPI({ id: connection.id, name: connection.name }) }
  function openSkill(skill: Skill) { setNotice(''); setSelectedSkill({ id: skill.id, name: skill.name }) }
  function openTool(tool: Tool) { setNotice(''); setSelectedTool({ id: tool.id, name: tool.name }) }
  const matches = (name: string) => name.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase())
  const filteredMCP = (servers.data ?? []).filter(server => matches(server.name))
  const filteredAPI = (connections.data ?? []).filter(connection => matches(connection.name))
  const filteredSkills = (skills.data ?? []).filter(skill => matches(skill.name))
  const filteredTools = (tools.data ?? []).filter(tool => matches(tool.name))
  const live = { MCP: { query: servers, count: filteredMCP.length }, API: { query: connections, count: filteredAPI.length }, Skills: { query: skills, count: filteredSkills.length }, Tools: { query: tools, count: filteredTools.length } }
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
    return [...groups].map(([key, group]) => key.startsWith('one:') ? row(group[0]) : <SkillCollection key={key} name={group[0].collection!} icon={group[0].icon} forced={!!search.trim()}
      count={<small>{group.filter(skill => skill.enabled).length} of {group.length} enabled</small>} control={(() => { const all = group.every(skill => skill.enabled), some = group.some(skill => skill.enabled)
        return <button type="button" role="switch" aria-checked={all ? true : some ? 'mixed' : false} aria-label={`Enable all skills in ${group[0].collection}`} title={all ? 'Turn all off' : 'Turn all on'} disabled={switchingGroup !== null || skills.isFetching} className={`switch ${all ? 'checked' : some ? 'mixed' : ''}`} onClick={event => { event.preventDefault(); event.stopPropagation(); void switchGroup(group[0].collection!, group, !all) }}><span /></button> })()}>{group.map(row)}</SkillCollection>)
  }
  function liveList(type: ResourceKind) {
    const query = live[type].query
    const rows = type === 'MCP' ? filteredMCP.map(server => <MCPRow key={server.id} server={server} stale={servers.isError || servers.isFetching} onOpen={() => openMCP(server)} />) : type === 'API' ? filteredAPI.map(connection => <APIRow key={connection.id} connection={connection} stale={connections.isError || connections.isFetching} onOpen={() => openAPI(connection)} onOpenEndpoint={name => { setNotice(''); setEditingEndpoint({ connection, endpoint: name }) }} />) : type === 'Tools' ? filteredTools.map(tool => <ToolRow key={tool.id} tool={tool} stale={tools.isError || tools.isFetching} onOpen={() => openTool(tool)} />) : skillRows()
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
      return <section key={type} className="resource-group" role="region" aria-label={type}>
        <div className="group-heading"><span><GroupIcon size={15} />{type}</span><div className="group-heading-actions"><span className="group-count">{live[type].query.isSuccess ? live[type].count : '—'}</span><button type="button" className="icon-button" aria-label={`Add ${addLabel[type]}`} title={`Add ${addLabel[type]}`} onClick={() => beginAdding(type)}><Plus size={15} /></button></div></div>
        {liveList(type)}
      </section>
    })}</div>
    <div className="page-footnote"><span className="small-dot" />MCP, API, Skills and Tools are saved to the local backend; servers connect, APIs forward and Tools run only when a test or an Agent call needs them.</div>
    <Modal open={!!adding} onOpenChange={open => { if (!open) setAdding(null) }} title="Add resource" description={adding === 'Tools' ? 'Runs one of your Python functions for Agents; saving tests it.' : adding === 'API' ? 'Registers an API connection and its endpoints; nothing goes online, calls a model or spends quota.' : adding === 'Skills' ? 'Copies the skill directory to the local backend; the original directory is untouched and no client loads it immediately.' : 'Saves the MCP server configuration; nothing is connected, executed or installed.'} className="mcp-dialog">
      <div className="dialog-form mcp-form resource-type-field"><label htmlFor="resource-type">Resource type</label><select id="resource-type" value={adding ?? 'MCP'} onChange={event => setAdding(event.target.value as ResourceKind)}><option value="MCP">MCP</option><option value="API">API</option><option value="Skills">Skill</option><option value="Tools">Tool</option></select></div>
      {adding === 'Tools' ? <ToolForm key="adding-tool" onSaved={tool => added(tool.name, tool.tested ? 'Tested and switched on.' : 'The test failed; open it to see why.')} onCancel={() => setAdding(null)} /> : adding === 'API' ? <APIForm key="adding-api" onSaved={connection => added(connection.name, 'Endpoints are not tested yet.')} onCancel={() => setAdding(null)} /> : adding === 'Skills' ? <SkillForm key="adding-skill" onSaved={skill => added(skill.name, skill.version > 1 ? 'Updated.' : 'Not enabled yet.')} onImported={summary => { setAdding(null); setSearch(''); setKind('All'); setNotice(summary) }} onCancel={() => setAdding(null)} /> : <MCPForm key="adding-mcp" onSaved={server => added(server.name, 'Connection is not tested yet.')} onCancel={() => setAdding(null)} />}
    </Modal>
    <Modal open={importing} onOpenChange={setImporting} title="Import configuration" description="Paste an mcpServers JSON configuration; no host client settings are read." className="mcp-dialog"><MCPImportForm key={importing ? 'importing' : 'closed'} onSaved={() => { setImporting(false); setSearch(''); setKind('All'); setNotice('Server configuration imported; all servers are disabled and untested.') }} onCancel={() => setImporting(false)} /></Modal>
    <Modal open={!!selectedMCP} onOpenChange={open => { if (!open) setSelectedMCP(null) }} title={selectedMCP?.name ?? 'MCP server'} description="Manage the connection and tool permissions of this server." className="mcp-dialog">{selectedMCP && <MCPDetail key={selectedMCP.id} id={selectedMCP.id} onDeleted={() => { setSelectedMCP(null); setNotice('Server configuration deleted.') }} onRenamed={server => setSelectedMCP({ id: server.id, name: server.name })} />}</Modal>
    <Modal open={!!selectedAPI} onOpenChange={open => { if (!open) setSelectedAPI(null) }} title={selectedAPI?.name ?? 'API connection'} description="Manage the endpoints, testing and enabling of this connection." className="mcp-dialog">{selectedAPI && <APIDetail key={selectedAPI.id} id={selectedAPI.id} onDeleted={() => { setSelectedAPI(null); setNotice('Connection deleted.') }} onRenamed={connection => setSelectedAPI({ id: connection.id, name: connection.name })} />}</Modal>
    <Modal open={!!editingEndpoint} onOpenChange={open => { if (!open) setEditingEndpoint(null) }} title="Edit connection" description="Changing the address, authentication or headers requires a new test. Saving does not go online." className="mcp-dialog">{editingEndpoint && <APIForm key={`${editingEndpoint.connection.id}:${editingEndpoint.endpoint}`} initial={editingEndpoint.connection} focus={editingEndpoint.endpoint} onSaved={() => { setEditingEndpoint(null); setNotice('Connection saved; if the address, authentication or headers changed, test it again.') }} onCancel={() => setEditingEndpoint(null)} />}</Modal>
    <Modal open={!!selectedSkill} onOpenChange={open => { if (!open) setSelectedSkill(null) }} title={selectedSkill?.name ?? 'Skill'} description="View the local copy; reimport or delete it." className="mcp-dialog">{selectedSkill && <SkillDetail key={selectedSkill.id} id={selectedSkill.id} onDeleted={() => { setSelectedSkill(null); setNotice('Skill deleted.') }} />}</Modal>
    <Modal open={!!selectedTool} onOpenChange={open => { if (!open) setSelectedTool(null) }} title={selectedTool?.name ?? 'Tool'} description="Test this function, switch it on for Agents, edit or delete it." className="mcp-dialog">{selectedTool && <ToolDetail key={selectedTool.id} id={selectedTool.id} onDeleted={() => { setSelectedTool(null); setNotice('Tool deleted.') }} onRenamed={tool => setSelectedTool({ id: tool.id, name: tool.name })} />}</Modal>
  </section>
}
