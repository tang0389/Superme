import { ArrowUpRight, Command, Hourglass, Plug, Sparkles, Terminal } from 'lucide-react'

const clients = [
  { name: 'ChatGPT', subtitle: '桌面客户端', icon: Sparkles },
  { name: 'Claude Code', subtitle: '命令行客户端', icon: Terminal },
  { name: 'Codex', subtitle: '编程助手', icon: Command },
]

export default function ConnectionsPage() {
  return <section className="page connections-page" aria-labelledby="connections-title"><div className="page-heading"><div><h1 id="connections-title">接入</h1><p>让熟悉的 Agent 共用一个工作区。</p></div><Plug className="heading-decoration" size={23} strokeWidth={1.4} /></div><div className="client-section-heading"><span>客户端</span><span>接入状态</span></div><div className="client-list">{clients.map(({ name, subtitle, icon: Icon }) => <div className="client-row" key={name}><span className="client-icon"><Icon size={25} strokeWidth={1.5} /></span><div className="client-name"><h2>{name}</h2><p>{subtitle}</p></div><span className="pending-badge"><span className="small-dot" />待验证</span><button type="button" className="button compact" disabled aria-describedby="client-verification-note">连接<ArrowUpRight size={14} /></button></div>)}</div><div className="verification-note" id="client-verification-note"><Hourglass size={18} strokeWidth={1.5} /><div><h3>等待实机验收</h3><p>安装与连接将在客户端实机验收后开放。</p></div></div></section>
}
