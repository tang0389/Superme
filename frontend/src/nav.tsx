// P20c §4 (user 2026-11-16): Back and Forward over the places the user went to: a page, and inside it what the page keeps under its
// key (Library: folder, directory, file, Files / Graph, the selected node; Memory: entry, topic, view). At most 50 steps; a reload starts
// again. Filters, searches, edits, deletes and dialogs are not places, and nothing moves while a dialog is open.
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { useLocation, useNavigate, useNavigationType } from 'react-router-dom'

type States = Record<string, unknown>
interface Entry { path: string; states: States }
interface Steps { entries: Entry[]; index: number; moves: number }
interface Nav { entry: Entry; moves: number; set: (key: string, next: (previous: unknown) => unknown, replace?: boolean) => void; back: () => void; forward: () => void; canBack: boolean; canForward: boolean }
const LIMIT = 50
const Context = createContext<Nav | null>(null)
const same = (a: Entry, b: Entry) => a.path === b.path && JSON.stringify(a.states) === JSON.stringify(b.states)
function step(steps: Steps, entry: Entry, replace = false): Steps {
  const current = steps.entries[steps.index]
  if (same(current, entry)) return steps
  if (replace) return { ...steps, entries: steps.entries.map((item, at) => at === steps.index ? entry : item) }
  const entries = [...steps.entries.slice(0, steps.index + 1), entry].slice(-LIMIT)  // going somewhere new drops what Forward had
  return { ...steps, entries, index: entries.length - 1 }
}

export function NavProvider({ children }: { children: ReactNode }) {
  const location = useLocation(), navigate = useNavigate(), kind = useNavigationType()
  const [steps, setSteps] = useState<Steps>(() => ({ entries: [{ path: location.pathname, states: {} }], index: 0, moves: 0 }))
  const entry = steps.entries[steps.index]
  // A page the user opened is a step and a redirect (/resources, unknown paths) corrects it; the page Back or Forward lands on is opened
  // by the effect below and already matches.
  useEffect(() => { setSteps(previous => previous.entries[previous.index].path === location.pathname ? previous
    : step(previous, { path: location.pathname, states: previous.entries[previous.index].states }, kind === 'REPLACE')) }, [location.pathname])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (entry.path !== location.pathname) navigate(entry.path, { replace: true }) }, [entry.path])  // eslint-disable-line react-hooks/exhaustive-deps
  const move = useCallback((by: number) => setSteps(previous => { const index = Math.min(Math.max(previous.index + by, 0), previous.entries.length - 1)
    return index === previous.index ? previous : { ...previous, index, moves: previous.moves + 1 } }), [])
  const set = useCallback((key: string, next: (previous: unknown) => unknown, replace = false) => setSteps(previous => {
    const current = previous.entries[previous.index]
    return step(previous, { path: current.path, states: { ...current.states, [key]: next(current.states[key]) } }, replace)
  }), [])
  // Cmd+[ and Cmd+] here and in a browser; the window's View menu sends the same as events. Not while a dialog is open over the page,
  // except a node's details (v0.30.1, user 2026-11-18): there they step through the nodes visited.
  useEffect(() => {
    const free = () => [...document.querySelectorAll('[role="dialog"]')].every(dialog => dialog.classList.contains('nav-through'))
    const key = (event: KeyboardEvent) => { if ((event.metaKey || event.ctrlKey) && !event.altKey && (event.key === '[' || event.key === ']')) { event.preventDefault(); if (free()) move(event.key === '[' ? -1 : 1) } }
    const back = () => { if (free()) move(-1) }, forward = () => { if (free()) move(1) }
    window.addEventListener('keydown', key); window.addEventListener('superme-back', back); window.addEventListener('superme-forward', forward)
    return () => { window.removeEventListener('keydown', key); window.removeEventListener('superme-back', back); window.removeEventListener('superme-forward', forward) }
  }, [move])
  const value = useMemo<Nav>(() => ({ entry, moves: steps.moves, set, back: () => move(-1), forward: () => move(1), canBack: steps.index > 0, canForward: steps.index < steps.entries.length - 1 }), [entry, set, move, steps])
  return <Context.Provider value={value}>{children}</Context.Provider>
}

export function useNav() {
  const nav = useContext(Context)
  if (!nav) throw new Error('useNav needs NavProvider')
  return nav
}

// A page's place, kept in the current step: setting it goes somewhere (a new step), or with replace corrects where the user already is.
export function usePlace<T>(key: string, initial: T): [T, (next: T | ((previous: T) => T), replace?: boolean) => void] {
  const { entry, set } = useNav()
  const value = key in entry.states ? entry.states[key] as T : initial
  const update = useCallback((next: T | ((previous: T) => T), replace = false) =>
    set(key, previous => typeof next === 'function' ? (next as (previous: T) => T)(previous === undefined ? initial : previous as T) : next, replace), [key, set])  // eslint-disable-line react-hooks/exhaustive-deps
  return [value, update]
}
