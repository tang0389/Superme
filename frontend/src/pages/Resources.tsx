import { useEffect, useId, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronRight, Download, Layers3, LoaderCircle, Plus, RefreshCw, Search, Server, Sparkles, Wrench, type LucideIcon } from 'lucide-react'
import { EmptyState, Modal, ResourceIcon, SearchField } from '../components'
import { resourceKinds, type ResourceKind } from '../data'
import { displayError, useMCPServers, type MCPServer } from '../api/mcp'
import { useConnections, type APIConnection } from '../api/api'
import { authHeaders } from '../api/token'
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

// v0.30.2 (user 2026-11-19): the order the page shows each list in is a display preference kept by Superme; every list Superme returns,
// the one Agents see included, keeps the order resources were added in. A list is mcp, api, skill, tool or endpoints:<connection id>.
type Lists = Record<string, string[]>
const orderKey = ['resource-order'] as const
async function orderRequest(body?: { name: string; keys: string[] }): Promise<Lists> {
  const response = await fetch('/backend/api/v1/resource-order', { method: body ? 'PUT' : 'GET', body: body && JSON.stringify(body), headers: body ? { ...authHeaders(), 'Content-Type': 'application/json' } : authHeaders(), credentials: 'omit', cache: 'no-store' })
  if (!response.ok) throw new Error()
  if (body) return {}
  const lists: unknown = ((await response.json()) as { lists?: unknown } | null)?.lists
  if (!lists || typeof lists !== 'object') throw new Error()
  return Object.fromEntries(Object.entries(lists).filter(([, keys]) => Array.isArray(keys) && keys.every(key => typeof key === 'string')))
}
/** Rows in the saved order; rows never moved follow in the order Superme lists them. */
function arrange<T>(items: T[], key: (item: T) => string, saved: string[] | undefined): T[] {
  if (!saved?.length) return items
  const rank = new Map(saved.map((item, index) => [item, index]))
  return items.map((item, index) => ({ item, index, rank: rank.get(key(item)) ?? Infinity }))
    .sort((a, b) => (a.rank - b.rank) || (a.index - b.index)).map(entry => entry.item)
}

const HOLD_MS = 500, SLOP = 6
const claimed = new WeakSet<Event>()  // the innermost list under the pointer owns a press
type Sortable = { key: string; node: React.ReactNode }

// v0.30.2 (user 2026-11-19): hold a row for half a second, then drag it among the rows of its own list: a skill collection's
// skills and an API connection's endpoints are lists of their own, and the collection or connection moves as one row. A click, and
// a press that moves at once, behave as before. The four groups themselves do not move.
function Reorderable({ items, enabled, onMove }: { items: Sortable[]; enabled: boolean; onMove: (keys: string[]) => void }) {
  const list = useId()
  // While dragging, and after a drop until the list itself changes, the rows follow the local order (no flash of the old one).
  const [order, setOrder] = useState<{ keys: string[]; from: string } | null>(null)
  const [lifted, setLifted] = useState<string | null>(null)
  const end = useRef<(() => void) | null>(null)
  useEffect(() => () => end.current?.(), [])
  const nodes = new Map(items.map(item => [item.key, item.node]))
  const now = items.map(item => item.key).join()
  useEffect(() => { if (order && lifted === null && now !== order.from) setOrder(null) })
  const keys = order && order.keys.length === items.length && order.keys.every(key => nodes.has(key)) ? order.keys : items.map(item => item.key)
  function down(event: React.PointerEvent, key: string) {
    if (claimed.has(event.nativeEvent)) return
    claimed.add(event.nativeEvent)
    if (!enabled || event.button !== 0 || end.current) return
    const start = { x: event.clientX, y: event.clientY }, original = items.map(item => item.key)
    let current = original, armed = false, last: string | null = null
    const swallow = (other: Event) => { other.preventDefault(); other.stopPropagation() }
    const timer = window.setTimeout(() => {
      armed = true
      window.getSelection()?.removeAllRanges()
      document.body.classList.add('reordering')
      document.addEventListener('selectstart', swallow, true)
      document.addEventListener('dragstart', swallow, true)
      setOrder({ keys: original, from: original.join() }); setLifted(key)
    }, HOLD_MS)
    const move = (other: PointerEvent) => {
      if (!armed) { if (Math.hypot(other.clientX - start.x, other.clientY - start.y) > SLOP) finish(false); return }
      const at = document.elementFromPoint?.(other.clientX, other.clientY) ?? other.target
      let row = at instanceof Element ? at.closest('[data-sort-key]') : null
      while (row && row.getAttribute('data-sort-list') !== list) row = row.parentElement?.closest('[data-sort-key]') ?? null
      const over = row?.getAttribute('data-sort-key') ?? null
      if (!over || over === last) return
      last = over
      if (over === key) return
      const next = current.filter(item => item !== key)
      next.splice(current.indexOf(over), 0, key)
      current = next; setOrder({ keys: next, from: original.join() })
    }
    const up = () => finish(true), cancel = () => finish(false)
    const escape = (other: KeyboardEvent) => {  // Esc puts the row back; the release that follows still opens nothing
      if (!armed || other.key !== 'Escape') return
      swallow(other)
      window.removeEventListener('pointermove', move)
      current = original; setOrder(null); setLifted(null)
    }
    function finish(drop: boolean) {
      window.clearTimeout(timer)
      window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); window.removeEventListener('pointercancel', cancel)
      window.removeEventListener('keydown', escape, true); window.removeEventListener('blur', cancel)
      document.removeEventListener('selectstart', swallow, true); document.removeEventListener('dragstart', swallow, true)
      document.body.classList.remove('reordering')
      end.current = null
      if (!armed) return
      window.addEventListener('click', swallow, { capture: true, once: true })  // the release opens nothing and flips no switch
      window.setTimeout(() => window.removeEventListener('click', swallow, true), 0)
      setLifted(null)
      if (drop && current.join() !== original.join()) onMove(current)
      else setOrder(null)
    }
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', up); window.addEventListener('pointercancel', cancel)
    window.addEventListener('keydown', escape, true); window.addEventListener('blur', cancel)
    end.current = () => finish(false)
  }
  return <>{keys.map(key => <div key={key} className={key === lifted ? 'sort-row lifted' : 'sort-row'} data-sort-key={key} data-sort-list={list} onPointerDown={event => down(event, key)}>{nodes.get(key)}</div>)}</>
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
  const order = useQuery({ queryKey: orderKey, queryFn: () => orderRequest(), networkMode: 'always', retry: false, refetchOnMount: 'always' })
  const saved = order.data ?? {}
  const filteredMCP = arrange(servers.data ?? [], server => server.id, saved.mcp).filter(server => matches(server.name))
  const filteredAPI = arrange(connections.data ?? [], connection => connection.id, saved.api).filter(connection => matches(connection.name))
  const filteredSkills = arrange(skills.data ?? [], skill => skill.id, saved.skill).filter(skill => matches(skill.name))
  const filteredTools = arrange(tools.data ?? [], tool => tool.id, saved.tool).filter(tool => matches(tool.name))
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
  // v0.30.2: a list is ordered only while it shows every row and it and its saved order are current.
  const sortable = (type: ResourceKind) => !search.trim() && live[type].query.isSuccess && !live[type].query.isFetching && order.isSuccess && !order.isFetching
  async function reorder(name: string, keys: string[]) {
    setNotice('')
    client.setQueryData<Lists>(orderKey, old => ({ ...old, [name]: keys }))
    try { await orderRequest({ name, keys }) } catch {
      setNotice('The new order could not be saved. Refresh and try again.')
      await client.invalidateQueries({ queryKey: orderKey })
    }
  }
  function skillRows(): { items: Sortable[]; save: (keys: string[]) => void } {
    const row = (skill: Skill) => <SkillRow key={skill.id} skill={skill} stale={skills.isError || skills.isFetching} onOpen={() => openSkill(skill)} />
    const groups = new Map<string, Skill[]>()
    for (const skill of filteredSkills) { const key = skill.collection ? `group:${skill.collection}` : `one:${skill.id}`; groups.set(key, [...(groups.get(key) ?? []), skill]) }
    const save = (keys: string[], members: Map<string, Skill[]> = groups) => void reorder('skill', keys.flatMap(key => members.get(key)!.map(skill => skill.id)))
    const within = (key: string, ids: string[]) => save([...groups.keys()], new Map([...groups, [key, ids.map(id => groups.get(key)!.find(skill => skill.id === id)!)]]))
    return { save, items: [...groups].map(([key, group]) => ({ key, node: key.startsWith('one:') ? row(group[0]) : <SkillCollection key={key} name={group[0].collection!} icon={group[0].icon} forced={!!search.trim()}
      count={<small>{group.filter(skill => skill.enabled).length} of {group.length} enabled</small>} control={(() => { const all = group.every(skill => skill.enabled), some = group.some(skill => skill.enabled)
        return <button type="button" role="switch" aria-checked={all ? true : some ? 'mixed' : false} aria-label={`Enable all skills in ${group[0].collection}`} title={all ? 'Turn all off' : 'Turn all on'} disabled={switchingGroup !== null || skills.isFetching} className={`switch ${all ? 'checked' : some ? 'mixed' : ''}`} onClick={event => { event.preventDefault(); event.stopPropagation(); void switchGroup(group[0].collection!, group, !all) }}><span /></button> })()}><Reorderable items={group.map(skill => ({ key: skill.id, node: row(skill) }))} enabled={sortable('Skills')} onMove={ids => within(key, ids)} /></SkillCollection> })) }
  }
  function liveList(type: ResourceKind) {
    const query = live[type].query
    const skillList = type === 'Skills' ? skillRows() : null
    const rows: Sortable[] = type === 'MCP' ? filteredMCP.map(server => ({ key: server.id, node: <MCPRow server={server} stale={servers.isError || servers.isFetching} onOpen={() => openMCP(server)} /> })) : type === 'API' ? filteredAPI.map(connection => ({ key: connection.id, node: <APIRow connection={connection} stale={connections.isError || connections.isFetching} onOpen={() => openAPI(connection)} onOpenEndpoint={name => { setNotice(''); setEditingEndpoint({ connection, endpoint: name }) }}
      endpointList={rows => <Reorderable items={arrange(rows, row => row.key, saved[`endpoints:${connection.id}`])} enabled={sortable('API')} onMove={keys => void reorder(`endpoints:${connection.id}`, keys)} />} /> })) : type === 'Tools' ? filteredTools.map(tool => ({ key: tool.id, node: <ToolRow tool={tool} stale={tools.isError || tools.isFetching} onOpen={() => openTool(tool)} /> })) : skillList!.items
    const move = (keys: string[]) => type === 'Skills' ? skillList!.save(keys) : void reorder(type === 'MCP' ? 'mcp' : type === 'API' ? 'api' : 'tool', keys)
    return <div className="resource-list">{query.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading {liveLabel[type]}…</div> : <>
      {query.isError && <div className="mcp-load-error"><p role="alert">{displayError(query.error)}</p>{query.data && <p className="field-help">Showing the last loaded data. Refresh before making changes.</p>}<button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={13} className={query.isFetching ? 'spin' : ''} />Retry</button></div>}
      <Reorderable items={rows} enabled={sortable(type)} onMove={move} />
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
