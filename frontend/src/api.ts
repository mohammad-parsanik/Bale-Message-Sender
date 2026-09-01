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

async function upload<T>(path: string, file: File): Promise<T> {
  const formData = new FormData()
  formData.append('file', file)
  const response = await fetch(path, { method: 'POST', credentials: 'same-origin', body: formData })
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

export interface ColumnPreview {
  name: string
  samples: string[]
}

export interface ExcelUpload {
  asset_id: number
  filename: string
  row_count: number
  columns: ColumnPreview[]
}

export interface AttachmentUpload {
  asset_id: number
  filename: string
}

export interface SourceSpec {
  asset_id: number
  phone_columns: string[]
  field_columns: string[]
  attachment_columns: string[]
}

export interface RecipientList {
  id: number
  name: string
  mode: string
  row_count: number
  created_at: string
  warnings: string[]
  attachment_columns: string[]
}

export interface ListSummary {
  id: number
  name: string
  mode: string
  row_count: number
  created_at: string
}

export interface ListRow {
  phone: string
  fields: Record<string, string>
}

export interface BundleUpload {
  asset_id: number
  filename: string
  file_count: number
  files: string[]
}

export interface Run {
  id: number
  list_id: number
  text: string
  status: string
  sent_count: number
  failed_count: number
  skipped_count: number
  recipient_count: number
  pending_count: number
  attachment_column: string | null
  parent_run_id: number | null
}

export interface ErrorGroup {
  code: number | null
  description: string | null
  count: number
  default_skip: boolean
}

export interface SendResult {
  sent: number
  failed: number
  skipped: number
  preview: string[]
}

export interface RunEvent {
  id: number
  level: string
  message: string
  at: string
}

export interface ResultRow {
  phone: string
  status: string
  error_description: string | null
  detail: string
  at: string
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

  uploadExcel: (file: File) => upload<ExcelUpload>('/api/uploads/excel', file),
  uploadAttachment: (file: File) => upload<AttachmentUpload>('/api/uploads/attachment', file),
  uploadBundle: (file: File) => upload<BundleUpload>('/api/uploads/bundle', file),

  createList: (name: string, sources: SourceSpec[]) =>
    request<RecipientList>('/api/lists', { method: 'POST', body: JSON.stringify({ name, sources }) }),
  listLists: () => request<ListSummary[]>('/api/lists'),
  getList: (id: number) => request<RecipientList>(`/api/lists/${id}`),
  getListRows: (id: number) => request<ListRow[]>(`/api/lists/${id}/rows`),

  createRun: (
    list_id: number,
    text: string,
    attachment: { attachment_asset_id?: number; attachment_column?: string; bundle_asset_id?: number } = {}
  ) =>
    request<Run>('/api/runs', {
      method: 'POST',
      body: JSON.stringify({ list_id, text, ...attachment }),
    }),
  getRun: (id: number) => request<Run>(`/api/runs/${id}`),
  dryRun: (id: number) => request<SendResult>(`/api/runs/${id}/dry-run`, { method: 'POST' }),
  testSend: (id: number) => request<SendResult>(`/api/runs/${id}/test`, { method: 'POST' }),
  execute: (id: number, confirm_count: number) =>
    request<{ status: string }>(`/api/runs/${id}/execute`, {
      method: 'POST',
      body: JSON.stringify({ confirm_count }),
    }),
  getEvents: (id: number, since = 0) => request<RunEvent[]>(`/api/runs/${id}/events?since=${since}`),
  getResults: (id: number, batch = 'real', status?: string) =>
    request<ResultRow[]>(
      `/api/runs/${id}/results?batch=${batch}${status ? `&status=${status}` : ''}`
    ),
  getErrorSummary: (id: number) => request<ErrorGroup[]>(`/api/runs/${id}/error-summary`),
  retry: (id: number, codes: number[]) =>
    request<Run>(`/api/runs/${id}/retry`, { method: 'POST', body: JSON.stringify({ codes }) }),
  reportUrl: (id: number, format: 'xlsx' | 'csv') => `/api/runs/${id}/report.${format}`,
  logUrl: (id: number) => `/api/runs/${id}/log.txt`,
}
