import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, Copy, Download, History, LoaderCircle, MoreHorizontal, Plug, RefreshCw, Sparkles, Trash2, type LucideIcon } from 'lucide-react'
import { ApprovalButtons } from '../ClientApproval'
import { EmptyState, Modal } from '../components'
import { ClientError, clientKeys, clientsAPI, exportFiles, exportKinds, useClientMutation, useClients, useOnboarding, type Client, type ExportFile, type ExportKind, type Onboarding } from '../api/clients'
import { displayError } from '../api/mcp'
import claudeLogo from '../assets/clients/claude.svg'
import claudeCodeLogo from '../assets/clients/claude-code.svg'
import codexLogo from '../assets/clients/codex.svg'
import mcpLogo from '../assets/clients/mcp.svg'
import openaiLogo from '../assets/clients/openai.svg'

// Every export is a download or a snippet plus 2–4 steps; the software never writes a client's configuration.
// one card per client (logo, name, one action); the steps and the copied text sit behind "How to install".
// A card whose client (matched by its self-reported name) has connected shows "Connected" in place of its button, which
// moves into "How to install" for a reinstall; every download and copy gets an access token of its own; installation
// itself is never detected. ChatGPT, the Codex CLI and the IDE extension report the same name, so both OpenAI cards follow it.
type Mark = { logo?: string; icon?: LucideIcon; client?: string }
const downloads: Array<Mark & { name: string; title: string; label: string; file: ExportFile; steps: string[] }> = [
  { name: 'Claude Desktop', title: 'Claude Desktop extension', logo: claudeLogo, client: 'claude-ai', label: '.mcpb', file: 'mcpb', steps: ['Download the .mcpb file', 'Double-click the .mcpb and confirm the installation in Claude Desktop', 'Requires Node 18+ (bundled with Claude Desktop)'] },
  { name: 'ChatGPT', title: 'ChatGPT local plugin', logo: openaiLogo, client: 'codex-mcp-client', label: 'zip', file: 'chatgpt', steps: ['Download the zip', 'Before unzipping: if ~/.agents/plugins/marketplace.json already lists other plugins, add -x .agents/plugins/marketplace.json to the command below and merge the plugins entry by hand; when updating an earlier export, first run rm -rf ~/.codex/plugins/superme/skills and rm -rf ~/.codex/plugins/cache/superme-local/superme/*/skills, and delete Superme skills you copied into ~/.codex/skills/','Run unzip -o superme-chatgpt-plugin.zip -d ~ in the download folder', 'Skills (one-time): run the Codex skills link command under Codex below', 'Restart the ChatGPT desktop app and install it from the local marketplace. Skills appear as superme:<name> and follow changes in Superme; the list of names updates when you quit and reopen the app','The Codex CLI and IDE extension share this setup and see Superme too', 'Requires Node 18+ on this machine'] },
]
const skills: (typeof downloads)[number] = { name: 'Skills', title: 'Skills', icon: Sparkles, label: 'zip', file: 'skills', steps: ['For clients that cannot read Superme\'s skills folder on this machine (for example claude.ai): download the zip and upload each directory the way that client asks', 'Claude Code, Codex and the ChatGPT desktop app do not need it: they read the skills folder directly'] }
type Extra = { title: string; text: string; step: string; kind?: ExportKind }
const snippets = (guide: Onboarding): Array<Mark & { name: string; action: string; text: string; kind: ExportKind; steps: string[]; extras?: Extra[] }> => [
  // one install item per client, through the client's own documented entry point; Superme never writes client files.
  { name: 'Claude Code', logo: claudeCodeLogo, client: 'claude-code', action: 'Copy install command', text: guide.snippets.claude_code_command, kind: 'claude-code', steps: ['Paste the command into a terminal and run it; Claude Code adds the server itself', 'Run claude mcp list to check that superme is connected'],
    extras: [{ title: 'Claude Code project file', text: guide.snippets.claude_code_mcp_json, kind: 'claude-code-project', step: 'Alternative to the command: save as .mcp.json at the project root (keeps the token out of shell history; do not commit the file)' },
      // a local marketplace that Claude Code loads in place from the skills folder Superme keeps current
      { title: 'Claude Code skills', text: guide.snippets.claude_code_skills_commands, step: 'Skills (one-time): run these two commands. Skills appear as superme:<name>; changes in Superme apply in a new session or after /reload-plugins. Delete Superme skills you copied into ~/.claude/skills/ earlier (both would load). After moving the data directory, run claude plugin marketplace remove superme-local before these commands' }] },
  { name: 'Codex', logo: codexLogo, client: 'codex-mcp-client', action: 'Copy config snippet', text: guide.snippets.codex_toml, kind: 'codex', steps: ['Skip this if the ChatGPT plugin is installed; adding both lists superme twice', 'Paste into ~/.codex/config.toml (the Codex CLI cannot add a server with a token header from the command line)', 'Run codex mcp list to check that superme is listed'],
    extras: [{ title: 'Codex skills link', text: guide.snippets.codex_skills_command, step: 'Skills (one-time): run this once, for the ChatGPT plugin too (move a real folder at ~/.agents/skills/superme away first)' }] },
  { name: 'Any MCP client', logo: mcpLogo, action: 'Copy connection details', text: guide.snippets.generic_http, kind: 'generic', steps: ['For any other client that connects to a Streamable HTTP MCP server with a custom header: enter these values where its documentation says', 'Clients that only start local command (stdio) servers need a package such as the Claude Desktop extension above'] },
]
const Steps = ({ steps }: { steps: string[] }) => <ol className="export-steps">{steps.map(step => <li key={step}>{step}</li>)}</ol>

type Seen = { seen?: Client }
function Card({ name, logo, icon: Icon, seen, action, open, onOpen, children }: Mark & Seen & { name: string; action: ReactNode; open: boolean; onOpen: (open: boolean) => void; children: ReactNode }) {
  return <div className="install-card">
    <div className="install-head"><span className="install-logo">{logo ? <img src={logo} alt="" /> : Icon && <Icon size={19} strokeWidth={1.6} />}</span><h3>{name}</h3>
      {seen ? <span className="install-status" title={`${seen.name} · last connected ${new Date(seen.last_seen).toLocaleString()}`}><span className="health-dot connected" />Connected</span> : action}</div>
    <details className="install-details" open={open} onToggle={event => onOpen(event.currentTarget.open)}><summary>How to install</summary>{children}
      {seen && <div className="install-again"><p className="export-steps">Already connected. Install again only to update it; Superme then asks you to allow it again.</p>{action}</div>}</details>
  </div>
}

// the archive travels with the token, so the button fetches it and hands the browser a Blob under the fixed filename.
function Archive({ name, title, logo, icon, label, file, steps, seen }: (typeof downloads)[number] & Seen) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [open, setOpen] = useState(false)
  async function save() {
    setBusy(true); setError('')
    try {
      const url = URL.createObjectURL(await clientsAPI.download(file))
      const anchor = Object.assign(document.createElement('a'), { href: url, download: exportFiles[file].filename })
      document.body.append(anchor); anchor.click(); anchor.remove()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (failure) { setError(displayError(failure)) }
    setBusy(false)
  }
  const button = <button type="button" className="button compact" aria-label={`Download ${title} (${label})`} disabled={busy} onClick={() => { void save() }}>{busy ? <LoaderCircle size={13} className="spin" /> : <Download size={13} />}Download {label}</button>
  return <Card name={name} logo={logo} icon={icon} seen={seen} action={button} open={open} onOpen={setOpen}>{error && <p className="field-error" role="alert">{error}</p>}<Steps steps={steps} /></Card>
}

/** Copies the text; without a clipboard it opens the card and selects the shown text so ⌘C works. An export (`kind`) is
 * fetched on the click with a new access token in it; until then the card shows a placeholder. */
function useCopy(shownText: string, reveal: () => void, kind?: ExportKind) {
  const block = useRef<HTMLPreElement>(null)
  const [state, setState] = useState<'' | 'busy' | 'copied' | 'selected'>('')
  const [own, setOwn] = useState<string>()
  const [error, setError] = useState('')
  const text = own ?? shownText
  useEffect(() => {
    if (state !== 'selected' || !block.current) return
    const range = document.createRange(); range.selectNodeContents(block.current)
    const selection = window.getSelection(); selection?.removeAllRanges(); selection?.addRange(range)
  }, [state])
  async function copy() {
    setError(''); setState('busy')
    const ready = kind ? clientsAPI.export(kind) : Promise.resolve(text)
    // WebKit allows a clipboard write only during the click itself, so it gets the text as a promise.
    const early = kind && typeof ClipboardItem !== 'undefined' && navigator.clipboard?.write
      ? navigator.clipboard.write([new ClipboardItem({ 'text/plain': ready.then(value => new Blob([value], { type: 'text/plain' })) })]).then(() => true, () => false) : Promise.resolve(false)
    let value: string
    try { value = await ready } catch (failure) { await early; setError(displayError(failure)); reveal(); setState(''); return }
    if (kind) setOwn(value)
    if (await early) { setState('copied'); return }
    try { await navigator.clipboard.writeText(value); setState('copied'); return } catch { /* no clipboard API or permission */ }
    reveal(); setState('selected')
  }
  const button = (action: string, label: string) => <button type="button" className="button compact" aria-label={`${action} for ${label}`} disabled={state === 'busy'} onClick={() => { void copy() }}>{state === 'copied' ? <Check size={13} /> : <Copy size={13} />}{state === 'copied' ? 'Copied' : action}</button>
  const shown = (label: string) => <><pre ref={block} className="diagnostic-result" tabIndex={0} aria-label={label}>{text}</pre>{error && <p className="field-error" role="alert">{error}</p>}{state === 'selected' && <p className="field-help" role="status">Clipboard unavailable; the text is selected, press ⌘C to copy.</p>}</>
  return { button, shown }
}

function ExtraBlock({ title, text, step, kind, reveal }: Extra & { reveal: () => void }) {
  const copy = useCopy(text, reveal, kind)
  return <div className="install-alternative"><div className="tools-heading"><p className="export-steps">{step}</p>{copy.button('Copy', title)}</div>{copy.shown(title)}</div>
}

function Snippet({ name, logo, action, text, kind, steps, extras = [], seen }: ReturnType<typeof snippets>[number] & Seen) {
  const [open, setOpen] = useState(false)
  const main = useCopy(text, () => setOpen(true), kind)
  return <Card name={name} logo={logo} seen={seen} action={main.button(action, name)} open={open} onOpen={setOpen}>
    <Steps steps={steps} />{main.shown(name)}
    {extras.map(extra => <ExtraBlock key={extra.title} {...extra} reveal={() => setOpen(true)} />)}
  </Card>
}

const outcome = { ok: 'Succeeded', error: 'Failed', refused: 'Refused', unavailable: 'Not checked' } as const
const duration = (ms: number | null) => ms === null ? '' : ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`

// The client's newest calls through /mcp, one row each, newest first.
function Activity({ id, name }: { id: string; name: string }) {
  // its own key, so list invalidations do not rescan the log; reopening Activity remounts and refetches
  const query = useQuery({ queryKey: ['client-activity', id], queryFn: () => clientsAPI.activity(id), networkMode: 'always', retry: false, refetchOnMount: 'always' })
  if (query.isPending) return <p className="form-note" role="status">Loading activity…</p>
  if (query.isError) return <p className="field-error" role="alert">{displayError(query.error)}</p>
  if (!query.data.length) return <p className="form-note">No calls recorded yet.</p>
  // A framed, scrolling table inside the dialog, one row per call
  return <div className="activity-frame"><table className="client-activity" aria-label={`Activity of ${name}`}>
    <thead><tr><th scope="col">Time</th><th scope="col">Tool</th><th scope="col">Status</th><th scope="col">Duration</th></tr></thead>
    <tbody>{query.data.map((call, index) => <tr key={index}><td><time dateTime={call.time}>{new Date(call.time).toLocaleString()}</time></td><td><code>{call.tool ?? '—'}</code></td><td className={`activity-${call.status}`}>{outcome[call.status]}</td><td>{duration(call.duration_ms)}</td></tr>)}</tbody>
  </table></div>
}

function ClientRow({ client }: { client: Client }) {
  const queryClient = useQueryClient()
  const [confirming, setConfirming] = useState(false)
  const [menu, setMenu] = useState(false)
  const [showing, setShowing] = useState(false)
  const menuRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  useEffect(() => {  // the menu closes on Escape (focus back to its button) and on a click elsewhere
    if (!menu) return
    menuRef.current?.querySelector<HTMLButtonElement>('[role="menuitem"]')?.focus()
    const key = (event: KeyboardEvent) => { if (event.key === 'Escape') { setMenu(false); triggerRef.current?.focus() } }
    const click = (event: MouseEvent) => { if (!menuRef.current?.contains(event.target as Node)) setMenu(false) }
    document.addEventListener('keydown', key)
    document.addEventListener('mousedown', click)
    return () => { document.removeEventListener('keydown', key); document.removeEventListener('mousedown', click) }
  }, [menu])
  const toggle = useClientMutation(client.id, (enabled: boolean) => clientsAPI.enabled(client.id, enabled))
  const removal = useClientMutation(client.id, () => clientsAPI.remove(client.id), 'forget')
  const error = toggle.error ?? removal.error
  const uncertain = error instanceof ClientError && error.uncertain
  const busy = toggle.isPending || removal.isPending
  return <div className="mcp-row-wrap"><div className="client-row">
    <span className="client-icon"><Plug size={21} strokeWidth={1.5} /></span>
    <div className="client-name"><h3>{client.name}</h3><p>{client.pending && 'Waiting for approval · '}{client.version ?? 'Unknown version'} · Last connected {new Date(client.last_seen).toLocaleString()} · Calls: {client.calls}</p><p>{client.export ? `Set up with: ${exportKinds[client.export]}` : 'Needs a new setup: Superme now gives each client its own access token. Install it again below.'}</p></div>
    <span className="client-presence" title="Online: a request in the last 30 minutes and the session is still open"><span className={`health-dot ${client.online ? 'connected' : 'offline'}`} />{client.online ? 'Online' : 'Offline'}</span>
    {client.pending ? <ApprovalButtons client={client} /> : <button type="button" role="switch" aria-checked={client.enabled} aria-label={`Enable ${client.name}`} disabled={busy || uncertain} className={`switch ${client.enabled ? 'checked' : ''}`} onClick={() => toggle.mutate(!client.enabled)}><span /></button>}
    {/* Delete (named Forget until 2026-11-16) lives in the row's "More" menu, away from the switch */}
    <div className="row-menu" ref={menuRef}><button type="button" ref={triggerRef} className="icon-button" aria-label={`More actions for ${client.name}`} aria-haspopup="menu" aria-expanded={menu} onClick={() => setMenu(!menu)}><MoreHorizontal size={17} /></button>
      {menu && <div className="row-menu-items" role="menu"><button type="button" role="menuitem" onClick={() => { setMenu(false); setShowing(true) }}><History size={14} />Activity</button><button type="button" role="menuitem" className="danger" disabled={busy} onClick={() => { setMenu(false); removal.reset(); setConfirming(true) }}><Trash2 size={14} />Delete</button></div>}</div>
  </div>
  {/* The confirmation follows the Memory page: a dialog naming the client */}
  <Modal open={confirming} onOpenChange={value => { if (!busy) setConfirming(value) }} title="Delete this client?" description={`"${client.name}" will be deleted: only this record and its call count are removed, and when the client connects again Superme asks you first.`}>
    {removal.isError && <p role="alert" className="field-error">{displayError(removal.error)}</p>}
    <div className="dialog-actions"><button type="button" className="button" disabled={busy} onClick={() => setConfirming(false)}>Cancel</button><button type="button" className="button danger" aria-label={`Confirm delete ${client.name}`} disabled={busy || uncertain} onClick={() => removal.mutate()}>{removal.isPending ? <LoaderCircle size={15} className="spin" /> : <Trash2 size={15} />}Confirm delete</button></div></Modal>
  <Modal open={showing} onOpenChange={setShowing} title="Activity" description={client.name} className="activity-dialog">{showing && <Activity id={client.id} name={client.name} />}</Modal>
  {toggle.isPending && <p className="row-help" role="status">Saving switch…</p>}
  {error && !confirming && <div className="row-error"><p role="alert">{displayError(error)}</p>{uncertain && <button type="button" className="text-button" onClick={() => { toggle.reset(); removal.reset(); void queryClient.invalidateQueries({ queryKey: clientKeys.all }) }}>Refresh client list</button>}</div>}
  </div>
}

export default function ConnectionsPage() {
  const clients = useClients()
  const guide = useOnboarding()
  // Only the four client cards carry a client name; "Any MCP client" and Skills are for repeated use and never quiet.
  const seen = (client?: string) => client ? clients.data?.find(entry => entry.name === client && entry.export !== null) : undefined
  const retry = (query: { isFetching: boolean; refetch: () => unknown }) => <button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={13} className={query.isFetching ? 'spin' : ''} />Retry</button>
  return <section className="page connections-page" aria-labelledby="connections-title">
    <div className="page-heading"><div><h1 id="connections-title">Clients</h1><p>Let the Agents you know share one workspace.</p></div><Plug className="heading-decoration" size={23} strokeWidth={1.4} /></div>
    <section className="settings-section" aria-labelledby="clients-title"><h2 id="clients-title">Connected clients</h2><p className="setting-description">New clients need your approval.</p>
      {clients.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading clients…</div> : clients.isError ? <div className="mcp-load-error"><p role="alert">{displayError(clients.error)}</p>{retry(clients)}</div> : clients.data.length ? <div className="client-list">{clients.data.map(client => <ClientRow key={client.id} client={client} />)}</div> : <EmptyState title="No client has connected yet." detail="Install any export below and connect once; the client then appears here." icon={Plug} />}
    </section>
    <section className="settings-section" aria-labelledby="export-title"><h2 id="export-title">Client exports</h2><p className="setting-description">Superme never writes to any client configuration. It only provides downloads and steps. They name this machine's data directory: on another machine, or after moving the data directory, set up again from that Superme.</p>
      {guide.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading export details…</div> : guide.isError ? <div className="mcp-load-error"><p role="alert">{displayError(guide.error)}</p>{retry(guide)}</div> : <>
        <div className="install-grid">
          {/* grouped by vendor: Anthropic, then OpenAI, then the generic item and skills */}
          {[downloads[0], snippets(guide.data)[0], downloads[1], snippets(guide.data)[1], snippets(guide.data)[2], skills].map(item =>
            'file' in item ? <Archive key={item.name} {...item} seen={seen(item.client)} /> : <Snippet key={item.name} {...item} seen={seen(item.client)} />)}
        </div>
        <p className="install-facts">Local MCP address <code>{guide.data.mcp_url}</code> · <span>Enabled skills: {guide.data.skills.length}</span> · Skills folder <code>{guide.data.skills_folder}</code> · Export version {guide.data.version}</p>
      </>}
    </section>
  </section>
}
