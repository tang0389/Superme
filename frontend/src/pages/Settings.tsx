import { useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Archive, Check, Laptop, LoaderCircle, Moon, RefreshCw, RotateCcw, Sun, Trash2, Upload } from 'lucide-react'
import { clientsAPI } from '../api/clients'
import { cacheKeys, dataModules, formatSize, moduleKeys, storageAPI, type CacheKey, type ModuleCount, type ModuleKey, type RestoredItem } from '../api/storage'
import { Modal } from '../components'
import { APIError, credentialKeys, credentialsAPI, useCredentials, type Credential } from '../api/api'
import { displayError } from '../api/mcp'

export type Theme = 'system' | 'light' | 'dark'
const themes = [{ value: 'system' as const, title: 'System', icon: Laptop }, { value: 'light' as const, title: 'Light', icon: Sun }, { value: 'dark' as const, title: 'Dark', icon: Moon }]

function CredentialSection() {
  const client = useQueryClient()
  const credentials = useCredentials()
  const [confirmId, setConfirmId] = useState<string | null>(null)
  const [inUse, setInUse] = useState<string[]>([])
  const removal = useMutation({ mutationFn: (id: string) => credentialsAPI.remove(id), networkMode: 'always', retry: false,
    onSuccess: (_, id) => client.setQueryData<Credential[]>(credentialKeys.all, old => old?.filter(item => item.id !== id)),
    onError: (error, id) => { if (error instanceof APIError && error.status === 409) setInUse(previous => [...previous, id]) },
    onSettled: async () => { setConfirmId(null); await client.invalidateQueries({ queryKey: credentialKeys.all }) } })
  return <section className="settings-section" aria-labelledby="credentials-title"><h2 id="credentials-title">Credentials</h2><p className="setting-description">Secrets live in the system keychain and only names are shown here; a credential referenced by an API connection cannot be deleted.</p>
    {credentials.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading credentials…</div> : credentials.isError ? <div className="mcp-load-error"><p role="alert">{displayError(credentials.error)}</p><button type="button" className="button compact" disabled={credentials.isFetching} onClick={() => { void credentials.refetch() }}><RefreshCw size={13} />Retry</button></div> : credentials.data.length ? credentials.data.map(item => {
      const used = inUse.includes(item.id)
      return <div className="setting-row credential-row" key={item.id}><div><h3>{item.name}</h3><p>Created {new Date(item.created_at).toLocaleString()}</p>{used && <p id={`credential-in-use-${item.id}`} className="field-error" role="alert">This credential is referenced by an API connection and cannot be deleted; edit or delete that connection first.</p>}{removal.isError && removal.variables === item.id && !used && <p className="field-error" role="alert">{displayError(removal.error)}</p>}</div>{confirmId === item.id ? <div className="editor-actions"><button type="button" className="button compact" disabled={removal.isPending} onClick={() => setConfirmId(null)}>Cancel</button><button type="button" className="button compact danger" disabled={removal.isPending} onClick={() => removal.mutate(item.id)}>{removal.isPending && <LoaderCircle size={13} className="spin" />}Confirm delete</button></div> : <button type="button" className="button compact" aria-label={`Delete credential ${item.name}`} aria-describedby={used ? `credential-in-use-${item.id}` : undefined} disabled={used || removal.isPending} onClick={() => { removal.reset(); setConfirmId(item.id) }}><Trash2 size={13} />Delete</button>}</div>
    }) : <p className="setting-description">No credentials yet. You can create one when adding an API connection.</p>}
  </section>
}

// A day's local date, its age, and the restore dialog: daily backups as an Activity-like table, a file as its own row.
const day = (value: string) => { const [y, m, d] = value.split('-').map(Number); return new Date(y, m - 1, d) }
const longDate = (value: string) => day(value).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' })
function age(value: string) {
  const now = new Date()
  const days = Math.round((new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime() - day(value).getTime()) / 86400000)
  return days <= 0 ? 'Today' : days === 1 ? 'Yesterday' : `${days} days ago`
}
type Source = ({ copy: string } | { file: File }) & { label: string }

// One row per module, checked by default, with All on top; only Restore says what each row will do.
const moduleText: Record<ModuleKey, string> = { memory: 'Memory', library: 'Library folders', graph: 'Graph', wiki: 'Wiki', mcp: 'MCP servers', api: 'API connections', tools: 'Tools', skills: 'Skills' }
function ModuleChoices({ counts, chosen, onChange, hint, column }: { counts: ModuleCount[]; chosen: ModuleKey[]; onChange: (next: ModuleKey[]) => void; hint?: (key: ModuleKey) => string; column?: string }) {
  const all = counts.every(({ key }) => chosen.includes(key))
  return <div className="activity-frame choice-list">
    <label className="choice-row choice-all"><input type="checkbox" checked={all} onChange={() => onChange(all ? [] : counts.map(({ key }) => key))} /><span><strong>All</strong></span>{column && <span className="choice-size">{column}</span>}</label>
    {counts.map(({ key, count }) => <label className="choice-row" key={key}>
      <input type="checkbox" checked={chosen.includes(key)} onChange={event => onChange(event.target.checked ? moduleKeys.filter(item => item === key || chosen.includes(item)) : chosen.filter(item => item !== key))} />
      <span><strong>{moduleText[key]}</strong>{hint && <small>{hint(key)}</small>}</span><span className="choice-size">{count}</span></label>)}</div>
}
const outcome = (item: RestoredItem) => item.result === 'added' ? (item.needs?.length ? `Added · fill in ${item.needs.join(', ')}` : 'Added')
  : item.result === 'exists' ? 'Skipped · same name exists'
  : item.result === 'credential_missing' ? `Skipped · add credential ${(item.needs ?? []).join(', ')}, then restore again`
  : `Skipped · ${item.reason ?? 'refused'}`

function BackupDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const counts = useQuery({ queryKey: ['backup-modules'], queryFn: storageAPI.modules, enabled: open, networkMode: 'always', retry: false, refetchOnMount: 'always' })
  const [chosen, setChosen] = useState<ModuleKey[]>([...moduleKeys])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function save() {
    setBusy(true); setError('')
    try {
      const { blob, filename } = await clientsAPI.backup(chosen)
      const url = URL.createObjectURL(blob)
      const anchor = Object.assign(document.createElement('a'), { href: url, download: filename })
      document.body.append(anchor); anchor.click(); anchor.remove()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
      onOpenChange(false)
    } catch (failure) { setError(displayError(failure)) }
    setBusy(false)
  }
  const close = (next: boolean) => { if (busy) return; onOpenChange(next); if (!next) { setChosen([...moduleKeys]); setError('') } }
  return <Modal open={open} onOpenChange={close} title="Back up" description="Keychain values are never included." className="activity-dialog">
    {counts.isPending ? <p className="form-note" role="status">Loading…</p>
      : counts.isError ? <p className="field-error" role="alert">{displayError(counts.error)}</p>
      : <ModuleChoices counts={counts.data} chosen={chosen} onChange={setChosen} />}
    {error && <p className="field-error" role="alert">{error}</p>}
    <div className="dialog-actions"><button type="button" className="button compact" disabled={!chosen.length || busy || !counts.isSuccess} onClick={() => { void save() }}>{busy ? <LoaderCircle size={13} className="spin" /> : <Archive size={13} />}Download</button></div>
  </Modal>
}

function RestoreDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const copies = useQuery({ queryKey: ['backup-copies'], queryFn: storageAPI.copies, enabled: open, networkMode: 'always', retry: false, refetchOnMount: 'always' })
  const now = useQuery({ queryKey: ['backup-modules'], queryFn: storageAPI.modules, enabled: open, networkMode: 'always', retry: false, refetchOnMount: 'always' })
  const hint = (key: ModuleKey) => {
    if (!dataModules.includes(key)) return 'Adds what is missing; same names are skipped'
    const count = now.data?.find(item => item.key === key)?.count
    const unit = { memory: 'memories', library: 'folders', graph: 'nodes', wiki: 'pages' }[key as 'memory' | 'library' | 'graph' | 'wiki']
    return count === undefined ? 'Replaces what is here now' : `Replaces the ${count} ${unit} here now`
  }
  const [file, setFile] = useState<File | null>(null)
  const [asking, setAsking] = useState<(Source & { token: string; counts: ModuleCount[] }) | null>(null)
  const [chosen, setChosen] = useState<ModuleKey[]>([])
  const [state, setState] = useState<'idle' | 'checking' | 'working' | 'restarting' | 'staged' | 'lost' | 'failed' | 'done'>('idle')
  const [restored, setRestored] = useState<RestoredItem[]>([])
  const [error, setError] = useState('')
  const picker = useRef<HTMLInputElement>(null)
  async function ask(source: Source) {
    setState('checking'); setError('')
    try {
      const { file: token, modules } = await storageAPI.check('copy' in source ? { copy: source.copy } : { file: source.file })
      setAsking({ ...source, token, counts: modules }); setChosen(modules.map(item => item.key)); setState('idle')
    } catch (failure) { setError(displayError(failure)); setState('idle'); setAsking(null) }
  }
  async function run() {
    if (!asking) return
    setState('working'); setError('')
    try {
      const { restarting, resources, back } = await storageAPI.restoreModules(asking.token, chosen)
      setRestored(resources)
      if (!chosen.some(key => dataModules.includes(key))) { setState('done'); return }
      if (!restarting) { setState('staged'); return }
      setState('restarting')
      if (!await back()) setState('lost')
      else if (!await storageAPI.restored()) setState('failed')
      else setState('done')
    } catch (failure) { setError(displayError(failure)); setState('idle') }
  }
  const close = (next: boolean) => { if (state === 'working' || state === 'checking' || state === 'restarting') return; if (!next && (state === 'done' || state === 'failed')) { window.location.reload(); return } onOpenChange(next); if (!next) { setFile(null); setAsking(null); setState('idle'); setError(''); setRestored([]) } }
  const report = restored.length ? <div className="activity-frame"><table className="client-activity" aria-label="Restored resources"><tbody>
    {restored.map((item, index) => <tr key={`${item.module}:${item.name}:${index}`}><td>{moduleText[item.module] ?? item.module}</td><td>{item.name}</td><td>{outcome(item)}</td></tr>)}</tbody></table></div> : null
  return <Modal open={open} onOpenChange={close} title="Restore" description="Before anything is replaced, the current data is kept aside." className="activity-dialog">
    {state === 'checking' || state === 'working' || state === 'restarting' ? <>{state === 'restarting' && report}<p className="form-note" role="status"><LoaderCircle size={13} className="spin" /> {state === 'checking' ? 'Checking…' : state === 'working' ? 'Restoring…' : 'Restarting…'}</p></>
      : state === 'staged' ? <>{report}<p className="form-note" role="status">Data is applied when Superme next starts.</p></>
      : state === 'lost' ? <>{report}<p className="field-error" role="alert">Superme did not come back. Open it again to finish.</p></>
      : state === 'failed' ? <>{report}<p className="field-error" role="alert">Restore failed. Your current data was kept.</p></>
      : state === 'done' ? <>{report}<div className="dialog-actions"><span className="form-note" role="status">Restored.</span><button type="button" className="button compact" onClick={() => window.location.reload()}>Done</button></div></>
      : asking ? <>
        <h3 className="dialog-label">Restore from {asking.label}</h3>
        <ModuleChoices counts={asking.counts} chosen={chosen} onChange={setChosen} hint={hint} column="In backup" />
        <div className="dialog-actions"><button type="button" className="button compact" onClick={() => setAsking(null)}>Cancel</button><button type="button" className="button compact danger" disabled={!chosen.length} onClick={() => { void run() }}>Restore</button></div>
      </>
      : <>
        <h3 className="dialog-label">Automatic backups</h3>
        {copies.isPending ? <p className="form-note" role="status">Loading…</p>
          : copies.isError ? <p className="field-error" role="alert">{displayError(copies.error)}</p>
          : copies.data.length ? <div className="activity-frame"><table className="client-activity backup-table" aria-label="Automatic backups">
            <thead><tr><th scope="col">Date</th><th scope="col">Age</th><th scope="col">Size</th><th scope="col"><span className="sr-only">Action</span></th></tr></thead>
            <tbody>{copies.data.map(item => <tr key={item.name}><td>{longDate(item.date)}</td><td className="backup-age">{age(item.date)}</td><td>{formatSize(item.size)}</td>
              <td className="row-action"><button type="button" className="button compact" aria-label={`Restore ${longDate(item.date)}`} onClick={() => { void ask({ copy: item.name, label: longDate(item.date) }) }}>Restore</button></td></tr>)}</tbody>
          </table></div>
          : <p className="form-note">No automatic backups yet.</p>}
        <h3 className="dialog-label">From a file</h3>
        <div className="file-restore"><button type="button" className="button compact" onClick={() => picker.current?.click()}>Choose file…</button>
          <span className="file-name">{file ? file.name : 'No file chosen'}</span>
          <input ref={picker} type="file" hidden aria-label="Backup file" onChange={event => { const picked = event.target.files?.[0]; event.target.value = ''; if (picked) { setFile(picked); setAsking(null) } }} />
          <button type="button" className="button compact" disabled={!file} onClick={() => { if (file) void ask({ file, label: file.name }) }}><Upload size={13} />Restore from file</button></div>
      </>}
    {error && <p className="field-error" role="alert">{error}</p>}
  </Modal>
}

// Like a browser's clear-data dialog; only the checked categories are removed.
const cacheText: Record<CacheKey, [string, string]> = {
  skill_downloads: ['Skill downloads', 'Re-import from GitHub to update those skills.'],
  tool_caches: ['Tool caches', 'Rebuilt on the next run.'],
  old_logs: ['Older logs', 'Client Activity keeps only recent calls.'],
  cached_images: ['Cached images', 'Downloaded again when shown.'],
}
function ClearDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const client = useQueryClient()
  const items = useQuery({ queryKey: ['storage'], queryFn: storageAPI.caches, enabled: open, networkMode: 'always', retry: false, refetchOnMount: 'always' })
  const defaults: CacheKey[] = ['skill_downloads', 'tool_caches', 'old_logs', 'cached_images']
  const [chosen, setChosen] = useState<CacheKey[]>(defaults)
  const clearing = useMutation({ mutationFn: () => storageAPI.clear(chosen), networkMode: 'always', retry: false, onSuccess: data => client.setQueryData(['storage'], data) })
  const close = (next: boolean) => { onOpenChange(next); if (!next) { clearing.reset(); setChosen(defaults) } }
  return <Modal open={open} onOpenChange={close} title="Clear cache" description="Only the checked items are removed." className="activity-dialog">
    {items.isPending ? <p className="form-note" role="status">Loading…</p>
      : items.isError ? <p className="field-error" role="alert">{displayError(items.error)}</p>
      : <div className="activity-frame choice-list">{cacheKeys.map(key => <label className="choice-row" key={key}><input type="checkbox" checked={chosen.includes(key)} onChange={event => { clearing.reset(); setChosen(previous => event.target.checked ? [...previous, key] : previous.filter(item => item !== key)) }} /><span><strong>{cacheText[key][0]}</strong><small>{cacheText[key][1]}</small></span><span className="choice-size">{formatSize(items.data.find(item => item.key === key)?.size ?? 0)}</span></label>)}</div>}
    {clearing.isError && <p className="field-error" role="alert">{displayError(clearing.error)}</p>}
    <div className="dialog-actions">{clearing.isSuccess && <span className="form-note" role="status">Cleared.</span>}<button type="button" className="button compact danger" disabled={!chosen.length || clearing.isPending || !items.isSuccess} onClick={() => clearing.mutate()}>{clearing.isPending ? <LoaderCircle size={13} className="spin" /> : <Trash2 size={13} />}Clear</button></div>
  </Modal>
}

// One grouped card like macOS System Settings; each row is a name, one short line and its button.
function DataSection() {
  const [backingUp, setBackingUp] = useState(false)
  const [restoring, setRestoring] = useState(false)
  const [clearing, setClearing] = useState(false)
  return <section className="settings-section" aria-labelledby="backup-title"><h2 id="backup-title">Data</h2>
    <div className="settings-group">
      <div className="group-row"><div><h3>Back up</h3><p>Choose modules: memory, Library, graph, wiki, MCP, API, Tools, Skills. Keychain values stay out.</p></div><button type="button" className="button compact" onClick={() => setBackingUp(true)}><Archive size={13} />Back up…</button></div>
      <div className="group-row"><div><h3>Restore</h3><p>From a daily backup (the last 7 are kept) or a backup file.</p></div><button type="button" className="button compact" onClick={() => setRestoring(true)}><RotateCcw size={13} />Restore…</button></div>
      <div className="group-row"><div><h3>Cache</h3><p>Downloads, temporary files and older logs. Sizes are shown before clearing.</p></div><button type="button" className="button compact" onClick={() => setClearing(true)}><Trash2 size={13} />Clear cache…</button></div>
    </div>
    <BackupDialog open={backingUp} onOpenChange={setBackingUp} />
    <RestoreDialog open={restoring} onOpenChange={setRestoring} />
    <ClearDialog open={clearing} onOpenChange={setClearing} />
  </section>
}

export default function SettingsPage({ theme, onThemeChange }: { theme: Theme; onThemeChange: (theme: Theme) => void }) {
  return <section className="page settings-page" aria-labelledby="settings-title"><div className="page-heading"><div><h1 id="settings-title">Settings</h1><p>Make it your own.</p></div></div><div className="settings-content"><fieldset className="appearance-fieldset"><legend>Appearance</legend><p className="setting-description">Choose the look that suits the moment.</p><div className="theme-options">{themes.map(({ value, title, icon: Icon }) => <label className={`theme-option ${theme === value ? 'selected' : ''}`} key={value}><input type="radio" name="appearance" value={value} checked={theme === value} onChange={() => onThemeChange(value)} /><Icon size={22} strokeWidth={1.5} /><span>{title}</span>{theme === value && <Check className="theme-check" size={14} />}</label>)}</div></fieldset><CredentialSection /><DataSection /><div className="about-preview"><span className="about-brand">Superme</span><span>Local capability management</span></div></div></section>
}
