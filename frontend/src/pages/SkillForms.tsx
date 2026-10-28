import { useState, type FormEvent } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { FolderInput, LoaderCircle } from 'lucide-react'
import { SkillError, skillKeys, skillsAPI, type Skill } from '../api/skills'
import { displayError } from '../api/mcp'

export function SkillForm({ onSaved, onCancel }: { onSaved: (skill: Skill) => void; onCancel: () => void }) {
  const client = useQueryClient()
  const [path, setPath] = useState('')
  const [validation, setValidation] = useState('')
  const save = useMutation({ mutationKey: ['skill-add'], mutationFn: (value: string) => skillsAPI.add(value), networkMode: 'always', retry: false,
    onSuccess: async skill => { client.setQueryData(skillKeys.detail(skill.id), skill); await client.invalidateQueries({ queryKey: skillKeys.all }); onSaved(skill) },
    onError: async error => { if (error instanceof SkillError && (error.status === 409 || error.uncertain)) await client.invalidateQueries({ queryKey: skillKeys.all }) } })
  const uncertain = save.error instanceof SkillError && save.error.uncertain
  const failed = !!validation || save.isError
  function submit(event: FormEvent) {
    event.preventDefault()
    if (save.isPending || uncertain) return
    if (!path.trim()) return setValidation('Enter the absolute path of the skill directory.')
    setValidation(''); save.mutate(path.trim())
  }
  // The typed path stays in place after a refusal; only the fixed text for the refusal code is shown.
  return <form className="dialog-form mcp-form" onSubmit={submit} noValidate>
    <label htmlFor="skill-path">Skill directory</label><input id="skill-path" aria-invalid={failed} aria-describedby={failed ? 'skill-form-error' : 'skill-path-help'} value={path} onChange={event => { setPath(event.target.value); setValidation('') }} placeholder="/Users/me/skills/pdf-tools" autoComplete="off" spellCheck={false} />
    <p id="skill-path-help" className="field-help">Copied to the local backend; the original directory is untouched. The directory must contain a SKILL.md whose frontmatter name equals the directory name.</p>
    {failed && <p id="skill-form-error" className="field-error" role="alert">{validation || displayError(save.error)}</p>}
    {uncertain && <p className="field-help">Close the dialog and refresh the list to check before deciding whether to resubmit.</p>}
    <div className="dialog-actions"><button type="button" className="button" onClick={onCancel}>Cancel</button><button type="submit" className="button primary" disabled={save.isPending || uncertain}>{save.isPending ? <LoaderCircle size={15} className="spin" /> : <FolderInput size={15} />}{save.isPending ? 'Importing…' : 'Import skill'}</button></div>
  </form>
}
