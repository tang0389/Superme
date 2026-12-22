import { useEffect, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Modal } from './components'
import { clientKeys, clientsAPI, useClientMutation, useClients, type Client } from './api/clients'
import { displayError } from './api/mcp'
import { clientLogo } from './clientLogo'

export function ApprovalButtons({ client }: { client: Client }) {
  const answer = useClientMutation(client.name, (enabled: boolean) => clientsAPI.enabled(client.name, enabled))
  return <>
    {answer.isError && <p role="alert" className="field-error">{displayError(answer.error)}</p>}
    <button type="button" className="button compact" aria-label={`Don't allow ${client.name}`} disabled={answer.isPending} onClick={() => answer.mutate(false)}>Don't allow</button>
    <button type="button" className="button primary compact" aria-label={`Allow ${client.name}`} disabled={answer.isPending} onClick={() => answer.mutate(true)}>Allow</button>
  </>
}

const key = (client: Client) => JSON.stringify([client.name, client.first_seen])

/** Asks about each new client. The macOS window looks for waiting clients, comes to the front and sends `superme-clients`;
 * a browser tab shows them on the Clients page only. */
export default function ClientApproval() {
  const [asked, setAsked] = useState(false)
  useEffect(() => {
    const ask = () => setAsked(true)
    window.addEventListener('superme-clients', ask)
    return () => window.removeEventListener('superme-clients', ask)
  }, [])
  return asked ? <Question /> : null
}

function Question() {
  const queryClient = useQueryClient()
  const clients = useClients()
  const [later, setLater] = useState<string[]>([])
  useEffect(() => {
    const refresh = () => { void queryClient.invalidateQueries({ queryKey: clientKeys.all }) }
    window.addEventListener('superme-clients', refresh)
    return () => window.removeEventListener('superme-clients', refresh)
  }, [queryClient])
  const client = clients.data?.find(entry => entry.pending && !later.includes(key(entry)))
  if (!client) return null
  // The window may come up while the user is typing elsewhere, so no button has the focus.
  return <Modal key={key(client)} className="approval-dialog" icon={<span className="install-logo"><img src={clientLogo(client.name)} alt="" /></span>} open focusFirst={false} onOpenChange={open => { if (!open) setLater([...later, key(client)]) }} title="New client needs your approval" description={`“${client.name}” would like to access Superme.`}>
    <div className="dialog-actions"><ApprovalButtons client={client} /></div>
  </Modal>
}
