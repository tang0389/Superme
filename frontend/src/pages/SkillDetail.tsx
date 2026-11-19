import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { LoaderCircle, RefreshCw, Trash2 } from 'lucide-react'
import { Modal, ResourceIcon } from '../components'
import { SkillError, formatBytes, skillKeys, skillStatus, skillsAPI, useSkillMutation, type Skill } from '../api/skills'
import { displayError } from '../api/mcp'

export function SkillRow({ skill, onOpen, stale }: { skill: Skill; onOpen: () => void; stale: boolean }) {
  const client = useQueryClient()
  const toggle = useSkillMutation(skill.id, (enabled: boolean) => skillsAPI.enabled(skill.id, skill.version, enabled))
  const uncertain = toggle.error instanceof SkillError && toggle.error.uncertain
  // A skill has nothing to test, so the switch is operable whenever the list is current.
  return <div className="mcp-row-wrap"><div className="resource-row"><span className="row-disclosure" aria-hidden="true" /><button type="button" className="resource-icon-open" tabIndex={-1} aria-hidden="true" onClick={onOpen}><ResourceIcon name={skill.name} icon={skill.icon} /></button><button type="button" className="resource-name" aria-label={skill.name} onClick={onOpen}><span>{skill.name}</span><small>{skillStatus(skill)}</small></button><button type="button" role="switch" aria-checked={skill.enabled} aria-label={`Enable ${skill.name}`} disabled={toggle.isPending || stale || uncertain} className={`switch ${skill.enabled ? 'checked' : ''}`} onClick={() => toggle.mutate(!skill.enabled)}><span /></button></div>{toggle.isPending && <p className="row-help" role="status">Saving switch…</p>}{toggle.isError && <div className="row-error"><p role="alert">{displayError(toggle.error)}</p>{uncertain && <button type="button" className="text-button" onClick={() => { toggle.reset(); void client.invalidateQueries({ queryKey: skillKeys.all }) }}>Refresh skill state</button>}</div>}</div>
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
  if (query.isPending) return <div className="mcp-loading" role="status"><LoaderCircle size={18} className="spin" />Loading skill…</div>
  if (!skill) return <div className="mcp-load-error"><p role="alert">{displayError(query.error)}</p><button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={14} />Retry</button></div>
  async function reimportNow() {
    setNotice('')
    try { await reimport.mutateAsync(skill!.version); setNotice(skill!.origin ? 'Pulled the latest from GitHub.' : 'Reimported from the source folder.') } catch { /* safe error is rendered below */ }
  }
  async function remove() {
    try { await removal.mutateAsync(skill!.version); setDeleting(false); onDeleted() } catch { /* confirmation stays open on failure */ }
  }
  return <>
    {query.isError && <p className="field-error" role="alert">Skill refresh failed; showing the last loaded data. {displayError(query.error)}</p>}
    <div className="detail-facts"><div><span>Name</span><strong>{skill.skill_name}</strong></div><div><span>Status</span><strong>{skillStatus(skill)}</strong></div><div><span>Source</span><strong>{skill.origin ? `github.com/${skill.origin}` : skill.source_path}</strong></div><div><span>Files and size</span><strong>{skill.file_count} files · {formatBytes(skill.byte_count)}</strong></div><div><span>Imported</span><strong>{new Date(skill.imported_at).toLocaleString()}</strong></div></div>
    <p className="detail-copy">{skill.description}</p>
    <p className="field-help">Enabling only decides whether later client exports include this skill; no client loads it immediately. Reimport reads the source folder again, or pulls the latest from GitHub.</p>
    <div className="mcp-detail-actions"><button type="button" className="button" disabled={busy || stale} onClick={() => { void reimportNow() }}>{reimport.isPending ? <LoaderCircle size={14} className="spin" /> : <RefreshCw size={14} />}{reimport.isPending ? 'Importing…' : 'Reimport'}</button><button type="button" className="button subtle-danger" disabled={busy} onClick={() => setDeleting(true)}><Trash2 size={14} />Delete</button></div>
    {reimport.isError && <p role="alert" className="field-error">{displayError(reimport.error)}</p>}
    {stale && <button type="button" className="button compact" disabled={query.isFetching} onClick={refresh}><RefreshCw size={13} className={query.isFetching ? 'spin' : ''} />Refresh skill state</button>}
    {notice && <p role="status" className="mcp-notice">{notice}</p>}
    <section className="mcp-tools" aria-labelledby="skill-md-title"><div className="tools-heading"><h3 id="skill-md-title">SKILL.md source</h3><span>Local copy · read-only</span></div>
      {content.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading SKILL.md…</div> : content.isError ? <div className="mcp-load-error"><p role="alert">{displayError(content.error)}</p><button type="button" className="button compact" disabled={content.isFetching} onClick={() => { void content.refetch() }}><RefreshCw size={13} />Retry</button></div> : <pre className="diagnostic-result skill-md" tabIndex={0} aria-labelledby="skill-md-title">{content.data}</pre>}
    </section>
    <Modal open={deleting} onOpenChange={setDeleting} title="Delete skill?" description={`This deletes the local copy of "${skill.name}". The source directory is untouched.`}><p className="form-note">After deletion this skill no longer ships with client exports.</p>{removal.isError && <p role="alert" className="field-error">{displayError(removal.error)}</p>}{uncertain && <button type="button" className="button compact" disabled={query.isFetching} onClick={refresh}>Refresh skill state</button>}<div className="dialog-actions"><button type="button" className="button" onClick={() => setDeleting(false)}>Cancel</button><button type="button" className="button danger" disabled={busy || stale} onClick={() => { void remove() }}>{removal.isPending && <LoaderCircle size={14} className="spin" />}Confirm delete</button></div></Modal>
  </>
}
