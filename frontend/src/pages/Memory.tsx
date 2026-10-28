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
const chips: Array<[Chip, string, LucideIcon | null]> = [['all', '全部', null], ['pinned', '已固定', Pin], ['suppressed', '已抑制', EyeOff]]
const note = '只有 Agent 显式调用 recall 才会读到记忆；抑制后 Agent 不再看到，用户仍可在“已抑制”中查看。'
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
    onSuccess: async entry => { placeEntry(client, entry.id, entry); clearDraft(NEW); setSelectedId(entry.id); setNotice('记忆已保存。'); await client.invalidateQueries({ queryKey: memoryKeys.all }) } })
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
    if (!input.title || !input.approach || !input.scope) return setValidation('标题、做法与适用范围不能为空。')
    setValidation('')
    if (!selected) return create.mutate(input)
    const patch = changes(selected, form)
    if (!Object.keys(patch).length) return
    try { await update.mutateAsync({ expected_version: selected.version, ...patch }); clearDraft(selected.id); setNotice('记忆已保存。') } catch { /* the fixed text is rendered below and the draft stays */ }
  }
  async function toggle(patch: { pinned: boolean } | { suppressed: boolean }) {
    if (!selected) return
    try {
      const entry = await update.mutateAsync({ expected_version: selected.version, ...patch })
      setNotice('suppressed' in patch ? patch.suppressed ? '已抑制：Agent 不再看到这条记忆，可在“已抑制”中查看。' : '已取消抑制。' : entry?.pinned ? '已固定。' : '已取消固定。')
    } catch { /* fixed text rendered below */ }
  }
  async function remove() {
    if (!selected) return
    try { await removal.mutateAsync(selected.version); clearDraft(selected.id); setDeleting(false); select(undefined); setNotice('记忆已删除。') } catch { /* confirmation stays open on failure */ }
  }
  return <section className="page collection-page" aria-labelledby="memory-title">
    <div className="page-heading"><div><h1 id="memory-title">记忆</h1><p>留下重要的，也随时调整。</p></div><button type="button" className="button primary" onClick={() => select(NEW)}><Plus size={16} />新建记忆</button></div>
    <div className="split-view memory-view">
      <aside className="collection-list" aria-label="记忆列表">
        <div className="list-search"><SearchField value={search} onChange={setSearch} placeholder="搜索记忆…" label="搜索记忆" /><input className="scope-filter" list="memory-scopes" aria-label="作用域筛选" placeholder="按适用范围筛选" value={scope} onChange={event => setScope(event.target.value)} autoComplete="off" /><datalist id="memory-scopes">{scopes.map(item => <option key={item} value={item} />)}</datalist></div>
        <div className="memory-filters filter-tabs">{chips.map(([value, label, Icon]) => <button key={value} type="button" className={chip === value ? 'active' : ''} aria-pressed={chip === value} onClick={() => setChip(value)}>{Icon && <Icon size={13} />}{label}</button>)}</div>
        <div className="list-section-heading"><span>{chip === 'pinned' ? '固定记忆' : chip === 'suppressed' ? '已抑制的记忆' : '全部记忆'}</span><span>{query.isSuccess ? shown.length : '—'}</span></div>
        <div className="list-items">{query.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />正在读取记忆…</div> : <>
          {query.isError && <div className="mcp-load-error"><p role="alert">{displayError(query.error)}</p><button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={13} className={query.isFetching ? 'spin' : ''} />重试</button></div>}
          {shown.map(entry => <button key={entry.id} type="button" className={`collection-item memory-item ${selected?.id === entry.id ? 'selected' : ''}`} aria-pressed={selected?.id === entry.id} onClick={() => select(entry.id)}><Brain size={18} strokeWidth={1.6} /><span><strong>{entry.title}</strong><small>{entry.scope}{entry.tags.length > 0 && <> <span>·</span> {entry.tags.join('、')}</>}</small>{entry.verified && <em><Check size={10} />已验证</em>}</span>{entry.pinned && <Pin size={13} className="pinned-icon" aria-label="已固定" />}</button>)}
          {!query.isError && !shown.length && <EmptyState title={filtering ? '没有找到记忆' : chip === 'pinned' ? '还没有固定记忆' : chip === 'suppressed' ? '还没有抑制的记忆' : '还没有记忆'} icon={filtering ? Search : Brain} />}
        </>}</div>
        <div className="list-bottom"><Brain size={14} />四个客户端共享同一份记忆</div>
      </aside>
      <article className="memory-editor" aria-label="记忆编辑">{form ? <>
        <div className="editor-topline"><span className="type-label">{selected ? selected.suppressed ? '已抑制' : selected.pinned ? '已固定' : '记忆' : '新记忆'}</span>{selected && <div className="editor-actions">
          <button type="button" className={`button compact ${selected.pinned ? 'is-pinned' : ''}`} aria-label={`${selected.pinned ? '取消固定' : '固定'} ${selected.title}`} disabled={busy} onClick={() => { void toggle({ pinned: !selected.pinned }) }}>{selected.pinned ? <PinOff size={15} /> : <Pin size={15} />}{selected.pinned ? '取消固定' : '固定'}</button>
          <button type="button" className="button compact" aria-label={`${selected.suppressed ? '取消抑制' : '抑制'} ${selected.title}`} disabled={busy} onClick={() => { void toggle({ suppressed: !selected.suppressed }) }}>{selected.suppressed ? <Eye size={15} /> : <EyeOff size={15} />}{selected.suppressed ? '取消抑制' : '抑制'}</button>
          <button type="button" className="icon-button delete-memory" aria-label={`删除 ${selected.title}`} title="删除记忆" disabled={busy} onClick={() => { removal.reset(); setDeleting(true) }}><Trash2 size={17} /></button>
        </div>}</div>
        <h2>{selected ? selected.title : '新建记忆'}</h2>
        <form className="dialog-form mcp-form" onSubmit={event => { event.preventDefault(); void save() }} noValidate>
          <label htmlFor="memory-entry-title">标题</label><input id="memory-entry-title" value={form.title} maxLength={120} autoComplete="off" onChange={event => edit({ title: event.target.value })} aria-invalid={!!error} aria-describedby={error ? 'memory-form-error' : undefined} />
          <label htmlFor="memory-entry-scope">适用范围</label><input id="memory-entry-scope" value={form.scope} maxLength={200} placeholder="项目名、领域或“个人”" autoComplete="off" onChange={event => edit({ scope: event.target.value })} />
          <label htmlFor="memory-entry-approach">做法</label><textarea id="memory-entry-approach" rows={6} value={form.approach} maxLength={4000} onChange={event => edit({ approach: event.target.value })} />
          <label htmlFor="memory-entry-outcome">结果 / 教训 <span className="optional">可选</span></label><textarea id="memory-entry-outcome" rows={4} value={form.outcome} maxLength={4000} onChange={event => edit({ outcome: event.target.value })} />
          <label htmlFor="memory-entry-tags">标签 <span className="optional">逗号分隔</span></label><input id="memory-entry-tags" value={form.tags} placeholder="流程, 阅读" autoComplete="off" onChange={event => edit({ tags: event.target.value })} />
          <label className="retry-confirm"><input type="checkbox" checked={form.verified} onChange={event => edit({ verified: event.target.checked })} />已验证</label>
          {error && <p id="memory-form-error" className="field-error" role="alert">{error}</p>}
          <div className="editor-save-row"><span className={`save-state ${dirty ? 'unsaved' : ''}`}>{dirty ? <><span className="small-dot" />未保存的更改</> : selected ? <><Check size={14} />已保存</> : '填写后保存'}</span><button type="submit" className="button primary" disabled={busy || (!!selected && !dirty)}>{create.isPending || update.isPending ? <LoaderCircle size={15} className="spin" /> : <Save size={15} />}保存</button></div>
        </form>
        {selected && <div className="detail-facts"><div><span>来源客户端</span><strong>{sourceLabel(selected)}</strong></div><div><span>更新时间</span><strong>{new Date(selected.updated_at).toLocaleString()}</strong></div></div>}
        <div className="editor-note"><Brain size={14} /><span>{note}</span></div>
      </> : <EmptyState title="选择一条记忆" detail={note} icon={Brain} />}{notice && <p role="status" className="mcp-notice">{notice}</p>}</article>
    </div>
    <Modal open={deleting} onOpenChange={setDeleting} title="删除这条记忆？" description={`将删除“${selected?.title ?? ''}”。此操作无法撤销。`}>{removal.isError && <p role="alert" className="field-error">{displayError(removal.error)}</p>}<div className="dialog-actions"><button type="button" className="button" onClick={() => setDeleting(false)}>取消</button><button type="button" className="button danger" disabled={busy} onClick={() => { void remove() }}>{removal.isPending ? <LoaderCircle size={15} className="spin" /> : <Trash2 size={15} />}确认删除</button></div></Modal>
  </section>
}
