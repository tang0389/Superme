import { act, render, screen, waitFor } from '@testing-library/react'
import { onlineManager } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import App from '../src/App'
import { expectOnlyReadOnlyHealthRequests, healthResponse, mockHealth } from './contract-helpers'

let fetchMock: ReturnType<typeof mockHealth>

beforeEach(() => {
  window.history.replaceState({}, '', '/')
  fetchMock = mockHealth()
})

afterEach(() => expectOnlyReadOnlyHealthRequests(fetchMock))

describe('P1a review additions frozen from contract 58e390c', () => {
  it('queries local health while initially offline and never claims connected before a successful response', async () => {
    const previousOnline = onlineManager.isOnline()
    let resolveHealth!: (response: Response) => void
    const deferred = new Promise<Response>((resolve) => { resolveHealth = resolve })
    fetchMock.mockImplementation(() => deferred)
    onlineManager.setOnline(false)
    const view = render(<App />)
    try {
      expect(screen.queryByText('Backend connected', { exact: true })).not.toBeInTheDocument()
      await waitFor(() => expect(fetchMock).toHaveBeenCalled())
      expect(screen.queryByText('Backend connected', { exact: true })).not.toBeInTheDocument()
      await act(async () => {
        resolveHealth(healthResponse({ status: 'ok', instance_id: 'p1a-offline-loopback-instance' }))
      })
      expect(await screen.findByText('Backend connected', { exact: true })).toBeVisible()
      expect(document.body.textContent).not.toContain('p1a-offline-loopback-instance')
    } finally {
      // Release the deferred boundary before cleanup, including an assertion failure.
      await act(async () => {
        resolveHealth(healthResponse({ status: 'ok', instance_id: 'p1a-offline-loopback-instance' }))
      })
      view.unmount()
      onlineManager.setOnline(previousOnline)
    }
  })
})
