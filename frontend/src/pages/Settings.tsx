import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Archive, Check, FlaskConical, Laptop, LoaderCircle, Moon, RefreshCw, RotateCcw, Sun, Trash2 } from 'lucide-react'
import { clientsAPI } from '../api/clients'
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

const RESTORE = 'python3 scripts/backend.py run python -m superme --data-dir <data dir> --restore <backup.zip>'

// P9 §4: one ZIP of the irreplaceable data, fetched with the token; restore is a terminal command while Superme is stopped.
function BackupSection() {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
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
  return <section className="settings-section" aria-labelledby="backup-title"><h2 id="backup-title">Backup</h2><p className="setting-description">One ZIP with Memory, MCP, API and Skills configuration, Library folder registrations and settings. It never contains the access token, logs or credential values, which stay in the macOS Keychain.</p>
    <div className="setting-row"><div><h3>Back up now</h3><p>Safe while Superme is running.</p></div><button type="button" className="button" disabled={busy} onClick={() => { void save() }}>{busy ? <LoaderCircle size={15} className="spin" /> : <Archive size={15} />}Back up</button></div>
    {error && <p role="alert" className="field-error">{error}</p>}
    <p className="setting-description">To restore, stop Superme (menu: Stop Backend and Quit), then run in the project folder:</p><pre className="diagnostic-result" tabIndex={0} aria-label="Restore command">{RESTORE}</pre><p className="setting-description">The data it replaces is kept under backups/pre-restore-… in the data directory.</p></section>
}

export default function SettingsPage({ theme, onThemeChange, onReset }: { theme: Theme; onThemeChange: (theme: Theme) => void; onReset: () => void }) {
  return <section className="page settings-page" aria-labelledby="settings-title"><div className="page-heading"><div><h1 id="settings-title">Settings</h1><p>Make it your own.</p></div></div><div className="settings-content"><fieldset className="appearance-fieldset"><legend>Appearance</legend><p className="setting-description">Choose the look that suits the moment.</p><div className="theme-options">{themes.map(({ value, title, icon: Icon }) => <label className={`theme-option ${theme === value ? 'selected' : ''}`} key={value}><input type="radio" name="appearance" value={value} checked={theme === value} onChange={() => onThemeChange(value)} /><Icon size={22} strokeWidth={1.5} /><span>{title}</span>{theme === value && <Check className="theme-check" size={14} />}</label>)}</div></fieldset><CredentialSection /><BackupSection /><section className="settings-section" aria-labelledby="demo-settings-title"><h2 id="demo-settings-title">Sample workspace</h2><div className="setting-row"><div><h3>Reset sample data</h3><p>Restores the Tools samples. Real MCP configuration is unaffected, and so are the Library, Memory, API connections, credentials and Skills.</p></div><button type="button" className="button" onClick={onReset}><RotateCcw size={15} />Reset sample data</button></div><div className="settings-note"><FlaskConical size={16} /><span>Sample changes stay in memory and reset when the page reloads. MCP servers, API connections, credentials, Library folders, Skills and Memory are persisted by the backend, as are the client records on the Clients page.</span></div></section><div className="about-preview"><span className="about-brand">Superme</span><span>Local capability management</span></div></div></section>
}
