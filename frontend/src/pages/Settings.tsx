import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Check, FlaskConical, Laptop, LoaderCircle, Moon, RefreshCw, RotateCcw, Sun, Trash2 } from 'lucide-react'
import { APIError, credentialKeys, credentialsAPI, useCredentials, type Credential } from '../api/api'
import { displayError } from '../api/mcp'

export type Theme = 'system' | 'light' | 'dark'
const themes = [{ value: 'system' as const, title: '跟随系统', icon: Laptop }, { value: 'light' as const, title: '浅色', icon: Sun }, { value: 'dark' as const, title: '深色', icon: Moon }]

function CredentialSection() {
  const client = useQueryClient()
  const credentials = useCredentials()
  const [confirmId, setConfirmId] = useState<string | null>(null)
  const [inUse, setInUse] = useState<string[]>([])
  const removal = useMutation({ mutationFn: (id: string) => credentialsAPI.remove(id), networkMode: 'always', retry: false,
    onSuccess: (_, id) => client.setQueryData<Credential[]>(credentialKeys.all, old => old?.filter(item => item.id !== id)),
    onError: (error, id) => { if (error instanceof APIError && error.status === 409) setInUse(previous => [...previous, id]) },
    onSettled: async () => { setConfirmId(null); await client.invalidateQueries({ queryKey: credentialKeys.all }) } })
  return <section className="settings-section" aria-labelledby="credentials-title"><h2 id="credentials-title">凭据</h2><p className="setting-description">密钥保存在系统钥匙串，这里只显示名称；被 API 连接引用的凭据不能删除。</p>
    {credentials.isPending ? <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />正在读取凭据…</div> : credentials.isError ? <div className="mcp-load-error"><p role="alert">{displayError(credentials.error)}</p><button type="button" className="button compact" disabled={credentials.isFetching} onClick={() => { void credentials.refetch() }}><RefreshCw size={13} />重试</button></div> : credentials.data.length ? credentials.data.map(item => {
      const used = inUse.includes(item.id)
      return <div className="setting-row credential-row" key={item.id}><div><h3>{item.name}</h3><p>创建于 {new Date(item.created_at).toLocaleString()}</p>{used && <p id={`credential-in-use-${item.id}`} className="field-error" role="alert">该凭据正被 API 连接引用，无法删除；请先修改或删除相关连接。</p>}{removal.isError && removal.variables === item.id && !used && <p className="field-error" role="alert">{displayError(removal.error)}</p>}</div>{confirmId === item.id ? <div className="editor-actions"><button type="button" className="button compact" disabled={removal.isPending} onClick={() => setConfirmId(null)}>取消</button><button type="button" className="button compact danger" disabled={removal.isPending} onClick={() => removal.mutate(item.id)}>{removal.isPending && <LoaderCircle size={13} className="spin" />}确认删除</button></div> : <button type="button" className="button compact" aria-label={`删除凭据 ${item.name}`} aria-describedby={used ? `credential-in-use-${item.id}` : undefined} disabled={used || removal.isPending} onClick={() => { removal.reset(); setConfirmId(item.id) }}><Trash2 size={13} />删除</button>}</div>
    }) : <p className="setting-description">还没有凭据。添加 API 连接时可以新建。</p>}
  </section>
}

export default function SettingsPage({ theme, onThemeChange, onReset }: { theme: Theme; onThemeChange: (theme: Theme) => void; onReset: () => void }) {
  return <section className="page settings-page" aria-labelledby="settings-title"><div className="page-heading"><div><h1 id="settings-title">设置</h1><p>按照自己的习惯。</p></div></div><div className="settings-content"><fieldset className="appearance-fieldset"><legend>外观</legend><p className="setting-description">选择适合此刻的界面。</p><div className="theme-options">{themes.map(({ value, title, icon: Icon }) => <label className={`theme-option ${theme === value ? 'selected' : ''}`} key={value}><input type="radio" name="appearance" value={value} checked={theme === value} onChange={() => onThemeChange(value)} /><Icon size={22} strokeWidth={1.5} /><span>{title}</span>{theme === value && <Check className="theme-check" size={14} />}</label>)}</div></fieldset><CredentialSection /><section className="settings-section" aria-labelledby="demo-settings-title"><h2 id="demo-settings-title">示例工作区</h2><div className="setting-row"><div><h3>重置示例数据</h3><p>恢复 Tools 与资料示例。真实 MCP 配置不受影响，记忆、API 连接、凭据与 Skills 也不受影响。</p></div><button type="button" className="button" onClick={onReset}><RotateCcw size={15} />重置示例数据</button></div><div className="settings-note"><FlaskConical size={16} /><span>示例更改保存在内存中，刷新页面后重置。MCP 服务、API 连接、凭据、Skills 与记忆由后台持久保存，接入页的客户端记录亦然。</span></div></section><div className="about-preview"><span className="about-brand">Subergar</span><span>P7 · 本地能力管理</span></div></div></section>
}
