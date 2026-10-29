import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import {
  expectOnlyReadOnlyHealthRequests, healthResponse, mockHealth, navigate,
} from './contract-helpers'

let fetchMock: ReturnType<typeof mockHealth>

beforeEach(() => {
  window.history.replaceState({}, '', '/')
  fetchMock = mockHealth()
})

afterEach(() => expectOnlyReadOnlyHealthRequests(fetchMock))

describe('P1a real health boundary represented by deterministic fetch fixtures', () => {
  it('shows connected only for a valid health result and reveals its instance only in requested diagnostics', async () => {
    const user = userEvent.setup()
    render(<App />)
    expect(await screen.findByText('Backend connected', { exact: true })).toBeVisible()
    expect(document.body.textContent).not.toContain('p1a-test-instance')
    expect(document.body.textContent).not.toContain('instance_id')
    expect(document.body.textContent).not.toContain('"status"')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Connection diagnostics' }))
    expect(await screen.findByText(/p1a-test-instance/)).toBeVisible()
    await user.click(screen.getByRole('button', { name: /Close/ }))
    expect(document.body.textContent).not.toContain('p1a-test-instance')
    await user.click(screen.getByRole('button', { name: 'Connection diagnostics' }))
    await user.keyboard('{Escape}')
    expect(document.body.textContent).not.toContain('p1a-test-instance')
  })

  it('treats non-2xx as unavailable even when the JSON body looks healthy', async () => {
    fetchMock.mockResolvedValue(healthResponse({ status: 'ok', instance_id: 'must-not-connect' }, 503))
    render(<App />)
    expect(await screen.findByText('Backend unavailable', { exact: true })).toBeVisible()
    expect(screen.queryByText('Backend connected', { exact: true })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Retry/ })).toBeEnabled()
    expect(document.body.textContent).not.toContain('must-not-connect')
  })

  it.each([
    ['a non-ok status', { status: 'error', instance_id: 'invalid-result' }],
    ['a missing instance ID', { status: 'ok' }],
    ['a non-string instance ID', { status: 'ok', instance_id: 42 }],
    ['a null payload', null],
    ['an array payload', [{ status: 'ok', instance_id: 'invalid-result' }]],
  ])('rejects invalid health data: %s', async (_description, body) => {
    fetchMock.mockResolvedValue(healthResponse(body))
    render(<App />)
    expect(await screen.findByText('Backend unavailable', { exact: true })).toBeVisible()
    expect(screen.queryByText('Backend connected', { exact: true })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Retry/ })).toBeEnabled()
  })

  it('handles JSON parsing failure as unavailable', async () => {
    fetchMock.mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => { throw new SyntaxError('P1a invalid JSON fixture') },
    } as unknown as Response)
    render(<App />)
    expect(await screen.findByText('Backend unavailable', { exact: true })).toBeVisible()
    expect(screen.getByRole('button', { name: /Retry/ })).toBeEnabled()
    expect(document.body.textContent).not.toContain('SyntaxError:')
    expect(document.body.textContent).not.toMatch(/\bat \w+.*\(/)
  })

  it('keeps resource and Library example operations available when the network fails', async () => {
    const user = userEvent.setup()
    fetchMock.mockRejectedValue(new TypeError('P1a offline fixture'))
    render(<App />)
    expect(await screen.findByText('Backend unavailable', { exact: true })).toBeVisible()
    const control = screen.getAllByRole('switch', { name: /^Enable / })[0]
    const initial = control.getAttribute('aria-checked')
    await user.click(control)
    expect(control).toHaveAttribute('aria-checked', String(initial !== 'true'))
    await navigate(user, 'Library')
    await user.click(screen.getByRole('button', { name: 'Add folder' }))
    expect(screen.getByRole('textbox', { name: 'Folder path' })).toBeEnabled()
  })

  it('retries an unavailable backend on request and replaces the status with the actual successful result', async () => {
    const user = userEvent.setup()
    fetchMock.mockRejectedValue(new TypeError('P1a retry fixture'))
    render(<App />)
    expect(await screen.findByText('Backend unavailable', { exact: true })).toBeVisible()
    const callsBefore = fetchMock.mock.calls.length
    fetchMock.mockResolvedValue(healthResponse({ status: 'ok', instance_id: 'p1a-retried-instance' }))
    await user.click(screen.getByRole('button', { name: /Retry/ }))
    await waitFor(() => expect(fetchMock.mock.calls.length).toBeGreaterThan(callsBefore))
    expect(await screen.findByText('Backend connected', { exact: true })).toBeVisible()
    expect(screen.queryByText('Backend unavailable', { exact: true })).not.toBeInTheDocument()
    expect(document.body.textContent).not.toContain('p1a-retried-instance')
    await user.click(screen.getByRole('button', { name: 'Connection diagnostics' }))
    expect(await screen.findByText(/p1a-retried-instance/)).toBeVisible()
  })

  it('bounds a hanging health request to at most five seconds without blocking the example switches', async () => {
    vi.useFakeTimers()
    fetchMock.mockImplementation((input, init) => new Promise<Response>((_resolve, reject) => {
      const signal = init?.signal ?? (typeof input === 'object' && 'signal' in input ? input.signal : undefined)
      const abort = () => reject(new DOMException('The operation was aborted.', 'AbortError'))
      if (signal?.aborted) abort()
      else signal?.addEventListener('abort', abort, { once: true })
    }))
    render(<App />)
    const control = screen.getAllByRole('switch', { name: /^Enable / })[0]
    const initial = control.getAttribute('aria-checked')
    // RTL's async user-event wrapper waits on a zero-delay timer that detects
    // Jest but not Vitest. Keep this clock-specific fixture free of that wait.
    fireEvent.click(control)
    expect(control).toHaveAttribute('aria-checked', String(initial !== 'true'))
    await act(async () => { await vi.advanceTimersByTimeAsync(5000) })
    expect(screen.getByText('Backend unavailable', { exact: true })).toBeVisible()
    expect(screen.getByRole('button', { name: /Retry/ })).toBeEnabled()
  })
})
