import { useEffect, useState } from 'react'
import { BrowserRouter, Navigate, NavLink, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import * as Tooltip from '@radix-ui/react-tooltip'
import { Activity, BookOpen, Boxes, Brain, Check, ChevronRight, FlaskConical, KeyRound, Laptop, LoaderCircle, Plug, RefreshCw, Settings, X } from 'lucide-react'
import { IconButton, Modal, Tip } from './components'
import { initialLibrary, initialResources, type LibraryItem } from './data'
import { getBackendHealth } from './health'
import { hasToken, tokenRequired } from './api/token'
import ResourcesPage from './pages/Resources'
import LibraryPage from './pages/Library'
import MemoryPage from './pages/Memory'
import ConnectionsPage from './pages/Connections'
import SettingsPage, { type Theme } from './pages/Settings'
import './styles.css'

const navigation = [{ to: '/', title: 'Resources', icon: Boxes }, { to: '/library', title: 'Library', icon: BookOpen }, { to: '/memory', title: 'Memory', icon: Brain }, { to: '/connections', title: 'Clients', icon: Plug }]

function HealthStatus() {
  const [diagnostics, setDiagnostics] = useState(false)
  const health = useQuery({ queryKey: ['backend-health'], queryFn: getBackendHealth, networkMode: 'always', retry: false, refetchOnWindowFocus: false })
  const pending = health.isPending || health.isFetching || health.isPaused
  const connected = !pending && health.isSuccess && health.data?.payload?.status === 'ok' && typeof health.data.payload.instance_id === 'string'
  const unavailable = !pending && !connected
  const status = connected ? 'Backend connected' : unavailable ? 'Backend unavailable' : 'Connecting'
  return <><footer className="statusbar"><div className="backend-state" aria-live="polite"><span className={`health-dot ${pending ? 'pending' : unavailable ? 'unavailable' : 'connected'}`} />{status}{unavailable && <IconButton label="Retry health check" onClick={() => { void health.refetch() }}><RefreshCw size={13} /></IconButton>}</div><button type="button" className="diagnostics-trigger" onClick={() => setDiagnostics(true)}><Activity size={14} />Connection diagnostics<ChevronRight size={12} /></button></footer><Modal open={diagnostics} onOpenChange={setDiagnostics} title="Connection diagnostics" description="A read-only check of the local backend; it changes no resources or tool permissions."><div className="diagnostic-summary"><span className={`health-dot ${pending ? 'pending' : unavailable ? 'unavailable' : 'connected'}`} /><strong>{status}</strong><button type="button" className="button compact" disabled={pending} onClick={() => { void health.refetch() }}>{pending ? <LoaderCircle size={14} className="spin" /> : <RefreshCw size={14} />}Retry</button></div><dl className="diagnostic-facts"><div><dt>Request</dt><dd>GET /backend/health</dd></div>{!pending && !unavailable && health.data && <><div><dt>Response</dt><dd>HTTP {health.data.httpStatus}</dd></div><div><dt>Checked at</dt><dd>{health.data.checkedAt}</dd></div></>}</dl>{!pending && unavailable && <p className="diagnostic-error" role="alert">{health.error instanceof Error ? health.error.message : 'Health check failed. Retry.'}</p>}{!pending && !unavailable && health.data && <pre className="diagnostic-result" aria-label="Actual health response">{JSON.stringify(health.data.payload, null, 2)}</pre>}<p className="diagnostic-note">Only the result of this health check is shown here. See the local backend log for details.</p></Modal></>
}

function Workspace() {
  const [resources, setResources] = useState(initialResources)
  const [library, setLibrary] = useState(initialLibrary)
  const [theme, setTheme] = useState<Theme>('system')
  const [notice, setNotice] = useState('')
  const [tokenMissing] = useState(() => !hasToken())

  useEffect(() => {
    const preference = typeof window.matchMedia === 'function' ? window.matchMedia('(prefers-color-scheme: dark)') : null
    const applyTheme = () => {
      const actual = theme === 'system' ? preference?.matches ? 'dark' : 'light' : theme
      document.documentElement.dataset.theme = actual
      document.documentElement.style.colorScheme = actual
    }
    applyTheme()
    preference?.addEventListener?.('change', applyTheme)
    return () => { preference?.removeEventListener?.('change', applyTheme); delete document.documentElement.dataset.theme; document.documentElement.style.removeProperty('color-scheme') }
  }, [theme])

  useEffect(() => {
    if (!notice) return
    const timer = setTimeout(() => setNotice(''), 3200)
    return () => clearTimeout(timer)
  }, [notice])

  function addLibrary(title: string, body: string): LibraryItem {
    const item = { id: `library-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`, title, body, collection: 'Uncategorized', kind: 'Text' }
    setLibrary(previous => [...previous, item])
    setNotice('Sample item added.')
    return item
  }

  function resetDemo() {
    setResources(initialResources())
    setLibrary(initialLibrary())
    setNotice('Sample data reset.')
  }

  return <div className="app-shell"><a className="skip-link" href="#main-content">Skip to main content</a><aside className="navigation-rail"><div className="brand-mark" aria-label="Subergar"><svg viewBox="0 0 30 30" fill="none" aria-hidden="true"><path d="m15 3 10 5.7v11.6L15 26 5 20.3V8.7L15 3Z" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" /><path d="m5.5 9 9.5 5.5L24.5 9M15 14.5v11M10 6l10 5.8v5.8l-5 2.9" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" /></svg></div><nav aria-label="Main navigation">{navigation.map(({ to, title, icon: Icon }) => <Tip key={to} label={title}><NavLink to={to} end={to === '/'} aria-label={title} className="nav-item"><Icon size={22} strokeWidth={1.65} /><span>{title}</span></NavLink></Tip>)}</nav><div className="rail-bottom"><Tip label="Settings"><NavLink to="/settings" aria-label="Settings" className="nav-item"><Settings size={21} strokeWidth={1.65} /><span>Settings</span></NavLink></Tip></div></aside><div className="workspace">{tokenMissing && <div className="token-banner" role="status"><KeyRound size={14} />{tokenRequired}</div>}<header className="workspace-topbar"><div className="workspace-wordmark">Subergar<span className="topbar-divider" /><Laptop size={14} /><span className="workspace-name">Local workspace</span></div><Tip label="MCP, API, Skills, Memory and Clients are saved to the local backend; other sample changes stay in memory and reset on refresh."><span className="demo-badge" tabIndex={0}><FlaskConical size={13} />MCP, API, Skills, Memory and Clients · the rest is sample</span></Tip></header><main id="main-content" className="workspace-content" tabIndex={-1}><Routes><Route path="/" element={<ResourcesPage resources={resources} onToggle={id => setResources(previous => previous.map(resource => resource.id === id ? { ...resource, enabled: !resource.enabled } : resource))} />} /><Route path="/resources" element={<Navigate to="/" replace />} /><Route path="/library" element={<LibraryPage items={library} onAdd={addLibrary} />} /><Route path="/memory" element={<MemoryPage />} /><Route path="/connections" element={<ConnectionsPage />} /><Route path="/settings" element={<SettingsPage theme={theme} onThemeChange={setTheme} onReset={resetDemo} />} /><Route path="*" element={<Navigate to="/" replace />} /></Routes></main><HealthStatus /></div>{notice && <div className="toast" role="status"><Check size={16} /><span>{notice}</span><IconButton label="Dismiss notice" onClick={() => setNotice('')}><X size={14} /></IconButton></div>}</div>
}

export default function App() {
  const [queryClient] = useState(() => new QueryClient())
  return <QueryClientProvider client={queryClient}><BrowserRouter><Tooltip.Provider delayDuration={300}><Workspace /></Tooltip.Provider></BrowserRouter></QueryClientProvider>
}
