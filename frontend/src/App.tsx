import { useEffect, useState } from 'react'
import { BrowserRouter, Navigate, NavLink, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import * as Tooltip from '@radix-ui/react-tooltip'
import { Activity, BookOpen, Boxes, Brain, Check, ChevronRight, FlaskConical, Laptop, LoaderCircle, Plug, RefreshCw, Settings, X } from 'lucide-react'
import { IconButton, Modal, Tip } from './components'
import { initialLibrary, initialMemories, initialResources, type LibraryItem } from './data'
import { getBackendHealth } from './health'
import ResourcesPage from './pages/Resources'
import LibraryPage from './pages/Library'
import MemoryPage from './pages/Memory'
import ConnectionsPage from './pages/Connections'
import SettingsPage, { type Theme } from './pages/Settings'
import './styles.css'

const navigation = [{ to: '/', title: '资源库', icon: Boxes }, { to: '/library', title: '资料库', icon: BookOpen }, { to: '/memory', title: '记忆', icon: Brain }, { to: '/connections', title: '接入', icon: Plug }]

function HealthStatus() {
  const [diagnostics, setDiagnostics] = useState(false)
  const health = useQuery({ queryKey: ['backend-health'], queryFn: getBackendHealth, networkMode: 'always', retry: false, refetchOnWindowFocus: false })
  const pending = health.isPending || health.isFetching || health.isPaused
  const connected = !pending && health.isSuccess && health.data?.payload?.status === 'ok' && typeof health.data.payload.instance_id === 'string'
  const unavailable = !pending && !connected
  const status = connected ? '后台已连接' : unavailable ? '后台不可用' : '连接中'
  return <><footer className="statusbar"><div className="backend-state" aria-live="polite"><span className={`health-dot ${pending ? 'pending' : unavailable ? 'unavailable' : 'connected'}`} />{status}{unavailable && <IconButton label="重试健康检查" onClick={() => { void health.refetch() }}><RefreshCw size={13} /></IconButton>}</div><button type="button" className="diagnostics-trigger" onClick={() => setDiagnostics(true)}><Activity size={14} />连接诊断<ChevronRight size={12} /></button></footer><Modal open={diagnostics} onOpenChange={setDiagnostics} title="连接诊断" description="只读检查本地后台，不更改资源或工具权限。"><div className="diagnostic-summary"><span className={`health-dot ${pending ? 'pending' : unavailable ? 'unavailable' : 'connected'}`} /><strong>{status}</strong><button type="button" className="button compact" disabled={pending} onClick={() => { void health.refetch() }}>{pending ? <LoaderCircle size={14} className="spin" /> : <RefreshCw size={14} />}重试</button></div><dl className="diagnostic-facts"><div><dt>请求</dt><dd>GET /backend/health</dd></div>{!pending && !unavailable && health.data && <><div><dt>响应</dt><dd>HTTP {health.data.httpStatus}</dd></div><div><dt>检查时间</dt><dd>{health.data.checkedAt}</dd></div></>}</dl>{!pending && unavailable && <p className="diagnostic-error" role="alert">{health.error instanceof Error ? health.error.message : '健康检查失败，请重试。'}</p>}{!pending && !unavailable && health.data && <pre className="diagnostic-result" aria-label="实际健康响应">{JSON.stringify(health.data.payload, null, 2)}</pre>}<p className="diagnostic-note">这里仅显示本次健康检查结果。详细诊断请查阅本机后台日志。</p></Modal></>
}

function Workspace() {
  const [resources, setResources] = useState(initialResources)
  const [library, setLibrary] = useState(initialLibrary)
  const [memories, setMemories] = useState(initialMemories)
  const [memoryDrafts, setMemoryDrafts] = useState<Record<string, string>>({})
  const [selectedMemoryId, setSelectedMemoryId] = useState<string | undefined>(() => initialMemories()[0]?.id)
  const [theme, setTheme] = useState<Theme>('system')
  const [notice, setNotice] = useState('')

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
    const item = { id: `library-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`, title, body, collection: '未分类', kind: '文本' }
    setLibrary(previous => [...previous, item])
    setNotice('已添加示例资料')
    return item
  }

  function resetDemo() {
    setResources(initialResources())
    setLibrary(initialLibrary())
    setMemories(initialMemories())
    setMemoryDrafts({})
    setSelectedMemoryId(initialMemories()[0]?.id)
    setNotice('示例数据已重置')
  }

  function clearMemoryDraft(id: string) {
    setMemoryDrafts(previous => {
      const next = { ...previous }
      delete next[id]
      return next
    })
  }

  function saveMemory(id: string, body: string) {
    setMemories(previous => previous.map(item => item.id === id ? { ...item, body } : item))
    clearMemoryDraft(id)
    setNotice('已保存示例记忆')
  }

  function deleteMemory(id: string) {
    setMemories(previous => previous.filter(item => item.id !== id))
    clearMemoryDraft(id)
    setNotice('已删除示例记忆')
  }

  return <div className="app-shell"><a className="skip-link" href="#main-content">跳到主要内容</a><aside className="navigation-rail"><div className="brand-mark" aria-label="Subergar"><svg viewBox="0 0 30 30" fill="none" aria-hidden="true"><path d="m15 3 10 5.7v11.6L15 26 5 20.3V8.7L15 3Z" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" /><path d="m5.5 9 9.5 5.5L24.5 9M15 14.5v11M10 6l10 5.8v5.8l-5 2.9" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" /></svg></div><nav aria-label="主导航">{navigation.map(({ to, title, icon: Icon }) => <Tip key={to} label={title}><NavLink to={to} end={to === '/'} aria-label={title} className="nav-item"><Icon size={22} strokeWidth={1.65} /><span>{title}</span></NavLink></Tip>)}</nav><div className="rail-bottom"><Tip label="设置"><NavLink to="/settings" aria-label="设置" className="nav-item"><Settings size={21} strokeWidth={1.65} /><span>设置</span></NavLink></Tip></div></aside><div className="workspace"><header className="workspace-topbar"><div className="workspace-wordmark">Subergar<span className="topbar-divider" /><Laptop size={14} /><span className="workspace-name">本地工作区</span></div><Tip label="MCP、API 与 Skills 保存到本地后台；其他示例更改保存在内存，刷新后重置。"><span className="demo-badge" tabIndex={0}><FlaskConical size={13} />MCP、API 与 Skills · 其余为示例</span></Tip></header><main id="main-content" className="workspace-content" tabIndex={-1}><Routes><Route path="/" element={<ResourcesPage resources={resources} onToggle={id => setResources(previous => previous.map(resource => resource.id === id ? { ...resource, enabled: !resource.enabled } : resource))} />} /><Route path="/resources" element={<Navigate to="/" replace />} /><Route path="/library" element={<LibraryPage items={library} onAdd={addLibrary} />} /><Route path="/memory" element={<MemoryPage items={memories} drafts={memoryDrafts} selectedId={selectedMemoryId} onSelect={setSelectedMemoryId} onDraftChange={(id, body) => setMemoryDrafts(previous => ({ ...previous, [id]: body }))} onSave={saveMemory} onPin={id => setMemories(previous => previous.map(item => item.id === id ? { ...item, pinned: !item.pinned } : item))} onDelete={deleteMemory} />} /><Route path="/connections" element={<ConnectionsPage />} /><Route path="/settings" element={<SettingsPage theme={theme} onThemeChange={setTheme} onReset={resetDemo} />} /><Route path="*" element={<Navigate to="/" replace />} /></Routes></main><HealthStatus /></div>{notice && <div className="toast" role="status"><Check size={16} /><span>{notice}</span><IconButton label="关闭提示" onClick={() => setNotice('')}><X size={14} /></IconButton></div>}</div>
}

export default function App() {
  const [queryClient] = useState(() => new QueryClient())
  return <QueryClientProvider client={queryClient}><BrowserRouter><Tooltip.Provider delayDuration={300}><Workspace /></Tooltip.Provider></BrowserRouter></QueryClientProvider>
}
