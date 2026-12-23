import { useEffect, useState, type FormEvent } from 'react'
import { useIsMutating, useMutation, useQueryClient } from '@tanstack/react-query'
import { LoaderCircle, Plus, Save } from 'lucide-react'
import { APIError, capabilities, connectionKeys, connectionsAPI, credentialKeys, credentialsAPI, isObject, methods, useCredentials, type APIConnection, type Auth, type Capability, type Credential, type Endpoint, type EndpointInput, type Method } from '../api/api'
import { displayError, originOf } from '../api/mcp'

interface EndpointDraft { name: string; method: Method; path: string; capability: '' | Capability; description: string; sample: string; schema: string; enabled: boolean }
interface Fields { name: string; description: string; base_url: string; authType: Auth['type']; headerName: string; credentialId: string; credentialName: string; secret: string; headers: string; endpoints: EndpointDraft[] }
type Validation = { field: string; message: string }
const text = (value: unknown) => value === null ? '' : JSON.stringify(value, null, 2)
const draftFor = (endpoint?: Endpoint): EndpointDraft => ({ name: endpoint?.name ?? '', method: endpoint?.method ?? 'POST', path: endpoint?.path ?? '', capability: endpoint?.capability ?? '', description: endpoint?.description ?? '', sample: text(endpoint?.sample ?? null), schema: text(endpoint?.input_schema ?? null), enabled: endpoint?.enabled ?? true })
const fieldsFor = (item?: APIConnection): Fields => ({ name: item?.name ?? '', description: item?.description ?? '', base_url: item?.base_url ?? '', authType: item?.auth.type ?? 'none', headerName: item?.auth.type === 'header' ? item.auth.name : '', credentialId: item && item.auth.type !== 'none' ? item.auth.credential_id : '', credentialName: '', secret: '', headers: Object.entries(item?.headers ?? {}).map(([name, value]) => `${name}: ${value}`).join('\n'), endpoints: (item?.endpoints ?? []).map(draftFor) })
const authFor = (fields: Fields, credentialId: string): Auth => fields.authType === 'none' ? { type: 'none' } : fields.authType === 'bearer' ? { type: 'bearer', credential_id: credentialId } : { type: 'header', name: fields.headerName.trim(), credential_id: credentialId }
const same = (left: unknown, right: unknown) => JSON.stringify(left) === JSON.stringify(right)
function parseJSON(value: string): Record<string, unknown> | null | undefined {
  if (!value.trim()) return null
  try { const parsed: unknown = JSON.parse(value); return isObject(parsed) ? parsed : undefined } catch { return undefined }
}
function parseHeaders(value: string): Record<string, string> | undefined {
  const headers: Record<string, string> = {}
  for (const line of value.split(/\r?\n/).filter(item => item.trim())) {
    const at = line.indexOf(':')
    if (at <= 0 || !line.slice(0, at).trim()) return undefined
    headers[line.slice(0, at).trim()] = line.slice(at + 1).trim()
  }
  return headers
}
function parseEndpoints(drafts: EndpointDraft[]): EndpointInput[] | Validation {
  const endpoints: EndpointInput[] = []
  for (const [index, draft] of drafts.entries()) {
    if (!draft.name.trim() || !draft.path.trim()) return { field: `endpoint-${index}`, message: `Enter the name and path of endpoint ${index + 1}.` }
    const sample = parseJSON(draft.sample), input_schema = parseJSON(draft.schema)
    if (sample === undefined || input_schema === undefined) return { field: `endpoint-${index}`, message: `The sample request and input schema of endpoint ${index + 1} must be JSON objects.` }
    endpoints.push({ name: draft.name.trim(), method: draft.method, path: draft.path.trim(), description: draft.description, capability: draft.capability || null, input_schema, sample, enabled: draft.enabled })
  }
  return endpoints
}

// `focus` names the endpoint clicked in Resources; the form scrolls to its fields and marks them.
export function APIForm({ initial, focus, onSaved, onCancel }: { initial?: APIConnection; focus?: string; onSaved: (item: APIConnection) => void; onCancel: () => void }) {
  const client = useQueryClient()
  const credentials = useCredentials()
  const [fields, setFields] = useState(() => fieldsFor(initial))
  const [focused] = useState(() => focus === undefined ? -1 : initial?.endpoints.findIndex(endpoint => endpoint.name === focus) ?? -1)
  useEffect(() => {  // after the dialog's own initial focus on the first field
    if (focused < 0) return
    const timer = setTimeout(() => { const input = document.getElementById(`api-endpoint-${focused}-name`); input?.closest('fieldset')?.scrollIntoView?.({ block: 'start' }); input?.focus({ preventScroll: true }) })
    return () => clearTimeout(timer)
  }, [focused])
  const [original, setOriginal] = useState(initial)
  const [validation, setValidation] = useState<Validation | null>(null)
  const [created, setCreated] = useState<Credential | null>(null)
  const [refreshError, setRefreshError] = useState('')
  const [confirmedFor, setConfirmedFor] = useState('')  // the new host the saved credential may go to
  const origin = originOf(fields.base_url)
  const moved = !!original && original.auth.type !== 'none' && fields.authType !== 'none' && fields.credentialId === original.auth.credential_id && !!origin && origin !== originOf(original.base_url)
  const savePending = useIsMutating({ mutationKey: initial ? ['api-edit', initial.id] : ['api-add'] }) > 0
  const save = useMutation({ mutationKey: initial ? ['api-edit', initial.id] : ['api-add'], mutationFn: async (input: { headers: Record<string, string>; endpoints: EndpointInput[] }) => {
    let credentialId = fields.credentialId
    if (fields.authType !== 'none' && credentialId === 'new') {
      // The secret leaves component state as soon as the request is issued, whatever the outcome.
      const item = await credentialsAPI.add({ name: fields.credentialName.trim(), secret: fields.secret }).finally(() => setFields(previous => ({ ...previous, secret: '' })))
      credentialId = item.id
      setCreated(item)
      setFields(previous => ({ ...previous, credentialId: item.id, credentialName: '' }))
      client.setQueryData<Credential[]>(credentialKeys.all, old => [...(old ?? []).filter(entry => entry.id !== item.id), item])
    }
    const auth = authFor(fields, credentialId)
    const body = { name: fields.name.trim(), description: fields.description, base_url: fields.base_url.trim(), ...input }
    if (!original) return connectionsAPI.add({ ...body, auth })
    const base = fieldsFor(original)
    return connectionsAPI.edit(original.id, { expected_version: original.version, name: body.name, description: body.description, ...(body.base_url !== original.base_url ? { base_url: body.base_url } : {}), ...(same(auth, authFor(base, base.credentialId)) ? {} : { auth }), ...(same(body.headers, parseHeaders(base.headers)) ? {} : { headers: body.headers }), ...(same(body.endpoints, parseEndpoints(base.endpoints)) ? {} : { endpoints: body.endpoints }), ...(moved ? { keep_secrets: true } : {}) })
  }, networkMode: 'always', retry: false, onSuccess: async item => {
    client.setQueryData(connectionKeys.detail(item.id), item)
    await Promise.all([client.invalidateQueries({ queryKey: connectionKeys.all }), client.invalidateQueries({ queryKey: credentialKeys.all })])
    onSaved(item)
  }, onError: async error => {
    await client.invalidateQueries({ queryKey: credentialKeys.all })
    if (error instanceof APIError && (error.status === 409 || error.uncertain)) await client.invalidateQueries({ queryKey: connectionKeys.all })
  } })
  const uncertain = save.error instanceof APIError && save.error.uncertain
  const conflict = save.error instanceof APIError && save.error.status === 409
  function change<K extends keyof Fields>(key: K, value: Fields[K]) { setFields(previous => ({ ...previous, [key]: value })); setValidation(null) }
  function changeEndpoint<K extends keyof EndpointDraft>(index: number, key: K, value: EndpointDraft[K]) { change('endpoints', fields.endpoints.map((draft, at) => at === index ? { ...draft, [key]: value } : draft)) }
  const invalid = (field: string) => ({ 'aria-invalid': validation?.field === field, 'aria-describedby': validation?.field === field ? 'api-form-error' : undefined })
  function submit(event: FormEvent) {
    event.preventDefault()
    if (savePending || conflict || uncertain) return
    const fail = (field: string, message: string) => setValidation({ field, message })
    if (!fields.name.trim()) return fail('name', 'Enter a connection name.')
    if (!fields.base_url.trim()) return fail('base_url', 'Enter a service address.')
    if (fields.authType === 'header' && !fields.headerName.trim()) return fail('headerName', 'Enter the authentication header name.')
    if (fields.authType !== 'none' && !fields.credentialId) return fail('credential', 'Select or create a credential.')
    if (fields.authType !== 'none' && fields.credentialId === 'new' && (!fields.credentialName.trim() || !fields.secret)) return fail('secret', 'Enter a credential name and secret.')
    if (moved && confirmedFor !== origin) return fail('credential', 'Confirm that the saved credential may be sent to the new address, or select another.')
    const headers = parseHeaders(fields.headers)
    if (!headers) return fail('headers', 'Static headers use the form "Name: value", one per line.')
    const endpoints = parseEndpoints(fields.endpoints)
    if (!Array.isArray(endpoints)) return fail(endpoints.field, endpoints.message)
    setValidation(null); save.mutate({ headers, endpoints })
  }
  async function refresh() {
    setRefreshError('')
    try { const latest = await connectionsAPI.get(original!.id); client.setQueryData(connectionKeys.detail(latest.id), latest); setOriginal(latest); setFields(fieldsFor(latest)); save.reset() }
    catch (error) { setRefreshError(displayError(error)) }
  }
  return <form className="dialog-form mcp-form" onSubmit={submit} noValidate>
    <label htmlFor="api-name">Connection name</label><input id="api-name" {...invalid('name')} value={fields.name} onChange={event => change('name', event.target.value)} maxLength={80} autoComplete="off" />
    <label htmlFor="api-description">Description <span className="optional">optional</span></label><input id="api-description" value={fields.description} onChange={event => change('description', event.target.value)} maxLength={500} autoComplete="off" />
    <label htmlFor="api-base-url">Service address</label><input id="api-base-url" type="url" {...invalid('base_url')} value={fields.base_url} onChange={event => change('base_url', event.target.value)} placeholder="https://api.example.com/v1" autoComplete="off" spellCheck={false} /><p className="field-help">Non-loopback addresses must use https. Saving only registers the connection; nothing goes online.</p>
    <label htmlFor="api-auth">Authentication</label><select id="api-auth" value={fields.authType} onChange={event => change('authType', event.target.value as Auth['type'])}><option value="none">No authentication</option><option value="bearer">Bearer token</option><option value="header">Custom header</option></select>
    {fields.authType === 'header' && <><label htmlFor="api-header-name">Authentication header name</label><input id="api-header-name" {...invalid('headerName')} value={fields.headerName} onChange={event => change('headerName', event.target.value)} placeholder="X-API-Key" autoComplete="off" spellCheck={false} /></>}
    {fields.authType !== 'none' && <><label htmlFor="api-credential">Credential</label><select id="api-credential" {...invalid('credential')} value={fields.credentialId} onChange={event => change('credentialId', event.target.value)}><option value="">Select a credential</option>{(credentials.data ?? []).map(item => <option key={item.id} value={item.id}>{item.name}</option>)}<option value="new">New credential…</option></select>
      {credentials.isError && <p className="field-help">Could not load credentials: {displayError(credentials.error)} You can still create a new one.</p>}
      {fields.credentialId === 'new' && <><label htmlFor="api-credential-name">Credential name</label><input id="api-credential-name" {...invalid('secret')} value={fields.credentialName} onChange={event => change('credentialName', event.target.value)} maxLength={80} autoComplete="off" /><label htmlFor="api-secret">Secret</label><input id="api-secret" type="password" {...invalid('secret')} value={fields.secret} onChange={event => change('secret', event.target.value)} autoComplete="new-password" spellCheck={false} /><p className="field-help">The secret goes only to the system keychain; this field is cleared on submit and never shown again.</p></>}
      {created && <p className="field-help" role="status">Credential "{created.name}" was created and is selected; the connection is not saved yet, so you can retry.</p>}</>}
    {moved && <label className="retry-confirm"><input type="checkbox" checked={confirmedFor === origin} onChange={event => { setConfirmedFor(event.target.checked ? origin : ''); setValidation(null) }} />Send the saved credential to {origin}</label>}
    <div className="tools-heading endpoints-heading"><h3>Endpoints</h3><button type="button" className="button compact" onClick={() => change('endpoints', [...fields.endpoints, draftFor()])}><Plus size={13} />Add endpoint</button></div>
    <p className="field-help">Each endpoint becomes one gateway tool; the sample request is used only for testing, and the hub forwards it as is without parsing the protocol.</p>
    {fields.endpoints.map((draft, index) => <fieldset className={`endpoint-fieldset ${index === focused ? 'focused' : ''}`} key={index}><legend>Endpoint {index + 1}</legend>
      <label htmlFor={`api-endpoint-${index}-name`}>Name</label><input id={`api-endpoint-${index}-name`} {...invalid(`endpoint-${index}`)} value={draft.name} onChange={event => changeEndpoint(index, 'name', event.target.value)} maxLength={64} autoComplete="off" spellCheck={false} />
      <label htmlFor={`api-endpoint-${index}-method`}>Method</label><select id={`api-endpoint-${index}-method`} value={draft.method} onChange={event => changeEndpoint(index, 'method', event.target.value as Method)}>{methods.map(method => <option key={method}>{method}</option>)}</select>
      <label htmlFor={`api-endpoint-${index}-path`}>Path</label><input id={`api-endpoint-${index}-path`} value={draft.path} onChange={event => changeEndpoint(index, 'path', event.target.value)} placeholder="/embeddings" autoComplete="off" spellCheck={false} />
      <label htmlFor={`api-endpoint-${index}-capability`}>Capability</label><select id={`api-endpoint-${index}-capability`} value={draft.capability} onChange={event => changeEndpoint(index, 'capability', event.target.value as EndpointDraft['capability'])}><option value="">None</option>{capabilities.map(item => <option key={item}>{item}</option>)}</select>
      <label htmlFor={`api-endpoint-${index}-description`}>Description <span className="optional">optional</span></label><input id={`api-endpoint-${index}-description`} value={draft.description} onChange={event => changeEndpoint(index, 'description', event.target.value)} maxLength={500} autoComplete="off" />
      <label htmlFor={`api-endpoint-${index}-sample`}>Sample request JSON</label><textarea id={`api-endpoint-${index}-sample`} rows={4} value={draft.sample} onChange={event => changeEndpoint(index, 'sample', event.target.value)} placeholder={'{ "input": "hello" }'} spellCheck={false} />
      <details className="advanced-fields"><summary>Advanced</summary><label htmlFor={`api-endpoint-${index}-schema`}>Input schema JSON <span className="optional">optional</span></label><textarea id={`api-endpoint-${index}-schema`} rows={4} value={draft.schema} onChange={event => changeEndpoint(index, 'schema', event.target.value)} spellCheck={false} /></details>
      <div className="endpoint-row-actions"><label className="retry-confirm"><input type="checkbox" checked={draft.enabled} onChange={event => changeEndpoint(index, 'enabled', event.target.checked)} />Expose to Agents</label><button type="button" className="text-button" onClick={() => change('endpoints', fields.endpoints.filter((_, at) => at !== index))}>Remove endpoint {index + 1}</button></div>
    </fieldset>)}
    <details className="advanced-fields"><summary>Advanced options</summary><label htmlFor="api-headers">Static headers (one per line, "Name: value")<span className="optional">optional</span></label><textarea id="api-headers" rows={3} {...invalid('headers')} value={fields.headers} onChange={event => change('headers', event.target.value)} spellCheck={false} /><p className="field-help">Secrets are injected only through credentials; never write them here.</p></details>
    {initial && <p className="form-note">After the address, authentication or static headers change, the connection is disabled and needs a new test; changing only the name, description or endpoints keeps the test result.</p>}
    {(validation || save.isError) && <p id="api-form-error" className="field-error" role="alert">{validation?.message || displayError(save.error)}</p>}
    {uncertain && <p className="field-help">Close the dialog and refresh the list to check before deciding whether to resubmit.</p>}
    {conflict && original && <div className="reconcile-box"><button type="button" className="button compact" onClick={() => { void refresh() }}>Load latest configuration (replaces draft)</button>{refreshError && <p className="field-error" role="alert">{refreshError}</p>}</div>}
    <div className="dialog-actions"><button type="button" className="button" onClick={onCancel}>Cancel</button><button type="submit" className="button primary" disabled={savePending || conflict || uncertain}>{savePending ? <LoaderCircle size={15} className="spin" /> : <Save size={15} />}{savePending ? 'Saving…' : 'Save connection'}</button></div>
  </form>
}
