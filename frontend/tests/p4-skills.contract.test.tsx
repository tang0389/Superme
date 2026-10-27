import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import App from '../src/App'
import { formScope, navigate } from './contract-helpers'
import { dto, expectNoContractViolations, expectNoServerText, mockSkills, skillsRoot, source, sourcePath } from './p4-skills-fixture'

type User = ReturnType<typeof userEvent.setup>
beforeEach(() => window.history.replaceState({}, '', '/'))
afterEach(expectNoContractViolations)
function skills() { return within(screen.getByRole('region', { name: 'Skills' })) }
function copyRegion() { return within(screen.getByRole('region', { name: 'SKILL.md 原文' })) }
async function openSkill(user: User, name: string) {
  const actions = screen.getAllByRole('button', { name })
  expect(actions).toHaveLength(1)
  await user.click(actions[0])
}
async function importPath(user: User, path: string) {
  const field = screen.getByRole('textbox', { name: '技能目录' })
  await user.clear(field)
  await user.type(field, path)
  await user.click(screen.getByRole('button', { name: '导入技能' }))
}

describe('P4 frozen skills user flow with strict HTTP/DTO fixtures', () => {
  it('imports a skill directory, enables it without a test, and loads the SKILL.md copy only when the detail opens', async () => {
    const fixture = mockSkills({ sources: { [sourcePath]: source() } })
    const user = userEvent.setup()
    render(<App />)
    await waitFor(() => expect(fixture.state.calls.some((call) => call.path === skillsRoot)).toBe(true))
    expect(skills().queryByText('示例', { exact: true })).not.toBeInTheDocument()
    expect(skills().queryAllByRole('switch')).toHaveLength(0)
    await user.click(skills().getByRole('button', { name: '添加 Skill' }))
    expect(screen.getByRole('combobox', { name: '资源类型' })).toHaveValue('Skills')
    expect(screen.getByText(/^复制到本地后台，不会修改原目录/)).toBeVisible()
    await importPath(user, sourcePath)
    const toggle = await skills().findByRole('switch', { name: '启用 pdf-tools' })
    expect(toggle).toBeEnabled()
    expect(toggle).toHaveAttribute('aria-checked', 'false')
    expect(fixture.mutations()).toEqual([{ method: 'POST', path: skillsRoot, body: { path: sourcePath } }])
    expect(fixture.state.skills[0]).toMatchObject({ enabled: false, status: 'stopped', skill_name: 'pdf-tools' })
    await user.click(toggle)
    await waitFor(() => expect(skills().getByRole('switch', { name: '启用 pdf-tools' })).toHaveAttribute('aria-checked', 'true'))
    expect(skills().getByText('已启用', { exact: true })).toBeVisible()
    const id = fixture.state.skills[0].id
    expect(fixture.mutations()[1]).toEqual({ method: 'PUT', path: `${skillsRoot}/${id}/enabled`, body: { expected_version: 1, enabled: true } })
    expect(fixture.state.calls.some((call) => call.path.endsWith('/content'))).toBe(false)
    await openSkill(user, 'pdf-tools')
    expect(formScope().getByText(sourcePath, { exact: true })).toBeVisible()
    expect(formScope().getByText('3 个文件 · 2.0 KiB', { exact: true })).toBeVisible()
    expect(formScope().getByText(/启用只影响后续接入导出/)).toBeVisible()
    const copy = await copyRegion().findByText(/使用 scripts\/extract\.py 抽取文本/)
    expect(copy.tagName).toBe('PRE')
    expect(copy).toHaveTextContent('name: pdf-tools')
    expect(fixture.state.calls.filter((call) => call.path === `${skillsRoot}/${id}/content`)).toHaveLength(1)
  })

  it('keeps the typed path after each refused import and shows only the fixed text for the refusal code', async () => {
    const fixture = mockSkills({ skills: [dto()], sources: { [sourcePath]: source(), '/skills/broken': 'invalid', '/skills/huge': 'too_large' } })
    const user = userEvent.setup()
    render(<App />)
    await skills().findByRole('switch', { name: '启用 pdf-tools' })
    await user.click(screen.getByRole('button', { name: '添加资源' }))
    await user.selectOptions(screen.getByRole('combobox', { name: '资源类型' }), 'Skills')
    await user.click(screen.getByRole('button', { name: '导入技能' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/请输入/)
    expect(fixture.mutations()).toHaveLength(0)
    const refusals: Array<[string, string]> = [
      ['/skills/missing', '路径不存在或不是目录'],
      ['/skills/broken', 'SKILL.md 头部无效（需要 name 与 description，且 name 等于目录名）'],
      ['/skills/huge', '技能目录超过体量上限'],
      [sourcePath, '同名技能已存在'],
    ]
    for (const [path, text] of refusals) {
      await importPath(user, path)
      expect(await screen.findByText(text, { exact: true })).toBeVisible()
      const field = screen.getByRole('textbox', { name: '技能目录' })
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
    await skills().findByRole('switch', { name: '启用 pdf-tools' })
    await openSkill(user, 'pdf-tools')
    await copyRegion().findByText(/抽取文本/)
    await user.click(screen.getByRole('button', { name: '重新导入' }))
    expect(await screen.findByText('配置已更新，请刷新后重试', { exact: true })).toBeVisible()
    const detail = `${skillsRoot}/${dto().id}`
    await waitFor(() => expect(fixture.state.calls.filter((call) => call.method === 'GET' && call.path === detail).length).toBeGreaterThan(1))
    fixture.state.sources[sourcePath] = source({ description: '处理 PDF 与扫描件的技能', file_count: 4, byte_count: 4096 })
    await user.click(screen.getByRole('button', { name: '重新导入' }))
    expect(await screen.findByText(/已从来源目录重新导入/)).toBeVisible()
    expect(await formScope().findByText('4 个文件 · 4.0 KiB', { exact: true })).toBeVisible()
    expect(await copyRegion().findByText(/description: 处理 PDF 与扫描件的技能/)).toBeVisible()
    expect(fixture.mutations().map((call) => `${call.method} ${call.path} ${call.body!.expected_version}`)).toEqual([`POST ${detail}/reimport 1`, `POST ${detail}/reimport 2`])
    expect(fixture.state.skills[0]).toMatchObject({ version: 3, description: '处理 PDF 与扫描件的技能', enabled: false })
    fixture.state.sources[sourcePath] = source({ name: 'renamed-skill' })
    await user.click(screen.getByRole('button', { name: '重新导入' }))
    expect(await screen.findByText(/SKILL\.md 头部无效/)).toBeVisible()
    expectNoServerText()
    expect(fixture.state.skills[0]).toMatchObject({ skill_name: 'pdf-tools', version: 3 })
    expect(copyRegion().getByText(/description: 处理 PDF 与扫描件的技能/)).toBeVisible()
  })

  it('deletes a skill only after confirmation and leaves the source directory untouched', async () => {
    const fixture = mockSkills({ skills: [dto({ enabled: true, status: 'ready' })], sources: { [sourcePath]: source() } })
    const user = userEvent.setup()
    render(<App />)
    expect(await skills().findByRole('switch', { name: '启用 pdf-tools' })).toHaveAttribute('aria-checked', 'true')
    await openSkill(user, 'pdf-tools')
    await user.click(screen.getByRole('button', { name: '删除' }))
    expect(formScope().getByText(/不会修改来源目录/)).toBeVisible()
    await user.click(formScope().getByRole('button', { name: '取消' }))
    expect(fixture.mutations()).toHaveLength(0)
    await user.click(screen.getByRole('button', { name: '删除' }))
    await user.click(formScope().getByRole('button', { name: '确认删除' }))
    await waitFor(() => expect(skills().queryByRole('switch', { name: '启用 pdf-tools' })).not.toBeInTheDocument())
    expect(screen.getByText('技能已删除。', { exact: true })).toBeVisible()
    expect(skills().getByText('还没有 Skill', { exact: true })).toBeVisible()
    expect(fixture.mutations().map((call) => `${call.method} ${call.path}`)).toEqual([`DELETE ${skillsRoot}/${dto().id}`])
    expect(fixture.state.skills).toHaveLength(0)
    expect(fixture.state.sources[sourcePath]).toEqual(source())
  })

  it('distinguishes a skills list failure from a real empty list, retries on request, and keeps samples out of Skills', async () => {
    const fixture = mockSkills()
    fixture.state.listFailure = true
    const user = userEvent.setup()
    render(<App />)
    expect(await skills().findByRole('alert')).toHaveTextContent(/失败|不可用|未就绪/)
    expect(skills().queryAllByRole('switch')).toHaveLength(0)
    expect(skills().queryByText(/还没有/)).not.toBeInTheDocument()
    fixture.state.listFailure = false
    await user.click(skills().getByRole('button', { name: /重试/ }))
    await waitFor(() => expect(skills().queryByRole('alert')).not.toBeInTheDocument())
    expect(skills().getByText('还没有 Skill', { exact: true })).toBeVisible()
    expect(within(screen.getByRole('region', { name: 'Tools' })).getByText('示例', { exact: true })).toBeVisible()
    expect(screen.getByText(/MCP、API 与 Skills 保存到本地后台/)).toBeVisible()
    await navigate(user, '设置')
    expect(screen.queryByText(/恢复 Skills/)).not.toBeInTheDocument()
    expect(screen.getByText(/Skills 也不受影响/)).toBeVisible()
    expect(fixture.mutations()).toHaveLength(0)
  })
})
