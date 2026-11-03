import * as Dialog from '@radix-ui/react-dialog'
import * as Tooltip from '@radix-ui/react-tooltip'
import { Search, X, Inbox, type LucideIcon } from 'lucide-react'
import { useRef, useState, type CSSProperties, type ReactNode } from 'react'

// P9: a resource's logo when one was found (its own MCP icon or its publisher's), else a letter tile coloured from the name.
const hue = (name: string) => [...name].reduce((sum, char) => (sum * 31 + char.codePointAt(0)!) % 360, 7)
// P9: the favicon of the site behind an https service address (api.example.com -> example.com); the tile falls back to a letter if it fails to load.
export function siteIcon(address: string): string | null {
  try {
    const url = new URL(address)
    if (url.protocol !== 'https:' || /^[\d.]+$|^\[/.test(url.hostname) || !url.hostname.includes('.')) return null
    const labels = url.hostname.split('.')
    return `https://${(labels.length > 2 && ['api', 'mcp', 'gateway'].includes(labels[0]) ? labels.slice(1) : labels).join('.')}/favicon.ico`
  } catch { return null }
}
export function ResourceIcon({ name, icon }: { name: string; icon?: string | null }) {
  const [broken, setBroken] = useState<string | null>(null)
  if (icon && broken !== icon) return <span className="resource-icon logo" aria-hidden="true"><img src={icon} alt="" referrerPolicy="no-referrer" onError={() => setBroken(icon)} /></span>
  return <span className="resource-icon monogram" style={{ '--hue': hue(name) } as CSSProperties} aria-hidden="true"><span className="mcp-monogram">{[...name.trim()][0]?.toLocaleUpperCase() ?? '?'}</span></span>
}

export function Tip({ label, children }: { label: string; children: ReactNode }) {
  return <Tooltip.Root><Tooltip.Trigger asChild>{children}</Tooltip.Trigger><Tooltip.Portal><Tooltip.Content className="tooltip" side="right" sideOffset={10}>{label}<Tooltip.Arrow className="tooltip-arrow" /></Tooltip.Content></Tooltip.Portal></Tooltip.Root>
}

export function IconButton({ label, onClick, children, disabled = false, className = '' }: { label: string; onClick?: () => void; children: ReactNode; disabled?: boolean; className?: string }) {
  return <button type="button" className={`icon-button ${className}`} aria-label={label} title={label} onClick={onClick} disabled={disabled}>{children}</button>
}

export function Modal({ open, onOpenChange, title, description, children, className = '' }: { open: boolean; onOpenChange: (open: boolean) => void; title: string; description: string; children: ReactNode; className?: string }) {
  const returnFocus = useRef<HTMLElement | null>(null)
  return <Dialog.Root open={open} onOpenChange={onOpenChange}>
    <Dialog.Portal>
      <Dialog.Overlay className="dialog-overlay" />
      <Dialog.Content className={`dialog-content ${className}`} onOpenAutoFocus={() => { returnFocus.current = document.activeElement instanceof HTMLElement ? document.activeElement : null }} onCloseAutoFocus={event => { event.preventDefault(); if (returnFocus.current?.isConnected) returnFocus.current.focus() }}>
        <div className="dialog-heading"><Dialog.Title>{title}</Dialog.Title><Dialog.Close asChild><button type="button" className="icon-button" aria-label={`Close ${title}`} title="Close"><X size={18} /></button></Dialog.Close></div>
        <Dialog.Description className="dialog-description">{description}</Dialog.Description>
        {children}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}

export function SearchField({ value, onChange, placeholder, label }: { value: string; onChange: (value: string) => void; placeholder: string; label: string }) {
  return <div className="search-field"><Search size={17} aria-hidden="true" /><input type="search" aria-label={label} value={value} onChange={event => onChange(event.target.value)} placeholder={placeholder} />{value && <IconButton label="Clear search" onClick={() => onChange('')}><X size={15} /></IconButton>}</div>
}

export function EmptyState({ title, detail, icon: Icon = Inbox }: { title: string; detail?: string; icon?: LucideIcon }) {
  return <div className="empty-state"><span className="empty-icon"><Icon size={26} strokeWidth={1.4} /></span><h3>{title}</h3>{detail && <p>{detail}</p>}</div>
}
