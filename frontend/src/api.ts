export class ApiError extends Error {
  status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', ...init?.headers },
  })
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: response.statusText }))
    throw new ApiError(response.status, body.detail ?? response.statusText)
  }
  return response.json() as Promise<T>
}

export interface User {
  username: string
}

export interface Settings {
  bot_id: string | null
  base_url: string
  send_rate_per_sec: string
  max_retries: string
  retry_delay: string
  request_timeout: string
  has_api_key: boolean
}

export interface TestNumber {
  id: number
  phone: string
}

export const api = {
  health: () => request<{ status: string }>('/api/health'),
  me: () => request<User>('/api/auth/me'),
  login: (username: string, password: string) =>
    request<User>('/api/auth/login', { method: 'POST', body: JSON.stringify({ username, password }) }),
  logout: () => request<{ ok: boolean }>('/api/auth/logout', { method: 'POST' }),
  getSettings: () => request<Settings>('/api/settings'),
  updateSettings: (patch: Partial<Settings> & { api_key?: string }) =>
    request<Settings>('/api/settings', { method: 'PUT', body: JSON.stringify(patch) }),
  listTestNumbers: () => request<TestNumber[]>('/api/test-numbers'),
  addTestNumber: (phone: string) =>
    request<TestNumber>('/api/test-numbers', { method: 'POST', body: JSON.stringify({ phone }) }),
  deleteTestNumber: (id: number) =>
    request<{ ok: boolean }>(`/api/test-numbers/${id}`, { method: 'DELETE' }),
}
