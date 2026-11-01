import { useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Check, Copy, Download, LoaderCircle, Plug, RefreshCw, Trash2 } from 'lucide-react'
import { EmptyState } from '../components'
import { ClientError, clientKeys, clientsAPI, exportFiles, useClientMutation, useClients, useOnboarding, type Client, type ExportFile, type Onboarding } from '../api/clients'
import { displayError } from '../api/mcp'

// Contract §4: every export is a download or a snippet plus 2–4 steps; the software never writes a client's configuration.
const downloads: Array<{ title: string; label: string; file: ExportFile; steps: string[] }> = [
  { title: 'Claude Desktop extension', label: '.mcpb', file: 'mcpb', steps: ['Download the .mcpb file', 'Double-click the .mcpb and confirm the installation in Claude Desktop', 'Requires Node 18+ (bundled with Claude Desktop)'] },
  { title: 'ChatGPT local plugin', label: 'zip', file: 'chatgpt', steps: ['Download the zip', 'Unzip into your home directory ~ (this creates .agents/plugins/marketplace.json and .codex/plugins/superme/; if marketplace.json already exists, merge the plugins entries)', 'Restart the ChatGPT desktop app and install it from the local marketplace', 'Requires Node 18+ on this machine'] },
  { title: 'Skills', label: 'zip', file: 'skills', steps: ['Download the zip', 'Unzip and copy into ~/.claude/skills/ or ~/.codex/skills/'] },
]
const snippets = (guide: Onboarding) => [
  // P9: one install item per client, through the client's own documented entry point; Superme never writes client files.
  { title: 'Claude Code', action: 'Copy install command', text: guide.snippets.claude_code_command, steps: ['Paste the command into a terminal and run it; Claude Code adds the server itself', 'Run claude mcp list to check that superme is connected'] },
  { title: 'Claude Code project file', action: 'Copy', text: guide.snippets.claude_code_mcp_json, steps: ['Alternative to the command: save as .mcp.json at the project root (keeps the token out of shell history)'] },
  { title: 'Codex', action: 'Copy config snippet', text: guide.snippets.codex_toml, steps: ['Paste into ~/.codex/config.toml (the Codex CLI cannot add a server with a token header from the command line)', 'Run codex mcp list to check that superme is listed'] },
  { title: 'Any MCP client', action: 'Copy connection details', text: guide.snippets.generic_http, steps: ['For any other client that connects to a Streamable HTTP MCP server with a custom header: enter these values where its documentation says', 'Clients that only start local command (stdio) servers need a package such as the Claude Desktop extension above'] },
]
const Steps = ({ steps }: { steps: string[] }) => <ol className="export-steps">{steps.map(step => <li key={step}>{step}</li>)}</ol>

// P8b: the archive travels with the token, so the button fetches it and hands the browser a Blob under the fixed filename.
function Archive({ title, label, file, steps }: (typeof downloads)[number]) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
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
  return <div className="export-item"><div className="tools-heading"><h3>{title}</h3><button type="button" className="button compact" aria-label={`Download ${title} (${label})`} disabled={busy} onClick={() => { void save() }}>{busy ? <LoaderCircle size={13} className="spin" /> : <Download size={13} />}Download {label}</button></div>{error && <p className="field-error" role="alert">{error}</p>}<Steps steps={steps} /></div>
}

function Snippet({ title, action = 'Copy', text, steps }: { title: string; action?: string; text: string; steps: string[] }) {
  const block = useRef<HTMLPreElement>(null)
  const [state, setState] = useState<'' | 'copied' | 'selected'>('')
  async function copy() {
    try { await navigator.clipboard.writeText(text); setState('copied'); return } catch { /* no clipboard API or permission: select the block so ⌘C works */ }
    const range = document.createRange(); range.selectNodeContents(block.current!)
    const selection = window.getSelection(); selection?.removeAllRanges(); selection?.addRange(range)
    setState('selected')
  }
  return <div className="export-item"><div className="tools-heading"><h3>{title}</h3><button type="button" className="button compact" aria-label={`${action} for ${title}`} onClick={() => { void copy() }}>{state === 'copied' ? <Check size={13} /> : <Copy size={13} />}{state === 'copied' ? 'Copied' : action}</button></div><pre ref={block} className="diagnostic-result" tabIndex={0} aria-label={title}>{text}</pre>{state === 'selected' && <p className="field-help" role="status">Clipboard unavailable; the text is selected, press ⌘C to copy.</p>}<Steps steps={steps} /></div>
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
  const retry = (query: { isFetching: boolean; refetch: () => unknown }) => <button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={13} className={query.isFetching ? 'spin' : ''} />Retry</button>
  return <section className="page connections-page" aria-labelledby="connections-title">
    <div className="page-heading"><div><h1 id="connections-title">Clients</h1><p>Let the Agents you know share one workspace.</p></div><Plug className="heading-decoration" size={23} strokeWidth={1.4} /></div>
    <section className="settings-section" aria-labelledby="clients-title"><h2 id="clients-title">Connected clients</h2><p className="setting-description">Clients are identified by their self-reported name; a disabled client can neither see nor call tools.</p>
      {clients.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading clients…</div> : clients.isError ? <div className="mcp-load-error"><p role="alert">{displayError(clients.error)}</p>{retry(clients)}</div> : clients.data.length ? <div className="client-list">{clients.data.map(client => <ClientRow key={client.name} client={client} />)}</div> : <EmptyState title="No client has connected yet." detail="Install any export below and connect once; the client then appears here." icon={Plug} />}
    </section>
    <section className="settings-section" aria-labelledby="export-title"><h2 id="export-title">Client exports</h2><p className="setting-description">Superme never writes to any client configuration. It only provides downloads and steps.</p>
      {guide.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading export details…</div> : guide.isError ? <div className="mcp-load-error"><p role="alert">{displayError(guide.error)}</p>{retry(guide)}</div> : <>
        <div className="detail-facts"><div><span>Local MCP address</span><strong>{guide.data.mcp_url}</strong></div><div><span>Included in exports</span><strong>Enabled skills: {guide.data.skills.length}</strong></div><div><span>Export version</span><strong>{guide.data.version}</strong></div></div>
        <div className="export-grid">
          {downloads.map(item => <Archive key={item.file} {...item} />)}
          {snippets(guide.data).map(item => <Snippet key={item.title} {...item} />)}
        </div>
      </>}
    </section>
  </section>
}
