import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import App from '../src/App'
import { formScope, navigate } from './contract-helpers'
import { dto, expectNoContractViolations, expectNoServerText, mockSkills, skillsRoot, source, sourcePath } from './skills-fixture'

type User = ReturnType<typeof userEvent.setup>
beforeEach(() => window.history.replaceState({}, '', '/'))
afterEach(expectNoContractViolations)
function skills() { return within(screen.getByRole('region', { name: 'Skills' })) }
function copyRegion() { return within(screen.getByRole('region', { name: 'SKILL.md source' })) }
async function openSkill(user: User, name: string) {
  const actions = screen.getAllByRole('button', { name })
  expect(actions).toHaveLength(1)
  await user.click(actions[0])
}
async function importPath(user: User, path: string) {
  const field = screen.getByRole('textbox', { name: 'Skill folder or GitHub address' })
  await user.clear(field)
  await user.type(field, path)
  await user.click(screen.getByRole('button', { name: 'Import' }))
}

describe('skills user flow with strict HTTP/DTO fixtures', () => {
  it('imports a skill directory, enables it without a test, and loads the SKILL.md copy only when the detail opens', async () => {
    const fixture = mockSkills({ sources: { [sourcePath]: source() } })
    const user = userEvent.setup()
    render(<App />)
    await waitFor(() => expect(fixture.state.calls.some((call) => call.path === skillsRoot)).toBe(true))
    expect(skills().queryByText('Sample', { exact: true })).not.toBeInTheDocument()
    expect(skills().queryAllByRole('switch')).toHaveLength(0)
    await user.click(skills().getByRole('button', { name: 'Add Skill' }))
    expect(screen.getByRole('combobox', { name: 'Resource type' })).toHaveValue('Skills')
    expect(screen.getByText(/^Superme keeps its own copy/)).toBeVisible()
    await importPath(user, sourcePath)
    const toggle = await skills().findByRole('switch', { name: 'Enable pdf-tools' })
    expect(toggle).toBeEnabled()
    expect(toggle).toHaveAttribute('aria-checked', 'false')
    expect(fixture.mutations()).toEqual([{ method: 'POST', path: skillsRoot, body: { path: sourcePath } }])
    expect(fixture.state.skills[0]).toMatchObject({ enabled: false, status: 'stopped', skill_name: 'pdf-tools' })
    await user.click(toggle)
    await waitFor(() => expect(skills().getByRole('switch', { name: 'Enable pdf-tools' })).toHaveAttribute('aria-checked', 'true'))
    expect(skills().getByText('Enabled', { exact: true })).toBeVisible()
    const id = fixture.state.skills[0].id
    expect(fixture.mutations()[1]).toEqual({ method: 'PUT', path: `${skillsRoot}/${id}/enabled`, body: { expected_version: 1, enabled: true } })
    expect(fixture.state.calls.some((call) => call.path.endsWith('/content'))).toBe(false)
    await openSkill(user, 'pdf-tools')
    expect(formScope().getByText(sourcePath, { exact: true })).toBeVisible()
    expect(formScope().getByText('3 files · 2.0 KiB', { exact: true })).toBeVisible()
    expect(formScope().getByText(/Clients can use this skill while it is on/)).toBeVisible()
    const copy = await copyRegion().findByText(/Use scripts\/extract\.py to extract the text/)
    expect(copy.tagName).toBe('PRE')
    expect(copy).toHaveTextContent('name: pdf-tools')
    expect(fixture.state.calls.filter((call) => call.path === `${skillsRoot}/${id}/content`)).toHaveLength(1)
  })

  it('keeps the typed path after each refused import and shows only the fixed text for the refusal code', async () => {
    const fixture = mockSkills({ skills: [dto()], sources: { [sourcePath]: source(), '/skills/broken': 'invalid', '/skills/huge': 'too_large' } })
    const user = userEvent.setup()
    render(<App />)
    await skills().findByRole('switch', { name: 'Enable pdf-tools' })
    await user.click(screen.getByRole('button', { name: 'Add resource' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Resource type' }), 'Skills')
    await user.click(screen.getByRole('button', { name: 'Import' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/Enter /)
    expect(fixture.mutations()).toHaveLength(0)
    const refusals: Array<[string, string]> = [
      ['/skills/missing', 'Path does not exist or is not a directory.'],
      ['/skills/broken', 'No valid SKILL.md found. Its frontmatter needs a name (lowercase letters, digits and single hyphens, at most 64) and a description (at most 1024 characters).'],
      ['/skills/huge', 'The skill directory exceeds the size limit.'],
      [sourcePath, 'A skill with this name already exists.'],
    ]
    for (const [path, text] of refusals) {
      await importPath(user, path)
      expect(await screen.findByText(text, { exact: true })).toBeVisible()
      const field = screen.getByRole('textbox', { name: 'Skill folder or GitHub address' })
      expect(field).toHaveValue(path)
      expect(field).toHaveAttribute('aria-invalid', 'true')
      expectNoServerText()
    }
    expect(fixture.mutations().map((call) => call.body)).toEqual(refusals.map(([path]) => ({ path })))
    expect(fixture.state.skills).toHaveLength(1)
    await user.keyboard('{Escape}')
    expect(skills().getAllByRole('switch')).toHaveLength(1)
  })

  it('reimports with the reread version after a conflict, refreshes the copy, and refuses a renamed source', async () => {
    const fixture = mockSkills({ skills: [dto()], sources: { [sourcePath]: source() } })
    fixture.state.conflict = true
    const user = userEvent.setup()
    render(<App />)
    await skills().findByRole('switch', { name: 'Enable pdf-tools' })
    await openSkill(user, 'pdf-tools')
    await copyRegion().findByText(/extract the text/)
    await user.click(screen.getByRole('button', { name: 'Reimport' }))
    expect(await screen.findByText('Configuration has changed. Refresh and retry.', { exact: true })).toBeVisible()
    const detail = `${skillsRoot}/${dto().id}`
    await waitFor(() => expect(fixture.state.calls.filter((call) => call.method === 'GET' && call.path === detail).length).toBeGreaterThan(1))
    fixture.state.sources[sourcePath] = source({ description: 'Works with PDFs and scans', file_count: 4, byte_count: 4096 })
    await user.click(screen.getByRole('button', { name: 'Reimport' }))
    expect(await screen.findByText(/Reimported from the source folder/)).toBeVisible()
    expect(await formScope().findByText('4 files · 4.0 KiB', { exact: true })).toBeVisible()
    expect(await copyRegion().findByText(/description: Works with PDFs and scans/)).toBeVisible()
    expect(fixture.mutations().map((call) => `${call.method} ${call.path} ${call.body!.expected_version}`)).toEqual([`POST ${detail}/reimport 1`, `POST ${detail}/reimport 2`])
    expect(fixture.state.skills[0]).toMatchObject({ version: 3, description: 'Works with PDFs and scans', enabled: false })
    fixture.state.sources[sourcePath] = source({ name: 'renamed-skill' })
    await user.click(screen.getByRole('button', { name: 'Reimport' }))
    expect(await screen.findByText(/No valid SKILL\.md found/)).toBeVisible()
    expectNoServerText()
    expect(fixture.state.skills[0]).toMatchObject({ skill_name: 'pdf-tools', version: 3 })
    expect(copyRegion().getByText(/description: Works with PDFs and scans/)).toBeVisible()
  })

  it('deletes a skill only after confirmation and leaves the source directory untouched', async () => {
    const fixture = mockSkills({ skills: [dto({ enabled: true, status: 'ready' })], sources: { [sourcePath]: source() } })
    const user = userEvent.setup()
    render(<App />)
    expect(await skills().findByRole('switch', { name: 'Enable pdf-tools' })).toHaveAttribute('aria-checked', 'true')
    await openSkill(user, 'pdf-tools')
    await user.click(screen.getByRole('button', { name: 'Delete' }))
    expect(formScope().getByText(/source directory is untouched/)).toBeVisible()
    await user.click(formScope().getByRole('button', { name: 'Cancel' }))
    expect(fixture.mutations()).toHaveLength(0)
    await user.click(screen.getByRole('button', { name: 'Delete' }))
    await user.click(formScope().getByRole('button', { name: 'Confirm delete' }))
    await waitFor(() => expect(skills().queryByRole('switch', { name: 'Enable pdf-tools' })).not.toBeInTheDocument())
    expect(screen.getByText('Skill deleted.', { exact: true })).toBeVisible()
    expect(skills().getByText('No Skills yet', { exact: true })).toBeVisible()
    expect(fixture.mutations().map((call) => `${call.method} ${call.path}`)).toEqual([`DELETE ${skillsRoot}/${dto().id}`])
    expect(fixture.state.skills).toHaveLength(0)
    expect(fixture.state.sources[sourcePath]).toEqual(source())
  })

  it('distinguishes a skills list failure from a real empty list, retries on request, and keeps samples out of Skills', async () => {
    const fixture = mockSkills()
    fixture.state.listFailure = true
    const user = userEvent.setup()
    render(<App />)
    expect(await skills().findByRole('alert')).toHaveTextContent(/failed|unavailable|not ready/)
    expect(skills().queryAllByRole('switch')).toHaveLength(0)
    expect(skills().queryByText(/No .+ yet/)).not.toBeInTheDocument()
    fixture.state.listFailure = false
    await user.click(skills().getByRole('button', { name: /Retry/ }))
    await waitFor(() => expect(skills().queryByRole('alert')).not.toBeInTheDocument())
    expect(skills().getByText('No Skills yet', { exact: true })).toBeVisible()
    expect(within(screen.getByRole('region', { name: 'Tools' })).queryByText('Sample', { exact: true })).not.toBeInTheDocument()  // Tools are real
    expect(screen.getByText(/MCP, API, Skills and Tools are saved to the local backend/)).toBeVisible()
    await navigate(user, 'Settings')
    expect(screen.queryByText(/Restores Skills/)).not.toBeInTheDocument()
    expect(screen.queryByText(/sample/i)).not.toBeInTheDocument()  // the sample reset section is gone
    expect(fixture.mutations()).toHaveLength(0)
  })
})
