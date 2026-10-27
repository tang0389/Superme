import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { LoaderCircle, RefreshCw, Trash2 } from 'lucide-react'
import { Modal } from '../components'
import { SkillError, formatBytes, skillKeys, skillStatus, skillsAPI, useSkillMutation, type Skill } from '../api/skills'
import { displayError } from '../api/mcp'

export function SkillRow({ skill, onOpen, stale }: { skill: Skill; onOpen: () => void; stale: boolean }) {
  const client = useQueryClient()
  const toggle = useSkillMutation(skill.id, (enabled: boolean) => skillsAPI.enabled(skill.id, skill.version, enabled))
  const uncertain = toggle.error instanceof SkillError && toggle.error.uncertain
  // A skill has nothing to test, so the switch is operable whenever the list is current.
  return <div className="mcp-row-wrap"><div className="resource-row"><span className="resource-icon"><span className="mcp-monogram">S</span></span><button type="button" className="resource-name" aria-label={skill.name} onClick={onOpen}><span>{skill.name}</span><small>{skillStatus(skill)}</small></button><button type="button" role="switch" aria-checked={skill.enabled} aria-label={`启用 ${skill.name}`} disabled={toggle.isPending || stale || uncertain} className={`switch ${skill.enabled ? 'checked' : ''}`} onClick={() => toggle.mutate(!skill.enabled)}><span /></button></div>{toggle.isPending && <p className="row-help" role="status">正在保存开关…</p>}{toggle.isError && <div className="row-error"><p role="alert">{displayError(toggle.error)}</p>{uncertain && <button type="button" className="text-button" onClick={() => { toggle.reset(); void client.invalidateQueries({ queryKey: skillKeys.all }) }}>刷新技能状态</button>}</div>}</div>
}

export default function SkillDetail({ id, onDeleted }: { id: string; onDeleted: () => void }) {
  const query = useQuery({ queryKey: skillKeys.detail(id), queryFn: () => skillsAPI.get(id), networkMode: 'always', retry: false, refetchOnMount: 'always' })
  // The SKILL.md copy is read only while a detail is open, never with the list.
  const content = useQuery({ queryKey: skillKeys.content(id), queryFn: () => skillsAPI.content(id), networkMode: 'always', retry: false, refetchOnMount: 'always' })
  const [deleting, setDeleting] = useState(false)
  const [notice, setNotice] = useState('')
  const reimport = useSkillMutation(id, (version: number) => skillsAPI.reimport(id, version), 'reimport')
  const removal = useSkillMutation(id, (version: number) => skillsAPI.remove(id, version))
  const skill = query.data
  const uncertain = [reimport.error, removal.error].some(error => error instanceof SkillError && error.uncertain)
  const stale = query.isError || uncertain
  const busy = reimport.isPending || removal.isPending
  const refresh = () => { reimport.reset(); removal.reset(); void query.refetch() }
  if (query.isPending) return <div className="mcp-loading" role="status"><LoaderCircle size={18} className="spin" />正在读取技能…</div>
  if (!skill) return <div className="mcp-load-error"><p role="alert">{displayError(query.error)}</p><button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={14} />重试</button></div>
  async function reimportNow() {
    setNotice('')
    try { await reimport.mutateAsync(skill!.version); setNotice('已从来源目录重新导入，本地副本已更新。') } catch { /* safe error is rendered below */ }
  }
  async function remove() {
    try { await removal.mutateAsync(skill!.version); setDeleting(false); onDeleted() } catch { /* confirmation stays open on failure */ }
  }
  return <>
    {query.isError && <p className="field-error" role="alert">技能刷新失败；显示的是上次读取的数据。{displayError(query.error)}</p>}
    <div className="detail-facts"><div><span>名称</span><strong>{skill.skill_name}</strong></div><div><span>状态</span><strong>{skillStatus(skill)}</strong></div><div><span>来源路径</span><strong>{skill.source_path}</strong></div><div><span>文件数与大小</span><strong>{skill.file_count} 个文件 · {formatBytes(skill.byte_count)}</strong></div><div><span>导入时间</span><strong>{new Date(skill.imported_at).toLocaleString()}</strong></div></div>
    <p className="detail-copy">{skill.description}</p>
    <p className="field-help">启用只影响后续接入导出（P7）是否包含此技能，不会让任何客户端立即加载它；重新导入会用来源目录替换本地副本。</p>
    <div className="mcp-detail-actions"><button type="button" className="button" disabled={busy || stale} onClick={() => { void reimportNow() }}>{reimport.isPending ? <LoaderCircle size={14} className="spin" /> : <RefreshCw size={14} />}{reimport.isPending ? '导入中…' : '重新导入'}</button><button type="button" className="button subtle-danger" disabled={busy} onClick={() => setDeleting(true)}><Trash2 size={14} />删除</button></div>
    {reimport.isError && <p role="alert" className="field-error">{displayError(reimport.error)}</p>}
    {stale && <button type="button" className="button compact" disabled={query.isFetching} onClick={refresh}><RefreshCw size={13} className={query.isFetching ? 'spin' : ''} />刷新技能状态</button>}
    {notice && <p role="status" className="mcp-notice">{notice}</p>}
    <section className="mcp-tools" aria-labelledby="skill-md-title"><div className="tools-heading"><h3 id="skill-md-title">SKILL.md 原文</h3><span>本地副本 · 只读</span></div>
      {content.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />正在读取 SKILL.md…</div> : content.isError ? <div className="mcp-load-error"><p role="alert">{displayError(content.error)}</p><button type="button" className="button compact" disabled={content.isFetching} onClick={() => { void content.refetch() }}><RefreshCw size={13} />重试</button></div> : <pre className="diagnostic-result skill-md" tabIndex={0} aria-labelledby="skill-md-title">{content.data}</pre>}
    </section>
    <Modal open={deleting} onOpenChange={setDeleting} title="删除技能？" description={`确认删除“${skill.name}”的本地副本。不会修改来源目录。`}><p className="form-note">删除后此技能不再随接入导出。</p>{removal.isError && <p role="alert" className="field-error">{displayError(removal.error)}</p>}{uncertain && <button type="button" className="button compact" disabled={query.isFetching} onClick={refresh}>刷新技能状态</button>}<div className="dialog-actions"><button type="button" className="button" onClick={() => setDeleting(false)}>取消</button><button type="button" className="button danger" disabled={busy || stale} onClick={() => { void remove() }}>{removal.isPending && <LoaderCircle size={14} className="spin" />}确认删除</button></div></Modal>
  </>
}
