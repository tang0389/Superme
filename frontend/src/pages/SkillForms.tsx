import { useState, type FormEvent } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { FolderInput, LoaderCircle } from 'lucide-react'
import { SkillError, skillKeys, skillsAPI, type FolderImport, type Skill } from '../api/skills'
import { displayError } from '../api/mcp'

const REASONS: Record<string, string> = { skill_exists: 'already imported', skill_invalid: 'invalid SKILL.md', skill_too_large: 'too large', skill_copy_failed: 'copy failed' }
// P9: one line for the Resources notice after a folder import.
export function folderSummary(result: FolderImport): string {
  const skipped = result.skipped.map(item => `${item.path} (${REASONS[item.code] ?? item.message})`)
  const updated = result.updated.length ? ` Updated ${result.updated.length} imported from here before.` : ''
  return `Imported ${result.items.length} new skill${result.items.length === 1 ? '' : 's'}; new skills start disabled.${updated}${skipped.length ? ` Skipped ${skipped.length}: ${skipped.join(', ')}.` : ''}`
}

export function SkillForm({ onSaved, onImported, onCancel }: { onSaved: (skill: Skill) => void; onImported: (summary: string) => void; onCancel: () => void }) {
  const client = useQueryClient()
  const [path, setPath] = useState('')
  const [validation, setValidation] = useState('')
  const save = useMutation({ mutationKey: ['skill-add'], mutationFn: (value: string) => skillsAPI.add(value), networkMode: 'always', retry: false,
    onSuccess: async result => {
      if ('items' in result) { await client.invalidateQueries({ queryKey: skillKeys.all }); onImported(folderSummary(result)); return }
      client.setQueryData(skillKeys.detail(result.id), result); await client.invalidateQueries({ queryKey: skillKeys.all }); onSaved(result)
    },
    onError: async error => { if (error instanceof SkillError && (error.status === 409 || error.uncertain)) await client.invalidateQueries({ queryKey: skillKeys.all }) } })
  const uncertain = save.error instanceof SkillError && save.error.uncertain
  const pending = save.isPending
  const failed = !!validation || save.isError
  function submit(event: FormEvent) {
    event.preventDefault()
    if (pending || uncertain) return
    if (!path.trim()) return setValidation('Enter a skill folder, a folder that holds skills, or a GitHub address.')
    setValidation(''); save.mutate(path.trim())
  }
  // The typed path stays in place after a refusal; only the fixed text for the refusal code is shown.
  return <form className="dialog-form mcp-form" onSubmit={submit} noValidate>
    <label htmlFor="skill-path">Skill folder or GitHub address</label><input id="skill-path" aria-invalid={failed} aria-describedby={failed ? 'skill-form-error' : 'skill-path-help'} value={path} onChange={event => { setPath(event.target.value); setValidation('') }} placeholder="Folder of skills, or owner/repo" autoComplete="off" spellCheck={false} />
    <p id="skill-path-help" className="field-help">Superme keeps its own copy; import again to update. New skills start disabled.</p>
    {failed && <p id="skill-form-error" className="field-error" role="alert">{validation || displayError(save.error)}</p>}
    {uncertain && <p className="field-help">Close the dialog and refresh the list to check before deciding whether to resubmit.</p>}
    <div className="dialog-actions"><button type="button" className="button" onClick={onCancel}>Cancel</button><button type="submit" className="button primary" disabled={pending || uncertain}>{pending ? <LoaderCircle size={15} className="spin" /> : <FolderInput size={15} />}{pending ? 'Importing…' : 'Import'}</button></div>
  </form>
}
