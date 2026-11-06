import { useEffect, useState, type FormEvent } from 'react'
import { useIsMutating, useMutation, useQueryClient } from '@tanstack/react-query'
import { LoaderCircle, RefreshCw, Save } from 'lucide-react'
import { displayError } from '../api/mcp'
import { useCredentials, type Credential } from '../api/api'
import { ToolError, toolKeys, toolsAPI, type Tool, type ToolConfig, type ToolFunction } from '../api/tools'
import { ExtrasEditor, parseExtras, rowsFor, type ExtraRow } from './MCPForms'
import { useInWindow } from './Library'

interface Fields { file: string; function: string; interpreter: string; name: string; description: string; cwd: string; extras: ExtraRow[] }
type Field = 'file' | 'function' | 'name' | 'extras'
const fieldsFor = (tool?: Tool, credentials?: Credential[]): Fields => ({ file: tool?.config.file ?? '', function: tool?.config.function ?? '', interpreter: tool?.config.interpreter ?? '', name: tool?.name ?? '', description: tool?.description ?? '', cwd: tool?.config.cwd ?? '', extras: rowsFor(tool?.config.env, credentials) })
function configFor(fields: Fields, credentials: Credential[]): ToolConfig {
  const env = parseExtras(fields.extras, false, credentials)
  const interpreter = fields.interpreter.trim(), cwd = fields.cwd.trim()
  return { file: fields.file.trim(), function: fields.function.trim(), ...(interpreter ? { interpreter } : {}), ...(cwd ? { cwd } : {}), ...(typeof env !== 'string' && Object.keys(env).length ? { env } : {}) }
}

export function ToolForm({ initial, onSaved, onCancel }: { initial?: Tool; onSaved: (tool: Tool) => void; onCancel: () => void }) {
  const client = useQueryClient()
  const credentials = useCredentials().data ?? []
  const [fields, setFields] = useState(() => fieldsFor(initial, credentials))
  const [original, setOriginal] = useState(initial)
  const [validation, setValidation] = useState<{ field: Field; message: string } | null>(null)
  const [checked, setChecked] = useState<string | null>(null)
  const [refreshError, setRefreshError] = useState('')
  // User 2026-11-05: leaving the File box (or choosing a file in the window) lists its functions to pick from; a new Tool
  // takes the function's name until Name is typed.
  const inWindow = useInWindow()
  const [found, setFound] = useState<ToolFunction[] | null>(null)
  const [autoName, setAutoName] = useState(!initial)
  const [advanced] = useState(() => !!(initial?.config.interpreter || initial?.config.cwd || Object.keys(initial?.config.env ?? {}).length))
  const [listed, setListed] = useState('')
  function loadFunctions(path: string) {
    const file = path.trim()
    if (!/^\/.*\.py$/.test(file) || file === listed) return
    setListed(file)
    toolsAPI.functions(file).then(list => setFound(list), () => setFound(null))
  }
  useEffect(() => { if (initial) loadFunctions(initial.config.file) }, [])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (found?.length && !found.some(item => item.name === fields.function)) pick(found[0].name)
  }, [found])  // eslint-disable-line react-hooks/exhaustive-deps
  function chooseFile() {
    window.supermeFilePicked = path => { change('file', path); loadFunctions(path) }
    window.location.href = 'superme-window://pick-file'
  }
  function pick(name: string) { setFields(previous => ({ ...previous, function: name, ...(autoName ? { name } : {}) })); setValidation(null) }
  const key = initial ? ['tool-edit', initial.id] : ['tool-add']
  const pending = useIsMutating({ mutationKey: key }) > 0
  const save = useMutation({ mutationKey: key, mutationFn: async () => {
    const config = configFor(fields, credentials)
    const changed = !original || JSON.stringify(config) !== JSON.stringify(configFor(fieldsFor(original, credentials), credentials))
    const saved = !original ? await toolsAPI.add({ name: fields.name.trim(), description: fields.description, config })
      : await toolsAPI.edit(original.id, { expected_version: original.version, name: fields.name.trim(), description: fields.description, ...(changed ? { config } : {}) })
    if (!changed) return saved
    // Saving a new or changed configuration tests it right away; a failed test leaves its error on the saved Tool.
    try { return await toolsAPI.test(saved.id, saved.version) } catch { return (await toolsAPI.list().catch(() => [saved])).find(item => item.id === saved.id) ?? saved }
  }, networkMode: 'always', retry: false, onSuccess: async tool => {
    client.setQueryData<Tool[]>(toolKeys.all, old => old && [...old.filter(item => item.id !== tool.id), tool])
    await client.invalidateQueries({ queryKey: toolKeys.all })
    onSaved(tool)
  } })
  const blocked = save.error instanceof ToolError && (save.error.status === 409 || save.error.uncertain)
  const invalid = (field: Field) => ({ 'aria-invalid': validation?.field === field, 'aria-describedby': validation?.field === field ? 'mcp-form-error' : undefined })
  function change<K extends keyof Fields>(name: K, value: Fields[K]) { setFields(previous => ({ ...previous, [name]: value })); setValidation(null) }
  function submit(event: FormEvent) {
    event.preventDefault()
    if (pending || blocked) return
    const env = parseExtras(fields.extras, false, credentials)
    const problem: [Field, string] | null = !/^\/.*\.py$/.test(fields.file.trim()) ? ['file', 'Enter the absolute path to a .py file.'] : !/^[A-Za-z_]\w*$/.test(fields.function.trim()) ? ['function', 'Enter the name of a function defined in that file.']
      : !fields.name.trim() ? ['name', 'Enter a tool name.'] : typeof env === 'string' ? ['extras', env] : null
    if (problem) { setValidation({ field: problem[0], message: problem[1] }); return }
    setChecked(null); save.mutate()
  }
  // After a conflict or an unconfirmed write: reload the saved Tool (edit) or show what is saved (add), then allow saving again.
  async function refresh() {
    setRefreshError('')
    try {
      const latest = await toolsAPI.list(), current = latest.find(tool => tool.id === original?.id)
      client.setQueryData(toolKeys.all, latest)
      if (original && !current) throw new ToolError('This tool no longer exists. Refresh the list.')
      if (current) { setOriginal(current); setFields(fieldsFor(current, credentials)) } else setChecked(latest.map(tool => tool.name).join(', ') || 'no tools')
      save.reset()
    } catch (error) { setRefreshError(displayError(error)) }
  }
  return <form className="dialog-form mcp-form" onSubmit={submit} noValidate>
    <label htmlFor="tool-file">File</label><div className="library-path-row"><input id="tool-file" {...invalid('file')} value={fields.file} onChange={event => { change('file', event.target.value); setFound(null); setListed('') }} onBlur={event => loadFunctions(event.target.value)} placeholder="/path/to/tools.py" autoComplete="off" spellCheck={false} />{inWindow && <button type="button" className="button" onClick={chooseFile}>Choose…</button>}</div>
    <p className="field-help">{'Code outside functions runs on every call; keep script code under if __name__ == "__main__":.'}</p>
    <label htmlFor="tool-function">Function</label>{found?.length ? <select id="tool-function" {...invalid('function')} value={fields.function} onChange={event => pick(event.target.value)}>{found.map(item => <option key={item.name} value={item.name}>{item.doc ? `${item.name} · ${item.doc}` : item.name}</option>)}</select>
      : <input id="tool-function" {...invalid('function')} value={fields.function} onChange={event => pick(event.target.value)} placeholder="format_code" autoComplete="off" spellCheck={false} />}
    {found && !found.length && <p className="field-help">No functions found; type the name.</p>}
    <label htmlFor="tool-name">Name</label><input id="tool-name" {...invalid('name')} value={fields.name} onChange={event => { setAutoName(false); change('name', event.target.value) }} maxLength={80} autoComplete="off" />
    <label htmlFor="tool-description">Description <span className="optional">optional</span></label><input id="tool-description" value={fields.description} onChange={event => change('description', event.target.value)} maxLength={500} placeholder="Defaults to the function's docstring" autoComplete="off" />
    <details className="advanced-fields" open={advanced || undefined}><summary>Advanced options</summary>
    <label htmlFor="tool-interpreter">Interpreter <span className="optional">optional</span></label><input id="tool-interpreter" value={fields.interpreter} onChange={event => change('interpreter', event.target.value)} placeholder="Superme's Python 3.12 (default)" autoComplete="off" spellCheck={false} />
    <p className="field-help">Only needed for third-party packages, e.g. /path/.venv/bin/python.</p>
    <label htmlFor="tool-cwd">Working directory <span className="optional">optional</span></label><input id="tool-cwd" value={fields.cwd} onChange={event => change('cwd', event.target.value)} placeholder="Defaults to the file's folder" autoComplete="off" spellCheck={false} />
    <ExtrasEditor rows={fields.extras} header={false} invalid={validation?.field === 'extras'} onChange={rows => change('extras', rows)} />
    </details>
    {(validation || save.isError) && <p id="mcp-form-error" className="field-error" role="alert">{validation?.message || displayError(save.error)}</p>}
    {blocked && <div className="reconcile-box"><button type="button" className="button compact" onClick={() => { void refresh() }}><RefreshCw size={13} />{original ? 'Load latest configuration (replaces draft)' : 'Refresh tool list'}</button>{refreshError && <p className="field-error" role="alert">{refreshError}</p>}</div>}
    {checked && <p className="field-help">Currently saved: {checked}. Check whether this tool is already included before saving again.</p>}
    <div className="dialog-actions"><button type="button" className="button" onClick={onCancel}>Cancel</button><button type="submit" className="button primary" disabled={pending || blocked}>{pending ? <LoaderCircle size={15} className="spin" /> : <Save size={15} />}{pending ? 'Saving and testing…' : 'Save tool'}</button></div>
  </form>
}
