import { useEffect, useRef, useState, type MouseEvent, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import Markdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import rehypeKatex from 'rehype-katex'
import { BookOpen, EyeOff, FileText, History, LoaderCircle, RotateCcw, Search, Trash2 } from 'lucide-react'
import { EmptyState, Modal, SearchField } from '../components'
import { displayError } from '../api/mcp'
import type { Folder } from '../api/library'
import { libraryTarget, wikiAPI, wikiKeys, type LinkState, type WikiVersion } from '../api/wiki'
import { BlobImage, decode, prepare, scrollTo, urlTransform } from './Library'

type Target = NonNullable<ReturnType<typeof libraryTarget>> & { dir?: boolean }
const when = (time: string) => new Date(time).toLocaleString()
const fold = (name: string) => name.trim().normalize('NFC').toLowerCase()

// P24 §7: page links move within the wiki; library: links and images open or show the file in Files; links Agents cannot read are marked.
function WikiMarkdown({ text, folders, links, dirs, pages, onPage, onOpen, root }: { text: string; folders: Folder[]; links?: Record<string, LinkState>; dirs?: string[]; pages?: Set<string>; onPage: (name: string, anchor?: string) => void; onOpen: (target: Target) => void; root: () => HTMLElement | null }) {
  const components: Components = {
    a: ({ href = '', children }) => {
      const follow = (action: () => void) => (event: MouseEvent) => { event.preventDefault(); action() }
      // §7: a link to a page that no longer exists (deleted by the user) shows as unavailable.
      const page = (name: string, anchor?: string) => pages && !pages.has(fold(name)) ? <span className="wiki-unavailable" title="Unavailable">{children}</span> : <a href="#" className="wiki-link" onClick={follow(() => onPage(name.trim(), anchor?.trim()))}>{children}</a>
      if (href.startsWith('anchor:')) return <span className="md-anchor" data-anchor={decode(href.slice(7))} />
      if (href.startsWith('wiki:')) { const [name, anchor] = decode(href.slice(5)).split('#') as [string, string?]; return page(name, anchor) }
      const target = libraryTarget(href)
      if (target) {
        const key = `${target.folder}/${target.path}`, state = links?.[key]
        return <a href="#" className={state === 'missing' ? 'wiki-unavailable' : undefined} title={state === 'missing' ? 'Unavailable' : state === 'hidden' ? 'Hidden from Agents' : undefined} onClick={follow(() => onOpen({ ...target, dir: dirs?.includes(key) }))}>{children}{state === 'hidden' && <EyeOff size={12} className="agent-mark" aria-label="Hidden from Agents" role="img" />}</a>
      }
      if (/^[a-z][a-z0-9+.-]*:/i.test(href)) return <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>
      const [file, anchor] = href.split('#') as [string, string?]
      if (!file) return <a href={href} onClick={follow(() => scrollTo(root(), decode(anchor ?? '')))}>{children}</a>
      if (!file.includes('/') && /\.md$/i.test(file)) return page(decode(file).slice(0, -3), anchor && decode(anchor))
      return <span className="wiki-unavailable" title="Unavailable">{children}</span>
    },
    img: ({ src, alt = '' }) => {
      const target = typeof src === 'string' ? libraryTarget(src) : null
      const folder = target && folders.find(item => item.name === target.folder)
      return folder && target ? <BlobImage folderId={folder.id} path={target.path} alt={alt} /> : <span className="optional">{alt}</span>
    },
  }
  return <div className="markdown-body"><Markdown remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[rehypeKatex]} urlTransform={urlTransform} components={components}>{prepare(text)}</Markdown></div>
}

function HistoryDialog({ name, open, current, folders, onClose }: { name: string; open: boolean; current: number; folders: Folder[]; onClose: () => void }) {
  const client = useQueryClient()
  const [shown, setShown] = useState<number>()
  const [older, setOlder] = useState<WikiVersion[]>([])
  const list = useQuery({ queryKey: [...wikiKeys.all, 'history', name], enabled: open, networkMode: 'always', retry: false, queryFn: () => wikiAPI.history(name) })
  const version = useQuery({ queryKey: [...wikiKeys.all, 'version', name, shown], enabled: open && shown !== undefined, networkMode: 'always', retry: false, queryFn: () => wikiAPI.version(name, shown!) })
  const restore = useMutation({ networkMode: 'always', retry: false, mutationFn: (number: number) => wikiAPI.restore(name, number),
    onSuccess: () => { setShown(undefined); onClose() }, onSettled: async () => { await client.invalidateQueries({ queryKey: wikiKeys.all }) } })
  const more = useMutation({ networkMode: 'always', retry: false, mutationFn: (before: number) => wikiAPI.history(name, before), onSuccess: page => setOlder(previous => [...previous, ...page.versions]) })
  useEffect(() => { if (!open) { setShown(undefined); setOlder([]); restore.reset() } }, [open])  // eslint-disable-line react-hooks/exhaustive-deps
  const versions = [...(list.data?.versions ?? []), ...older]
  const last = versions[versions.length - 1]
  const hasMore = older.length ? more.data?.more : list.data?.more
  return <Modal open={open} onOpenChange={value => { if (!value) onClose() }} title={shown === undefined ? `History of ${name}` : `${name}, version ${shown}`} description={shown === undefined ? 'Every version is kept.' : 'Read-only.'} className="wiki-history-dialog">
    {shown === undefined ? list.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading…</div> : list.isError ? <p role="alert" className="field-error">{displayError(list.error)}</p> : <>
      <ul className="memory-history">{versions.map(item => <li key={item.version}><button type="button" className="link-button" onClick={() => setShown(item.version)}>Version {item.version}</button> <small>{item.op} · {item.client} · {when(item.time)}{item.name !== name ? ` · as ${item.name}` : ''}</small></li>)}</ul>
      {hasMore && last && <button type="button" className="button compact" disabled={more.isPending} onClick={() => more.mutate(last.version)}>Load more</button>}
    </> : <>
      <div className="dialog-actions"><button type="button" className="button" onClick={() => setShown(undefined)}>All versions</button><button type="button" className="button primary" disabled={restore.isPending || shown === current} onClick={() => restore.mutate(shown)}>{restore.isPending ? <LoaderCircle size={15} className="spin" /> : <RotateCcw size={15} />}Restore this version</button></div>
      {restore.isError && <p role="alert" className="field-error">{displayError(restore.error)}</p>}
      <div className="reader-body wiki-version">{version.isPending ? <LoaderCircle size={17} className="spin" /> : version.isError ? <p role="alert" className="field-error">{displayError(version.error)}</p> : <WikiMarkdown text={version.data.text} folders={folders} onPage={() => undefined} onOpen={() => undefined} root={() => null} />}</div>
    </>}
  </Modal>
}

export default function LibraryWiki({ tabs, page, anchor, folders, onPage, onOpen, onDeleted }: { tabs: ReactNode; page?: string; anchor?: string; folders: Folder[]; onPage: (name: string, anchor?: string) => void; onOpen: (target: Target) => void; onDeleted: () => void }) {
  const client = useQueryClient()
  const body = useRef<HTMLDivElement>(null)
  const [search, setSearch] = useState('')
  const [term, setTerm] = useState('')
  const [dialog, setDialog] = useState<'history' | 'delete'>()
  useEffect(() => { const timer = setTimeout(() => setTerm(search.trim()), 300); return () => clearTimeout(timer) }, [search])
  const list = useQuery({ queryKey: wikiKeys.pages, queryFn: wikiAPI.pages, networkMode: 'always', retry: false, refetchOnMount: 'always' })
  const hits = useQuery({ queryKey: [...wikiKeys.all, 'search', term], enabled: !!term, networkMode: 'always', retry: false, queryFn: () => wikiAPI.search(term) })
  const shown = page ?? list.data?.pages[0]?.name
  const reading = useQuery({ queryKey: [...wikiKeys.all, 'page', shown], enabled: !!shown, networkMode: 'always', retry: false, queryFn: () => wikiAPI.page(shown!) })
  const removal = useMutation({ networkMode: 'always', retry: false, mutationFn: (name: string) => wikiAPI.remove(name),
    onSuccess: (_, name) => { client.setQueryData<{ pages: { name: string }[] }>(wikiKeys.pages, old => old && { pages: old.pages.filter(item => item.name !== name) }); setDialog(undefined); onDeleted() }, onSettled: async () => { await client.invalidateQueries({ queryKey: wikiKeys.all }) } })
  useEffect(() => { if (anchor && reading.data) scrollTo(body.current, anchor) }, [anchor, reading.data])
  // the page a link opened is the one marked in the list, scrolled into view (names compare as the backend does)
  const current = reading.data?.name ?? shown
  const row = useRef<HTMLButtonElement>(null)
  useEffect(() => { row.current?.scrollIntoView?.({ block: 'nearest' }) }, [current, list.data, term])
  const data = reading.data
  return <div className="split-view">
    <aside className="collection-list" aria-label="Wiki pages">
      {tabs}
      <div className="list-search"><SearchField value={search} onChange={setSearch} placeholder="Search the wiki…" label="Search wiki" /></div>
      <div className="list-items">{term ? hits.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Searching…</div> : hits.isError ? <p role="alert" className="mcp-load-error">{displayError(hits.error)}</p> : <>
        {hits.data.hits.map((hit, index) => <button key={index} type="button" className="collection-item" onClick={() => onPage(hit.page)}><FileText size={18} strokeWidth={1.7} /><span><strong>{hit.page}</strong><small>Line {hit.line} · {hit.text}</small></span></button>)}
        {!hits.data.hits.length && <EmptyState title="No matches" icon={Search} />}{hits.data.truncated && <p className="optional">More matches exist; refine the search.</p>}</>
        : list.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading pages…</div> : list.isError ? <p role="alert" className="mcp-load-error">{displayError(list.error)}</p>
        : list.data.pages.length ? list.data.pages.map(item => { const on = !!current && fold(item.name) === fold(current); return <button key={item.name} ref={on ? row : undefined} type="button" className={`collection-item ${on ? 'selected' : ''}`} aria-pressed={on} onClick={() => onPage(item.name)}><FileText size={18} strokeWidth={1.7} /><span><strong>{item.name}</strong><small>{item.updated_by ?? 'unknown'} · {when(item.updated_at)}</small></span></button> })
        : <EmptyState title="No wiki pages yet" detail="Agents write the wiki." icon={BookOpen} />}</div>
      <div className="list-bottom"><BookOpen size={14} />Kept by Agents; you can restore or delete</div>
    </aside>
    <article key={shown ? fold(shown) : ''} className="reader-pane" aria-label="Wiki page">
      {!shown ? <EmptyState title="Select a page" icon={BookOpen} /> : reading.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading page…</div>
        : reading.isError ? <p role="alert" className="mcp-load-error">{displayError(reading.error)}</p> : data && <>
        <div className="reader-kicker"><span className="type-label">Wiki</span><span className="truncate">Version {data.version} · {data.updated_by ?? 'unknown'} · {when(data.updated_at)}</span><span className="reader-actions">
          <button type="button" className="button compact" onClick={() => setDialog('history')}><History size={14} />History</button>
          <button type="button" className="icon-button" aria-label="Delete page" title="Delete page" onClick={() => { removal.reset(); setDialog('delete') }}><Trash2 size={15} /></button></span></div>
        <h2>{data.name}</h2>
        <div className="reader-body library-body" ref={body}><WikiMarkdown text={data.text} folders={folders} links={data.links} dirs={data.dirs} pages={list.data && new Set(list.data.pages.map(item => fold(item.name)))} onPage={onPage} onOpen={onOpen} root={() => body.current} /></div>
        <HistoryDialog name={data.name} open={dialog === 'history'} current={data.version} folders={folders} onClose={() => setDialog(undefined)} />
      </>}
    </article>
    <Modal open={dialog === 'delete'} onOpenChange={value => { if (!value) setDialog(undefined) }} title="Delete this page?" description={`"${shown ?? ''}" is deleted; its history is kept and links to it show as unavailable.`}>{removal.isError && <p role="alert" className="field-error">{displayError(removal.error)}</p>}<div className="dialog-actions"><button type="button" className="button" onClick={() => setDialog(undefined)}>Cancel</button><button type="button" className="button danger" disabled={removal.isPending || !shown} onClick={() => { if (shown) removal.mutate(shown) }}>{removal.isPending ? <LoaderCircle size={15} className="spin" /> : <Trash2 size={15} />}Delete page</button></div></Modal>
  </div>
}
