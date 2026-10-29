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

export const resourceKinds: ResourceKind[] = ['MCP', 'Skills', 'API', 'Tools']

export function initialResources(): Resource[] {
  return [
    { id: 'tool-markdown', name: 'Markdown Formatter', kind: 'Tools', enabled: true, icon: 'code', summary: 'Text formatting', detail: 'A sample entry for a text-processing tool. The switch runs no script and starts no process.' },
    { id: 'tool-citation', name: 'Citation Helper', kind: 'Tools', enabled: false, icon: 'search', summary: 'Citation cleanup', detail: 'A sample entry for a citation tool. This preview reads no local files and calls no external API.' },
  ]
}
