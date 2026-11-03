import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Check, Copy, Download, LoaderCircle, Plug, RefreshCw, Sparkles, Trash2, type LucideIcon } from 'lucide-react'
import { EmptyState } from '../components'
import { ClientError, clientKeys, clientsAPI, exportFiles, useClientMutation, useClients, useOnboarding, type Client, type ExportFile, type Onboarding } from '../api/clients'
import { displayError } from '../api/mcp'
import claudeLogo from '../assets/clients/claude.svg'
import claudeCodeLogo from '../assets/clients/claude-code.svg'
import codexLogo from '../assets/clients/codex.svg'
import mcpLogo from '../assets/clients/mcp.svg'
import openaiLogo from '../assets/clients/openai.svg'

// Contract §4: every export is a download or a snippet plus 2–4 steps; the software never writes a client's configuration.
// P9: one card per client (logo, name, one action); the steps and the copied text sit behind "How to install".
// A card whose client (matched by its self-reported name) has connected shows "Connected" in place of its button, which
// moves into "How to install" for a reinstall (e.g. after a token change); installation
// itself is never detected. ChatGPT, the Codex CLI and the IDE extension report the same name, so both OpenAI cards follow it.
type Mark = { logo?: string; icon?: LucideIcon; client?: string }
const downloads: Array<Mark & { name: string; title: string; label: string; file: ExportFile; steps: string[] }> = [
  { name: 'Claude Desktop', title: 'Claude Desktop extension', logo: claudeLogo, client: 'claude-ai', label: '.mcpb', file: 'mcpb', steps: ['Download the .mcpb file', 'Double-click the .mcpb and confirm the installation in Claude Desktop', 'Requires Node 18+ (bundled with Claude Desktop)'] },
  { name: 'ChatGPT', title: 'ChatGPT local plugin', logo: openaiLogo, client: 'codex-mcp-client', label: 'zip', file: 'chatgpt', steps: ['Download the zip', 'Unzip into your home directory ~ (this creates .agents/plugins/marketplace.json and .codex/plugins/superme/; if marketplace.json already exists, merge the plugins entries)', 'Restart the ChatGPT desktop app and install it from the local marketplace', 'The Codex CLI and IDE extension share this setup and see Superme too', 'Requires Node 18+ on this machine'] },
]
const skills: (typeof downloads)[number] = { name: 'Skills', title: 'Skills', icon: Sparkles, label: 'zip', file: 'skills', steps: ['Download the zip', 'Unzip and copy into ~/.claude/skills/ or ~/.codex/skills/'] }
const snippets = (guide: Onboarding): Array<Mark & { name: string; action: string; text: string; steps: string[]; alternative?: { title: string; text: string; step: string } }> => [
  // P9: one install item per client, through the client's own documented entry point; Superme never writes client files.
  { name: 'Claude Code', logo: claudeCodeLogo, client: 'claude-code', action: 'Copy install command', text: guide.snippets.claude_code_command, steps: ['Paste the command into a terminal and run it; Claude Code adds the server itself', 'Run claude mcp list to check that superme is connected'],
    alternative: { title: 'Claude Code project file', text: guide.snippets.claude_code_mcp_json, step: 'Alternative to the command: save as .mcp.json at the project root (keeps the token out of shell history)' } },
  { name: 'Codex', logo: codexLogo, client: 'codex-mcp-client', action: 'Copy config snippet', text: guide.snippets.codex_toml, steps: ['Skip this if the ChatGPT plugin is installed; adding both lists superme twice', 'Paste into ~/.codex/config.toml (the Codex CLI cannot add a server with a token header from the command line)', 'Run codex mcp list to check that superme is listed'] },
  { name: 'Any MCP client', logo: mcpLogo, action: 'Copy connection details', text: guide.snippets.generic_http, steps: ['For any other client that connects to a Streamable HTTP MCP server with a custom header: enter these values where its documentation says', 'Clients that only start local command (stdio) servers need a package such as the Claude Desktop extension above'] },
]
const Steps = ({ steps }: { steps: string[] }) => <ol className="export-steps">{steps.map(step => <li key={step}>{step}</li>)}</ol>

type Seen = { seen?: Client }
function Card({ name, logo, icon: Icon, seen, action, open, onOpen, children }: Mark & Seen & { name: string; action: ReactNode; open: boolean; onOpen: (open: boolean) => void; children: ReactNode }) {
  return <div className="install-card">
    <div className="install-head"><span className="install-logo">{logo ? <img src={logo} alt="" /> : Icon && <Icon size={19} strokeWidth={1.6} />}</span><h3>{name}</h3>
      {seen ? <span className="install-status" title={`${seen.name} · last connected ${new Date(seen.last_seen).toLocaleString()}`}><span className="health-dot connected" />Connected</span> : action}</div>
    <details className="install-details" open={open} onToggle={event => onOpen(event.currentTarget.open)}><summary>How to install</summary>{children}
      {seen && <div className="install-again"><p className="export-steps">Already connected. Install again only to update it, for example after the access token changes.</p>{action}</div>}</details>
  </div>
}

// P8b: the archive travels with the token, so the button fetches it and hands the browser a Blob under the fixed filename.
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

/** Copies the text; without a clipboard it opens the card and selects the shown text so ⌘C works. */
function useCopy(text: string, reveal: () => void) {
  const block = useRef<HTMLPreElement>(null)
  const [state, setState] = useState<'' | 'copied' | 'selected'>('')
  useEffect(() => {
    if (state !== 'selected' || !block.current) return
    const range = document.createRange(); range.selectNodeContents(block.current)
    const selection = window.getSelection(); selection?.removeAllRanges(); selection?.addRange(range)
  }, [state])
  async function copy() {
    try { await navigator.clipboard.writeText(text); setState('copied'); return } catch { /* no clipboard API or permission */ }
    reveal(); setState('selected')
  }
  const button = (action: string, label: string) => <button type="button" className="button compact" aria-label={`${action} for ${label}`} onClick={() => { void copy() }}>{state === 'copied' ? <Check size={13} /> : <Copy size={13} />}{state === 'copied' ? 'Copied' : action}</button>
  const shown = (label: string) => <><pre ref={block} className="diagnostic-result" tabIndex={0} aria-label={label}>{text}</pre>{state === 'selected' && <p className="field-help" role="status">Clipboard unavailable; the text is selected, press ⌘C to copy.</p>}</>
  return { button, shown }
}

function Snippet({ name, logo, action, text, steps, alternative, seen }: ReturnType<typeof snippets>[number] & Seen) {
  const [open, setOpen] = useState(false)
  const main = useCopy(text, () => setOpen(true))
  const other = useCopy(alternative?.text ?? '', () => setOpen(true))
  return <Card name={name} logo={logo} seen={seen} action={main.button(action, name)} open={open} onOpen={setOpen}>
    <Steps steps={steps} />{main.shown(name)}
    {alternative && <div className="install-alternative"><div className="tools-heading"><p className="export-steps">{alternative.step}</p>{other.button('Copy', alternative.title)}</div>{other.shown(alternative.title)}</div>}
  </Card>
}

function ClientRow({ client }: { client: Client }) {
  const queryClient = useQueryClient()
  const [confirming, setConfirming] = useState(false)
  const toggle = useClientMutation(client.name, (enabled: boolean) => clientsAPI.enabled(client.name, enabled))
  const removal = useClientMutation(client.name, () => clientsAPI.remove(client.name), 'forget')
  const error = toggle.error ?? removal.error
  const uncertain = error instanceof ClientError && error.uncertain
  const busy = toggle.isPending || removal.isPending
  return <div className="mcp-row-wrap"><div className="client-row">
    <span className="client-icon"><Plug size={21} strokeWidth={1.5} /></span>
    <div className="client-name"><h3>{client.name}</h3><p>{client.version ?? 'Unknown version'} · Last connected {new Date(client.last_seen).toLocaleString()} · Calls: {client.calls}</p></div>
    <span className="client-presence" title="Online: a request in the last 30 minutes and the session is still open"><span className={`health-dot ${client.online ? 'connected' : 'offline'}`} />{client.online ? 'Online' : 'Offline'}</span>
    {confirming ? <div className="editor-actions"><button type="button" className="button compact" disabled={busy} onClick={() => setConfirming(false)}>Cancel</button><button type="button" className="button compact danger" aria-label={`Confirm forget ${client.name}`} disabled={busy || uncertain} onClick={() => removal.mutate()}>{removal.isPending ? <LoaderCircle size={13} className="spin" /> : <Trash2 size={13} />}Confirm forget</button></div> : <button type="button" className="button compact" aria-label={`Forget ${client.name}`} disabled={busy} onClick={() => { removal.reset(); setConfirming(true) }}><Trash2 size={13} />Forget</button>}
    <button type="button" role="switch" aria-checked={client.enabled} aria-label={`Enable ${client.name}`} disabled={busy || uncertain} className={`switch ${client.enabled ? 'checked' : ''}`} onClick={() => toggle.mutate(!client.enabled)}><span /></button>
  </div>
  {confirming && <p className="row-help">Forgetting removes only this record and its call count; when the client connects again it is registered anew and enabled by default.</p>}
  {toggle.isPending && <p className="row-help" role="status">Saving switch…</p>}
  {error && <div className="row-error"><p role="alert">{displayError(error)}</p>{uncertain && <button type="button" className="text-button" onClick={() => { toggle.reset(); removal.reset(); void queryClient.invalidateQueries({ queryKey: clientKeys.all }) }}>Refresh client list</button>}</div>}
  </div>
}

export default function ConnectionsPage() {
  const clients = useClients()
  const guide = useOnboarding()
  // Only the four client cards carry a client name; "Any MCP client" and Skills are for repeated use and never quiet.
  const seen = (client?: string) => client ? clients.data?.find(entry => entry.name === client) : undefined
  const retry = (query: { isFetching: boolean; refetch: () => unknown }) => <button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={13} className={query.isFetching ? 'spin' : ''} />Retry</button>
  return <section className="page connections-page" aria-labelledby="connections-title">
    <div className="page-heading"><div><h1 id="connections-title">Clients</h1><p>Let the Agents you know share one workspace.</p></div><Plug className="heading-decoration" size={23} strokeWidth={1.4} /></div>
    <section className="settings-section" aria-labelledby="clients-title"><h2 id="clients-title">Connected clients</h2><p className="setting-description">Clients are identified by their self-reported name; a disabled client can neither see nor call tools.</p>
      {clients.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading clients…</div> : clients.isError ? <div className="mcp-load-error"><p role="alert">{displayError(clients.error)}</p>{retry(clients)}</div> : clients.data.length ? <div className="client-list">{clients.data.map(client => <ClientRow key={client.name} client={client} />)}</div> : <EmptyState title="No client has connected yet." detail="Install any export below and connect once; the client then appears here." icon={Plug} />}
    </section>
    <section className="settings-section" aria-labelledby="export-title"><h2 id="export-title">Client exports</h2><p className="setting-description">Superme never writes to any client configuration. It only provides downloads and steps.</p>
      {guide.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading export details…</div> : guide.isError ? <div className="mcp-load-error"><p role="alert">{displayError(guide.error)}</p>{retry(guide)}</div> : <>
        <div className="install-grid">
          {/* grouped by vendor: Anthropic, then OpenAI, then the generic item and skills */}
          {[downloads[0], snippets(guide.data)[0], downloads[1], snippets(guide.data)[1], snippets(guide.data)[2], skills].map(item =>
            'file' in item ? <Archive key={item.name} {...item} seen={seen(item.client)} /> : <Snippet key={item.name} {...item} seen={seen(item.client)} />)}
        </div>
        <p className="install-facts">Local MCP address <code>{guide.data.mcp_url}</code> · <span>Enabled skills: {guide.data.skills.length}</span> · Export version {guide.data.version}</p>
      </>}
    </section>
  </section>
}
