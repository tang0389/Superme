import { useEffect, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Brain, Check, History, LoaderCircle, PenLine, Pin, PinOff, Plus, RefreshCw, Save, Search, SlidersHorizontal, Trash2, X } from 'lucide-react'
import { EmptyState, IconButton, Modal, SearchField } from '../components'
import { editorLabel, editorName, MemoryError, memoryAPI, memoryKeys, parseTags, placeEntry, sourceLabel, useMemories, useMemoryFull, useMemoryHistory, useMemoryMutation, type Detail, type MemoryEntry, type MemoryFilter, type MemoryInput, type MemoryPatch, type TopicEntry } from '../api/memory'
import { displayError } from '../api/mcp'
import { RetrievalDialog } from './MemoryRetrieval'
import { TopicsPane } from './MemoryTopics'
import { useNav, usePlace } from '../nav'

type Chip = 'all' | 'pinned' | 'unfiled' | 'disabled'
type View = 'memories' | 'topics'
/** One line per detail; the condition follows in small text. */
const detailText = (detail: Detail) => detail.kind === 'version' ? `${detail.subject} ${detail.version}` : detail.kind === 'number' ? `${detail.name} = ${detail.value}${detail.unit ? ` ${detail.unit}` : ''}` : detail.value
type Form = { title: string; scope: string; approach: string; outcome: string; tags: string; verified: boolean }
/** Unsaved edits with the entry they started from: what changed is told against that entry and saved on its version, so an
 * agent's later change to the same memory is a conflict and never overwritten. */
type Draft = { form: Form; base?: MemoryEntry }
const NEW = 'new'
const empty: Form = { title: '', scope: '', approach: '', outcome: '', tags: '', verified: false }
// "Disabled" is the suppressed flag (Enabled off = Agents never get the entry).
const chips: Array<[Chip, string, MemoryFilter, string]> = [['all', 'All', {}, 'All memories'], ['pinned', 'Pinned', {}, 'Pinned memories'], ['unfiled', 'Unfiled', { unfiled: true }, 'Memories in no topic'], ['disabled', 'Disabled', { suppressed: true }, 'Disabled memories']]
const toForm = (entry: MemoryEntry): Form => ({ title: entry.title, scope: entry.scope, approach: entry.approach, outcome: entry.outcome, tags: entry.tags.join(', '), verified: entry.verified })
const toInput = (form: Form): MemoryInput => ({ title: form.title.trim(), approach: form.approach.trim(), outcome: form.outcome.trim(), scope: form.scope.trim(), tags: parseTags(form.tags), verified: form.verified })
// PATCH carries only the fields whose normalised value differs from the saved entry.
const changes = (entry: MemoryEntry, form: Form): Partial<MemoryInput> => Object.fromEntries(Object.entries(toInput(form)).filter(([key, value]) => JSON.stringify(value) !== JSON.stringify(entry[key as keyof MemoryInput]))) as Partial<MemoryInput>
const flags = (entry: Pick<MemoryEntry, 'verified' | 'pinned' | 'suppressed'>) => [entry.verified && 'Verified', entry.pinned && 'Pinned', entry.suppressed && 'Disabled'].filter(Boolean).join(', ')

/** Read-only past versions, newest first. */
function HistoryList({ id }: { id: string }) {
  const query = useMemoryHistory(id, true)
  if (query.isPending) return <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading history…</div>
  if (query.isError) return <div className="mcp-load-error"><p role="alert">{displayError(query.error)}</p><button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={13} />Retry</button></div>
  if (!query.data.length) return <EmptyState title="No earlier versions" icon={History} />
  return <ol className="memory-history">{query.data.map(item => <li key={item.version}>
    <div className="tools-heading"><h3>Version {item.version}</h3><span>{editorName(item.changed_by)} · {new Date(item.changed_at).toLocaleString()}</span></div>
    <p><strong>{item.entry.title}</strong></p>
    <p><small>{[item.entry.scope, item.entry.tags.join(', '), flags(item.entry)].filter(Boolean).join(' · ')}</small></p>
    <p><small>Approach</small> {item.entry.approach}</p>
    {item.entry.outcome && <p><small>Outcome</small> {item.entry.outcome}</p>}
  </li>)}</ol>
}

export default function MemoryPage() {
  const client = useQueryClient()
  const [search, setSearch] = useState('')
  const [scope, setScope] = useState('')
  // The open entry or topic and the view are places for Back / Forward; an entry keeps the chip it was listed under, so a
  // disabled one comes back where it can be seen (filters themselves are not steps).
  const [place, go] = usePlace<{ view: View; entry?: string; topic?: string; chip?: Chip }>('memory', { view: 'memories' })
  const { view, entry: selectedId, topic: topicId } = place
  const { moves } = useNav()
  const [chip, setChip] = useState<Chip>(() => place.chip ?? 'all')
  const [typed, setTyped] = useState<MemoryFilter>({})
  const setSelectedId = (entry?: string, replace = false) => go(previous => ({ ...previous, entry, chip }), replace)
  const [drafts, setDrafts] = useState<Record<string, Draft>>({})
  const [validation, setValidation] = useState('')
  const [deleting, setDeleting] = useState(false)
  const [showHistory, setShowHistory] = useState(false)
  const [retrieving, setRetrieving] = useState(false)
  const [notice, setNotice] = useState('')
  const setTopicId = (topic?: string, replace = false) => go(previous => ({ ...previous, topic }), replace)
  // Typed filters are debounced into one list request; the chips apply at once and the pinned chip filters the loaded page.
  useEffect(() => {
    const timer = setTimeout(() => setTyped({ ...(search.trim() ? { q: search.trim() } : {}), ...(scope.trim() ? { scope: scope.trim() } : {}) }), 300)
    return () => clearTimeout(timer)
  }, [search, scope])
  const [, , chipFilter, chipTitle] = chips.find(([value]) => value === chip)!
  const query = useMemories({ ...typed, ...chipFilter })
  const entries = query.data ?? []
  const shown = chip === 'pinned' ? entries.filter(entry => entry.pinned) : entries
  const scopes = [...new Set(entries.map(entry => entry.scope))]
  const selected = selectedId === NEW ? undefined : entries.find(entry => entry.id === selectedId)
  const key = selectedId === NEW ? NEW : selected?.id
  const draft = key ? drafts[key] : undefined
  const base = selected && (draft?.base ?? selected)
  const form = key ? draft?.form ?? (selected ? toForm(selected) : empty) : undefined
  const id = selected?.id ?? ''
  const full = useMemoryFull(id)
  const topics = full.data?.id === id ? full.data.topics : []
  const create = useMutation({ mutationKey: ['memory-add'], mutationFn: (input: MemoryInput) => memoryAPI.add(input), networkMode: 'always', retry: false,
    onSuccess: async entry => { placeEntry(client, entry.id, entry); clearDraft(NEW); setSelectedId(entry.id, true); setNotice('Memory saved.'); await client.invalidateQueries({ queryKey: memoryKeys.all }) } })
  const update = useMemoryMutation(id, (patch: MemoryPatch) => memoryAPI.edit(id, patch))
  const removal = useMemoryMutation(id, (version: number) => memoryAPI.remove(id, version), 'delete')
  const busy = create.isPending || update.isPending || removal.isPending
  const error = validation || (create.isError ? displayError(create.error) : update.isError ? displayError(update.error) : '')
  const conflict = !!draft && update.error instanceof MemoryError && update.error.code === 'version_conflict'
  const dirty = !!form && (base ? Object.keys(changes(base, form)).length > 0 : JSON.stringify(form) !== JSON.stringify(empty))
  const filtering = !!(search.trim() || scope.trim())
  useEffect(() => { if (moves) { setSearch(''); setScope(''); setTyped({}); setChip(place.chip ?? 'all'); setValidation(''); setNotice(''); create.reset(); update.reset(); removal.reset() } }, [moves])  // eslint-disable-line react-hooks/exhaustive-deps
  function select(next?: string, replace = false) { setSelectedId(next, replace); setValidation(''); setNotice(''); create.reset(); update.reset(); removal.reset() }
  function clearDraft(target: string) { setDrafts(previous => { const rest = { ...previous }; delete rest[target]; return rest }) }
  function edit(patch: Partial<Form>) {
    if (!key) return
    setDrafts(previous => ({ ...previous, [key]: { base: previous[key]?.base ?? selected, form: { ...(previous[key]?.form ?? form ?? empty), ...patch } } }))
    setValidation('')
  }
  async function save() {
    if (!form || busy || conflict) return
    const input = toInput(form)
    if (!input.title || !input.approach || !input.scope) return setValidation('Title, approach and scope cannot be empty.')
    setValidation('')
    if (!selected || !base) return create.mutate(input)
    const patch = changes(base, form)
    if (!Object.keys(patch).length) return
    try { await update.mutateAsync({ expected_version: base.version, ...patch }); clearDraft(selected.id); setNotice('Memory saved.') } catch { /* the fixed text is rendered below and the draft stays */ }
  }
  /** The user's own pin, switch or detail change moves the version on under an open draft; that is not a conflict. */
  function rebase(from: MemoryEntry, next?: MemoryEntry) {
    if (next) setDrafts(previous => previous[from.id]?.base?.version === from.version ? { ...previous, [from.id]: { ...previous[from.id], base: next } } : previous)
  }
  async function loadLatest() {
    if (!selected) return
    if ((await query.refetch()).isSuccess) { clearDraft(selected.id); update.reset() }
  }
  async function toggle(patch: { pinned: boolean } | { suppressed: boolean }) {
    if (!selected) return
    try {
      const entry = await update.mutateAsync({ expected_version: selected.version, ...patch })
      rebase(selected, entry)
      setNotice('suppressed' in patch ? patch.suppressed ? 'Disabled; see the "Disabled" filter.' : 'Enabled.' : entry?.pinned ? 'Pinned.' : 'Unpinned.')
    } catch { /* fixed text rendered below */ }
  }
  async function dropDetail(index: number) {
    if (!selected || busy) return
    try { rebase(selected, await update.mutateAsync({ expected_version: selected.version, details: selected.details.filter((_, at) => at !== index) })); setNotice('Detail removed.') } catch { /* fixed text rendered below */ }
  }
  function openEntry(entry: TopicEntry) {
    setSearch(''); setScope(''); setChip(entry.suppressed ? 'disabled' : 'all'); go(previous => ({ ...previous, view: 'memories', entry: entry.id, chip: entry.suppressed ? 'disabled' : 'all' })); setValidation(''); setNotice(''); create.reset(); update.reset(); removal.reset()
  }
  function openTopic(next: string) { go(previous => ({ ...previous, view: 'topics', topic: next })) }
  const tabs = <div className="filter-tabs memory-views" role="group" aria-label="Memory views">{(['memories', 'topics'] as View[]).map(value => <button key={value} type="button" className={view === value ? 'active' : ''} aria-pressed={view === value} onClick={() => go(previous => ({ ...previous, view: value }))}>{value === 'memories' ? 'Memories' : 'Topics'}</button>)}</div>
  async function remove() {
    if (!selected) return
    try { await removal.mutateAsync(selected.version); clearDraft(selected.id); setDeleting(false); select(undefined, true); setNotice('Memory deleted.') } catch { /* confirmation stays open on failure */ }
  }
  return <section className="page collection-page" aria-labelledby="memory-title">
    <div className="page-heading"><div><h1 id="memory-title">Memory</h1><p>Keep what matters, and adjust it any time.</p></div><div className="heading-actions"><button type="button" className="button" onClick={() => setRetrieving(true)}><SlidersHorizontal size={15} />Retrieval</button><button type="button" className="button primary" onClick={() => select(NEW)}><Plus size={16} />New memory</button></div></div>
    {view === 'topics' ? <TopicsPane tabs={tabs} selectedId={topicId} onSelect={setTopicId} onOpenEntry={openEntry} /> : <div className="split-view memory-view">
      <aside className="collection-list" aria-label="Memory list">
        {tabs}
        <div className="list-search"><SearchField value={search} onChange={setSearch} placeholder="Search memories…" label="Search memories" /><input className="scope-filter" list="memory-scopes" aria-label="Scope filter" placeholder="Filter by scope" value={scope} onChange={event => setScope(event.target.value)} autoComplete="off" /><datalist id="memory-scopes">{scopes.map(item => <option key={item} value={item} />)}</datalist></div>
        <div className="memory-filters filter-tabs">{chips.map(([value, label]) => <button key={value} type="button" className={chip === value ? 'active' : ''} aria-pressed={chip === value} onClick={() => setChip(value)}>{label}</button>)}</div>
        <div className="list-section-heading"><span>{chipTitle}</span><span>{query.isSuccess ? shown.length : '—'}</span></div>
        <div className="list-items">{query.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading memories…</div> : <>
          {query.isError && <div className="mcp-load-error"><p role="alert">{displayError(query.error)}</p><button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={13} className={query.isFetching ? 'spin' : ''} />Retry</button></div>}
          {shown.map(entry => <button key={entry.id} type="button" className={`collection-item memory-item ${selected?.id === entry.id ? 'selected' : ''}`} aria-pressed={selected?.id === entry.id} onClick={() => select(entry.id)}><Brain size={18} strokeWidth={1.6} /><span><strong>{entry.title}</strong><small>{entry.scope}{entry.tags.length > 0 && <> <span>·</span> {entry.tags.join(', ')}</>}</small>
            <span className="memory-meta">{entry.verified && <em><Check size={10} />Verified</em>}{entry.suppressed && <em className="flag">Disabled</em>}<em className="flag" title="Last edited by"><PenLine size={10} />{editorLabel(entry)}</em></span></span>{entry.pinned && <Pin size={13} className="pinned-icon" aria-label="Pinned" />}</button>)}
          {!query.isError && !shown.length && <EmptyState title={filtering ? 'No memories found' : chip === 'all' ? 'No memories yet' : `No ${chipTitle.toLowerCase()} yet`} icon={filtering ? Search : Brain} />}
        </>}</div>
        <div className="list-bottom"><Brain size={14} />Shared by all connected clients</div>
      </aside>
      <article className="memory-editor" aria-label="Memory editor">{form ? <>
        <div className="editor-topline"><span className="type-label">{selected ? selected.suppressed ? 'Disabled' : selected.pinned ? 'Pinned' : 'Memory' : 'New memory'}</span>{selected && <div className="editor-actions">
          <span className="memory-enabled"><button type="button" role="switch" aria-checked={!selected.suppressed} aria-label="Enabled" className={`switch ${selected.suppressed ? '' : 'checked'}`} disabled={busy} onClick={() => { void toggle({ suppressed: !selected.suppressed }) }}><span /></button>Enabled</span>
          <button type="button" className={`button compact ${selected.pinned ? 'is-pinned' : ''}`} aria-label={`${selected.pinned ? 'Unpin' : 'Pin'} ${selected.title}`} disabled={busy} onClick={() => { void toggle({ pinned: !selected.pinned }) }}>{selected.pinned ? <PinOff size={15} /> : <Pin size={15} />}{selected.pinned ? 'Unpin' : 'Pin'}</button>
          <button type="button" className="button compact" onClick={() => setShowHistory(true)}><History size={15} />History</button>
          <button type="button" className="icon-button delete-memory" aria-label={`Delete ${selected.title}`} title="Delete memory" disabled={busy} onClick={() => { removal.reset(); setDeleting(true) }}><Trash2 size={17} /></button>
        </div>}</div>
        <h2>{selected ? selected.title : 'New memory'}</h2>
        <form className="dialog-form mcp-form" onSubmit={event => { event.preventDefault(); void save() }} noValidate>
          <label htmlFor="memory-entry-title">Title</label><input id="memory-entry-title" value={form.title} maxLength={120} autoComplete="off" onChange={event => edit({ title: event.target.value })} aria-invalid={!!error} aria-describedby={error ? 'memory-form-error' : undefined} />
          <label htmlFor="memory-entry-scope">Scope</label><input id="memory-entry-scope" value={form.scope} maxLength={200} placeholder='Project name, domain or "general"' autoComplete="off" onChange={event => edit({ scope: event.target.value })} />
          <label htmlFor="memory-entry-approach">Approach</label><textarea id="memory-entry-approach" rows={6} value={form.approach} maxLength={4000} onChange={event => edit({ approach: event.target.value })} />
          <label htmlFor="memory-entry-outcome">Outcome <span className="optional">optional</span></label><textarea id="memory-entry-outcome" rows={4} value={form.outcome} maxLength={4000} onChange={event => edit({ outcome: event.target.value })} />
          <label htmlFor="memory-entry-tags">Tags <span className="optional">comma-separated</span></label><input id="memory-entry-tags" value={form.tags} placeholder="process, reading" autoComplete="off" onChange={event => edit({ tags: event.target.value })} />
          <label className="retry-confirm"><input type="checkbox" checked={form.verified} onChange={event => edit({ verified: event.target.checked })} />Verified</label>
          {error && <p id="memory-form-error" className="field-error" role="alert">{error}</p>}
          {conflict && <div className="reconcile-box"><button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void loadLatest() }}>Load latest (replaces draft)</button></div>}
          <div className="editor-save-row"><span className={`save-state ${dirty ? 'unsaved' : ''}`}>{dirty ? <><span className="small-dot" />Unsaved changes</> : selected ? <><Check size={14} />Saved</> : 'Fill in and save'}</span><button type="submit" className="button primary" disabled={busy || conflict || (!!selected && !dirty)}>{create.isPending || update.isPending ? <LoaderCircle size={15} className="spin" /> : <Save size={15} />}Save</button></div>
        </form>
        {selected && <div className="detail-facts">
          <div><span>Source client</span><strong>{sourceLabel(selected)}</strong></div><div><span>Updated</span><strong>{new Date(selected.updated_at).toLocaleString()} by {editorLabel(selected)}</strong></div><div><span>Uses</span><strong>{selected.use_count}</strong></div>
        </div>}
        {selected && selected.details.length > 0 && <section className="mcp-tools" aria-labelledby="memory-details"><div className="tools-heading"><h3 id="memory-details">Details</h3><span>{selected.details.length}</span></div><ul className="memory-graph">{selected.details.map((detail, index) => <li key={index}><strong>{detailText(detail)}</strong><small>{[detail.kind, detail.condition].filter(Boolean).join(' · ')}</small><IconButton label={`Remove detail ${detailText(detail)}`} disabled={busy} onClick={() => { void dropDetail(index) }}><X size={14} /></IconButton></li>)}</ul></section>}
        {selected && topics.length > 0 && <section className="mcp-tools" aria-labelledby="memory-topics"><div className="tools-heading"><h3 id="memory-topics">Topics</h3><span>{topics.length}</span></div><ul className="memory-graph">{topics.map(item => <li key={item.id}><button type="button" className="link-button" onClick={() => openTopic(item.id)}>{item.title}</button></li>)}</ul></section>}
      </> : <EmptyState title="Select a memory" icon={Brain} />}{notice && <p role="status" className="mcp-notice">{notice}</p>}</article>
    </div>}
    <Modal open={deleting} onOpenChange={setDeleting} title="Delete this memory?" description={`"${selected?.title ?? ''}" will be deleted. This cannot be undone.`}>{removal.isError && <p role="alert" className="field-error">{displayError(removal.error)}</p>}<div className="dialog-actions"><button type="button" className="button" onClick={() => setDeleting(false)}>Cancel</button><button type="button" className="button danger" disabled={busy} onClick={() => { void remove() }}>{removal.isPending ? <LoaderCircle size={15} className="spin" /> : <Trash2 size={15} />}Confirm delete</button></div></Modal>
    <Modal open={showHistory} onOpenChange={setShowHistory} title="History" description={selected?.title ?? ''} className="mcp-dialog">{showHistory && selected && <HistoryList id={selected.id} />}</Modal>
    <RetrievalDialog open={retrieving} onOpenChange={setRetrieving} />
  </section>
}
