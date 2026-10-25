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
      throw new Error('无法连接本地后台，请确认服务已启动后重试。')
    }
    if (!response.ok) throw new Error(`健康检查返回 HTTP ${response.status}，请重试。`)
    let payload: unknown
    try { payload = await response.json() } catch { throw new Error('健康响应不是有效的 JSON，请重试。') }
    if (!payload || typeof payload !== 'object' || !('status' in payload) || payload.status !== 'ok' || !('instance_id' in payload) || typeof payload.instance_id !== 'string') {
      throw new Error('健康响应格式不正确，请重试。')
    }
    return { payload: { status: 'ok', instance_id: payload.instance_id }, httpStatus: response.status, checkedAt: new Date().toLocaleTimeString() }
  }
  try {
    return await Promise.race([
      request(),
      new Promise<never>((_, reject) => {
        timer = setTimeout(() => { reject(new Error('健康检查超时，请确认服务已启动后重试。')); controller.abort() }, 4500)
      }),
    ])
  } finally {
    if (timer !== undefined) clearTimeout(timer)
  }
}
