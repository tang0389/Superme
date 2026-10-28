import { useState, type FormEvent } from 'react'
import { BookOpen, ChevronRight, FileText, Plus, Search } from 'lucide-react'
import { EmptyState, Modal, SearchField } from '../components'
import type { LibraryItem } from '../data'

export default function LibraryPage({ items, onAdd }: { items: LibraryItem[]; onAdd: (title: string, body: string) => LibraryItem }) {
  const [search, setSearch] = useState('')
  const [selectedId, setSelectedId] = useState<string | undefined>(items[0]?.id)
  const [adding, setAdding] = useState(false)
  const [title, setTitle] = useState('')
  const [body, setBody] = useState('')
  const [error, setError] = useState('')
  const filtered = items.filter(item => item.title.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()))
  const selected = items.find(item => item.id === selectedId)
  function addItem(event: FormEvent) {
    event.preventDefault()
    if (!title.trim()) { setError('Enter a title for the item.'); return }
    const added = onAdd(title.trim(), body.trim() || 'A newly added sample item.')
    setSelectedId(added.id)
    setSearch('')
    setAdding(false)
    setTitle('')
    setBody('')
    setError('')
  }
  return <section className="page collection-page" aria-labelledby="library-title">
    <div className="page-heading"><div><h1 id="library-title">Library</h1><p>Keep your material within reach.</p></div><button type="button" className="button primary" onClick={() => { setError(''); setAdding(true) }}><Plus size={16} />Add item</button></div>
    <div className="split-view">
      <aside className="collection-list" aria-label="Item list"><div className="list-search"><SearchField value={search} onChange={setSearch} placeholder="Search items…" label="Search items" /></div><div className="list-section-heading"><span>All items</span><span>{items.length}</span></div><div className="list-items">{filtered.length ? filtered.map(item => <button key={item.id} type="button" className={`collection-item ${selected?.id === item.id ? 'selected' : ''}`} aria-pressed={selected?.id === item.id} onClick={() => setSelectedId(item.id)}><FileText size={18} strokeWidth={1.7} /><span><strong>{item.title}</strong><small>{item.collection} <span>·</span> {item.kind}</small></span><ChevronRight size={14} className="item-chevron" /></button>) : <EmptyState title="No items found" icon={Search} />}</div><div className="list-bottom"><BookOpen size={14} />Sample library</div></aside>
      <article className="reader-pane" aria-label="Item preview">{selected ? <><div className="reader-kicker"><span className="type-label">{selected.kind}</span><span>{selected.collection}</span></div><h2>{selected.title}</h2><div className="reader-body">{selected.body.split('\n\n').map((paragraph, index) => index === 0 ? <h3 key={index}>{paragraph}</h3> : <p key={index}>{paragraph}</p>)}</div><div className="reader-end"><span />Sample item<span /></div></> : <EmptyState title="Select an item" detail="The reading preview appears here." icon={BookOpen} />}</article>
    </div>
    <Modal open={adding} onOpenChange={setAdding} title="Add item" description="Adds a sample entry only; no local files are read.">
      <form onSubmit={addItem} noValidate className="dialog-form"><label htmlFor="library-item-title">Item title</label><input id="library-item-title" value={title} onChange={event => { setTitle(event.target.value); setError('') }} placeholder="Give this item a name" aria-invalid={!!error} aria-describedby={error ? 'library-title-error' : undefined} maxLength={140} />{error && <p role="alert" id="library-title-error" className="field-error">{error}</p>}<label htmlFor="library-item-body">Content <span className="optional">optional</span></label><textarea id="library-item-body" rows={5} value={body} onChange={event => setBody(event.target.value)} placeholder="Write sample content…" /><div className="dialog-actions"><button type="button" className="button" onClick={() => setAdding(false)}>Cancel</button><button type="submit" className="button primary"><Plus size={15} />Add</button></div></form>
    </Modal>
  </section>
}
