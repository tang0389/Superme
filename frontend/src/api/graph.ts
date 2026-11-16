// P19 §5/§6, P20 §2: the Library graph over HTTP. Hidden items come with `hidden: true`; only nodes and relations can be deleted here.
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
export interface Overview { directions: Direction[]; counts: Record<NodeType | 'paper', number> }
export interface SearchResult { nodes: NodeHead[]; papers: PaperHead[] }
export interface NodePage { node: GraphNode; papers: List<{ attachment: string; role: string; paper: PaperHead & { locations?: Location[] } }>; outgoing: List<Relation>; incoming: List<Relation>; derived: Record<string, List<NodeHead | PaperHead>> }
export interface Paper extends PaperHead, Stamps { authors: string[]; venue: string | null; locations: Location[] }
export interface PaperPage { paper: Paper; attachments: List<{ attachment: string; role: string; node: NodeHead }> }
export interface LogItem { id: number; time: string; client: string; op: 'create' | 'update' | 'delete'; kind: string; item: string; before: unknown; after: unknown; cascade: unknown; hidden?: boolean }
export interface LogPage { items: LogItem[]; next: number | null }
export interface MapRelation { id: string; type: string; source: string; target: string; hidden?: boolean }
export interface GraphMap { nodes: NodeHead[]; relations: MapRelation[]; more: number }
export interface Listed extends NodeHead { parents: string[] }  // P20: same-type nodes it sits under (subdirections, based_on)
export type Listing = Partial<Record<NodeType, List<Listed>>>
export interface ListedPaper extends PaperHead { unlinked?: boolean }  // P20b: no node has it attached and no evidence cites it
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
const isDirection: Check = value => isNodeHead(value) && isObject(value) && every(value.children, isDirection)
const isOverview: Check = value => isObject(value) && every(value.directions, isDirection) && isObject(value.counts) && Object.values(value.counts).every(Number.isInteger)
const isSearch: Check = value => isObject(value) && every(value.nodes, isNodeHead) && every(value.papers, isPaperHead)
const isNodePage: Check = value => isObject(value) && isNode(value.node) && list(item => isObject(item) && text(item.attachment) && text(item.role) && isPaperHead(item.paper) && isObject(item.paper) && maybe(locations => every(locations, isLocation))(item.paper.locations))(value.papers)
  && list(isRelation)(value.outgoing) && list(isRelation)(value.incoming) && isObject(value.derived) && Object.values(value.derived).every(list(item => isNodeHead(item) || isPaperHead(item)))
const isPaperPage: Check = value => isObject(value) && isPaperHead(value.paper) && isObject(value.paper) && every(value.paper.authors, text) && maybe(text)(value.paper.venue) && every(value.paper.locations, isLocation)
  && list(item => isObject(item) && text(item.attachment) && text(item.role) && isNodeHead(item.node))(value.attachments)
const isLog: Check = value => isObject(value) && maybe(Number.isInteger)(value.next) && every(value.items, item => isObject(item) && Number.isInteger(item.id) && text(item.time) && text(item.client)
  && ['create', 'update', 'delete'].includes(item.op as string) && text(item.kind) && text(item.item))
const isMap: Check = value => isObject(value) && every(value.nodes, isNodeHead) && Number.isInteger(value.more)
  && every(value.relations, item => isObject(item) && text(item.id) && text(item.type) && text(item.source) && text(item.target))
const isListing: Check = value => isObject(value) && Object.entries(value).every(([key, found]) => nodeTypes.includes(key as NodeType) && list(item => isNodeHead(item) && isObject(item) && every(item.parents, text))(found))
const isPapers: Check = list(item => isPaperHead(item) && isObject(item) && maybe(value => value === true)(item.unlinked))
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
  paper: (id: string) => call(`/papers/${at(id)}`, as<PaperPage>(isPaperPage)),
  map: (node?: string) => call(`/map${query({ node })}`, as<GraphMap>(isMap)),
  nodes: (type?: NodeType) => call(`/nodes${query({ type })}`, as<Listing>(isListing)),
  log: (options: { before?: number; item?: string }) => call(`/log${query(options)}`, as<LogPage>(isLog)),
  removeNode: (id: string) => call<void>(`/nodes/${at(id)}`, null, 'DELETE'),
  removeRelation: (id: string) => call<void>(`/relations/${at(id)}`, null, 'DELETE'),
  papers: () => call('/papers', as<List<ListedPaper>>(isPapers)),
  removePaper: (id: string) => call<void>(`/papers/${at(id)}`, null, 'DELETE'),  // P20b: the record only; the file stays in the Library
}
