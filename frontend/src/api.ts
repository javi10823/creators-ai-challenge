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

/** A readable message for any failure, including field-level validation errors. */
export function explain(err: unknown, fallback = 'Something went wrong.'): string {
  // fetch() rejects with a TypeError when the server cannot be reached (restart, redeploy,
  // offline). Say so: the views keep their last data and polling recovers on its own.
  if (err instanceof TypeError) return 'Cannot reach the server right now. Retrying automatically…'
  if (!(err instanceof ApiError)) return fallback
  if (err.code === 'validation_error' && Array.isArray(err.details)) {
    return (err.details as { field: string; message: string }[])
      .map((d) => d.message.replace(/^Value error, /, ''))
      .join(' · ')
  }
  return err.message
}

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
  standard_terms?: string[]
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
export interface DealSheet {
  brand_card: Card | null
  offer: { id: string; total: string; card: Card } | null
}
export interface Conversation {
  id: string
  creator: { id: string; name: string; slug: string }
  brand_name: string
  status: string
  awaiting_creator: boolean
  messages: Message[]
  last_seq: number
  deal_sheet: DealSheet
  agreement: {
    id: string
    total: string
    first_brand_offer: string | null
    uplift: string | null
    created_at: string
  } | null
  active_input: { input_id: string; after_seq: number } | null
}
export interface InboxItem {
  id: string
  brand_name: string
  status: string
  bucket: 'attention' | 'active' | 'done' | 'filtered'
  priority_score: string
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
  reasons: { code: string; kind?: string; message: string }[]
  recommendation: string | null
  proposal_card: Card | null
  proposal_total: string | null
  derived_from: string | null
  answer: Record<string, unknown> | null
  instruction: string | null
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
  conversation_id: string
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

// ---- profile (rate card, rules, voice) ---------------------------------------------------
export interface RateItem {
  key: string
  label: string
  platform: string
  list_price: string
  floor: string
  needs_approval: boolean
}
export interface SurchargeRule {
  rate_pct: string
  max_days: number
}
export interface Rules {
  usage: SurchargeRule
  exclusivity: SurchargeRule
  bundle: { min_deliverables: number; max_discount_pct: string } | null
  max_net_days: number
  blocked_categories: string[]
  approval_categories: string[]
  approve_gifting: boolean
  min_lead_days: number | null
  content_languages: string[]
  notes: string
}
export interface ProfileData {
  handle: string
  vertical: string
  audience: string
  chat_languages: string[]
  currency: string
  voice: string
  rate_card: RateItem[]
  rules: Rules
  standard_terms: { items: string[] }
}
export interface ProfileResponse {
  creator_id: string
  version: number
  data: ProfileData
}

// ---- inspector -------------------------------------------------------------------------------
export interface TraceEvent {
  id: number
  run_id: string
  kind: 'node' | 'llm' | 'tool' | 'decision' | 'guard' | 'commit'
  name: string
  input: unknown
  output: unknown
  error: string | null
  model: string | null
  tokens_in: number | null
  tokens_out: number | null
  duration_ms: number | null
  started_at: string
}
export interface Metrics {
  conversations_by_status: Record<string, number>
  agreements: number
  escalations: number
  commit_rejections: number
  safe_template_fallbacks: number
  guard_rewrites: number
  llm_calls: number
  tokens_in: number
  tokens_out: number
  avg_run_ms: number | null
}

export const money = (v: string | null | undefined) =>
  v == null
    ? '—'
    : `$${Number(v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`

export const when = (iso: string) =>
  new Date(iso).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })

export const statusLabel = (s: string) => s.replace(/_/g, ' ')

/** What the BRAND sees: "spam" is the agent's internal triage, so it reads as declined. */
export const brandStatusLabel = (s: string) => statusLabel(s === 'spam' ? 'declined' : s)

const LANGUAGE_NAMES: Record<string, string> = { es: 'Spanish', en: 'English', pt: 'Portuguese' }
export const languageName = (code: string) => LANGUAGE_NAMES[code.toLowerCase()] ?? code

// ---- live events -------------------------------------------------------------------------
export interface StreamHandlers {
  onStatus?: (label: string) => void
  onDelta?: (seq: number, text: string) => void
  onMessage?: (m: Message) => void
  onSheet?: (sheet: DealSheet) => void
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
  es.addEventListener('deal_sheet', (e) => h.onSheet?.(JSON.parse((e as MessageEvent).data)))
  es.addEventListener('done', () => {
    end()
    h.onDone?.()
  })
  es.addEventListener('timeout', () => {
    end()
    h.onError?.('Still working. Refresh in a moment.')
  })
  // The agent failed on the server: its own event, with a message for the user.
  es.addEventListener('agent_error', (e) => {
    end()
    h.onError?.(JSON.parse((e as MessageEvent).data).message)
  })
  // The connection dropped. No automatic reconnect: this URL replays from the same after_seq.
  // The run keeps going on the server, and the view picks it up again from `active_input`.
  es.addEventListener('error', () => {
    if (finished) return
    end()
    h.onError?.('The connection was interrupted.')
  })
  return end
}
