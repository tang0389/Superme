import { useEffect, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Brain, Check, Eye, EyeOff, LoaderCircle, Pin, PinOff, Plus, RefreshCw, Save, Search, Trash2, type LucideIcon } from 'lucide-react'
import { EmptyState, Modal, SearchField } from '../components'
import { memoryAPI, memoryKeys, parseTags, placeEntry, sourceLabel, useMemories, useMemoryMutation, type MemoryEntry, type MemoryFilter, type MemoryInput, type MemoryPatch } from '../api/memory'
import { displayError } from '../api/mcp'

type Chip = 'all' | 'pinned' | 'suppressed'
type Form = { title: string; scope: string; approach: string; outcome: string; tags: string; verified: boolean }
const NEW = 'new'
const empty: Form = { title: '', scope: '', approach: '', outcome: '', tags: '', verified: false }
const chips: Array<[Chip, string, LucideIcon | null]> = [['all', 'All', null], ['pinned', 'Pinned', Pin], ['suppressed', 'Suppressed', EyeOff]]
const note = 'Only an explicit recall call by an Agent reads memory; a suppressed memory is hidden from Agents but stays visible under "Suppressed".'
const toForm = (entry: MemoryEntry): Form => ({ title: entry.title, scope: entry.scope, approach: entry.approach, outcome: entry.outcome, tags: entry.tags.join(', '), verified: entry.verified })
const toInput = (form: Form): MemoryInput => ({ title: form.title.trim(), approach: form.approach.trim(), outcome: form.outcome.trim(), scope: form.scope.trim(), tags: parseTags(form.tags), verified: form.verified })
// PATCH carries only the fields whose normalised value differs from the saved entry.
const changes = (entry: MemoryEntry, form: Form): Partial<MemoryInput> => Object.fromEntries(Object.entries(toInput(form)).filter(([key, value]) => JSON.stringify(value) !== JSON.stringify(entry[key as keyof MemoryInput]))) as Partial<MemoryInput>

export default function MemoryPage() {
  const client = useQueryClient()
  const [search, setSearch] = useState('')
  const [scope, setScope] = useState('')
  const [chip, setChip] = useState<Chip>('all')
  const [typed, setTyped] = useState<MemoryFilter>({})
  const [selectedId, setSelectedId] = useState<string>()
  const [drafts, setDrafts] = useState<Record<string, Form>>({})
  const [validation, setValidation] = useState('')
  const [deleting, setDeleting] = useState(false)
  const [notice, setNotice] = useState('')
  // Typed filters are debounced into one list request; the chips apply at once and the pinned chip filters the loaded page.
  useEffect(() => {
    const timer = setTimeout(() => setTyped({ ...(search.trim() ? { q: search.trim() } : {}), ...(scope.trim() ? { scope: scope.trim() } : {}) }), 300)
    return () => clearTimeout(timer)
  }, [search, scope])
  const query = useMemories({ ...typed, ...(chip === 'suppressed' ? { suppressed: true } : {}) })
  const entries = query.data ?? []
  const shown = chip === 'pinned' ? entries.filter(entry => entry.pinned) : entries
  const scopes = [...new Set(entries.map(entry => entry.scope))]
  const selected = selectedId === NEW ? undefined : entries.find(entry => entry.id === selectedId)
  const key = selectedId === NEW ? NEW : selected?.id
  const form = key ? drafts[key] ?? (selected ? toForm(selected) : empty) : undefined
  const id = selected?.id ?? ''
  const create = useMutation({ mutationKey: ['memory-add'], mutationFn: (input: MemoryInput) => memoryAPI.add(input), networkMode: 'always', retry: false,
    onSuccess: async entry => { placeEntry(client, entry.id, entry); clearDraft(NEW); setSelectedId(entry.id); setNotice('Memory saved.'); await client.invalidateQueries({ queryKey: memoryKeys.all }) } })
  const update = useMemoryMutation(id, (patch: MemoryPatch) => memoryAPI.edit(id, patch))
  const removal = useMemoryMutation(id, (version: number) => memoryAPI.remove(id, version), 'delete')
  const busy = create.isPending || update.isPending || removal.isPending
  const error = validation || (create.isError ? displayError(create.error) : update.isError ? displayError(update.error) : '')
  const dirty = !!form && (selected ? Object.keys(changes(selected, form)).length > 0 : JSON.stringify(form) !== JSON.stringify(empty))
  const filtering = !!(search.trim() || scope.trim())
  function select(next?: string) { setSelectedId(next); setValidation(''); setNotice(''); create.reset(); update.reset(); removal.reset() }
  function clearDraft(target: string) { setDrafts(previous => { const rest = { ...previous }; delete rest[target]; return rest }) }
  function edit(patch: Partial<Form>) {
    if (!key) return
    setDrafts(previous => ({ ...previous, [key]: { ...(previous[key] ?? form ?? empty), ...patch } }))
    setValidation('')
  }
  async function save() {
    if (!form || busy) return
    const input = toInput(form)
    if (!input.title || !input.approach || !input.scope) return setValidation('Title, approach and scope cannot be empty.')
    setValidation('')
    if (!selected) return create.mutate(input)
    const patch = changes(selected, form)
    if (!Object.keys(patch).length) return
    try { await update.mutateAsync({ expected_version: selected.version, ...patch }); clearDraft(selected.id); setNotice('Memory saved.') } catch { /* the fixed text is rendered below and the draft stays */ }
  }
  async function toggle(patch: { pinned: boolean } | { suppressed: boolean }) {
    if (!selected) return
    try {
      const entry = await update.mutateAsync({ expected_version: selected.version, ...patch })
      setNotice('suppressed' in patch ? patch.suppressed ? 'Suppressed: Agents no longer see this memory; find it under "Suppressed".' : 'No longer suppressed.' : entry?.pinned ? 'Pinned.' : 'Unpinned.')
    } catch { /* fixed text rendered below */ }
  }
  async function remove() {
    if (!selected) return
    try { await removal.mutateAsync(selected.version); clearDraft(selected.id); setDeleting(false); select(undefined); setNotice('Memory deleted.') } catch { /* confirmation stays open on failure */ }
  }
  return <section className="page collection-page" aria-labelledby="memory-title">
    <div className="page-heading"><div><h1 id="memory-title">Memory</h1><p>Keep what matters, and adjust it any time.</p></div><button type="button" className="button primary" onClick={() => select(NEW)}><Plus size={16} />New memory</button></div>
    <div className="split-view memory-view">
      <aside className="collection-list" aria-label="Memory list">
        <div className="list-search"><SearchField value={search} onChange={setSearch} placeholder="Search memories…" label="Search memories" /><input className="scope-filter" list="memory-scopes" aria-label="Scope filter" placeholder="Filter by scope" value={scope} onChange={event => setScope(event.target.value)} autoComplete="off" /><datalist id="memory-scopes">{scopes.map(item => <option key={item} value={item} />)}</datalist></div>
        <div className="memory-filters filter-tabs">{chips.map(([value, label, Icon]) => <button key={value} type="button" className={chip === value ? 'active' : ''} aria-pressed={chip === value} onClick={() => setChip(value)}>{Icon && <Icon size={13} />}{label}</button>)}</div>
        <div className="list-section-heading"><span>{chip === 'pinned' ? 'Pinned memories' : chip === 'suppressed' ? 'Suppressed memories' : 'All memories'}</span><span>{query.isSuccess ? shown.length : '—'}</span></div>
        <div className="list-items">{query.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading memories…</div> : <>
          {query.isError && <div className="mcp-load-error"><p role="alert">{displayError(query.error)}</p><button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={13} className={query.isFetching ? 'spin' : ''} />Retry</button></div>}
          {shown.map(entry => <button key={entry.id} type="button" className={`collection-item memory-item ${selected?.id === entry.id ? 'selected' : ''}`} aria-pressed={selected?.id === entry.id} onClick={() => select(entry.id)}><Brain size={18} strokeWidth={1.6} /><span><strong>{entry.title}</strong><small>{entry.scope}{entry.tags.length > 0 && <> <span>·</span> {entry.tags.join(', ')}</>}</small>{entry.verified && <em><Check size={10} />Verified</em>}</span>{entry.pinned && <Pin size={13} className="pinned-icon" aria-label="Pinned" />}</button>)}
          {!query.isError && !shown.length && <EmptyState title={filtering ? 'No memories found' : chip === 'pinned' ? 'No pinned memories yet' : chip === 'suppressed' ? 'No suppressed memories yet' : 'No memories yet'} icon={filtering ? Search : Brain} />}
        </>}</div>
        <div className="list-bottom"><Brain size={14} />Four clients share one memory</div>
      </aside>
      <article className="memory-editor" aria-label="Memory editor">{form ? <>
        <div className="editor-topline"><span className="type-label">{selected ? selected.suppressed ? 'Suppressed' : selected.pinned ? 'Pinned' : 'Memory' : 'New memory'}</span>{selected && <div className="editor-actions">
          <button type="button" className={`button compact ${selected.pinned ? 'is-pinned' : ''}`} aria-label={`${selected.pinned ? 'Unpin' : 'Pin'} ${selected.title}`} disabled={busy} onClick={() => { void toggle({ pinned: !selected.pinned }) }}>{selected.pinned ? <PinOff size={15} /> : <Pin size={15} />}{selected.pinned ? 'Unpin' : 'Pin'}</button>
          <button type="button" className="button compact" aria-label={`${selected.suppressed ? 'Unsuppress' : 'Suppress'} ${selected.title}`} disabled={busy} onClick={() => { void toggle({ suppressed: !selected.suppressed }) }}>{selected.suppressed ? <Eye size={15} /> : <EyeOff size={15} />}{selected.suppressed ? 'Unsuppress' : 'Suppress'}</button>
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
          <div className="editor-save-row"><span className={`save-state ${dirty ? 'unsaved' : ''}`}>{dirty ? <><span className="small-dot" />Unsaved changes</> : selected ? <><Check size={14} />Saved</> : 'Fill in and save'}</span><button type="submit" className="button primary" disabled={busy || (!!selected && !dirty)}>{create.isPending || update.isPending ? <LoaderCircle size={15} className="spin" /> : <Save size={15} />}Save</button></div>
        </form>
        {selected && <div className="detail-facts"><div><span>Source client</span><strong>{sourceLabel(selected)}</strong></div><div><span>Updated</span><strong>{new Date(selected.updated_at).toLocaleString()}</strong></div></div>}
        <div className="editor-note"><Brain size={14} /><span>{note}</span></div>
      </> : <EmptyState title="Select a memory" detail={note} icon={Brain} />}{notice && <p role="status" className="mcp-notice">{notice}</p>}</article>
    </div>
    <Modal open={deleting} onOpenChange={setDeleting} title="Delete this memory?" description={`"${selected?.title ?? ''}" will be deleted. This cannot be undone.`}>{removal.isError && <p role="alert" className="field-error">{displayError(removal.error)}</p>}<div className="dialog-actions"><button type="button" className="button" onClick={() => setDeleting(false)}>Cancel</button><button type="button" className="button danger" disabled={busy} onClick={() => { void remove() }}>{removal.isPending ? <LoaderCircle size={15} className="spin" /> : <Trash2 size={15} />}Confirm delete</button></div></Modal>
  </section>
}
