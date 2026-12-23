import { useEffect, useRef, useState, type FormEvent, type MouseEvent, type ReactNode } from 'react'
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import Markdown, { defaultUrlTransform, type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import rehypeKatex from 'rehype-katex'
import 'katex/dist/katex.min.css'
import katex from 'katex'
import { BookOpen, ChevronRight, Eye, EyeOff, Maximize2, Minimize2, Copy, File, FileText, Folder as FolderIcon, FolderOpen, FolderSearch, Image as ImageIcon, LoaderCircle, Plus, RefreshCw, Search, Settings2, Trash2, X } from 'lucide-react'
import { EmptyState, Modal, SearchField } from '../components'
import { libraryAPI, libraryKeys, type Folder } from '../api/library'
import { displayError } from '../api/mcp'
import type { Location } from '../api/graph'
import LibraryGraph, { ShowInGraph } from './LibraryGraph'
import LibraryWiki from './LibraryWiki'
import { useNav, usePlace } from '../nav'

declare global { interface Window { supermeWindow?: boolean; supermeFolderPicked?: (path: string) => void; supermeFilePicked?: (path: string) => void } }
type Opened = { path: string; kind: string; anchor?: string; page?: string }
type Form = { path: string; name: string; description: string; excluded: string }
type Settings = { folder: Folder; name: string; description: string; excluded: string[]; included: string[] }
// One path hidden from Agents per line, relative to the folder.
const excludedList = (text: string) => text.split('\n').map(line => line.trim()).filter(Boolean)
const note = 'Superme and Agents only read registered folders; nothing inside them is written, moved or deleted.'
const extension = (path: string) => path.slice(path.lastIndexOf('.') + 1).toLowerCase()
const baseName = (path: string) => path.slice(path.lastIndexOf('/') + 1)
const parent = (path: string) => path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : ''
const isMarkdown = (path: string) => ['md', 'markdown'].includes(extension(path))
// Kind by extension; anything else is settled by the read endpoint (text or binary).
const guessKind = (path: string) => extension(path) === 'pdf' ? 'pdf' : ['png', 'jpg', 'jpeg', 'gif', 'webp'].includes(extension(path)) ? 'image' : ['html', 'htm'].includes(extension(path)) ? 'html' : 'text'
function resolve(from: string, href: string) {
  const parts = href.startsWith('/') ? [] : from.split('/').slice(0, -1)
  for (const segment of href.split('/')) if (segment === '..') parts.pop(); else if (segment && segment !== '.') parts.push(segment)
  return parts.join('/')
}
export const decode = (text: string) => { try { return decodeURIComponent(text) } catch { return text } }
// Raw HTML is never rendered: `<a id="X"></a>` becomes an anchor link and `[[name]]` a wiki link, both handled in `components.a`.
// Code, fenced or inline, stays as written: the first alternative takes it whole.
const LINKS = /^[ \t>]*(`{3,}|~{3,})[^\n]*\n[\s\S]*?(?:^[ \t>]*\1[`~]*[ \t]*$|$(?![\s\S]))|(`+)(?!`)(?:(?!\n[ \t]*\n)[\s\S])*?[^`]\2(?!`)|<a\s+(?:id|name)="([^"]+)"\s*>\s*<\/a>|\[\[([^\]|]+?)(?:\|([^\]]+))?\]\]/gm
export const prepare = (text: string) => text.replace(LINKS, (all, _fence, _ticks, id?: string, name?: string, label?: string) =>
  id !== undefined ? `[​](anchor:${encodeURIComponent(id)})` : name !== undefined ? `[${(label ?? name).trim()}](wiki:${encodeURIComponent(name.trim())})` : all)
export const urlTransform = (url: string) => /^(anchor|wiki|library):/.test(url) ? url : defaultUrlTransform(url)
const absolute = (folder: Folder, path: string) => path ? `${folder.path.replace(/\/$/, '')}/${path}` : folder.path

export function scrollTo(root: HTMLElement | null, anchor: string) {
  if (!root || !anchor) return
  const target = [...root.querySelectorAll<HTMLElement>('[data-anchor]')].find(element => element.dataset.anchor === anchor)
    ?? [...root.querySelectorAll<HTMLElement>('h1,h2,h3,h4,h5,h6')].find(element => { const text = element.textContent?.trim() ?? ''; return text === anchor || text.startsWith(`${anchor} `) || text.startsWith(`${anchor}·`) })
  target?.scrollIntoView?.({ block: 'start' })
}
export function useInWindow() {
  const [inWindow, setInWindow] = useState(() => window.supermeWindow === true)
  useEffect(() => {
    const update = () => setInWindow(window.supermeWindow === true)
    update()
    window.addEventListener('superme-window', update)
    return () => window.removeEventListener('superme-window', update)
  }, [])
  return inWindow
}
function useBlob(folderId: string, path: string) {
  const [state, setState] = useState<{ url?: string; error?: string }>({})
  useEffect(() => {
    let live = true, url = ''
    setState({})
    libraryAPI.file(folderId, path).then(blob => { if (!live) return; url = URL.createObjectURL(blob); setState({ url }) }, (error: unknown) => { if (live) setState({ error: displayError(error) }) })
    return () => { live = false; if (url) URL.revokeObjectURL(url) }
  }, [folderId, path])
  return state
}
export function BlobImage({ folderId, path, alt }: { folderId: string; path: string; alt: string }) {
  const blob = useBlob(folderId, path)
  return blob.url ? <img className="library-image" src={blob.url} alt={alt} /> : blob.error ? <span className="field-error">{alt || baseName(path)}: {blob.error}</span> : <LoaderCircle size={14} className="spin" />
}
// The eye shows only whether Agents can see this path; pressed means hidden.
function EyeToggle({ hidden, busy, onToggle }: { hidden: boolean; busy: boolean; onToggle: () => void }) {
  return <button type="button" className="icon-button" aria-label="Hidden from Agents" aria-pressed={hidden} title={hidden ? 'Hidden from Agents' : 'Visible to Agents'} disabled={busy} onClick={onToggle}>{hidden ? <EyeOff size={16} /> : <Eye size={16} />}</button>
}
const HiddenMark = ({ hidden }: { hidden?: boolean }) => hidden ? <EyeOff size={13} className="agent-mark" aria-label="Hidden from Agents" role="img" /> : null
function PathActions({ folder, path, inWindow, onCopied }: { folder: Folder; path: string; inWindow: boolean; onCopied: (text: string) => void }) {
  const target = absolute(folder, path)
  return inWindow
    ? <button type="button" className="button compact" onClick={() => { window.location.href = `superme-window://reveal?path=${encodeURIComponent(target)}` }}><FolderSearch size={14} />Show in Finder</button>
    : <button type="button" className="button compact" onClick={() => { void navigator.clipboard?.writeText(target).then(() => onCopied('Path copied.'), () => onCopied('Could not copy the path.')) }}><Copy size={14} />Copy path</button>
}

function MarkdownView({ text, folder, path, onOpen, onWiki, root }: { text: string; folder: Folder; path: string; onOpen: (path: string, anchor?: string) => void; onWiki: (name: string) => void; root: () => HTMLElement | null }) {
  const components: Components = {
    a: ({ href = '', children }) => {
      const follow = (action: () => void) => (event: MouseEvent) => { event.preventDefault(); action() }
      if (href.startsWith('anchor:')) return <span className="md-anchor" data-anchor={decode(href.slice(7))} />
      if (href.startsWith('wiki:')) return <a href="#" className="wiki-link" onClick={follow(() => onWiki(decode(href.slice(5))))}>{children}</a>
      if (href.startsWith('library:')) return <span>{children}</span>  // Library links belong to the built-in wiki
      if (/^[a-z][a-z0-9+.-]*:/i.test(href)) return <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>
      const [target, anchor] = href.split('#') as [string, string | undefined]
      return <a href={href} onClick={follow(() => target ? onOpen(resolve(path, decode(target)), anchor && decode(anchor)) : scrollTo(root(), decode(anchor ?? '')))}>{children}</a>
    },
    img: ({ src, alt = '' }) => typeof src === 'string' && src && !/^[a-z][a-z0-9+.-]*:/i.test(src) ? <BlobImage folderId={folder.id} path={resolve(path, decode(src))} alt={alt} /> : <span className="optional">{alt}</span>,
  }
  return <div className="markdown-body"><Markdown remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[rehypeKatex]} urlTransform={urlTransform} components={components}>{prepare(text)}</Markdown></div>
}

function FileView({ folder, opened, onOpen, onWiki, actions }: { folder: Folder; opened: Opened; onOpen: (path: string, anchor?: string) => void; onWiki: (name: string) => void; actions: (hidden?: boolean) => ReactNode }) {
  const body = useRef<HTMLDivElement>(null)
  const binary = opened.kind === 'pdf' || opened.kind === 'image'
  const reading = useInfiniteQuery({ queryKey: ['library', 'read', folder.id, opened.path], enabled: !binary, networkMode: 'always', retry: false, initialPageParam: 1,
    queryFn: ({ pageParam }) => libraryAPI.read(folder.id, opened.path, pageParam > 1 ? { start_line: pageParam } : {}),
    getNextPageParam: last => last.next_start_line ?? undefined })
  const first = reading.data?.pages[0]
  const text = reading.data?.pages.reduce((all, page) => all && !all.endsWith('\n') ? `${all}\n${page.text ?? ''}` : all + (page.text ?? ''), '') ?? ''
  const markdown = first?.kind === 'text' && isMarkdown(opened.path)
  useEffect(() => { if (opened.anchor && text) scrollTo(body.current, opened.anchor) }, [opened.anchor, text])
  return <>
    <div className="reader-kicker"><span className="type-label">{markdown ? 'Markdown' : (first?.kind ?? opened.kind).toUpperCase()}</span><span className="truncate" title={`${folder.name}${parent(opened.path) && ` / ${parent(opened.path)}`}`}>{folder.name}{parent(opened.path) && ` / ${parent(opened.path)}`}</span><span className="reader-actions">{actions(first?.hidden)}</span></div>
    <h2>{baseName(opened.path)}</h2>
    <div className="reader-body library-body" ref={body}>
      {opened.kind === 'pdf' ? <BlobFrame folderId={folder.id} path={opened.path} page={opened.page} /> : opened.kind === 'html' ? <HtmlFrame folderId={folder.id} path={opened.path} /> : opened.kind === 'image' ? <BlobImage folderId={folder.id} path={opened.path} alt={baseName(opened.path)} />
        : reading.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading file…</div>
        : reading.isError && !first ? <div className="mcp-load-error"><p role="alert">{displayError(reading.error)}</p><button type="button" className="button compact" onClick={() => { void reading.refetch() }}><RefreshCw size={13} />Retry</button></div>
        : first && first.text === undefined ? <dl className="detail-facts"><div><span>Type</span><strong>{first.kind}</strong></div>{first.size !== undefined && <div><span>Size</span><strong>{first.size.toLocaleString()} bytes</strong></div>}{first.modified && <div><span>Modified</span><strong>{new Date(first.modified).toLocaleString()}</strong></div>}<p className="optional">No preview for this file.</p></dl>
        : <>{markdown ? <MarkdownView text={text} folder={folder} path={opened.path} onOpen={onOpen} onWiki={onWiki} root={() => body.current} /> : <pre className={first?.kind === 'html' ? 'library-text plain' : 'library-text'}>{text}</pre>}
          {reading.hasNextPage && <button type="button" className="button compact" disabled={reading.isFetchingNextPage} onClick={() => { void reading.fetchNextPage() }}>{reading.isFetchingNextPage && <LoaderCircle size={13} className="spin" />}Load more</button>}
          {reading.isFetchNextPageError && <p role="alert" className="field-error">{displayError(reading.error)}</p>}</>}
    </div>
  </>
}
const LOCAL = (url: string | null) => !!url && !/^([a-z][a-z0-9+.-]*:|\/\/|#)/i.test(url)
const asDataURL = (blob: Blob) => new Promise<string>((done, fail) => { const reader = new FileReader(); reader.onload = () => done(String(reader.result)); reader.onerror = fail; reader.readAsDataURL(blob) })

// Pages saved before MathJax ran keep raw TeX between \( \), \[ \] or $$ $$. Render it here as MathML, which WebKit draws
// natively, so the script-free sandbox needs no fonts or styles for it. \newcommand definitions carry across the page.
const TEX = /\\\(([\s\S]+?)\\\)|\\\[([\s\S]+?)\\\]|\$\$([\s\S]+?)\$\$/g
// MathJax accepts a few forms KaTeX does not: \newcommand{name} without a backslash or redefining a known name (made a
// global \gdef, so it also survives align cells), \require{ext}, \label and \eqref.
const mathjaxCompat = (tex: string) => tex
  .replace(/\\(?:re)?newcommand\{\\?([A-Za-z]+)\}(?!\[)/g, '\\gdef\\$1')
  .replace(/\\(require|label)\{[^}]*\}/g, '')
  .replace(/\\eqref\{([^}]*)\}/g, '\\text{($1)}')

function renderTeX(doc: Document) {
  const macros = {}
  const walker = doc.createTreeWalker(doc.body, NodeFilter.SHOW_TEXT, { acceptNode: node => node.parentElement?.closest('code, pre, textarea, style') ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT })
  const nodes: Text[] = []
  for (let node = walker.nextNode(); node; node = walker.nextNode()) if (new RegExp(TEX.source).test(node.nodeValue ?? '')) nodes.push(node as Text)
  for (const node of nodes) {
    const holder = doc.createElement('span')
    holder.innerHTML = (node.nodeValue ?? '').replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]!)).replace(TEX, (_, inline?: string, display?: string, dollars?: string) => {
      const tex = (inline ?? display ?? dollars ?? '').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&')
      return katex.renderToString(mathjaxCompat(tex), { output: 'mathml', displayMode: inline === undefined, throwOnError: false, macros, globalGroup: true })
    })
    node.replaceWith(...holder.childNodes)
  }
}

// Saved web pages render in a sandboxed iframe with no scripts, so they never reach the UI or its token.
// Local images and stylesheets are fetched with the token and inlined; anything else local stays unresolved.
async function sandboxedPage(folderId: string, path: string): Promise<string> {
  const doc = new DOMParser().parseFromString(await (await libraryAPI.file(folderId, path)).text(), 'text/html')
  doc.querySelectorAll('script, noscript, base, meta[http-equiv], iframe, object, embed').forEach(node => node.remove())
  renderTeX(doc)
  const local = (value: string | null) => resolve(path, decode((value ?? '').split(/[?#]/)[0]))
  const jobs: Promise<void>[] = []
  // At most 200 local images are fetched; the rest keep their unresolved source.
  Array.from(doc.querySelectorAll('img')).slice(0, 200).forEach(image => {
    image.removeAttribute('srcset')
    if (LOCAL(image.getAttribute('src'))) jobs.push(libraryAPI.file(folderId, local(image.getAttribute('src'))).then(asDataURL).then(url => { image.src = url }, () => undefined))
  })
  doc.querySelectorAll('link[rel~="stylesheet"]').forEach(link => {
    const href = link.getAttribute('href')
    link.remove()
    if (LOCAL(href)) jobs.push(libraryAPI.file(folderId, local(href)).then(blob => blob.text()).then(css => { const style = doc.createElement('style'); style.textContent = css; doc.head.append(style) }, () => undefined))
  })
  await Promise.all(jobs)
  // The page was saved from the web: nothing in it may load from there again and tell a site it was opened.
  const policy = doc.createElement('meta')
  policy.httpEquiv = 'Content-Security-Policy'
  policy.content = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:"
  doc.head.prepend(policy)
  return '<!doctype html>' + doc.documentElement.outerHTML
}

function HtmlFrame({ folderId, path }: { folderId: string; path: string }) {
  const [state, setState] = useState<{ html?: string; error?: string }>({})
  useEffect(() => {
    let live = true
    setState({})
    sandboxedPage(folderId, path).then(html => { if (live) setState({ html }) }, (error: unknown) => { if (live) setState({ error: displayError(error) }) })
    return () => { live = false }
  }, [folderId, path])
  return state.html !== undefined ? <iframe className="library-pdf library-html" sandbox="" srcDoc={state.html} title={baseName(path)} /> : state.error ? <p role="alert" className="field-error">{state.error}</p> : <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading page…</div>
}

function BlobFrame({ folderId, path, page }: { folderId: string; path: string; page?: string }) {
  const blob = useBlob(folderId, path)
  return blob.url ? <iframe className="library-pdf" src={page ? `${blob.url}#page=${parseInt(page, 10) || 1}` : blob.url} title={baseName(path)} /> : blob.error ? <p role="alert" className="field-error">{blob.error}</p> : <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading file…</div>
}

export default function LibraryPage() {
  const client = useQueryClient()
  const inWindow = useInWindow()
  // The folder, directory, open file, Files / Graph and the graph's selected node are places for Back / Forward.
  // the Wiki view and its page (with an anchor) are places too.
  const [place, go] = usePlace<{ view: 'files' | 'graph' | 'wiki'; folder?: string; dir: string; opened?: Opened; node?: string; page?: string; anchor?: string }>('library', { view: 'files', dir: '' })
  const { view, folder: folderId, dir, opened, node: graphNode, page: wikiPage, anchor: wikiAnchor } = place
  const { moves } = useNav()
  useEffect(() => { if (moves) { setSearch(''); setTerm(''); setNotice('') } }, [moves])  // Back / Forward show the place, not a search left over
  const [search, setSearch] = useState('')
  const [term, setTerm] = useState('')
  const [dialog, setDialog] = useState<'add' | 'delete' | 'settings'>()
  const [target, setTarget] = useState<Folder>()
  const [settings, setSettings] = useState<Settings>()
  const [form, setForm] = useState<Form>({ path: '', name: '', description: '', excluded: '' })
  const [notice, setNotice] = useState('')
  // Focus mode: the reader covers the whole window until toggled off or Escape.
  const [focused, setFocused] = useState(false)
  useEffect(() => {
    if (!focused) return
    const leave = (event: KeyboardEvent) => { if (event.key === 'Escape') setFocused(false) }
    window.addEventListener('keydown', leave)
    return () => window.removeEventListener('keydown', leave)
  }, [focused])
  useEffect(() => { const timer = setTimeout(() => setTerm(search.trim()), 300); return () => clearTimeout(timer) }, [search])
  const list = useQuery({ queryKey: libraryKeys.folders, queryFn: libraryAPI.folders, networkMode: 'always', retry: false, refetchOnMount: 'always' })
  const folders = list.data ?? []
  const folder = folders.find(item => item.id === folderId)
  const entries = useInfiniteQuery({ queryKey: ['library', 'entries', folder?.id, dir], enabled: !!folder, networkMode: 'always', retry: false, initialPageParam: 0,
    queryFn: ({ pageParam }) => libraryAPI.entries(folder!.id, dir, pageParam),
    getNextPageParam: (last, all) => last.truncated ? all.reduce((count, page) => count + page.entries.length, 0) : undefined })
  const results = useQuery({ queryKey: ['library', 'search', folder?.name, term], enabled: !!term, networkMode: 'always', retry: false, queryFn: () => libraryAPI.search(term, { folder: folder?.name, limit: 100 }) })
  const save = useMutation({ networkMode: 'always', retry: false,
    mutationFn: async (input: Form) => libraryAPI.add({ path: input.path.trim(), ...(input.name.trim() ? { name: input.name.trim() } : {}), ...(input.description.trim() ? { description: input.description.trim() } : {}), ...(excludedList(input.excluded).length ? { excluded: excludedList(input.excluded) } : {}) }),
    onSuccess: item => { go(previous => ({ ...previous, view: 'files', folder: item.id, dir: '', opened: undefined }), true); setDialog(undefined); setNotice('Folder added.') },
    onSettled: async () => { await client.invalidateQueries({ queryKey: libraryKeys.folders }) } })
  const edit = useMutation({ networkMode: 'always', retry: false,
    mutationFn: (input: Settings) => libraryAPI.update(input.folder.id, input.folder.version, { name: input.name.trim(), description: input.description.trim(), excluded: input.excluded, included: input.included }),
    onSuccess: () => { setDialog(undefined); setNotice('Folder settings saved.') },
    onSettled: async () => { await client.invalidateQueries({ queryKey: libraryKeys.all }) } })
  const visibility = useMutation({ networkMode: 'always', retry: false,
    mutationFn: (input: { folder: Folder; path: string; hidden: boolean }) => libraryAPI.setHidden(input.folder.id, input.folder.version, input.path, input.hidden),
    onSuccess: () => setNotice(''), onError: error => setNotice(displayError(error)),
    onSettled: async () => { await client.invalidateQueries({ queryKey: libraryKeys.all }) } })
  const removal = useMutation({ networkMode: 'always', retry: false, mutationFn: (item: Folder) => libraryAPI.remove(item.id, item.version),
    onSuccess: () => { choose(undefined, true); setDialog(undefined); setNotice('Folder removed from the Library. Its files were not touched.') },
    onSettled: async () => { await client.invalidateQueries({ queryKey: libraryKeys.folders }) } })

  function choose(id?: string, replace = false) { go(previous => ({ ...previous, folder: id, dir: '', opened: undefined }), replace); setSearch(''); setTerm(''); setNotice('') }
  function open(target: Folder, path: string, kind = guessKind(path), anchor?: string, page?: string) { go(previous => ({ ...previous, view: 'files', folder: target.id, dir: parent(path), opened: { path, kind, anchor, page } })); setNotice('') }
  function jump(location: Location) {
    const target = folders.find(item => item.name === location.folder) ?? folders.find(item => item.id === location.folder)
    setSearch(''); setTerm('')
    if (target) open(target, location.path, guessKind(location.path), location.anchor ?? undefined, location.pages ? String(location.pages) : undefined)
    else { go(previous => ({ ...previous, view: 'files' })); setNotice('This folder is not in the Library.') }
  }
  const tabs = <div className="filter-tabs memory-views" role="group" aria-label="Library views">{(['files', 'wiki', 'graph'] as const).map(value => <button key={value} type="button" className={view === value ? 'active' : ''} aria-pressed={view === value} onClick={() => go(previous => ({ ...previous, view: value }))}>{{ files: 'Files', graph: 'Graph', wiki: 'Wiki' }[value]}</button>)}</div>
  async function wiki(name: string) {
    if (!folder) return
    const [file, anchor] = name.split('#') as [string, string | undefined]
    const wanted = (/\.[a-z0-9]+$/i.test(file) ? file : `${file}.md`).toLowerCase()
    try {
      const found = (await libraryAPI.search(baseName(file), { folder: folder.name, limit: 100 })).hits.find(hit => hit.kind === 'name' && baseName(hit.path).toLowerCase() === wanted)
      if (found) open(folder, found.path, guessKind(found.path), anchor)
      else setNotice(`No file named ${wanted} in this folder.`)
    } catch (error) { setNotice(displayError(error)) }
  }
  function openDialog(kind: 'add' | 'delete') {
    save.reset(); removal.reset()
    setForm({ path: '', name: '', description: '', excluded: '' })
    setDialog(kind)
  }
  function openSettings(item: Folder) { edit.reset(); setSettings({ folder: item, name: item.name, description: item.description, excluded: item.excluded, included: item.included }); setDialog('settings') }
  function toggle(path: string, hidden: boolean) { if (folder && !visibility.isPending) visibility.mutate({ folder, path, hidden }) }
  function submit(event: FormEvent) { event.preventDefault(); if (!save.isPending) save.mutate(form) }
  function pick() { window.supermeFolderPicked = path => setForm(previous => ({ ...previous, path })); window.location.href = 'superme-window://pick-folder' }
  const crumbs = dir ? dir.split('/') : []
  const formError = save.isError ? displayError(save.error) : ''
  const shown = entries.data?.pages.flatMap(page => page.entries) ?? []
  const dirHidden = entries.data?.pages[0]?.hidden
  const fileHidden = opened && shown.find(entry => (dir ? `${dir}/${entry.name}` : entry.name) === opened.path)?.hidden
  const ruleRows = settings ? [...settings.excluded.map(path => ({ path, hidden: true })), ...settings.included.map(path => ({ path, hidden: false }))].sort((a, b) => a.path.localeCompare(b.path)) : []

  return <section className="page collection-page" aria-labelledby="library-title">
    <div className="page-heading"><div><h1 id="library-title">Library</h1><p>Read your local folders in one place.</p></div><button type="button" className="button primary" onClick={() => openDialog('add')}><Plus size={16} />Add folder</button></div>
    {view === 'wiki' ? <LibraryWiki tabs={tabs} page={wikiPage} anchor={wikiAnchor} folders={folders} onPage={(page, anchor) => go(previous => ({ ...previous, page, anchor }))} onDeleted={() => go(previous => ({ ...previous, page: undefined, anchor: undefined }), true)}
      onOpen={target => { const home = folders.find(item => item.name === target.folder); if (home && target.dir) { go(previous => ({ ...previous, view: 'files', folder: home.id, dir: target.path, opened: undefined })); setNotice('') } else jump({ folder: target.folder, path: target.path, anchor: target.anchor, pages: target.page }) }} />
    : view === 'graph' ? <LibraryGraph tabs={tabs} selected={graphNode} onSelect={(node, replace) => go(previous => ({ ...previous, node }), replace)} onOpen={jump} /> : <div className="split-view">
      <aside className="collection-list" aria-label="Library browser">
        {tabs}
        <div className="list-search"><SearchField value={search} onChange={setSearch} placeholder={folder ? `Search ${folder.name}…` : 'Search all folders…'} label="Search library" /></div>
        <div className="library-crumbs" role="group" aria-label="Breadcrumbs"><button type="button" onClick={() => choose(undefined)}>Folders</button>{folder && <span><ChevronRight size={12} /><button type="button" title={folder.name} onClick={() => go(previous => ({ ...previous, dir: '', opened: undefined }))}>{folder.name}</button></span>}{crumbs.map((segment, index) => <span key={index}><ChevronRight size={12} /><button type="button" title={segment} onClick={() => go(previous => ({ ...previous, dir: crumbs.slice(0, index + 1).join('/'), opened: undefined }))}>{segment}</button></span>)}</div>
        <div className="list-items">{term ? results.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Searching…</div> : results.isError ? <p role="alert" className="mcp-load-error">{displayError(results.error)}</p> : <>
          {results.data.hits.map((hit, index) => { const target = folders.find(item => item.name === hit.folder); return target && <button key={index} type="button" className={`collection-item ${hit.hidden ? 'agent-hidden' : ''}`} onClick={() => open(target, hit.path)}><FileText size={18} strokeWidth={1.7} /><span><strong>{baseName(hit.path)}</strong><small>{hit.kind === 'line' ? `Line ${hit.line ?? ''} · ${hit.text ?? ''}` : folder ? hit.path : `${hit.folder} / ${hit.path}`}</small></span><HiddenMark hidden={hit.hidden} /></button> })}
          {!results.data.hits.length && <EmptyState title="No matches" icon={Search} />}{results.data.truncated && <p className="optional">More matches exist; refine the search.</p>}</>
        : !folder ? list.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading folders…</div> : list.isError ? <div className="mcp-load-error"><p role="alert">{displayError(list.error)}</p><button type="button" className="button compact" onClick={() => { void list.refetch() }}><RefreshCw size={13} />Retry</button></div>
          : folders.length ? folders.map(item => <div key={item.id} className="library-folder-row"><button type="button" className="collection-item" onClick={() => choose(item.id)}><FolderIcon size={18} strokeWidth={1.7} /><span><strong>{item.name}</strong><small>{item.description || item.path}</small></span></button><button type="button" className="icon-button row-action" aria-label={`Settings for ${item.name}`} title="Folder settings" onClick={() => openSettings(item)}><Settings2 size={15} /></button></div>) : <EmptyState title="No folders yet" detail="Add a local folder to read it here." icon={FolderOpen} />
        : entries.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading…</div> : entries.isError && !shown.length ? <div className="mcp-load-error"><p role="alert">{displayError(entries.error)}</p><button type="button" className="button compact" onClick={() => { void entries.refetch() }}><RefreshCw size={13} />Retry</button></div> : <>
          {shown.map(entry => { const path = dir ? `${dir}/${entry.name}` : entry.name; const Icon = entry.type === 'dir' ? FolderIcon : entry.kind === 'image' ? ImageIcon : entry.kind === 'binary' ? File : FileText
            return <button key={path} type="button" className={`collection-item ${opened?.path === path ? 'selected' : ''} ${entry.hidden ? 'agent-hidden' : ''}`} aria-pressed={opened?.path === path} onClick={() => entry.type === 'dir' ? go(previous => ({ ...previous, dir: path, opened: undefined })) : open(folder, path, entry.kind ?? guessKind(path))}><Icon size={18} strokeWidth={1.7} /><span><strong>{entry.name}</strong>{entry.type === 'file' && entry.size !== undefined && <small>{entry.kind} · {entry.size.toLocaleString()} bytes</small>}</span><HiddenMark hidden={entry.hidden} />{entry.type === 'dir' && <ChevronRight size={14} className="item-chevron" />}</button> })}
          {!shown.length && <EmptyState title="This folder is empty" icon={FolderOpen} />}
          {entries.hasNextPage && <button type="button" className="button compact" disabled={entries.isFetchingNextPage} onClick={() => { void entries.fetchNextPage() }}>{entries.isFetchingNextPage && <LoaderCircle size={13} className="spin" />}Load more</button>}</>}</div>
        <div className="list-bottom"><BookOpen size={14} />Read-only: files are never changed</div>
      </aside>
      <article className={focused ? 'reader-pane reader-focused' : 'reader-pane'} aria-label="Reader">
        {notice && <p role="status" className="mcp-notice">{notice}</p>}
        {folder && opened ? <FileView key={`${folder.id}:${opened.path}:${opened.anchor ?? ''}:${opened.page ?? ''}`} folder={folder} opened={opened} onOpen={(path, anchor) => open(folder, path, guessKind(path), anchor)} onWiki={name => { void wiki(name) }} actions={readHidden => { const hidden = fileHidden ?? readHidden; return <><PathActions folder={folder} path={opened.path} inWindow={inWindow} onCopied={setNotice} /><ShowInGraph folder={folder.id} path={opened.path} onOpen={jump} onPick={(node, locate) => go(previous => ({ ...previous, node, ...(locate ? { view: 'graph' as const } : {}) }), !locate)} />{hidden !== undefined && <EyeToggle hidden={hidden} busy={visibility.isPending} onToggle={() => toggle(opened.path, !hidden)} />}<button type="button" className="icon-button" aria-label={focused ? 'Exit focus mode' : 'Focus mode'} aria-pressed={focused} title={focused ? 'Exit focus mode (Esc)' : 'Focus mode'} onClick={() => setFocused(value => !value)}>{focused ? <Minimize2 size={16} /> : <Maximize2 size={16} />}</button></> }} />
          : folder ? <><div className="reader-kicker"><span className="type-label">Folder</span>{dir && <span className="truncate" title={`${folder.name}${parent(dir) && ` / ${parent(dir)}`}`}>{folder.name}{parent(dir) && ` / ${parent(dir)}`}</span>}<span className="reader-actions"><PathActions folder={folder} path={dir} inWindow={inWindow} onCopied={setNotice} />{dir && dirHidden !== undefined && <EyeToggle hidden={dirHidden} busy={visibility.isPending} onToggle={() => toggle(dir, !dirHidden)} />}</span></div>
            {/* A folder shows only its name, located like an open file; nothing inside is rendered, not even README.md. */}
            <h2>{dir ? baseName(dir) : folder.name}</h2></>
          : <EmptyState title="Select a folder" detail={note} icon={BookOpen} />}
      </article>
    </div>}
    <Modal open={dialog === 'add'} onOpenChange={value => { if (!value) setDialog(undefined) }} title="Add folder" description={note}>
      <form onSubmit={submit} noValidate className="dialog-form">
        <><label htmlFor="library-folder-path">Folder path</label><div className="library-path-row"><input id="library-folder-path" value={form.path} placeholder="/Users/you/Documents/notes" autoComplete="off" onChange={event => setForm({ ...form, path: event.target.value })} aria-invalid={!!formError} />{inWindow && <button type="button" className="button" onClick={pick}>Choose…</button>}</div></>
        <label htmlFor="library-folder-name">Name <span className="optional">optional, defaults to the folder name</span></label><input id="library-folder-name" value={form.name} maxLength={64} autoComplete="off" onChange={event => setForm({ ...form, name: event.target.value })} />
        <label htmlFor="library-folder-description">Description <span className="optional">optional, shown to Agents with the folder list</span></label><textarea id="library-folder-description" rows={3} maxLength={500} value={form.description} onChange={event => setForm({ ...form, description: event.target.value })} />
        <label htmlFor="library-folder-excluded">Hidden from Agents <span className="optional">optional, one per line</span></label><textarea id="library-folder-excluded" rows={2} value={form.excluded} placeholder="outputs" onChange={event => setForm({ ...form, excluded: event.target.value })} /><p className="optional">Agents never see these paths; you still see them here, marked.</p>
        {formError && <p role="alert" className="field-error">{formError}</p>}
        <div className="dialog-actions"><button type="button" className="button" onClick={() => setDialog(undefined)}>Cancel</button><button type="submit" className="button primary" disabled={save.isPending || !form.path.trim()}>{save.isPending && <LoaderCircle size={15} className="spin" />}Add</button></div>
      </form>
    </Modal>
    <Modal open={dialog === 'settings' && !!settings} onOpenChange={value => { if (!value) setDialog(undefined) }} title="Folder settings" description={settings?.folder.path ?? ''}>
      {settings && <form noValidate className="dialog-form" onSubmit={event => { event.preventDefault(); if (!edit.isPending) edit.mutate(settings) }}>
        <label htmlFor="library-settings-name">Name</label><input id="library-settings-name" value={settings.name} maxLength={64} autoComplete="off" onChange={event => setSettings({ ...settings, name: event.target.value })} />
        <label htmlFor="library-settings-description">Description <span className="optional">shown to Agents with the folder list</span></label><textarea id="library-settings-description" rows={3} maxLength={500} value={settings.description} onChange={event => setSettings({ ...settings, description: event.target.value })} />
        <span className="field-label">Hidden from Agents</span>
        {ruleRows.length ? <ul className="library-rules">{ruleRows.map(rule => <li key={rule.path}>{rule.hidden ? <EyeOff size={14} aria-label="Hidden from Agents" role="img" /> : <Eye size={14} aria-label="Visible to Agents" role="img" />}<code>{rule.path}</code><button type="button" className="icon-button" aria-label={`Remove ${rule.path}`} onClick={() => setSettings({ ...settings, excluded: settings.excluded.filter(path => path !== rule.path), included: settings.included.filter(path => path !== rule.path) })}><X size={14} /></button></li>)}</ul> : <p className="optional">Nothing is hidden from Agents.</p>}
        {edit.isError && <p role="alert" className="field-error">{displayError(edit.error)}</p>}
        <div className="dialog-actions"><button type="button" className="button danger library-remove" onClick={() => { removal.reset(); setTarget(settings.folder); setDialog('delete') }}><Trash2 size={15} />Remove folder</button><button type="button" className="button" onClick={() => setDialog(undefined)}>Cancel</button><button type="submit" className="button primary" disabled={edit.isPending}>{edit.isPending && <LoaderCircle size={15} className="spin" />}Save</button></div>
      </form>}
    </Modal>
    {/* The confirmation opens from Folder settings, so cancelling returns there with the unsaved edits intact. */}
    <Modal open={dialog === 'delete'} onOpenChange={value => { if (!value) setDialog('settings') }} title="Remove this folder?" description={`"${target?.name ?? ''}" will be removed from the Library. The folder and its files are not touched.`}>{removal.isError && <p role="alert" className="field-error">{displayError(removal.error)}</p>}<div className="dialog-actions"><button type="button" className="button" onClick={() => setDialog('settings')}>Cancel</button><button type="button" className="button danger" disabled={removal.isPending || !target} onClick={() => { if (target) removal.mutate(target) }}>{removal.isPending ? <LoaderCircle size={15} className="spin" /> : <Trash2 size={15} />}Remove folder</button></div></Modal>
  </section>
}
