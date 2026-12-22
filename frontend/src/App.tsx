import { useEffect, useState } from 'react'
import { BrowserRouter, Navigate, NavLink, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import * as Tooltip from '@radix-ui/react-tooltip'
import { Activity, BookOpen, Boxes, Brain, ChevronLeft, ChevronRight, KeyRound, Laptop, LoaderCircle, Plug, RefreshCw, Settings } from 'lucide-react'
import { IconButton, Modal, Tip } from './components'
import { getBackendHealth } from './health'
import { hasToken, tokenRequired } from './api/token'
import ClientApproval from './ClientApproval'
import { NavProvider, useNav } from './nav'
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

// P20c §4: Back and Forward over the places the user went to, as in Finder.
function HistoryButtons() {
  const { back, forward, canBack, canForward } = useNav()
  return <div className="history-buttons"><IconButton label="Back" disabled={!canBack} onClick={back}><ChevronLeft size={17} /></IconButton><IconButton label="Forward" disabled={!canForward} onClick={forward}><ChevronRight size={17} /></IconButton></div>
}

function Workspace() {
  // The theme survives a reload (user 2026-11-26): kept in this window's localStorage, like the token.
  const [theme, setTheme] = useState<Theme>(() => { try { const saved = localStorage.getItem('superme.theme'); return saved === 'light' || saved === 'dark' ? saved : 'system' } catch { return 'system' } })
  const chooseTheme = (next: Theme) => {
    setTheme(next)
    try { localStorage.setItem('superme.theme', next) } catch { /* storage blocked: the theme lasts for this page load */ }
  }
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

  return <div className="app-shell"><aside className="navigation-rail"><div className="brand-mark"><img src="/favicon.svg" alt="Superme" /></div><nav aria-label="Main navigation">{navigation.map(({ to, title, icon: Icon }) => <Tip key={to} label={title}><NavLink to={to} end={to === '/'} aria-label={title} className="nav-item"><Icon size={22} strokeWidth={1.65} /><span>{title}</span></NavLink></Tip>)}</nav><div className="rail-bottom"><Tip label="Settings"><NavLink to="/settings" aria-label="Settings" className="nav-item"><Settings size={21} strokeWidth={1.65} /><span>Settings</span></NavLink></Tip></div></aside><div className="workspace">{tokenMissing && <div className="token-banner" role="status"><KeyRound size={14} />{tokenRequired}</div>}<header className="workspace-topbar"><div className="workspace-wordmark"><HistoryButtons />Superme<span className="topbar-divider" /><Laptop size={14} /><span className="workspace-name">Local workspace</span></div></header><main id="main-content" className="workspace-content" tabIndex={-1}><Routes><Route path="/" element={<ResourcesPage />} /><Route path="/resources" element={<Navigate to="/" replace />} /><Route path="/library" element={<LibraryPage />} /><Route path="/memory" element={<MemoryPage />} /><Route path="/connections" element={<ConnectionsPage />} /><Route path="/settings" element={<SettingsPage theme={theme} onThemeChange={chooseTheme} />} /><Route path="*" element={<Navigate to="/" replace />} /></Routes></main><ClientApproval /><HealthStatus /></div></div>
}

export default function App() {
  const [queryClient] = useState(() => new QueryClient())
  return <QueryClientProvider client={queryClient}><BrowserRouter><NavProvider><Tooltip.Provider delayDuration={300}><Workspace /></Tooltip.Provider></NavProvider></BrowserRouter></QueryClientProvider>
}
