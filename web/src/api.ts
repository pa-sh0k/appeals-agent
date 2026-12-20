export type Priority = 'high' | 'normal' | 'low'
export type Confidence = 'high' | 'medium' | 'low'
export type SessionStatus = 'new' | 'idle' | 'needs_confirmation' | 'needs_human' | 'done'
export type Source = { doc_id: string; title: string; source: string }

export type QueueRow = {
  appeal_id: string
  received: string
  category_title: string | null
  priority: Priority | null
  due_date: string
  days_left: number
  status: SessionStatus
  needs_human: boolean
  needs_human_reasons: string[]
  draft: string | null
}

export type Appeal = {
  appeal_id: string
  received: string
  channel: string
  due_date: string
  days_left: number
  has_return_address: boolean
  text: string
  session_id: string | null
}

export type Card = {
  priority: Priority | null
  confidence: Confidence | null
  reason: string | null
  addressee: string | null
  needs_human: boolean
  needs_human_reasons: string[]
  draft: string | null
}

export type Pending = {
  action_id: string
  expires: string
  card: {
    action: string
    appeal_id: string
    recipient: string
    category: string
    priority: Priority
    due_date: string
    draft: string
    sources: Source[]
  }
}

export type Session = {
  session_id: string
  session_status: SessionStatus
  card: Card
  category_title: string | null
  sources: Source[]
  pending: Pending | null
  history: { role: 'user' | 'assistant'; text: string }[]
}

export type TraceRow = {
  ts: string
  step: number
  kind: string
  name: string
  input: string
  output: string
  reasoning: string
  tokens_in: number
  tokens_out: number
  cost_usd: number
  duration_ms: number
  error: string
}

export type Trace = {
  rows: TraceRow[]
  total: {
    requests: number
    model_calls: number
    tool_calls: number
    tokens_in: number
    tokens_out: number
    cost_usd: number
    duration_ms: number
    errors: number
  }
}

export class ApiError extends Error {
  status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

const TOKEN_KEY = 'operatorToken'

export const getToken = () => localStorage.getItem(TOKEN_KEY) ?? 'demo-token-1'
export const setToken = (token: string) => localStorage.setItem(TOKEN_KEY, token)

async function request<T>(path: string, body?: unknown): Promise<T> {
  let response: Response
  try {
    response = await fetch(path, {
      method: body === undefined ? 'GET' : 'POST',
      headers: { Authorization: `Bearer ${getToken()}`, 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new ApiError(0, 'Сервис не отвечает. Проверьте, что он запущен.')
  }
  const data = await response.json().catch(() => null)
  if (!response.ok) {
    throw new ApiError(response.status, data?.error?.message ?? `Ошибка ${response.status}`)
  }
  return data as T
}

export const api = {
  queue: () => request<{ rows: QueueRow[] }>('/queue').then((r) => r.rows),
  appeal: (id: string) => request<{ appeal: Appeal }>(`/appeals/${encodeURIComponent(id)}`).then((r) => r.appeal),
  session: (id: string) => request<{ session: Session }>(`/sessions/${id}`).then((r) => r.session),
  trace: (id: string) => request<{ trace: Trace }>(`/sessions/${id}/trace`).then((r) => r.trace),
  open: (appealId: string) =>
    request<{ session_id: string }>('/sessions', { appeal_id: appealId }).then((r) => r.session_id),
  send: (id: string, text: string) => request<unknown>(`/sessions/${id}/messages`, { text }),
  confirm: (id: string, actionId: string, decision: 'approve' | 'reject') =>
    request<unknown>(`/sessions/${id}/confirm`, { action_id: actionId, decision }),
}
