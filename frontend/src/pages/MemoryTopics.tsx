import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { BookOpen, Check, LoaderCircle, Plus, RefreshCw, Save, Trash2, X } from 'lucide-react'
import { EmptyState, IconButton, Modal } from '../components'
import { displayError } from '../api/mcp'
import { editorName, memoryAPI, memoryKeys, useTopic, useTopics, type Topic, type TopicEntry, type TopicInput, type TopicPatch } from '../api/memory'

const NEW = 'new'
const blank: TopicInput = { title: '', description: '', summary: '' }
const toInput = (topic: Topic): TopicInput => ({ title: topic.title, description: topic.description, summary: topic.summary })

/** P18 Topics view: agent-kept topic pages over the memories; the user can edit, take entries out and delete a topic. */
export function TopicsPane({ tabs, selectedId, onSelect, onOpenEntry }: { tabs: React.ReactNode; selectedId: string | undefined; onSelect: (id: string | undefined) => void; onOpenEntry: (entry: TopicEntry) => void }) {
  const client = useQueryClient()
  const list = useTopics()
  const current = useTopic(selectedId && selectedId !== NEW ? selectedId : '')
  const topic = current.data?.id === selectedId ? current.data : undefined
  const [drafts, setDrafts] = useState<Record<string, TopicInput>>({})
  const [deleting, setDeleting] = useState(false)
  const [notice, setNotice] = useState('')
  const [invalid, setInvalid] = useState('')
  const key = selectedId === NEW ? NEW : topic?.id
  const form = key ? drafts[key] ?? (topic ? toInput(topic) : blank) : undefined
  const settle = async (next?: Topic) => {
    if (next) client.setQueryData(memoryKeys.topic(next.id), next)
    await client.invalidateQueries({ queryKey: memoryKeys.all })
  }
  const create = useMutation({ mutationFn: (input: TopicInput) => memoryAPI.addTopic(input), networkMode: 'always', retry: false,
    onSuccess: async next => { clear(NEW); onSelect(next.id); setNotice('Topic saved.'); await settle(next) } })
  const update = useMutation({ mutationFn: (patch: TopicPatch) => memoryAPI.editTopic(topic!.id, patch), networkMode: 'always', retry: false,
    onSuccess: settle, onError: async () => { await client.invalidateQueries({ queryKey: memoryKeys.topics }) } })
  const removal = useMutation({ mutationFn: (version: number) => memoryAPI.removeTopic(topic!.id, version), networkMode: 'always', retry: false,
    onSuccess: async () => { setDeleting(false); onSelect(undefined); setNotice('Topic deleted.'); await settle() } })
  const busy = create.isPending || update.isPending || removal.isPending
  const error = invalid || (create.isError ? displayError(create.error) : update.isError ? displayError(update.error) : '')
  const dirty = !!form && JSON.stringify(form) !== JSON.stringify(topic ? toInput(topic) : blank)
  function clear(target: string) { setDrafts(previous => { const rest = { ...previous }; delete rest[target]; return rest }) }
  function pick(next: string | undefined) { onSelect(next); setNotice(''); setInvalid(''); create.reset(); update.reset(); removal.reset() }
  function edit(patch: Partial<TopicInput>) { if (key) setDrafts(previous => ({ ...previous, [key]: { ...(previous[key] ?? form ?? blank), ...patch } })); setInvalid('') }
  async function save() {
    if (!form || busy) return
    const input = { title: form.title.trim(), description: form.description.trim(), summary: form.summary.trim() }
    if (!input.title || !input.description) return setInvalid('Title and description cannot be empty.')
    if (!topic) return create.mutate(input)
    const changed = Object.fromEntries(Object.entries(input).filter(([field, value]) => value !== topic[field as keyof TopicInput]))
    if (!Object.keys(changed).length) return
    try { await update.mutateAsync({ expected_version: topic.version, ...changed }); clear(topic.id); setNotice('Topic saved.') } catch { /* the backend's text is shown below */ }
  }
  async function takeOut(entry: TopicEntry) {
    if (!topic || busy) return
    try { await update.mutateAsync({ expected_version: topic.version, remove: [entry.id] }); setNotice(`Removed "${entry.title}" from this topic.`) } catch { /* shown below */ }
  }
  const items = list.data?.items ?? []
  return <div className="split-view memory-view">
    <aside className="collection-list" aria-label="Topic list">
      {tabs}
      <div className="list-section-heading"><span>Topics</span><span>{list.isSuccess ? items.length : '—'}</span></div>
      <div className="list-items">{list.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading topics…</div> : <>
        {list.isError && <div className="mcp-load-error"><p role="alert">{displayError(list.error)}</p><button type="button" className="button compact" disabled={list.isFetching} onClick={() => { void list.refetch() }}><RefreshCw size={13} />Retry</button></div>}
        {items.map(item => <button key={item.id} type="button" className={`collection-item memory-item ${selectedId === item.id ? 'selected' : ''}`} aria-pressed={selectedId === item.id} onClick={() => pick(item.id)}>
          <strong>{item.title}</strong><small>{item.description}</small><span className="memory-meta"><em>{item.entries} {item.entries === 1 ? 'memory' : 'memories'}</em></span></button>)}
        {!list.isError && !items.length && <EmptyState title="No topics yet" detail="Agents file memories into topics with memory_topic." icon={BookOpen} />}
      </>}</div>
      <div className="list-bottom"><BookOpen size={14} />{list.isSuccess ? `${list.data.unfiled} unfiled ${list.data.unfiled === 1 ? 'memory' : 'memories'}` : 'Topics'}<button type="button" className="button compact" onClick={() => pick(NEW)}><Plus size={14} />New topic</button></div>
    </aside>
    <article className="memory-editor" aria-label="Topic editor">{form ? <>
      <div className="editor-topline"><span className="type-label">{topic ? 'Topic' : 'New topic'}</span>{topic && <div className="editor-actions">
        <button type="button" className="icon-button delete-memory" aria-label={`Delete ${topic.title}`} title="Delete topic" disabled={busy} onClick={() => { removal.reset(); setDeleting(true) }}><Trash2 size={17} /></button></div>}</div>
      <h2>{topic ? topic.title : 'New topic'}</h2>
      <form className="dialog-form mcp-form" onSubmit={event => { event.preventDefault(); void save() }} noValidate>
        <label htmlFor="topic-title">Title</label><input id="topic-title" value={form.title} maxLength={80} autoComplete="off" onChange={event => edit({ title: event.target.value })} />
        <label htmlFor="topic-description">Description</label><input id="topic-description" value={form.description} maxLength={200} autoComplete="off" onChange={event => edit({ description: event.target.value })} />
        <label htmlFor="topic-summary">Summary <span className="optional">cite memories by id</span></label><textarea id="topic-summary" rows={8} value={form.summary} maxLength={4000} onChange={event => edit({ summary: event.target.value })} />
        {error && <p className="field-error" role="alert">{error}</p>}
        <div className="editor-save-row"><span className={`save-state ${dirty ? 'unsaved' : ''}`}>{dirty ? <><span className="small-dot" />Unsaved changes</> : topic ? <><Check size={14} />Saved</> : 'Fill in and save'}</span>
          <button type="submit" className="button primary" disabled={!dirty || busy}>{busy ? <LoaderCircle size={15} className="spin" /> : <Save size={15} />}Save</button></div>
      </form>
      {topic && <>
        <div className="detail-facts"><div><span>Updated</span><strong>{new Date(topic.updated_at).toLocaleString()} by {editorName(topic.updated_by)}</strong></div></div>
        <section className="mcp-tools" aria-labelledby="topic-entries"><div className="tools-heading"><h3 id="topic-entries">Memories</h3><span>{topic.entries.length}</span></div>
          {topic.entries.length ? <ul className="memory-graph">{topic.entries.map(entry => <li key={entry.id}>
            <button type="button" className="link-button" onClick={() => onOpenEntry(entry)}>{entry.title}</button>
            <small>{[entry.scope, entry.superseded && 'Superseded', entry.suppressed && 'Disabled'].filter(Boolean).join(' · ')}</small>
            <IconButton label={`Remove ${entry.title} from this topic`} disabled={busy} onClick={() => { void takeOut(entry) }}><X size={14} /></IconButton></li>)}</ul>
            : <p className="field-help">No memories in this topic.</p>}
        </section>
      </>}
    </> : <EmptyState title="Select a topic" icon={BookOpen} />}{notice && <p role="status" className="mcp-notice">{notice}</p>}</article>
    <Modal open={deleting} onOpenChange={setDeleting} title="Delete this topic?" description={`"${topic?.title ?? ''}" will be deleted. Its memories stay.`}>
      {removal.isError && <p role="alert" className="field-error">{displayError(removal.error)}</p>}
      <div className="dialog-actions"><button type="button" className="button" onClick={() => setDeleting(false)}>Cancel</button><button type="button" className="button danger" disabled={removal.isPending || !topic} onClick={() => { if (topic) removal.mutate(topic.version) }}>Delete topic</button></div>
    </Modal>
  </div>
}
