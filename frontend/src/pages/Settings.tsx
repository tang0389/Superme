import { useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Archive, Check, Laptop, LoaderCircle, Moon, RefreshCw, RotateCcw, Sun, Trash2, Upload } from 'lucide-react'
import { clientsAPI } from '../api/clients'
import { cacheKeys, formatSize, storageAPI, type CacheKey } from '../api/storage'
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

// P18d: a day's local date, its age, and the restore dialog: daily backups as an Activity-like table, a file as its own row.
const day = (value: string) => { const [y, m, d] = value.split('-').map(Number); return new Date(y, m - 1, d) }
const longDate = (value: string) => day(value).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' })
function age(value: string) {
  const now = new Date()
  const days = Math.round((new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime() - day(value).getTime()) / 86400000)
  return days <= 0 ? 'Today' : days === 1 ? 'Yesterday' : `${days} days ago`
}
type Source = ({ copy: string } | { file: File }) & { label: string }

function RestoreDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const copies = useQuery({ queryKey: ['backup-copies'], queryFn: storageAPI.copies, enabled: open, networkMode: 'always', retry: false, refetchOnMount: 'always' })
  const [file, setFile] = useState<File | null>(null)
  const [asking, setAsking] = useState<Source | null>(null)
  const [state, setState] = useState<'idle' | 'checking' | 'working' | 'staged' | 'lost'>('idle')
  const [error, setError] = useState('')
  const picker = useRef<HTMLInputElement>(null)
  async function run(source: Source) {
    setState('checking'); setError('')
    try {
      const { restarting, back } = await storageAPI.restore('copy' in source ? { copy: source.copy } : { file: source.file })
      if (!restarting) { setState('staged'); return }
      setState('working')
      if (await back()) window.location.reload()
      else setState('lost')
    } catch (failure) { setError(displayError(failure)); setState('idle'); setAsking(null) }
  }
  const close = (next: boolean) => { if (state === 'working' || state === 'checking') return; onOpenChange(next); if (!next) { setFile(null); setAsking(null); setState('idle'); setError('') } }
  const ask = (source: Source) => { setAsking(source); setError('') }
  return <Modal open={open} onOpenChange={close} title="Restore" description="Replaces memory and Library. MCP, API, Skills and Tools stay as they are." className="activity-dialog">
    {state === 'checking' || state === 'working' ? <p className="form-note" role="status"><LoaderCircle size={13} className="spin" /> {state === 'checking' ? 'Checking…' : 'Restarting…'}</p>
      : state === 'staged' ? <p className="form-note" role="status">Applied when Superme next starts.</p>
      : state === 'lost' ? <p className="field-error" role="alert">Superme did not come back. Open it again to finish.</p>
      : <>
        <h3 className="dialog-label">Automatic backups</h3>
        {copies.isPending ? <p className="form-note" role="status">Loading…</p>
          : copies.isError ? <p className="field-error" role="alert">{displayError(copies.error)}</p>
          : copies.data.length ? <div className="activity-frame"><table className="client-activity backup-table" aria-label="Automatic backups">
            <thead><tr><th scope="col">Date</th><th scope="col">Age</th><th scope="col">Size</th><th scope="col"><span className="sr-only">Action</span></th></tr></thead>
            <tbody>{copies.data.map(item => <tr key={item.name}><td>{longDate(item.date)}</td><td className="backup-age">{age(item.date)}</td><td>{formatSize(item.size)}</td>
              <td className="row-action"><button type="button" className="button compact" aria-label={`Restore ${longDate(item.date)}`} onClick={() => ask({ copy: item.name, label: longDate(item.date) })}>Restore</button></td></tr>)}</tbody>
          </table></div>
          : <p className="form-note">No automatic backups yet.</p>}
        <h3 className="dialog-label">From a file</h3>
        <div className="file-restore"><button type="button" className="button compact" onClick={() => picker.current?.click()}>Choose file…</button>
          <span className="file-name">{file ? file.name : 'No file chosen'}</span>
          <input ref={picker} type="file" hidden aria-label="Backup file" onChange={event => { const chosen = event.target.files?.[0]; event.target.value = ''; if (chosen) { setFile(chosen); setAsking(null) } }} />
          <button type="button" className="button compact" disabled={!file} onClick={() => { if (file) ask({ file, label: file.name }) }}><Upload size={13} />Restore from file</button></div>
        {asking && <div className="confirm-bar"><span>Replace memory and Library with {asking.label}?</span><button type="button" className="button compact" onClick={() => setAsking(null)}>Cancel</button><button type="button" className="button compact danger" onClick={() => { void run(asking) }}>Restore</button></div>}
        {error && <p className="field-error" role="alert">{error}</p>}
      </>}
  </Modal>
}

// P18c: like a browser's clear-data dialog; only the checked categories are removed.
const cacheText: Record<CacheKey, [string, string]> = {
  skill_downloads: ['Skill downloads', 'Re-import from GitHub to update those skills.'],
  tool_caches: ['Tool caches', 'Rebuilt on the next run.'],
  old_logs: ['Older logs', 'Client Activity keeps only recent calls.'],
  restore_leftovers: ['Restore leftovers', 'Data replaced by earlier restores. Cannot be recovered.'],
}
function ClearDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const client = useQueryClient()
  const items = useQuery({ queryKey: ['storage'], queryFn: storageAPI.caches, enabled: open, networkMode: 'always', retry: false, refetchOnMount: 'always' })
  const defaults: CacheKey[] = ['skill_downloads', 'tool_caches', 'old_logs']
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

// P18d (user 2026-11-14): one grouped card like macOS System Settings; each row is a name, one short line and its button.
function DataSection() {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [restoring, setRestoring] = useState(false)
  const [clearing, setClearing] = useState(false)
  async function save() {
    setBusy(true); setError('')
    try {
      const { blob, filename } = await clientsAPI.backup()
      const url = URL.createObjectURL(blob)
      const anchor = Object.assign(document.createElement('a'), { href: url, download: filename })
      document.body.append(anchor); anchor.click(); anchor.remove()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (failure) { setError(displayError(failure)) }
    setBusy(false)
  }
  return <section className="settings-section" aria-labelledby="backup-title"><h2 id="backup-title">Data</h2>
    <div className="settings-group">
      <div className="group-row"><div><h3>Back up</h3><p>Memory and Library only. MCP, API, Skills and Tools are listed in the backup, not restored.</p></div><button type="button" className="button compact" disabled={busy} onClick={() => { void save() }}>{busy ? <LoaderCircle size={13} className="spin" /> : <Archive size={13} />}Back up</button></div>
      <div className="group-row"><div><h3>Restore</h3><p>From a daily backup (the last 7 are kept) or a backup file.</p></div><button type="button" className="button compact" onClick={() => setRestoring(true)}><RotateCcw size={13} />Restore…</button></div>
      <div className="group-row"><div><h3>Cache</h3><p>Downloads, temporary files and older logs. Sizes are shown before clearing.</p></div><button type="button" className="button compact" onClick={() => setClearing(true)}><Trash2 size={13} />Clear cache…</button></div>
    </div>
    {error && <p role="alert" className="field-error">{error}</p>}
    <RestoreDialog open={restoring} onOpenChange={setRestoring} />
    <ClearDialog open={clearing} onOpenChange={setClearing} />
  </section>
}

export default function SettingsPage({ theme, onThemeChange }: { theme: Theme; onThemeChange: (theme: Theme) => void }) {
  return <section className="page settings-page" aria-labelledby="settings-title"><div className="page-heading"><div><h1 id="settings-title">Settings</h1><p>Make it your own.</p></div></div><div className="settings-content"><fieldset className="appearance-fieldset"><legend>Appearance</legend><p className="setting-description">Choose the look that suits the moment.</p><div className="theme-options">{themes.map(({ value, title, icon: Icon }) => <label className={`theme-option ${theme === value ? 'selected' : ''}`} key={value}><input type="radio" name="appearance" value={value} checked={theme === value} onChange={() => onThemeChange(value)} /><Icon size={22} strokeWidth={1.5} /><span>{title}</span>{theme === value && <Check className="theme-check" size={14} />}</label>)}</div></fieldset><CredentialSection /><DataSection /><div className="about-preview"><span className="about-brand">Superme</span><span>Local capability management</span></div></div></section>
}
