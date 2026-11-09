import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import { expectNoContractViolations, folderDto, libraryRoot, mockLibrary, tree } from './p6-library-fixture'

beforeEach(() => window.history.replaceState({}, '', '/library'))
afterEach(expectNoContractViolations)
const browser = () => within(screen.getByRole('complementary', { name: 'Library browser' }))
const reader = () => within(screen.getByRole('article', { name: 'Reader' }))
const crumbs = () => within(screen.getByRole('group', { name: 'Breadcrumbs' }))
const item = (name: string) => browser().findByRole('button', { name: new RegExp(`^${name.replace('.', '\\.')}`) })

describe('P6 Library user flow over the frozen HTTP contract (§5, §7)', () => {
  it('adds a folder by path in the browser (no window picker) and opens it', async () => {
    const fixture = mockLibrary()
    const user = userEvent.setup()
    render(<App />)
    expect(await browser().findByText('No folders yet', { exact: true })).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Add folder' }))
    expect(screen.queryByRole('button', { name: 'Choose…' })).not.toBeInTheDocument()
    await user.type(screen.getByLabelText('Folder path'), '/fixture/Docs')
    await user.type(screen.getByLabelText(/^Name/), 'Docs')
    await user.type(screen.getByLabelText(/^Description/), 'Team notes')
    await user.click(screen.getByRole('button', { name: 'Add' }))
    expect(await reader().findByRole('heading', { name: 'Docs' })).toBeVisible()
    expect(fixture.library().filter((call) => call.method !== 'GET')).toEqual([{ method: 'POST', path: `${libraryRoot}/folders`, query: {}, body: { path: '/fixture/Docs', name: 'Docs', description: 'Team notes' } }])
    expect(await item('notes')).toBeVisible()
    expect(fixture.state.folders).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Copy path' })).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Show in Finder' })).not.toBeInTheDocument()
  })

  it('browses into a subdirectory with breadcrumbs, dirs first, and does not render the folder guide (v0.21.1, user 2026-11-09)', async () => {
    const fixture = mockLibrary({ folders: [folderDto()] })
    const user = userEvent.setup()
    render(<App />)
    await user.click(await item('Docs'))
    expect(await reader().findByRole('heading', { name: 'Docs' })).toBeVisible()
    expect(reader().queryByRole('heading', { name: 'Docs guide' })).toBeNull()
    const names = () => browser().getAllByRole('button').filter((button) => !button.closest('[aria-label="Breadcrumbs"]')).map((button) => button.textContent ?? '').filter((text) => /^(notes|zeta|readme\.md|guide\.md|plain\.txt|target note\.md)/.test(text))
    expect(names().map((text) => text.split(/text ·/)[0])).toEqual(['notes', 'zeta', 'readme.md'])
    await user.click(await item('notes'))
    expect(await item('guide.md')).toBeVisible()
    expect(names().map((text) => text.split(/text ·/)[0])).toEqual(['guide.md', 'plain.txt', 'target note.md'])
    expect(crumbs().getByRole('button', { name: 'notes' })).toBeVisible()
    expect(fixture.library().filter((call) => call.path.endsWith('/entries')).map((call) => call.query.path ?? '')).toEqual(['', 'notes'])
    await user.click(crumbs().getByRole('button', { name: 'Docs' }))
    expect(await item('zeta')).toBeVisible()
    expect(fixture.library().every((call) => call.method === 'GET')).toBe(true)
  })

  it('renders markdown without raw HTML, jumps to an <a id> anchor, and follows a [[link]] by file-name search', async () => {
    const scrolled: Element[] = []
    vi.spyOn(HTMLElement.prototype, 'scrollIntoView').mockImplementation(function (this: Element) { scrolled.push(this) })
    const fixture = mockLibrary({ folders: [folderDto()] })
    const user = userEvent.setup()
    render(<App />)
    await user.click(await item('Docs'))
    await user.click(await item('notes'))
    await user.click(await item('guide.md'))
    expect(await reader().findByRole('heading', { name: 'Guide page', level: 1 })).toBeVisible()
    expect(reader().getByRole('heading', { name: 'Setup', level: 2 })).toBeVisible()
    expect(document.getElementById('rawhtml')).toBeNull()
    expect(document.querySelector('.reader-pane b')).toBeNull()
    // Supervisor addendum 2026-10-29 (user request): TeX renders through KaTeX; focus mode covers the window until Escape.
    expect(document.querySelector('.reader-pane .katex')).not.toBeNull()
    expect(reader().queryByText('$$E = mc^2$$')).toBeNull()
    await user.click(reader().getByRole('button', { name: 'Focus mode' }))
    expect(screen.getByRole('article', { name: 'Reader' })).toHaveClass('reader-focused')
    await user.keyboard('{Escape}')
    expect(screen.getByRole('article', { name: 'Reader' })).not.toHaveClass('reader-focused')
    await user.click(reader().getByRole('link', { name: 'jump down' }))
    await waitFor(() => expect(scrolled.length).toBeGreaterThan(0))
    expect(scrolled.at(-1)!.getAttribute('data-anchor') ?? scrolled.at(-1)!.id).toBe('setup')
    expect(fixture.reads()).toEqual(['notes/guide.md'])
    await user.click(reader().getByRole('link', { name: 'Target Note' }))
    expect(await reader().findByRole('heading', { name: 'Target heading' })).toBeVisible()
    const search = fixture.library().find((call) => call.path === `${libraryRoot}/search`)!
    expect(search.query.q.toLowerCase()).toContain('target note')
    expect(search.query.folder).toBe('Docs')
    expect(fixture.reads()).toEqual(['notes/guide.md', 'notes/target note.md'])
  })

  it('opens a search result in the reader', async () => {
    const fixture = mockLibrary({ folders: [folderDto()] })
    const user = userEvent.setup()
    render(<App />)
    await item('Docs')
    await user.type(screen.getByRole('searchbox', { name: 'Search library' }), 'reached WIKI')
    const hit = await browser().findByRole('button', { name: /target note\.md.*Line 3/ })
    expect(fixture.library().filter((call) => call.path === `${libraryRoot}/search`).at(-1)!.query.q).toBe('reached WIKI')
    await user.click(hit)
    expect(await reader().findByRole('heading', { name: 'Target heading' })).toBeVisible()
    expect(reader().getByText('Reached through the wiki link.')).toBeVisible()
    expect(fixture.reads()).toEqual(['notes/target note.md'])
  })

  // Supervisor addendum 2026-10-29 (user request): saved web pages render in a script-free sandbox with local images and CSS inlined.
  it('renders a saved html page in a sandboxed iframe without scripts, inlining local images and stylesheets', async () => {
    const extra = { 'notes/page.html': '<html><head><link rel="stylesheet" href="style.css"></head><body><script>parent.pwned = 1</script><p>Saved page body \\(x^2\\)</p><img src="img/pic.png" alt="pic"></body></html>', 'notes/style.css': 'p { color: rebeccapurple }', 'notes/img/': '', 'notes/img/pic.png': 'PNGDATA' }
    Object.assign(tree, extra)
    try {
      mockLibrary({ folders: [folderDto()] })
      const user = userEvent.setup()
      render(<App />)
      await user.click(await item('Docs'))
      await user.click(await item('notes'))
      await user.click(await item('page.html'))
      const frame = await waitFor(() => { const found = reader().getByTitle('page.html'); expect(found.getAttribute('srcdoc')).toContain('Saved page body'); return found })
      const html = frame.getAttribute('srcdoc')!
      expect(frame.getAttribute('sandbox')).toBe('')
      expect(html).not.toContain('<script')
      expect(html).toContain('rebeccapurple')
      expect(html).toMatch(/src="data:[^"]+"/)
      expect(html).toContain('<math') // raw TeX left by MathJax-at-load pages is rendered to MathML before sandboxing
      expect((window as { pwned?: number }).pwned).toBeUndefined()
    } finally {
      for (const key of Object.keys(extra)) delete tree[key]
    }
  })
})
