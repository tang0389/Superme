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
    if (!title.trim()) { setError('请输入资料标题。'); return }
    const added = onAdd(title.trim(), body.trim() || '这是一条新添加的示例资料。')
    setSelectedId(added.id)
    setSearch('')
    setAdding(false)
    setTitle('')
    setBody('')
    setError('')
  }
  return <section className="page collection-page" aria-labelledby="library-title">
    <div className="page-heading"><div><h1 id="library-title">Library</h1><p>把资料留在触手可及的地方。</p></div><button type="button" className="button primary" onClick={() => { setError(''); setAdding(true) }}><Plus size={16} />添加资料</button></div>
    <div className="split-view">
      <aside className="collection-list" aria-label="资料列表"><div className="list-search"><SearchField value={search} onChange={setSearch} placeholder="搜索资料…" label="搜索资料" /></div><div className="list-section-heading"><span>全部资料</span><span>{items.length}</span></div><div className="list-items">{filtered.length ? filtered.map(item => <button key={item.id} type="button" className={`collection-item ${selected?.id === item.id ? 'selected' : ''}`} aria-pressed={selected?.id === item.id} onClick={() => setSelectedId(item.id)}><FileText size={18} strokeWidth={1.7} /><span><strong>{item.title}</strong><small>{item.collection} <span>·</span> {item.kind}</small></span><ChevronRight size={14} className="item-chevron" /></button>) : <EmptyState title="没有找到资料" icon={Search} />}</div><div className="list-bottom"><BookOpen size={14} />示例资料库</div></aside>
      <article className="reader-pane" aria-label="资料预览">{selected ? <><div className="reader-kicker"><span className="type-label">{selected.kind}</span><span>{selected.collection}</span></div><h2>{selected.title}</h2><div className="reader-body">{selected.body.split('\n\n').map((paragraph, index) => index === 0 ? <h3 key={index}>{paragraph}</h3> : <p key={index}>{paragraph}</p>)}</div><div className="reader-end"><span />示例资料<span /></div></> : <EmptyState title="选择一份资料" detail="阅读预览会显示在这里。" icon={BookOpen} />}</article>
    </div>
    <Modal open={adding} onOpenChange={setAdding} title="添加资料" description="仅添加示例条目，不会读取本机文件。">
      <form onSubmit={addItem} noValidate className="dialog-form"><label htmlFor="library-item-title">资料标题</label><input id="library-item-title" value={title} onChange={event => { setTitle(event.target.value); setError('') }} placeholder="给这份资料起个名字" aria-invalid={!!error} aria-describedby={error ? 'library-title-error' : undefined} maxLength={140} />{error && <p role="alert" id="library-title-error" className="field-error">{error}</p>}<label htmlFor="library-item-body">内容 <span className="optional">可选</span></label><textarea id="library-item-body" rows={5} value={body} onChange={event => setBody(event.target.value)} placeholder="写下示例内容…" /><div className="dialog-actions"><button type="button" className="button" onClick={() => setAdding(false)}>取消</button><button type="submit" className="button primary"><Plus size={15} />添加</button></div></form>
    </Modal>
  </section>
}
