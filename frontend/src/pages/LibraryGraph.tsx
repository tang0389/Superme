import { Fragment, useCallback, useEffect, useMemo, useRef, useState, type PointerEvent, type ReactNode } from 'react'
import { useInfiniteQuery, useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { ChevronRight, FileText, History, LoaderCircle, LocateFixed, Network, RefreshCw, RotateCcw, Search, Trash2 } from 'lucide-react'
import { EmptyState, IconButton, Modal, SearchField } from '../components'
import { isObject } from '../api/api'
import { displayError } from '../api/mcp'
import { editorName } from '../api/memory'
import { GraphError, graphAPI, graphKeys, nodeTypes, type Evidence, type List, type Location, type LogItem, type MapRelation, type NodeHead, type NodeType, type PaperHead, type PaperInfo, type RecordHead, type RecordLink, type Relation, type Result, type SourceStatus } from '../api/graph'

// P19 §6, P20 §3, P20c, P21: the Graph view of the Library: the map, and one kind of page, a node's details, in a dialog (user 2026-11-16).
// Read-only apart from deleting a node, a relation or a result and taking a paper or record off a node; hidden items carry a Hidden badge.
type Select = (node?: string, replace?: boolean) => void
type Open = (location: Location) => void
type Pick = (node: NodeHead) => void
type LogTarget = { item?: string; name: string }
type Removal = { kind: 'node' | 'relation' | 'result'; id: string; name: string }

const label = (text: string) => text.charAt(0).toUpperCase() + text.slice(1).replace(/_/g, ' ')
const derivedText: Record<string, string> = { children: 'Subdirections', followups: 'Follow-ups', team_followups: 'Same-team follow-ups' }
const roleText: Record<string, string> = { sft: 'SFT', rl: 'RL', evaluated_on: 'Evaluated on' }  // P21: record roles
const roleLabel = (role: string) => roleText[role] ?? label(role)
const amount = (result: Result) => result.unit === '%' ? `${result.value}%` : result.unit ? `${result.value} ${result.unit}` : String(result.value)
const settingText = (result: Result) => Object.entries(result.setting).map(([key, value]) => ['model', 'note'].includes(key) ? String(value) : `${label(key)} ${value}`).join(' · ')
const recordNames = (list?: RecordHead[]) => list?.length ? list.map(item => item.name).join(', ') : null
const sourceText: Record<SourceStatus, string> = { quote: 'Quote', paper: 'Paper', none: 'Missing' }  // P20b: no Unsourced list; a missing source is tagged
const ids = (paper: PaperHead) => paper.identifiers.map(item => `${item.type}:${item.value}`).join(' · ')
const isPaper = (item: NodeHead | PaperHead): item is PaperHead => 'title' in item
const named = (value: unknown) => isObject(value) ? [value.name, value.title].find((item): item is string => typeof item === 'string') : undefined
const stamp = (time: string, by: string | null) => `${new Date(time).toLocaleString()} by ${editorName(by)}`
const loading = <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading…</div>
const options = { networkMode: 'always', retry: false } as const

function Failed({ error, retry }: { error: unknown; retry: () => void }) {
  return <div className="mcp-load-error"><p role="alert">{displayError(error)}</p><button type="button" className="button compact" onClick={retry}><RefreshCw size={13} />Retry</button></div>
}
// A page deleted elsewhere (404) clears the selection and refreshes the graph instead of offering a Retry that cannot work.
function useGone(error: unknown, gone: () => void) {
  const client = useQueryClient()
  useEffect(() => { if (error instanceof GraphError && error.status === 404) { gone(); void client.invalidateQueries({ queryKey: graphKeys.all }) } }, [error, client])  // eslint-disable-line react-hooks/exhaustive-deps
}
const Hidden = ({ hidden }: { hidden?: boolean }) => hidden ? <span className="graph-badge" title="Hidden from Agents">Hidden</span> : null
function NodeLink({ node, onNode }: { node: NodeHead; onNode: Pick }) {
  return <><button type="button" className="link-button" onClick={() => onNode(node)}>{node.name}</button><Hidden hidden={node.hidden} /></>
}
const PaperName = ({ paper }: { paper: PaperHead }) => <><span className="graph-paper-title">{paper.title}</span>{paper.year !== null && <small>{paper.year}</small>}<Hidden hidden={paper.hidden} /></>
// A Library location opens the reader at its file and anchor or page; a location in an unregistered folder cannot open.
function Place({ location, onOpen, bare }: { location: Location; onOpen: Open; bare?: boolean }) {
  const text = `${location.folder} / ${location.path}${location.anchor ? ` #${location.anchor}` : ''}${location.pages ? ` p. ${location.pages}` : ''}`
  return <>{location.missing ? <><span className="graph-missing">{text}</span>{!bare && <span className="graph-badge">Unavailable</span>}</> : <button type="button" className="link-button" onClick={() => onOpen(location)}>{text}</button>}<Hidden hidden={location.hidden} /></>
}
function Source({ evidence, onOpen }: { evidence: Evidence | null; onOpen: Open }) {
  if (!evidence || (!evidence.paper && !evidence.location)) return null
  return <span className="graph-evidence">{evidence.paper && <PaperName paper={evidence.paper} />}{evidence.location && <Place location={evidence.location} onOpen={onOpen} />}{evidence.quote && <q className="graph-quote">{evidence.quote}</q>}</span>
}
function Section({ title, list, counted = true, children }: { title: string; list: List<unknown>; counted?: boolean; children: ReactNode }) {
  if (!list.items.length && !list.more) return null
  return <section className="graph-section" aria-label={title}><div className="tools-heading"><h3>{title}</h3>{counted && <span>{list.items.length + list.more}</span>}</div>{children}{list.more > 0 && <p className="field-help">+{list.more} more</p>}</section>
}
function Facts({ rows }: { rows: [string, ReactNode][] }) {
  return <dl className="detail-facts">{rows.filter(([, value]) => value !== null && value !== undefined && value !== '').map(([name, value]) => <div key={name}><span>{name}</span><strong>{value}</strong></div>)}</dl>
}
// Delete confirmations follow the Memory page (user 2026-11-16): a dialog naming the item, then Cancel or Confirm delete.
function DeleteDialog({ title, text, pending, error, onCancel, onConfirm, action = 'Confirm delete' }: { title?: string; text: string; pending: boolean; error: unknown; onCancel: () => void; onConfirm: () => void; action?: string }) {
  return <Modal open={!!title} onOpenChange={value => { if (!value) onCancel() }} title={title ?? ''} description={`${text} This cannot be undone.`}>
    {error ? <p role="alert" className="field-error">{displayError(error)}</p> : null}
    <div className="dialog-actions"><button type="button" className="button" onClick={onCancel}>Cancel</button>
      <button type="button" className="button danger" disabled={pending} onClick={onConfirm}>{pending ? <LoaderCircle size={15} className="spin" /> : <Trash2 size={15} />}{action}</button></div></Modal>
}
function Row({ node, selected, onSelect }: { node: NodeHead; selected: boolean; onSelect: Select }) {
  return <button type="button" className={`collection-item ${selected ? 'selected' : ''} ${node.hidden ? 'agent-hidden' : ''}`} aria-pressed={selected} onClick={() => onSelect(node.id)}><span><strong>{node.name}</strong><small>{label(node.type)}</small></span><Hidden hidden={node.hidden} /></button>
}
// P20: a type's nodes nest under the same-type nodes they sit under (kids), opened level by level; a node with several such parents
// shows under each.
function Tree({ items, depth, kids, open, toggle, selected, onSelect }: { items: NodeHead[]; depth: number; kids: (id: string) => NodeHead[]; open: Set<string>; toggle: (id: string) => void; selected?: string; onSelect: Select }) {
  return <>{items.map(item => { const children = kids(item.id)
    return <Fragment key={item.id}>
      <div className="graph-branch" style={{ paddingLeft: depth * 14 }}>
        {children.length ? <button type="button" className="row-disclosure" aria-label={`Expand ${item.name}`} aria-expanded={open.has(item.id)} onClick={() => toggle(item.id)}><ChevronRight size={14} className={`collection-chevron ${open.has(item.id) ? 'open' : ''}`} /></button> : <span className="row-disclosure" />}
        <Row node={item} selected={selected === item.id} onSelect={onSelect} />
      </div>
      {open.has(item.id) && <Tree items={children} depth={depth + 1} kids={kids} open={open} toggle={toggle} selected={selected} onSelect={onSelect} />}
    </Fragment> })}</>
}

// P20c (user 2026-11-16): a paper is material of nodes, so it shows only here: its row opens to its details, and one attached here can be
// taken off this node (a paper nothing uses any more then goes, its file stays). A paper cited as a Source goes with its relation.
function PaperItem({ paper, role, attachment, node, onOpen }: { paper: PaperInfo; role: string; attachment?: string; node: string; onOpen: Open }) {
  const client = useQueryClient()
  const [open, setOpen] = useState(false), [asking, setAsking] = useState(false)
  const removal = useMutation({ ...options, mutationFn: (id: string) => graphAPI.removeAttachment(id), onSuccess: () => setAsking(false),
    onSettled: async () => { await client.invalidateQueries({ queryKey: graphKeys.all }) } })
  return <li className="graph-paper">
    <button type="button" className="row-disclosure" aria-label={`Details of ${paper.title}`} aria-expanded={open} onClick={() => setOpen(!open)}><ChevronRight size={13} className={`collection-chevron ${open ? 'open' : ''}`} /></button>
    <PaperName paper={paper} /><small>{role}</small>{paper.locations?.map((location, index) => <span key={index}><Place location={location} onOpen={onOpen} /></span>)}
    {open && <div className="graph-paper-detail"><Facts rows={[['Authors', paper.authors?.join(', ')], ['Venue', paper.venue], ['Identifiers', ids(paper)], ['Updated', paper.updated_at ? stamp(paper.updated_at, paper.updated_by ?? null) : null]]} />
      {attachment && <IconButton label={`Remove ${paper.title} from ${node}`} className="delete-action" onClick={() => { removal.reset(); setAsking(true) }}><Trash2 size={15} /></IconButton>}</div>}
    <DeleteDialog title={asking ? 'Remove this paper from the node?' : undefined} action="Remove" pending={removal.isPending} error={removal.isError ? removal.error : null} onCancel={() => setAsking(false)} onConfirm={() => { if (attachment) removal.mutate(attachment) }}
      text={`"${paper.title}" will no longer be attached to ${node}. If nothing else uses it, its record goes; the file stays in the Library.`} />
  </li>
}

// P21 (user 2026-11-17): a training data or evaluation record is material of nodes like a paper: its row opens to its details and it can be
// taken off this node (a record nothing uses any more then goes).
function RecordItem({ link, node, onOpen }: { link: RecordLink; node: string; onOpen: Open }) {
  const client = useQueryClient()
  const [open, setOpen] = useState(false), [asking, setAsking] = useState(false)
  const page = useQuery({ queryKey: [...graphKeys.all, 'record', link.record.id], queryFn: () => graphAPI.record(link.record.id), enabled: open, ...options })
  const removal = useMutation({ ...options, mutationFn: (id: string) => graphAPI.removeAttachment(id), onSuccess: () => setAsking(false),
    onSettled: async () => { await client.invalidateQueries({ queryKey: graphKeys.all }) } })
  const { record } = link, detail = page.data
  return <li className="graph-paper">
    <button type="button" className="row-disclosure" aria-label={`Details of ${record.name}`} aria-expanded={open} onClick={() => setOpen(!open)}><ChevronRight size={13} className={`collection-chevron ${open ? 'open' : ''}`} /></button>
    <span className="graph-paper-title">{record.name}</span><small>{label(record.kind)}</small><small>{roleLabel(link.role)}</small>
    <span className="graph-badge">{sourceText[link.source_status]}</span><Hidden hidden={link.hidden || record.hidden} />
    {link.evidence?.location && <span><Place location={link.evidence.location} onOpen={onOpen} /></span>}
    {open && <div className="graph-paper-detail">{page.isError ? <Failed error={page.error} retry={() => { void page.refetch() }} /> : !detail ? loading
      : <Facts rows={[['Description', detail.record.description], ['Aliases', record.aliases.join(', ')], ['Derived from', recordNames(detail.record.derived_from)],
        ['Derived data', recordNames(detail.downstream)], ['Overlaps', recordNames(detail.record.overlaps)], ['Overlapped by', recordNames(detail.overlapped_by)],
        ['Adopts', recordNames(detail.record.adopts)], ['Adopted by', recordNames(detail.adopted_by)]]} />}
      <IconButton label={`Remove ${record.name} from ${node}`} className="delete-action" onClick={() => { removal.reset(); setAsking(true) }}><Trash2 size={15} /></IconButton></div>}
    <DeleteDialog title={asking ? 'Remove this record from the node?' : undefined} action="Remove" pending={removal.isPending} error={removal.isError ? removal.error : null} onCancel={() => setAsking(false)} onConfirm={() => removal.mutate(link.attachment)}
      text={`"${record.name}" will no longer be attached to ${node}. If nothing else uses it, it goes.`} />
  </li>
}

// P21: a result row opens to every technique's value on the same evaluation and metric, best first (from the evaluation's record).
function Ranking({ result, onNode }: { result: Result; onNode: Pick }) {
  const page = useQuery({ queryKey: [...graphKeys.all, 'record', result.evaluation.id], queryFn: () => graphAPI.record(result.evaluation.id), ...options })
  if (page.isPending) return loading
  if (page.isError) return <Failed error={page.error} retry={() => { void page.refetch() }} />
  const group = page.data.comparison?.find(item => item.results.some(other => other.id === result.id))
  return <ol className="graph-ranking" aria-label={`Ranking on ${result.evaluation.name} ${result.metric}`}>{group?.results.map(item =>
    <li key={item.id} className={item.id === result.id ? 'current' : undefined}><NodeLink node={item.technique} onNode={onNode} /><span className="graph-value">{amount(item)}</span>
      {settingText(item) && <small>{settingText(item)}</small>}<Hidden hidden={item.hidden} /></li>)}</ol>
}
function ResultTable({ results, onNode, onOpen, onDelete }: { results: Result[]; onNode: Pick; onOpen: Open; onDelete: (result: Result) => void }) {
  const [open, setOpen] = useState<string>()
  return <div className="activity-frame"><table className="client-activity graph-relations graph-results" aria-label="Results">
    <thead><tr><th scope="col">Evaluation</th><th scope="col">Metric</th><th scope="col">Value</th><th scope="col">Setting</th><th scope="col">Source</th><th scope="col"><span className="sr-only">Action</span></th></tr></thead>
    <tbody>{results.map(result => <Fragment key={result.id}><tr>
      <td><button type="button" className="row-disclosure" aria-label={`Ranking of ${result.evaluation.name} ${result.metric}`} aria-expanded={open === result.id} onClick={() => setOpen(open === result.id ? undefined : result.id)}><ChevronRight size={13} className={`collection-chevron ${open === result.id ? 'open' : ''}`} /></button>{result.evaluation.name}</td>
      <td>{result.metric}{result.lower_is_better && <small>Lower is better</small>}</td><td className="graph-value">{amount(result)}</td><td>{settingText(result)}</td>
      <td><span className="graph-badge">{result.evidence?.location?.missing ? 'Missing' : sourceText[result.source_status]}</span><Hidden hidden={result.hidden} />
        {result.evidence?.location && <small><Place location={result.evidence.location} onOpen={onOpen} bare /></small>}{result.evidence?.quote && <q className="graph-quote">{result.evidence.quote}</q>}</td>
      <td className="row-action"><IconButton label={`Delete result ${result.evaluation.name} ${result.metric}`} className="delete-action" onClick={() => onDelete(result)}><Trash2 size={14} /></IconButton></td></tr>
      {open === result.id && <tr><td colSpan={6}><Ranking result={result} onNode={onNode} /></td></tr>}</Fragment>)}</tbody></table></div>
}

// A node's details (P19 §6): the page the map's Details button and Files' Show in graph open in a dialog.
function NodeView({ id, onNode, onGone, onOpen, onLog }: { id: string; onNode: Pick; onGone: () => void; onOpen: Open; onLog?: (target: LogTarget) => void }) {
  const client = useQueryClient()
  const page = useQuery({ queryKey: [...graphKeys.all, 'node', id], queryFn: () => graphAPI.node(id), ...options })
  const [asking, setAsking] = useState<Removal>()
  const removal = useMutation({ ...options, mutationFn: (target: Removal) => ({ node: graphAPI.removeNode, relation: graphAPI.removeRelation, result: graphAPI.removeResult })[target.kind](target.id),
    onSuccess: (_, target) => { setAsking(undefined); if (target.kind === 'node') onGone() },
    onSettled: async () => { await client.invalidateQueries({ queryKey: graphKeys.all }) } })
  useGone(page.error, onGone)
  if (page.isPending) return loading
  if (page.isError) return <Failed error={page.error} retry={() => { void page.refetch() }} />
  const { node, papers, cited = [], outgoing, incoming, derived, records = { items: [], more: 0 }, results = [] } = page.data
  // the backend caps a node's records at 50 (training data listed first); the rest are counted under the last section shown
  const last: RecordHead['type'] = records.items.some(item => item.record.type === 'evaluation') ? 'evaluation' : 'training_data'
  const recordsOf = (type: RecordHead['type']) => ({ items: records.items.filter(item => item.record.type === type), more: type === last ? records.more : 0 })
  const ask = (target: Removal) => { removal.reset(); setAsking(target) }
  const attached = new Set(papers.items.map(item => item.paper.id))
  const material: { key: string; role: string; paper: PaperInfo; attachment?: string }[] = [...papers.items.map(({ attachment, role, paper }) => ({ key: attachment, role: label(role), paper, attachment })),
    ...cited.filter(item => !attached.has(item.paper.id)).map(({ paper }) => ({ key: `cited-${paper.id}`, role: 'Source', paper }))]
  // A direction's members are listed by type below, so its incoming belongs_to relations are not repeated.
  const relations = [...outgoing.items.map(item => ({ item, out: true })), ...incoming.items.filter(item => node.type !== 'direction' || item.type !== 'belongs_to').map(item => ({ item, out: false }))]
  const groups = Object.entries(derived).filter(([, list]) => list.items.length || list.more)
  const relation = ({ item, out }: { item: Relation; out: boolean }) => {
    const other = out ? item.target : item.source, about = item.problem?.id === node.id && item.source.id !== node.id && item.target.id !== node.id
    return <Fragment key={item.id}><tr>
      <td className="graph-arrow" title={about ? undefined : out ? 'Outgoing' : 'Incoming'}>{about ? '' : out ? '→' : '←'}</td>
      {about ? <td colSpan={2}><NodeLink node={item.source} onNode={onNode} /> {item.type.replace(/_/g, ' ')} <NodeLink node={item.target} onNode={onNode} />{item.condition && <small>{item.condition}</small>}</td>
        : <><td>{label(item.type)}{item.problem && <> on <NodeLink node={item.problem} onNode={onNode} /></>}{item.condition && <small>{item.condition}</small>}</td><td><NodeLink node={other} onNode={onNode} /></td></>}
      <td>{(item.type !== 'belongs_to' || item.source_status !== 'none') && <span className="graph-badge">{sourceText[item.source_status]}</span>}<Hidden hidden={item.hidden} /></td>
      <td title={item.evidence?.quote ?? undefined}>{item.evidence?.location ? <Place location={item.evidence.location} onOpen={onOpen} /> : item.evidence?.paper && <PaperName paper={item.evidence.paper} />}</td>
      <td className="row-action"><IconButton label={`Delete relation ${label(item.type)} ${other.name}`} className="delete-action" onClick={() => ask({ kind: 'relation', id: item.id, name: `${item.source.name} ${item.type.replace(/_/g, ' ')} ${item.target.name}` })}><Trash2 size={14} /></IconButton></td>
    </tr></Fragment>
  }
  return <>
    <div className="reader-kicker"><span className="type-label">{label(node.type)}</span>{node.aliases.length > 0 && <span className="truncate" title={node.aliases.join(', ')}>{node.aliases.join(' · ')}</span>}
      <span className="reader-actions"><Hidden hidden={node.hidden} />{onLog && <button type="button" className="button compact" aria-label={`Log of ${node.name}`} onClick={() => onLog({ item: node.id, name: node.name })}><History size={13} />Log</button>}
        <IconButton label={`Delete ${node.name}`} className="delete-action" onClick={() => ask({ kind: 'node', id: node.id, name: node.name })}><Trash2 size={16} /></IconButton></span></div>
    <h2>{node.name}</h2>
    <DeleteDialog title={asking && `Delete this ${asking.kind}?`} pending={removal.isPending} error={removal.isError ? removal.error : null}
      text={asking ? `"${asking.name}" will be deleted${asking.kind === 'node' ? ` with its relations and attachments${node.type === 'technique' ? ', and its results' : ''}` : ''}.` : ''} onCancel={() => setAsking(undefined)} onConfirm={() => { if (asking) removal.mutate(asking) }} />
    {node.description && <p className="detail-copy">{node.description}</p>}
    <Facts rows={[['Kind', node.kind && label(node.kind)], ['Stage', node.stage && label(node.stage)], ['Condition', node.condition], ['Source', node.source && sourceText[node.source]], ['Updated', stamp(node.updated_at, node.updated_by)]]} />
    <Section title="Evidence" counted={false} list={{ items: node.evidence?.location || node.evidence?.paper ? [node.evidence] : [], more: 0 }}><Source evidence={node.evidence} onOpen={onOpen} /></Section>
    <Section title="Pages" list={{ items: node.pages ?? [], more: 0 }}><ul className="memory-graph">{node.pages?.map((location, index) => <li key={index}><Place location={location} onOpen={onOpen} /></li>)}</ul></Section>
    <Section title="Papers" list={{ items: material, more: papers.more }}><ul className="memory-graph">{material.map(item => <PaperItem key={item.key} paper={item.paper} role={item.role} attachment={item.attachment} node={node.name} onOpen={onOpen} />)}</ul></Section>
    {(['training_data', 'evaluation'] as const).map(type => <Section key={type} title={type === 'training_data' ? 'Training data' : 'Evaluations'} list={recordsOf(type)}>
      <ul className="memory-graph">{recordsOf(type).items.map(link => <RecordItem key={link.attachment} link={link} node={node.name} onOpen={onOpen} />)}</ul></Section>)}
    <Section title="Results" list={{ items: results, more: 0 }}><ResultTable results={results} onNode={onNode} onOpen={onOpen} onDelete={result => ask({ kind: 'result', id: result.id, name: `${result.evaluation.name} ${result.metric}` })} /></Section>
    <Section title="Relations" list={{ items: relations, more: outgoing.more + incoming.more }}><div className="activity-frame"><table className="client-activity graph-relations" aria-label="Relations">
      <thead><tr><th scope="col"><span className="sr-only">Direction</span></th><th scope="col">Type</th><th scope="col">Node</th><th scope="col">Source</th><th scope="col">Location</th><th scope="col"><span className="sr-only">Action</span></th></tr></thead>
      <tbody>{relations.map(relation)}</tbody></table></div></Section>
    {groups.length > 0 && <div className="settings-group graph-group">{groups.map(([key, list]) => <section key={key} className="group-row" aria-label={derivedText[key] ?? label(key)}><h3>{derivedText[key] ?? label(key)}</h3>
      <span className="graph-links">{list.items.map(item => <span key={item.id}>{isPaper(item) ? <PaperName paper={item} /> : <><NodeLink node={item} onNode={onNode} />{item.count !== undefined && <small>{item.count}</small>}</>}</span>)}{list.more > 0 && <small>+{list.more} more</small>}</span></section>)}</div>}
  </>
}

// P20c §2 (user 2026-11-16): Files' Show in graph. Every node whose details show a paper of this file, one collapsible section each (as a
// provider's endpoints), only the first open; a section's locate button shows that node on the map. Grey when no paper points here.
export function ShowInGraph({ folder, path, onOpen, onPick }: { folder: string; path: string; onOpen: Open; onPick: (node: string, locate: boolean) => void }) {
  const found = useQuery({ queryKey: [...graphKeys.all, 'file', folder, path], queryFn: () => graphAPI.file(folder, path), ...options })
  const [open, setOpen] = useState(false), [shut, setShut] = useState<Set<string>>(new Set()), [focus, setFocus] = useState<NodeHead>(), [log, setLog] = useState<LogTarget>()
  const uses = new Map<string, { node: NodeHead; via: string[] }>()
  for (const { uses: list } of found.data?.items ?? []) for (const use of list) {
    const via = use.role ? label(use.role) : use.record ? `Source of ${use.record.name}` : use.result ? `Source of ${use.result.evaluation.name} ${use.result.metric}` : use.relation ? `Source of ${use.relation.source.name} ${use.relation.type.replace(/_/g, ' ')} ${use.relation.target.name}` : 'Source'
    const at = uses.get(use.node.id) ?? { node: use.node, via: [] }
    if (!at.via.includes(via)) at.via.push(via)
    uses.set(use.node.id, at)
  }
  const sections = focus ? [{ node: focus, via: [] as string[] }] : [...uses.values()]
  const titles = (found.data?.items ?? []).map(item => item.paper.title).join(' · ')
  const show = () => { setFocus(undefined); setShut(new Set([...uses.keys()].slice(1))); setOpen(true) }
  const flip = (id: string) => setShut(previous => { const next = new Set(previous); if (!next.delete(id)) next.add(id); return next })
  const other = (node: NodeHead) => { setFocus(node); setShut(new Set()); onPick(node.id, false) }  // another node: the dialog shows it, the Graph selects it
  return <>
    <button type="button" className="button compact" disabled={!uses.size && !found.isError} title={found.isError ? `${displayError(found.error)} Click to retry.` : uses.size ? undefined : 'Not in the graph'}
      onClick={() => { if (found.isError) void found.refetch(); else show() }}><Network size={14} />Show in graph</button>
    <Modal open={open} onOpenChange={setOpen} title="In the graph" description={titles} className="details-dialog">
      {sections.map(({ node, via }) => <section key={node.id} className="graph-use" aria-label={node.name}>
        <div className="graph-use-heading"><button type="button" className="row-disclosure" aria-label={`${shut.has(node.id) ? 'Expand' : 'Collapse'} ${node.name}`} aria-expanded={!shut.has(node.id)} onClick={() => flip(node.id)}><ChevronRight size={14} className={`collection-chevron ${shut.has(node.id) ? '' : 'open'}`} /></button>
          <span className="type-label">{label(node.type)}</span><strong>{node.name}</strong>{via.length > 0 && <small>{via.join(' · ')}</small>}<Hidden hidden={node.hidden} />
          <IconButton label={`Show ${node.name} on the map`} onClick={() => { setOpen(false); onPick(node.id, true) }}><LocateFixed size={15} /></IconButton></div>
        {!shut.has(node.id) && <div className="graph-use-body"><NodeView id={node.id} onNode={other} onGone={() => { setFocus(undefined); void found.refetch() }} onOpen={location => { setOpen(false); onOpen(location) }} onLog={setLog} /></div>}
      </section>)}
      <Modal open={!!log} onOpenChange={value => { if (!value) setLog(undefined) }} title="Log" description={log?.name ?? ''} className="activity-dialog">{log && <LogTable item={log.item} />}</Modal>
    </Modal>
  </>
}

// Log rows name their item (a node's name, a paper's title, a relation's type with its ends when known, an attachment's role); an expanded
// row shows only what changed: the new record, the changed fields, or the deleted record with how many items went with it.
function itemText(row: LogItem, names: Record<string, string>) {
  const record = [row.after, row.before].find(isObject)
  if (!record) return ''
  const end = (value: unknown) => typeof value === 'string' ? names[value] : named(value), type = typeof record.type === 'string' ? record.type : ''
  if (row.kind === 'relation') return end(record.source) && end(record.target) ? `${end(record.source)} ${type.replace(/_/g, ' ')} ${end(record.target)}` : label(type)
  if (row.kind === 'result') return [end(record.technique), record.metric, end(record.evaluation) && `on ${end(record.evaluation)}`].filter(Boolean).join(' ')  // P21
  return row.kind === 'attachment' ? roleLabel(typeof record.role === 'string' ? record.role : '') : named(record) ?? ''
}
function changes(row: LogItem): [string, unknown][] {
  if (row.op !== 'update') return [row.op === 'create' ? ['After', row.after] : ['Before', row.before]]
  const before = isObject(row.before) ? row.before : {}, after = isObject(row.after) ? row.after : {}
  const keys = [...new Set([...Object.keys(before), ...Object.keys(after)])].filter(key => !key.startsWith('updated_') && JSON.stringify(before[key]) !== JSON.stringify(after[key]))
  return [['Before', Object.fromEntries(keys.map(key => [key, before[key]]))], ['After', Object.fromEntries(keys.map(key => [key, after[key]]))]]
}
// P20b: a paper delete also lists the items that only lost their reference to it (kind source); they are not deleted
const cascaded = (value: unknown, lost = false): number => Array.isArray(value) ? value.filter(item => isObject(item) && item.kind !== 'reference' && (item.kind === 'source') === lost).length : 0  // P21: a reference is only unlinked
// Names of every node already loaded in this view, so a relation's ends can be named when the log stores only ids.
function known(client: QueryClient) {
  const names: Record<string, string> = {}
  const walk = (value: unknown): void => { if (Array.isArray(value)) value.forEach(walk); else if (isObject(value)) { if (typeof value.id === 'string' && typeof value.name === 'string') names[value.id] = value.name; Object.values(value).forEach(walk) } }
  client.getQueriesData({ queryKey: graphKeys.all }).forEach(([, data]) => walk(data))
  return names
}
function LogTable({ item }: { item?: string }) {
  const [expanded, setExpanded] = useState<number>()
  const names = known(useQueryClient())
  const log = useInfiniteQuery({ queryKey: [...graphKeys.all, 'log', item ?? ''], ...options, refetchOnMount: 'always', initialPageParam: 0,
    queryFn: ({ pageParam }) => graphAPI.log({ before: pageParam || undefined, item }), getNextPageParam: last => last.next ?? undefined })
  const rows = log.data?.pages.flatMap(page => page.items) ?? []
  if (log.isPending) return <p className="form-note" role="status">Loading…</p>
  if (log.isError && !rows.length) return <p role="alert" className="field-error">{displayError(log.error)}</p>
  if (!rows.length) return <p className="form-note">No changes yet.</p>
  return <>
    <div className="activity-frame"><table className="client-activity graph-log" aria-label="Log">
      <thead><tr><th scope="col">Time</th><th scope="col">Client</th><th scope="col">Op</th><th scope="col">Item</th></tr></thead>
      <tbody>{rows.map(row => { const text = itemText(row, names), gone = cascaded(row.cascade), lost = cascaded(row.cascade, true)
        return <Fragment key={row.id}><tr><td><button type="button" className="row-disclosure" aria-label="Changes" aria-expanded={expanded === row.id} onClick={() => setExpanded(expanded === row.id ? undefined : row.id)}><ChevronRight size={13} className={`collection-chevron ${expanded === row.id ? 'open' : ''}`} /></button><time dateTime={row.time}>{new Date(row.time).toLocaleString()}</time></td>
          <td>{editorName(row.client)}</td><td>{label(row.op)}</td><td>{label(row.kind)}{text && ` · ${text}`}<Hidden hidden={row.hidden} /></td></tr>
        {expanded === row.id && <tr><td colSpan={4}><div className="graph-change">{changes(row).map(([name, value]) => <div key={name}><small>{name}</small><pre className="diagnostic-result">{JSON.stringify(value, null, 2)}</pre></div>)}
          {row.op === 'delete' && gone > 0 && <small>{`Also deleted: ${gone}`}</small>}{lost > 0 && <small>{`Source removed: ${lost}`}</small>}</div></td></tr>}</Fragment> })}</tbody>
    </table></div>
    {log.hasNextPage && <button type="button" className="button compact graph-more" disabled={log.isFetchingNextPage} onClick={() => { void log.fetchNextPage() }}>{log.isFetchingNextPage && <LoaderCircle size={13} className="spin" />}Load more</button>}
    {log.isFetchNextPageError && <p role="alert" className="field-error">{displayError(log.error)}</p>}
  </>
}

// P20 §3: the map. Fruchterman–Reingold from a circle in the order the API gives, a fixed number of steps and no randomness, so the
// same data always draws the same picture, turned to landscape; drawn in SVG so every node is an ordinary focusable button.
type Point = [number, number]
type Box = [number, number, number, number]
const EDGE = 60, GRAVITY = 0.1, STEPS = 300
function layout(nodes: NodeHead[], relations: MapRelation[]): Point[] {
  const n = nodes.length, at = new Map(nodes.map((node, index) => [node.id, index])), spread = EDGE * Math.sqrt(n) / 2
  const x = nodes.map((_, i) => spread * Math.cos(2 * Math.PI * i / n)), y = nodes.map((_, i) => spread * Math.sin(2 * Math.PI * i / n))
  const links = relations.flatMap(r => { const a = at.get(r.source), b = at.get(r.target); return a === undefined || b === undefined || a === b ? [] : [[a, b]] })
  for (let step = 0; step < STEPS; step++) {
    const fx = new Array<number>(n).fill(0), fy = new Array<number>(n).fill(0), heat = EDGE * (1 - step / STEPS) + 1
    for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
      const dx = x[i] - x[j] || 0.01 * (j - i), dy = y[i] - y[j], force = EDGE * EDGE / Math.max(dx * dx + dy * dy, 1)
      fx[i] += dx * force; fy[i] += dy * force; fx[j] -= dx * force; fy[j] -= dy * force
    }
    for (const [a, b] of links) {
      const dx = x[a] - x[b], dy = y[a] - y[b], force = Math.hypot(dx, dy) / EDGE
      fx[a] -= dx * force; fy[a] -= dy * force; fx[b] += dx * force; fy[b] += dy * force
    }
    for (let i = 0; i < n; i++) {
      fx[i] -= x[i] * GRAVITY; fy[i] -= y[i] * GRAVITY
      const length = Math.hypot(fx[i], fy[i]), move = length ? Math.min(length, heat) / length : 0
      x[i] += fx[i] * move; y[i] += fy[i] * move
    }
  }
  const tall = Math.max(...y) - Math.min(...y) > Math.max(...x) - Math.min(...x)
  return nodes.map((_, i) => tall ? [y[i], x[i]] : [x[i], y[i]])
}
function bounds(points: Point[]): Box {
  if (!points.length) return [-100, -100, 200, 200]
  const xs = points.map(point => point[0]), ys = points.map(point => point[1]), left = Math.min(...xs) - 40, top = Math.min(...ys) - 30
  return [left, top, Math.max(...xs) + 170 - left, Math.max(...ys) + 30 - top]
}
const radius = (node: NodeHead, center?: string) => node.id === center ? 9 : node.type === 'direction' ? 7 : 5
type Pair = { a: number; b: number; forward: string[]; backward: string[]; member: boolean; hidden: boolean }

function GraphMap({ center, onPick, onGone, onDetails }: { center?: string; onPick: Pick; onGone: () => void; onDetails?: () => void }) {
  const map = useQuery({ queryKey: [...graphKeys.all, 'map', center ?? ''], queryFn: () => graphAPI.map(center), ...options, refetchOnMount: 'always' })
  useGone(center ? map.error : null, onGone)  // only a deleted centre is gone; a whole map that fails offers Retry instead of refetching
  const points = useMemo(() => map.data ? layout(map.data.nodes, map.data.relations) : [], [map.data])
  const fit = useMemo(() => bounds(points), [points])
  const [box, setBox] = useState<Box>()
  const svg = useRef<SVGSVGElement | null>(null), drag = useRef<{ x: number; y: number; box: Box }>(undefined), view = box ?? fit, current = useRef({ view, fit })
  current.current = { view, fit }
  const scale = ([, , w, h]: Box, rect: DOMRect) => Math.max(w / (rect.width || 1), h / (rect.height || 1))
  // A native wheel listener on whichever svg is mounted (React's is passive, so the pane would scroll); zoom stays within 1/20–4 times the fit.
  const attach = useCallback((element: SVGSVGElement | null) => {
    svg.current = element
    if (!element) return
    const wheel = (event: WheelEvent) => {
      event.preventDefault()
      const { view: [x, y, w, h], fit: [, , fw] } = current.current, rect = element.getBoundingClientRect(), s = scale(current.current.view, rect)
      const factor = Math.min(Math.max(w * Math.exp(event.deltaY * 0.002), fw / 20), fw * 4) / w
      const px = x + w / 2 + (event.clientX - rect.left - rect.width / 2) * s, py = y + h / 2 + (event.clientY - rect.top - rect.height / 2) * s
      setBox([px - (px - x) * factor, py - (py - y) * factor, w * factor, h * factor])
    }
    element.addEventListener('wheel', wheel, { passive: false })
    return () => { element.removeEventListener('wheel', wheel); svg.current = null }
  }, [])
  if (map.isPending) return loading
  if (map.isError) return <Failed error={map.error} retry={() => { void map.refetch() }} />
  const { nodes, relations, more } = map.data
  if (!nodes.length) return <EmptyState title="No graph yet" detail="Agents add to it with library_graph_write." icon={Network} />
  const index = new Map(nodes.map((node, i) => [node.id, i])), pairs = new Map<string, Pair>()
  for (const r of relations) {  // one line per pair of nodes with an arrowhead at each end a relation points to; its tooltip lists them
    const source = index.get(r.source), target = index.get(r.target)
    if (source === undefined || target === undefined || source === target) continue
    const [a, b] = source < target ? [source, target] : [target, source], pair = pairs.get(`${a}-${b}`) ?? { a, b, forward: [], backward: [], member: true, hidden: false }
    ;(source === a ? pair.forward : pair.backward).push(label(r.type).toLowerCase()); pair.member &&= r.type === 'belongs_to'; pair.hidden ||= !!r.hidden
    pairs.set(`${a}-${b}`, pair)
  }
  const said = ({ a, b, forward, backward }: Pair) => [forward.length ? `${nodes[a].name} ${forward.join(', ')} ${nodes[b].name}` : '', backward.length ? `${nodes[b].name} ${backward.join(', ')} ${nodes[a].name}` : ''].filter(Boolean).join('; ')
  const ends = ({ a, b }: Pair) => {
    const [x1, y1] = points[a], [x2, y2] = points[b], d = Math.hypot(x2 - x1, y2 - y1) || 1, ra = radius(nodes[a], center) + 2, rb = radius(nodes[b], center) + 2
    return { x1: x1 + (x2 - x1) / d * ra, y1: y1 + (y2 - y1) / d * ra, x2: x2 - (x2 - x1) / d * rb, y2: y2 - (y2 - y1) / d * rb }
  }
  const down = (event: PointerEvent<SVGSVGElement>) => {
    if ((event.target as Element).closest('.map-node')) return
    drag.current = { x: event.clientX, y: event.clientY, box: view }
    event.currentTarget.setPointerCapture?.(event.pointerId)
  }
  const move = (event: PointerEvent<SVGSVGElement>) => {
    const start = drag.current
    if (!start || !svg.current) return
    const s = scale(start.box, svg.current.getBoundingClientRect()), [x, y, w, h] = start.box
    setBox([x - (event.clientX - start.x) * s, y - (event.clientY - start.y) * s, w, h])
  }
  const up = () => { drag.current = undefined }
  const middle = center ? nodes.find(node => node.id === center)?.name : undefined
  return <div className="graph-map">
    <div className="graph-map-bar">{more > 0 && <span>+{more} more</span>}<button type="button" className="button compact" disabled={!onDetails} onClick={onDetails}><FileText size={13} />Details</button><button type="button" className="button compact" onClick={() => setBox(undefined)}><RotateCcw size={13} />Reset</button></div>
    <svg ref={attach} viewBox={view.join(' ')} role="group" aria-label={middle ? `Map around ${middle}` : 'Graph map'} onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up}>
      <defs>{['line', 'member'].map(kind => <marker key={kind} id={`map-arrow-${kind}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,1 L9,5 L0,9 z" className={`map-arrow ${kind}`} /></marker>)}</defs>
      {[...pairs.values()].map(pair => { const arrow = `url(#map-arrow-${pair.member ? 'member' : 'line'})`
        return <g key={`${pair.a}-${pair.b}`} className={`map-edge${pair.member ? ' member' : ''}${pair.hidden ? ' hidden' : ''}`}>
          <title>{said(pair)}</title><line className="hit" {...ends(pair)} /><line {...ends(pair)} markerEnd={pair.forward.length ? arrow : undefined} markerStart={pair.backward.length ? arrow : undefined} /></g> })}
      {nodes.map((node, i) => <g key={node.id} className={`map-node ${node.type}${node.id === center ? ' center' : ''}${node.hidden ? ' hidden' : ''}`} transform={`translate(${points[i][0]} ${points[i][1]})`}
        role="button" tabIndex={0} aria-label={`${label(node.type)} ${node.name}`} onClick={() => onPick(node)} onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onPick(node) } }}>
        <title>{node.hidden ? `${node.name} (Hidden from Agents)` : node.name}</title><circle r={radius(node, center)} /><text x={radius(node, center) + 4} y={4}>{node.name.length > 40 ? `${node.name.slice(0, 39)}…` : node.name}</text></g>)}
    </svg>
    <div className="map-legend">{nodeTypes.map(type => <span key={type}><i className={`map-dot ${type}`} />{label(type)}</span>)}</div>
  </div>
}

export default function LibraryGraph({ tabs, selected, onSelect, onOpen }: { tabs: ReactNode; selected?: string; onSelect: Select; onOpen: Open }) {
  const [search, setSearch] = useState('')
  const [term, setTerm] = useState('')
  const [type, setType] = useState('')
  const [open, setOpen] = useState<Set<string>>(() => new Set())
  const [log, setLog] = useState<LogTarget>()
  const [details, setDetails] = useState(false)
  // §3 (user 2026-11-15): the sidebar's type groups start closed, a type filter opens its own. P20c (user 2026-11-16): the right side is
  // always the map, any selection recentres it, and its Details button opens the selected node's details in a dialog.
  const [groups, setGroups] = useState<Set<NodeType>>(() => new Set())
  useEffect(() => { const value = search.trim(); if (!value) return setTerm(''); const timer = setTimeout(() => setTerm(value), 300); return () => clearTimeout(timer) }, [search])
  const overview = useQuery({ queryKey: [...graphKeys.all, 'overview'], queryFn: () => graphAPI.overview(), ...options, refetchOnMount: 'always' })
  // A node picked on the map opens its type group and every branch above it.
  const pick = (node: NodeHead) => {
    const up = new Map((listed.data?.[node.type]?.items ?? []).map(item => [item.id, item.parents])), above = new Set<string>(), queue = [...(up.get(node.id) ?? [])]
    for (let id = queue.pop(); id !== undefined; id = queue.pop()) if (!above.has(id) && up.has(id)) { above.add(id); queue.push(...up.get(id)!) }
    if (above.size) setOpen(previous => new Set([...previous, ...above]))
    setGroups(previous => new Set(previous).add(node.type))
    onSelect(node.id)
  }
  const results = useQuery({ queryKey: [...graphKeys.all, 'search', term], queryFn: () => graphAPI.search(term), enabled: !!term, ...options })
  const listed = useQuery({ queryKey: [...graphKeys.all, 'nodes', type], queryFn: () => graphAPI.nodes(type ? type as NodeType : undefined), enabled: !term, ...options })
  const toggle = (id: string) => setOpen(previous => { const next = new Set(previous); if (!next.delete(id)) next.add(id); return next })
  const flip = (kind: NodeType) => setGroups(previous => { const next = new Set(previous); if (!next.delete(kind)) next.add(kind); return next })
  const filter = (value: string) => { setType(value); if (value) setGroups(previous => new Set(previous).add(value as NodeType)) }
  const fits = (node: NodeHead) => !type || node.type === type
  const row = (node: NodeHead) => <Row key={node.id} node={node} selected={selected === node.id} onSelect={onSelect} />
  const query = term ? results : overview
  let heading = 'Directions', count: number | undefined, body: ReactNode = null
  if (query.isPending) body = loading
  else if (query.isError) body = <Failed error={query.error} retry={() => { void query.refetch() }} />
  else if (term && results.data) {
    const nodes = results.data.nodes.filter(fits)  // P20c: papers are not listed; they show in the details of their nodes
    heading = 'Results'; count = nodes.length
    body = count ? nodes.map(row) : <EmptyState title="No matches" icon={Search} />
  } else if (overview.data) {
    // §3 (user 2026-11-15): one expandable group per type (only the filtered one under a type filter); a group opens to its top level
    // by name, and a node opens to the same-type nodes under it (subdirections, based_on) as the graph has them; otherwise it stays flat.
    const { counts } = overview.data, kinds = type ? [type as NodeType] : [...nodeTypes]
    const total = (kind: NodeType) => { const found = listed.data?.[kind]; return found ? found.items.length + found.more : counts[kind] }
    heading = type ? `${label(type)}s` : 'All types'; count = kinds.reduce((sum, kind) => sum + total(kind), 0)
    const members = (kind: NodeType) => { const found = listed.data?.[kind]
      if (listed.isError) return <Failed error={listed.error} retry={() => { void listed.refetch() }} />
      if (!found) return loading
      const ids = new Set(found.items.map(item => item.id)), under = new Map<string, NodeHead[]>()
      for (const item of found.items) for (const parent of item.parents) if (ids.has(parent)) under.set(parent, [...(under.get(parent) ?? []), item])
      const tops = found.items.filter(item => !item.parents.some(parent => ids.has(parent)))
      return <><Tree items={tops} depth={1} kids={id => under.get(id) ?? []} open={open} toggle={toggle} selected={selected} onSelect={onSelect} />{found.more > 0 && <p className="field-help">+{found.more} more</p>}</>
    }
    body = !nodeTypes.some(kind => counts[kind]) ? <EmptyState title="No graph yet" detail="Agents add to it with library_graph_write." icon={Network} />
      : kinds.map(kind => <Fragment key={kind}><div className="graph-branch"><button type="button" className="graph-type" aria-expanded={groups.has(kind)} onClick={() => flip(kind)}>
          <ChevronRight size={14} className={`collection-chevron ${groups.has(kind) ? 'open' : ''}`} /><strong>{`${label(kind)}s`}</strong><small>{total(kind)}</small></button></div>
        {groups.has(kind) && members(kind)}</Fragment>)
  }
  const counts = overview.data?.counts
  return <div className="split-view">
    <aside className="collection-list" aria-label="Graph browser">
      {tabs}
      <div className="list-search"><SearchField value={search} onChange={setSearch} placeholder="Search graph…" label="Search graph" />
        <div className="graph-filters"><select className="scope-filter" aria-label="Node type" value={type} onChange={event => filter(event.target.value)}><option value="">All types</option>{nodeTypes.map(item => <option key={item} value={item}>{label(item)}</option>)}</select></div></div>
      <div className="list-section-heading"><span>{heading}</span><span>{count ?? '—'}</span></div>
      <div className="list-items">{body}</div>
      <div className="list-bottom graph-bottom"><Network size={14} />{counts ? `${nodeTypes.reduce((sum, kind) => sum + counts[kind], 0)} nodes` : 'Graph'}
        <button type="button" className="button compact" onClick={() => setLog({ name: '' })}><History size={13} />Log</button></div>
    </aside>
    <article className="reader-pane map-pane" aria-label="Graph page">
      <GraphMap key={selected ?? ''} center={selected} onPick={pick} onGone={() => onSelect(undefined, true)} onDetails={selected ? () => setDetails(true) : undefined} />
    </article>
    <Modal open={details && !!selected} onOpenChange={setDetails} title="Details" description="" className="details-dialog">
      {selected && <NodeView key={selected} id={selected} onNode={node => onSelect(node.id)} onGone={() => { setDetails(false); onSelect(undefined, true) }}
        onOpen={location => { setDetails(false); onOpen(location) }} onLog={target => { setDetails(false); setLog(target) }} />}
    </Modal>
    <Modal open={!!log} onOpenChange={value => { if (!value) setLog(undefined) }} title="Log" description={log?.name ?? ''} className="activity-dialog">{log && <LogTable item={log.item} />}</Modal>
  </div>
}
