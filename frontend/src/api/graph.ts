// P19 §5/§6, P20 §2, P20c, P21: the Library graph over HTTP. Hidden items come with `hidden: true`; nodes, relations and results can be
// deleted and a paper or a record taken off a node.
import { isObject } from './api'
import { MCPError } from './mcp'
import { authHeaders, tokenRequired } from './token'

export const nodeTypes = ['direction', 'problem', 'technique', 'finding'] as const
export type NodeType = typeof nodeTypes[number]
export type SourceStatus = 'quote' | 'paper' | 'none'
export interface Location { folder: string; path: string; anchor?: string | null; pages?: string | number | null; missing?: boolean; hidden?: boolean }
export interface PaperHead { id: string; title: string; year: number | null; identifiers: { type: string; value: string }[]; hidden?: boolean }
export interface Evidence { paper: PaperHead | null; location: Location | null; quote: string | null }
export interface NodeHead { id: string; type: NodeType; name: string; aliases: string[]; source?: SourceStatus; hidden?: boolean }
interface Stamps { created_by: string | null; updated_by: string | null; created_at: string; updated_at: string }
export interface GraphNode extends NodeHead, Stamps { description: string | null; kind: string | null; stage: string | null; condition: string | null; pages?: Location[] | null; evidence: Evidence | null }
export interface Relation extends Stamps { id: string; type: string; source: NodeHead; target: NodeHead; problem: NodeHead | null; condition: string | null; evidence: Evidence | null; source_status: SourceStatus; hidden?: boolean }
export interface List<T> { items: T[]; more: number }
export interface Direction extends NodeHead { children: Direction[] }
export interface Overview { directions: Direction[]; counts: Record<NodeType | 'paper' | 'training_data' | 'evaluation' | 'result', number> }
// P21 (user 2026-11-17): training data and evaluations are records on nodes, like papers; a result is a technique's value on an evaluation.
export interface RecordHead { id: string; type: 'training_data' | 'evaluation'; kind: string; name: string; aliases: string[]; hidden?: boolean }
export interface RecordLink { attachment: string; role: string; record: RecordHead; evidence: Evidence | null; source_status: SourceStatus; hidden?: boolean }
export interface Result extends Stamps { id: string; technique: NodeHead; evaluation: RecordHead; metric: string; value: number; unit: string | null; lower_is_better: boolean; setting: Record<string, string | number>; evidence: Evidence | null; source_status: SourceStatus; hidden?: boolean }
export interface Comparison { metric: string; unit?: string | null; lower_is_better: boolean; results: Result[]; more: number }
export interface RecordPage { record: RecordHead & { description: string; derived_from?: RecordHead[]; overlaps?: RecordHead[]; adopts?: RecordHead[] }; upstream?: RecordHead[]; downstream?: RecordHead[]; adopted_by?: RecordHead[]; overlapped_by?: RecordHead[]; comparison?: Comparison[] }
export interface SearchResult { nodes: NodeHead[]; papers: PaperHead[] }
// P20c (user 2026-11-16): a paper is material of nodes, shown only in their details, attached (with a role) or cited as a source.
export interface PaperInfo extends PaperHead { locations?: Location[]; authors?: string[]; venue?: string | null; updated_by?: string | null; updated_at?: string }
export interface NodePage { node: GraphNode; papers: List<{ attachment: string; role: string; paper: PaperInfo }>; cited?: { paper: PaperInfo }[]; outgoing: List<Relation>; incoming: List<Relation>; derived: Record<string, List<(NodeHead & { count?: number }) | PaperHead>>; records?: List<RecordLink>; results?: Result[] }
export interface PaperUse { node: NodeHead; role: string | null; relation?: Relation | null; record?: RecordHead | null; result?: Result | null }
export interface FilePapers { items: { paper: PaperHead; uses: PaperUse[] }[] }  // P20c: Show in graph for one file
export interface LogItem { id: number; time: string; client: string; op: 'create' | 'update' | 'delete'; kind: string; item: string; before: unknown; after: unknown; cascade: unknown; hidden?: boolean }
export interface LogPage { items: LogItem[]; next: number | null }
export interface MapRelation { id: string; type: string; source: string; target: string; hidden?: boolean }
export interface GraphMap { nodes: NodeHead[]; relations: MapRelation[]; more: number }
export interface Listed extends NodeHead { parents: string[] }  // P20: same-type nodes it sits under (subdirections, based_on)
export type Listing = Partial<Record<NodeType, List<Listed>>>
export class GraphError extends MCPError {}

type Check = (value: unknown) => boolean
const text = (value: unknown) => typeof value === 'string'
const maybe = (check: Check): Check => value => value === undefined || value === null || check(value)
const every = (value: unknown, check: Check) => Array.isArray(value) && value.every(check)
const list = (check: Check): Check => value => isObject(value) && every(value.items, check) && Number.isInteger(value.more)
const isLocation: Check = value => isObject(value) && text(value.folder) && text(value.path) && maybe(text)(value.anchor) && maybe(pages => text(pages) || Number.isInteger(pages))(value.pages)
const isPaperHead: Check = value => isObject(value) && text(value.id) && text(value.title) && maybe(Number.isInteger)(value.year) && every(value.identifiers, item => isObject(item) && text(item.type) && text(item.value))
const isEvidence = maybe(value => isObject(value) && maybe(isPaperHead)(value.paper) && maybe(isLocation)(value.location) && maybe(text)(value.quote))
const isStatus: Check = value => value === 'quote' || value === 'paper' || value === 'none'
const isNodeHead: Check = value => isObject(value) && text(value.id) && nodeTypes.includes(value.type as NodeType) && text(value.name) && every(value.aliases, text) && maybe(isStatus)(value.source)
const isNode: Check = value => isNodeHead(value) && isObject(value) && [value.description, value.kind, value.stage, value.condition].every(maybe(text)) && maybe(pages => every(pages, isLocation))(value.pages) && isEvidence(value.evidence) && text(value.updated_at)
const isRelation: Check = value => isObject(value) && text(value.id) && text(value.type) && isNodeHead(value.source) && isNodeHead(value.target) && maybe(isNodeHead)(value.problem) && maybe(text)(value.condition) && isEvidence(value.evidence) && isStatus(value.source_status)
const isRecordHead: Check = value => isObject(value) && text(value.id) && (value.type === 'training_data' || value.type === 'evaluation') && text(value.kind) && text(value.name) && every(value.aliases, text)
const isRecordLink: Check = value => isObject(value) && text(value.attachment) && text(value.role) && isRecordHead(value.record) && isEvidence(value.evidence) && isStatus(value.source_status)
const isResult: Check = value => isObject(value) && text(value.id) && isNodeHead(value.technique) && isRecordHead(value.evaluation) && text(value.metric) && typeof value.value === 'number'
  && maybe(text)(value.unit) && typeof value.lower_is_better === 'boolean' && isObject(value.setting) && isEvidence(value.evidence) && isStatus(value.source_status)
const heads = maybe(value => every(value, isRecordHead))
const isRecordPage: Check = value => isObject(value) && isRecordHead(value.record) && isObject(value.record) && text(value.record.description)
  && [value.upstream, value.downstream, value.adopted_by, value.overlapped_by, value.record.derived_from, value.record.overlaps, value.record.adopts].every(heads)
  && maybe(groups => every(groups, group => isObject(group) && text(group.metric) && every(group.results, isResult) && Number.isInteger(group.more)))(value.comparison)
const isDirection: Check = value => isNodeHead(value) && isObject(value) && every(value.children, isDirection)
const isOverview: Check = value => isObject(value) && every(value.directions, isDirection) && isObject(value.counts) && Object.values(value.counts).every(Number.isInteger)
const isSearch: Check = value => isObject(value) && every(value.nodes, isNodeHead) && every(value.papers, isPaperHead)
const isPaperInfo: Check = value => isPaperHead(value) && isObject(value) && maybe(locations => every(locations, isLocation))(value.locations) && maybe(authors => every(authors, text))(value.authors)
const isNodePage: Check = value => isObject(value) && isNode(value.node) && list(item => isObject(item) && text(item.attachment) && text(item.role) && isPaperInfo(item.paper))(value.papers)
  && maybe(cited => every(cited, item => isObject(item) && isPaperInfo(item.paper)))(value.cited) && list(isRelation)(value.outgoing) && list(isRelation)(value.incoming) && isObject(value.derived) && Object.values(value.derived).every(list(item => isNodeHead(item) || isPaperHead(item)))
  && maybe(list(isRecordLink))(value.records) && maybe(results => every(results, isResult))(value.results)
const isLog: Check = value => isObject(value) && maybe(Number.isInteger)(value.next) && every(value.items, item => isObject(item) && Number.isInteger(item.id) && text(item.time) && text(item.client)
  && ['create', 'update', 'delete'].includes(item.op as string) && text(item.kind) && text(item.item))
const isMap: Check = value => isObject(value) && every(value.nodes, isNodeHead) && Number.isInteger(value.more)
  && every(value.relations, item => isObject(item) && text(item.id) && text(item.type) && text(item.source) && text(item.target))
const isListing: Check = value => isObject(value) && Object.entries(value).every(([key, found]) => nodeTypes.includes(key as NodeType) && list(item => isNodeHead(item) && isObject(item) && every(item.parents, text))(found))
const isFilePapers: Check = value => isObject(value) && every(value.items, item => isObject(item) && isPaperHead(item.paper) && every(item.uses, use => isObject(use) && isNodeHead(use.node) && maybe(text)(use.role) && maybe(isRelation)(use.relation) && maybe(isRecordHead)(use.record) && maybe(isResult)(use.result)))
const as = <T>(check: Check) => (value: unknown): T => { if (!check(value)) throw new Error('invalid_response'); return value as T }

// Fixed texts: the status alone picks the message.
function failure(status: number): GraphError {
  if (status === 401) return new GraphError(tokenRequired, status)
  if (status === 404) return new GraphError('Not found. It may have been deleted. Refresh.', status)
  if (status === 422) return new GraphError('The request was not accepted. Refresh and retry.', status)
  if (status === 503) return new GraphError('Backend is not ready yet. Try again later.', status)
  return new GraphError('Request failed. Try again later.', status)
}
async function call<T>(path: string, parse: ((value: unknown) => T) | null, method = 'GET'): Promise<T> {
  let response: Response
  try {
    response = await fetch(`/backend/api/v1/library/graph${path}`, { method, headers: authHeaders(), credentials: 'omit', cache: 'no-store' })
  } catch { throw method === 'GET' ? new GraphError('Could not reach the backend. Make sure it is running and retry.') : new GraphError('Request interrupted; the outcome is unknown. Refresh to check.', 0, true) }
  if (!response.ok) throw failure(response.status)
  if (!parse) return undefined as T
  try { return parse(await response.json()) } catch { throw new GraphError('Backend response has an unexpected shape. Retry.', response.status) }
}
const at = (id: string) => encodeURIComponent(id)
const query = (params: Record<string, string | number | undefined>) => {
  const search = new URLSearchParams(Object.entries(params).filter((pair): pair is [string, string | number] => pair[1] !== undefined && pair[1] !== '').map(([key, value]) => [key, String(value)])).toString()
  return search ? `?${search}` : ''
}

export const graphKeys = { all: ['library', 'graph'] as const }
export const graphAPI = {
  overview: (depth = 4) => call(query({ depth }), as<Overview>(isOverview)),
  search: (q: string) => call(`/search${query({ q })}`, as<SearchResult>(isSearch)),
  node: (id: string) => call(`/nodes/${at(id)}`, as<NodePage>(isNodePage)),
  map: (node: string) => call(`/map${query({ node })}`, as<GraphMap>(isMap)),
  nodes: (type?: NodeType) => call(`/nodes${query({ type })}`, as<Listing>(isListing)),
  log: (options: { before?: number; item?: string }) => call(`/log${query(options)}`, as<LogPage>(isLog)),
  removeNode: (id: string) => call<void>(`/nodes/${at(id)}`, null, 'DELETE'),
  removeRelation: (id: string) => call<void>(`/relations/${at(id)}`, null, 'DELETE'),
  file: (folder: string, path: string) => call(`/papers${query({ folder, path })}`, as<FilePapers>(isFilePapers)),
  removeAttachment: (id: string) => call<void>(`/attachments/${at(id)}`, null, 'DELETE'),  // P20c: off this node; an unused paper goes, its file stays
  record: (id: string) => call(`/records/${at(id)}`, as<RecordPage>(isRecordPage)),  // P21: shown inside node details only
  removeResult: (id: string) => call<void>(`/results/${at(id)}`, null, 'DELETE'),
}
