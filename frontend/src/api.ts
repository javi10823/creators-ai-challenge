export class ApiError extends Error {
  status: number
  code: string
  details?: unknown
  constructor(status: number, code: string, message: string, details?: unknown) {
    super(message)
    this.status = status
    this.code = code
    this.details = details
  }
}

async function req<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: 'same-origin',
  })
  if (!res.ok) {
    let j: { code?: string; message?: string; details?: unknown } = {}
    try {
      j = await res.json()
    } catch {
      // the body was not JSON
    }
    throw new ApiError(res.status, j.code ?? 'error', j.message ?? res.statusText, j.details)
  }
  return res.json() as Promise<T>
}

export const get = <T,>(p: string) => req<T>('GET', p)
export const post = <T,>(p: string, b?: unknown) => req<T>('POST', p, b ?? {})
export const put = <T,>(p: string, b: unknown) => req<T>('PUT', p, b)

// ---- types (money is always text: "1200.00") ------------------------------------------
export interface Creator {
  id: string
  slug: string
  name: string
  handle: string
  vertical: string
  audience: string
  profile_version: number
}
export interface Card {
  deliverables: { key: string; label: string; quantity: number }[]
  content_fee: string | null
  usage: { days: number | null; fee: string | null } | null
  exclusivity: { days: number | null; category: string | null; fee: string | null } | null
  payment: string | null
  go_live: string | null
  content_language: string | null
  gifting: boolean
  total: string | null
  standard_terms: string[]
}
export interface Message {
  id: string
  seq: number
  role: 'brand' | 'agent' | 'creator' | 'system'
  kind: string
  content: string
  created_at: string
  card: Card | null
}
export interface Conversation {
  id: string
  creator: { id: string; name: string; slug: string }
  brand_name: string
  status: string
  awaiting_creator: boolean
  messages: Message[]
  last_seq: number
  deal_sheet: {
    brand_terms: Record<string, unknown> | null
    current_offer: { id: string; total: string; terms: Record<string, unknown> } | null
  }
  agreement: { id: string; total: string; first_brand_offer: string | null; uplift: string | null } | null
}
export interface InboxItem {
  id: string
  brand_name: string
  status: string
  bucket: string
  priority_reason: string
  needs_attention: boolean
  brand_offer: string | null
  our_offer: string | null
  filtered_reason: string | null
  last_message: string
  updated_at: string
}
export interface Inbox {
  items: InboxItem[]
  filtered: InboxItem[]
}
export interface Escalation {
  id: string
  conversation_id: string
  brand_name: string
  kind: string
  status: string
  brand_quote: string
  reasons: { code: string; message: string }[]
  recommendation: string | null
  proposal_card: Card | null
  proposal_total: string | null
  created_at: string
}
export interface Submitted {
  conversation_id: string
  input_id: string
  after_seq: number
}
export interface Interpreted {
  understood: boolean
  question: string | null
  escalation_id: string | null
  summary: string | null
  card: Card | null
  needs_approval: string[]
}
export interface AgreementItem {
  id: string
  brand_name: string
  total: string
  first_brand_offer: string | null
  uplift: string | null
  comparable: boolean
  card: Card
  created_at: string
}
export interface Agreements {
  items: AgreementItem[]
  aggregate: {
    count: number
    comparable_count: number
    total_closed: string
    total_first_offers: string
    uplift: string | null
  }
}

export const money = (v: string | null | undefined) =>
  v == null
    ? '—'
    : `$${Number(v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`

// ---- live events -------------------------------------------------------------------------
export interface StreamHandlers {
  onStatus?: (label: string) => void
  onDelta?: (seq: number, text: string) => void
  onMessage?: (m: Message) => void
  onDone?: () => void
  onError?: (message: string) => void
}

/** Follow one input: progress steps, the reply in pieces, then done. Returns a closer. */
export function follow(s: Submitted, h: StreamHandlers): () => void {
  const es = new EventSource(`/api/inputs/${s.input_id}/stream?after_seq=${s.after_seq}`)
  let finished = false
  const end = () => {
    finished = true
    es.close()
  }
  es.addEventListener('status', (e) => h.onStatus?.(JSON.parse((e as MessageEvent).data).label))
  es.addEventListener('message_delta', (e) => {
    const d = JSON.parse((e as MessageEvent).data)
    h.onDelta?.(d.seq, d.text)
  })
  es.addEventListener('message', (e) => h.onMessage?.(JSON.parse((e as MessageEvent).data)))
  es.addEventListener('done', () => {
    end()
    h.onDone?.()
  })
  es.addEventListener('timeout', () => {
    end()
    h.onError?.('Still working. Refresh in a moment.')
  })
  es.addEventListener('error', (e) => {
    if (finished) return
    const data = (e as MessageEvent).data
    end()
    h.onError?.(data ? JSON.parse(data).message : 'The connection was interrupted.')
  })
  return end
}
