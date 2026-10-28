export interface HealthResult {
  payload: { status: 'ok'; instance_id: string }
  httpStatus: number
  checkedAt: string
}

export async function getBackendHealth(): Promise<HealthResult> {
  const controller = new AbortController()
  let timer: ReturnType<typeof setTimeout> | undefined
  const request = async (): Promise<HealthResult> => {
    let response: Response
    try {
      response = await fetch('/backend/health', { method: 'GET', signal: controller.signal, cache: 'no-store', credentials: 'omit' })
    } catch {
      throw new Error('Backend unreachable. Make sure the service is running and retry.')
    }
    if (!response.ok) throw new Error(`Health check returned HTTP ${response.status}. Retry.`)
    let payload: unknown
    try { payload = await response.json() } catch { throw new Error('Health response is not valid JSON. Retry.') }
    if (!payload || typeof payload !== 'object' || !('status' in payload) || payload.status !== 'ok' || !('instance_id' in payload) || typeof payload.instance_id !== 'string') {
      throw new Error('Health response has an unexpected shape. Retry.')
    }
    return { payload: { status: 'ok', instance_id: payload.instance_id }, httpStatus: response.status, checkedAt: new Date().toLocaleTimeString() }
  }
  try {
    return await Promise.race([
      request(),
      new Promise<never>((_, reject) => {
        timer = setTimeout(() => { reject(new Error('Health check timed out. Make sure the service is running and retry.')); controller.abort() }, 4500)
      }),
    ])
  } finally {
    if (timer !== undefined) clearTimeout(timer)
  }
}
