import { useEffect, useState } from 'react'
import { Brain, Check, Pin, PinOff, Save, Trash2 } from 'lucide-react'
import { EmptyState, Modal } from '../components'
import type { MemoryItem } from '../data'

export default function MemoryPage({ items, drafts, selectedId, onSelect, onDraftChange, onSave, onPin, onDelete }: { items: MemoryItem[]; drafts: Record<string, string>; selectedId: string | undefined; onSelect: (id: string | undefined) => void; onDraftChange: (id: string, body: string) => void; onSave: (id: string, body: string) => void; onPin: (id: string) => void; onDelete: (id: string) => void }) {
  const [pinnedOnly, setPinnedOnly] = useState(false)
  const selected = items.find(item => item.id === selectedId)
  const draft = selected ? drafts[selected.id] ?? selected.body : ''
  const [error, setError] = useState('')
  const [deleting, setDeleting] = useState(false)
  const filtered = items.filter(item => !pinnedOnly || item.pinned)
  useEffect(() => { setError('') }, [selected?.id, selected?.body])
  function save() {
    if (!draft.trim()) { setError('记忆正文不能为空。'); return }
    if (selected) { onSave(selected.id, draft.trim()); setError('') }
  }
  function remove() {
    if (!selected) return
    const next = items.find(item => item.id !== selected.id)
    onDelete(selected.id)
    onSelect(next?.id)
    setDeleting(false)
  }
  const dirty = selected ? draft !== selected.body : false
  return <section className="page collection-page" aria-labelledby="memory-title">
    <div className="page-heading"><div><h1 id="memory-title">Memory</h1><p>留下重要的，也随时调整。</p></div><span className="quiet-label">你来掌握</span></div>
    <div className="split-view memory-view"><aside className="collection-list" aria-label="记忆列表"><div className="memory-filters filter-tabs"><button type="button" className={!pinnedOnly ? 'active' : ''} aria-pressed={!pinnedOnly} onClick={() => setPinnedOnly(false)}>全部</button><button type="button" className={pinnedOnly ? 'active' : ''} aria-pressed={pinnedOnly} onClick={() => setPinnedOnly(true)}><Pin size={13} />已固定</button></div><div className="list-section-heading"><span>{pinnedOnly ? '固定记忆' : '全部记忆'}</span><span>{filtered.length}</span></div><div className="list-items">{filtered.length ? filtered.map(item => <button key={item.id} type="button" className={`collection-item memory-item ${selected?.id === item.id ? 'selected' : ''}`} aria-pressed={selected?.id === item.id} onClick={() => onSelect(item.id)}><Brain size={18} strokeWidth={1.6} /><span><strong>{item.title}</strong><small>{item.body}</small><em>{item.scope}</em></span>{item.pinned && <Pin size={13} className="pinned-icon" aria-label="已固定" />}</button>) : <EmptyState title={pinnedOnly ? '还没有固定记忆' : '还没有记忆'} icon={Brain} />}</div><div className="list-bottom"><Brain size={14} />示例记忆</div></aside>
      <article className="memory-editor" aria-label="记忆编辑">{selected ? <><div className="editor-topline"><span className="type-label">{selected.scope}</span><div className="editor-actions"><button type="button" className={`button compact ${selected.pinned ? 'is-pinned' : ''}`} aria-label={selected.pinned ? '取消固定' : '固定记忆'} onClick={() => onPin(selected.id)}>{selected.pinned ? <PinOff size={15} /> : <Pin size={15} />}{selected.pinned ? '取消固定' : '固定'}</button><button type="button" className="icon-button delete-memory" aria-label="删除记忆" title="删除记忆" onClick={() => setDeleting(true)}><Trash2 size={17} /></button></div></div><h2>{selected.title}</h2><label className="editor-label" htmlFor="memory-body">记忆正文</label><textarea id="memory-body" className="memory-textarea" value={draft} onChange={event => { onDraftChange(selected.id, event.target.value); setError('') }} aria-invalid={!!error} aria-describedby={error ? 'memory-body-error' : undefined} />{error && <p id="memory-body-error" className="field-error" role="alert">{error}</p>}<div className="editor-save-row"><span className={`save-state ${dirty ? 'unsaved' : ''}`}>{dirty ? <><span className="small-dot" />未保存的更改</> : <><Check size={14} />已保存到示例</>}</span><button type="button" className="button primary" onClick={save}><Save size={15} />保存</button></div><div className="editor-note"><Pin size={14} /><span>{selected.pinned ? '已固定，方便在列表中找到。' : '固定这条记忆，方便下次找到。'}</span></div></> : <EmptyState title="选择一条记忆" detail="可以查看、修改或固定示例记忆。" icon={Brain} />}</article>
    </div>
    <Modal open={deleting} onOpenChange={setDeleting} title="删除这条记忆？" description={`将删除示例记忆“${selected?.title ?? ''}”。此操作无法撤销。`} className="confirmation-dialog"><div className="dialog-actions"><button type="button" className="button" onClick={() => setDeleting(false)}>取消</button><button type="button" className="button danger" onClick={remove}><Trash2 size={15} />删除</button></div></Modal>
  </section>
}
