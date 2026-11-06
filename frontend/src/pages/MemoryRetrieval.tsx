import { useState, type FormEvent } from 'react'
import { Check, LoaderCircle, RefreshCw, Save } from 'lucide-react'
import { Modal } from '../components'
import { displayError } from '../api/mcp'
import { memoryAPI, useRetrieval, useRetrievalMutation, type Layer, type LayerConfig, type ModelRef, type Ranking, type Retrieval, type RetrievalEndpoint } from '../api/memory'

// User 2026-11-06: industry terms, and these four one-line texts are the only helper text here.
const layerName: Record<Layer, string> = { semantic: 'Semantic search', graph: 'Knowledge graph' }
const layerHelp: Record<Layer, string> = { semantic: 'Search by meaning.', graph: 'Entities and relationships, extracted by an LLM.' }
const SENT = 'Entries are sent to this API.'
const NO_ENDPOINT = 'Register an API first.'
// [field, label, min, max, step] per contract §4; step 1 means a whole number.
const rankingFields: Array<[keyof Ranking, string, number, number, number]> = [['top_k', 'Top K', 1, 20, 1], ['keyword_weight', 'Keyword weight', 0, 1, 0.05], ['semantic_weight', 'Semantic weight', 0, 1, 0.05], ['graph_weight', 'Graph weight', 0, 1, 0.05], ['max_depth', 'Max depth', 1, 2, 1],
  ['entity_threshold', 'Entity match threshold', 0.5, 0.99, 0.01], ['duplicate_threshold', 'Duplicate threshold', 0.5, 0.99, 0.01], ['min_similarity', 'Min similarity', 0, 0.9, 0.05], ['recency_weight', 'Recency weight', 0, 1, 0.05], ['half_life_days', 'Half-life (days)', 7, 3650, 1]]
const keyOf = (ref: Pick<ModelRef, 'resource_id' | 'endpoint'> | null | undefined) => ref ? JSON.stringify([ref.resource_id, ref.endpoint]) : ''
const refOf = (key: string) => { const [resource_id, endpoint] = JSON.parse(key) as [string, string]; return { resource_id, endpoint } }

function Picker({ id, label, value, wanted, endpoints, optional = false, onChange }: { id: string; label: string; value: string; wanted: string; endpoints: RetrievalEndpoint[]; optional?: boolean; onChange: (value: string) => void }) {
  const sorted = [...endpoints].sort((a, b) => Number(b.capability === wanted) - Number(a.capability === wanted))
  return <><label htmlFor={id}>{label}{optional && <span className="optional">optional</span>}</label>
    <select id={id} value={value} onChange={event => onChange(event.target.value)}><option value="">{optional ? 'None' : 'Choose a model'}</option>{sorted.map(item => <option key={keyOf(item)} value={keyOf(item)}>{item.label}</option>)}</select></>
}

/** Choosing the models for one layer; saving tests them on the spot and turns the layer on only if the test passes. */
function LayerForm({ layer, data, onDone }: { layer: Layer; data: Retrieval; onDone: () => void }) {
  const known = (ref: ModelRef | null) => ref && data.endpoints.some(item => keyOf(item) === keyOf(ref)) ? keyOf(ref) : ''
  const [model, setModel] = useState(() => (layer === 'semantic' ? known(data.semantic.embedding) : known(data.graph.model)) || keyOf(data.endpoints.find(item => item.capability === (layer === 'semantic' ? 'embed' : 'generate'))))
  const [rerank, setRerank] = useState(() => known(data.semantic.rerank))
  const [keywords, setKeywords] = useState(data.graph.query_keywords)
  const [missing, setMissing] = useState(false)
  const save = useRetrievalMutation((input: { version: number; config: LayerConfig }) => memoryAPI.enable(layer, input.version, input.config), `${layer}-on`)
  function submit(event: FormEvent) {
    event.preventDefault()
    if (save.isPending) return
    if (!model) return setMissing(true)
    const config: LayerConfig = layer === 'semantic' ? { embedding: refOf(model), rerank: rerank ? refOf(rerank) : null } : { model: refOf(model), query_keywords: keywords }
    save.mutate({ version: data.version, config }, { onSuccess: onDone })
  }
  const change = (set: (value: string) => void) => (value: string) => { set(value); setMissing(false); save.reset() }
  return <form className="dialog-form mcp-form" onSubmit={submit} noValidate>
    {!data.endpoints.length && <p className="field-help">{NO_ENDPOINT}</p>}
    {layer === 'semantic' ? <><Picker id="retrieval-embedding" label="Embedding model" value={model} wanted="embed" endpoints={data.endpoints} onChange={change(setModel)} /><Picker id="retrieval-rerank" label="Rerank model" value={rerank} wanted="rerank" endpoints={data.endpoints} optional onChange={change(setRerank)} /></>
      : <><Picker id="retrieval-model" label="Extraction model" value={model} wanted="generate" endpoints={data.endpoints} onChange={change(setModel)} /><label className="retry-confirm"><input type="checkbox" checked={keywords} onChange={event => { setKeywords(event.target.checked); save.reset() }} />Extract query keywords</label></>}
    {(missing || save.isError) && <p className="field-error" role="alert">{missing ? `Choose ${layer === 'semantic' ? 'an embedding' : 'an extraction'} model.` : displayError(save.error)}</p>}
    <div className="dialog-actions"><button type="button" className="button" onClick={onDone}>Cancel</button><button type="submit" className="button primary" disabled={save.isPending || !data.endpoints.length}>{save.isPending ? <LoaderCircle size={15} className="spin" /> : <Check size={15} />}{save.isPending ? 'Testing…' : 'Test and enable'}</button></div>
  </form>
}

function LayerRow({ layer, data, onConfigure }: { layer: Layer; data: Retrieval; onConfigure: () => void }) {
  const state = data[layer]
  const off = useRetrievalMutation((version: number) => memoryAPI.disable(layer, version), `${layer}-off`)
  const reindex = useRetrievalMutation((version: number) => memoryAPI.reindex(layer, version), `${layer}-reindex`)
  const models: Array<[string, ModelRef | null]> = layer === 'semantic' ? [['Embedding model', data.semantic.embedding], ['Rerank model', data.semantic.rerank]] : [['Extraction model', data.graph.model]]
  const counts: Array<[string, number]> = [['Indexed', state.indexed], ['Pending', state.pending], ['Failed', state.failed], ...(layer === 'graph' ? [['Entities', data.graph.entities], ['Relationships', data.graph.relationships]] as Array<[string, number]> : [])]
  const error = off.error ?? reindex.error
  function flip() { off.reset(); reindex.reset(); if (state.enabled) off.mutate(data.version); else onConfigure() }
  return <section className="retrieval-layer" aria-label={layerName[layer]}>
    <div className="resource-row"><span className="resource-name"><span>{layerName[layer]}</span><small>{layerHelp[layer]}</small></span>
      <button type="button" role="switch" aria-checked={state.enabled} aria-label={layerName[layer]} disabled={off.isPending || (!state.enabled && !data.endpoints.length)} className={`switch ${state.enabled ? 'checked' : ''}`} onClick={flip}><span /></button></div>
    {state.enabled && <>
      <div className="detail-facts">{models.map(([label, ref]) => <div key={label}><span>{label}</span><strong>{ref?.label ?? 'None'}</strong></div>)}</div>
      <div className="retrieval-stats">{counts.map(([label, count]) => <span key={label}>{label} <strong>{count}</strong></span>)}
        <button type="button" className="button compact" disabled={reindex.isPending} onClick={() => { off.reset(); reindex.mutate(data.version) }}><RefreshCw size={13} className={reindex.isPending ? 'spin' : ''} />Reindex</button></div>
      {state.last_error && <p className="endpoint-result failed">Last error: {state.last_error}</p>}
    </>}
    {error && <p className="field-error" role="alert">{displayError(error)}</p>}
  </section>
}

function RankingForm({ data }: { data: Retrieval }) {
  const [draft, setDraft] = useState<Partial<Record<keyof Ranking, string>>>({})
  const [invalid, setInvalid] = useState('')
  const save = useRetrievalMutation((input: { version: number; ranking: Ranking }) => memoryAPI.ranking(input.version, input.ranking), 'ranking')
  const value = (key: keyof Ranking) => draft[key] ?? String(data.ranking[key])
  const dirty = rankingFields.some(([key]) => value(key).trim() === '' || Number(value(key)) !== data.ranking[key])
  function submit(event: FormEvent) {
    event.preventDefault()
    if (save.isPending) return
    const ranking = { ...data.ranking }
    for (const [key, label, min, max, step] of rankingFields) {
      const number = Number(value(key))
      if (value(key).trim() === '' || !Number.isFinite(number) || number < min || number > max || (step === 1 && !Number.isInteger(number))) return setInvalid(`${label} must be between ${min} and ${max}.`)
      ranking[key] = number
    }
    setInvalid('')
    save.mutate({ version: data.version, ranking }, { onSuccess: () => setDraft({}) })
  }
  return <form className="mcp-tools dialog-form mcp-form" onSubmit={submit} noValidate aria-labelledby="retrieval-ranking">
    <div className="tools-heading"><h3 id="retrieval-ranking">Ranking</h3></div>
    <div className="ranking-grid">{rankingFields.map(([key, label, min, max, step]) => <div key={key}><label htmlFor={`ranking-${key}`}>{label}</label>
      <input id={`ranking-${key}`} type="number" inputMode="decimal" min={min} max={max} step={step} value={value(key)} aria-invalid={invalid.startsWith(label)} onChange={event => { setDraft(previous => ({ ...previous, [key]: event.target.value })); setInvalid(''); save.reset() }} /></div>)}</div>
    {(invalid || save.isError) && <p className="field-error" role="alert">{invalid || displayError(save.error)}</p>}
    <div className="editor-save-row"><span className="save-state">{save.isSuccess && !dirty && <><Check size={14} />Saved</>}</span><button type="submit" className="button primary" disabled={!dirty || save.isPending}>{save.isPending ? <LoaderCircle size={15} className="spin" /> : <Save size={15} />}Save</button></div>
  </form>
}

function RetrievalPanel() {
  const query = useRetrieval()
  const [configuring, setConfiguring] = useState<Layer | null>(null)
  const data = query.data
  if (query.isPending) return <div className="mcp-loading" role="status"><LoaderCircle size={17} className="spin" />Loading…</div>
  if (!data) return <div className="mcp-load-error"><p role="alert">{displayError(query.error)}</p><button type="button" className="button compact" disabled={query.isFetching} onClick={() => { void query.refetch() }}><RefreshCw size={13} />Retry</button></div>
  return <>
    {query.isError && <p className="field-error" role="alert">{displayError(query.error)}</p>}
    <section className="retrieval-layer" aria-label="Keyword search"><div className="resource-row"><span className="resource-name"><span>Keyword search</span></span><span className="type-label">Always on</span></div></section>
    <LayerRow layer="semantic" data={data} onConfigure={() => setConfiguring('semantic')} />
    <LayerRow layer="graph" data={data} onConfigure={() => setConfiguring('graph')} />
    {!data.endpoints.length && <p className="field-help">{NO_ENDPOINT}</p>}
    <RankingForm data={data} />
    <Modal open={!!configuring} onOpenChange={open => { if (!open) setConfiguring(null) }} title={configuring ? layerName[configuring] : ''} description={SENT} className="mcp-dialog">{configuring && <LayerForm layer={configuring} data={data} onDone={() => setConfiguring(null)} />}</Modal>
  </>
}

export function RetrievalDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  return <Modal open={open} onOpenChange={onOpenChange} title="Retrieval" description="" className="mcp-dialog">{open && <RetrievalPanel />}</Modal>
}
