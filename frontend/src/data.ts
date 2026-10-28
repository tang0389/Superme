export type ResourceKind = 'MCP' | 'Skills' | 'API' | 'Tools'

export interface Resource {
  id: string
  name: string
  kind: ResourceKind
  enabled: boolean
  summary: string
  detail: string
  icon: 'folder' | 'globe' | 'pen' | 'book' | 'sparkles' | 'layers' | 'code' | 'search'
}

export interface LibraryItem {
  id: string
  title: string
  collection: string
  kind: string
  body: string
}

export const resourceKinds: ResourceKind[] = ['MCP', 'Skills', 'API', 'Tools']

export function initialResources(): Resource[] {
  return [
    { id: 'tool-markdown', name: 'Markdown Formatter', kind: 'Tools', enabled: true, icon: 'code', summary: 'Text formatting', detail: 'A sample entry for a text-processing tool. The switch runs no script and starts no process.' },
    { id: 'tool-citation', name: 'Citation Helper', kind: 'Tools', enabled: false, icon: 'search', summary: 'Citation cleanup', detail: 'A sample entry for a citation tool. This preview reads no local files and calls no external API.' },
  ]
}

export function initialLibrary(): LibraryItem[] {
  return [
    { id: 'library-product', title: 'Subergar product notes', collection: 'Product', kind: 'Markdown', body: 'A quiet workspace for capabilities\n\nResources, library items and memory live in one local workspace, so different Agents can use the same capabilities.\n\nResources\nCapabilities are organized by MCP, Skills, API and Tools. The enabled selection is shown apart from the actual run state, and details open when needed.\n\nLibrary and Memory\nLibrary is for reading and managing material; Memory keeps information needed across tasks. Each has its own lifecycle.\n\nThis is a sample item for the interface preview; it does not come from a local knowledge base.' },
    { id: 'library-design', title: 'Interface design principles', collection: 'Design', kind: 'Markdown', body: 'Fewer interruptions\n\nShow the name, the necessary state and the main action first. Descriptions, configuration and diagnostics expand when needed.\n\nClear feedback\nA sample switch reflects the current selection at once. Whether the real backend is available is reported by a separate read-only health check.\n\nA familiar desktop feel\nSystem fonts, comfortable list spacing and consistent keyboard focus. Follows the system light and dark setting, with a manual choice as well.' },
    { id: 'library-reading', title: 'Research reading list', collection: 'Research', kind: 'Text', body: 'Reading list\n\nTopics worth reading further, with questions and sources gathered before they turn into notes.\n\n· Interaction patterns for local capability management\n· Citations and traceability of material\n· User control over long-term memory\n\nThis list is for the preview only and contains no external files or real personal material.' },
  ]
}
