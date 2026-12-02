import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  explain,
  follow,
  get,
  post,
  brandStatusLabel,
  when,
  type Conversation,
  type Creator,
  type Inbox,
  type InboxItem,
  type Submitted,
} from './api'
import DealSheetPanel from './DealSheet'
import { go } from './route'
import { Badge, Empty, OfferCard, Query, Thinking } from './ui'
import { toneOf } from './tone'

/** The evaluator plays the brand here: pick a creator, start or continue a conversation. */
export default function Brand({
  creator,
  selected,
  canList,
}: {
  creator: Creator
  selected: string | null
  /** A brand-role login cannot read the creator's inbox: it only sees the conversation it opened. */
  canList: boolean
}) {
  const [started, setStarted] = useState<Submitted | undefined>()
  const inbox = useQuery({
    queryKey: ['inbox', creator.id],
    queryFn: () => get<Inbox>(`/api/creators/${creator.id}/inbox`),
    refetchInterval: 6000,
    enabled: canList,
  })
  const open = (id: string | null) => go({ view: 'brand', creator: creator.slug, rest: id })
  const all: InboxItem[] = inbox.data ? [...inbox.data.items, ...inbox.data.filtered] : []
  const isNew = selected === null || selected === 'new'

  return (
    <div className="page">
      <div className={`split ${isNew ? '' : 'three has-selection'}`}>
        <aside className="stack" aria-label="Conversations">
          <button className="primary" onClick={() => open('new')}>
            New conversation
          </button>
          {canList && (
          <Query q={inbox} empty={() => all.length === 0} emptyTitle="No conversations yet" emptyHint="Start one: you are the brand.">
            {() => (
              <ul className="list">
                {all.map((c) => (
                  <li key={c.id}>
                    <button className="item" aria-current={selected === c.id} onClick={() => open(c.id)}>
                      <span className="meta">
                        <strong>{c.brand_name}</strong>
                        <span className="muted small">{c.last_message}</span>
                      </span>
                      <Badge tone={toneOf(c.status)}>{brandStatusLabel(c.status)}</Badge>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </Query>
          )}
        </aside>
        {isNew ? (
          <NewConversation
            creator={creator}
            onStarted={(s) => {
              setStarted(s)
              open(s.conversation_id)
            }}
          />
        ) : (
          <Chat
            key={selected + (started?.input_id ?? '')}
            conversationId={selected}
            initial={started?.conversation_id === selected ? started : undefined}
            onBack={() => open(null)}
          />
        )}
      </div>
    </div>
  )
}

function NewConversation({ creator, onStarted }: { creator: Creator; onStarted: (s: Submitted) => void }) {
  const qc = useQueryClient()
  const [brand, setBrand] = useState('')
  const [text, setText] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setErr(null)
    try {
      const s = await post<Submitted>('/api/conversations', { creator_id: creator.id, brand_name: brand, text })
      qc.invalidateQueries({ queryKey: ['inbox', creator.id] })
      onStarted(s)
    } catch (ex) {
      setErr(explain(ex, 'Could not start the conversation.'))
      setBusy(false)
    }
  }
  return (
    <form onSubmit={submit} className="panel stack">
      <div>
        <h2>Write to {creator.name}</h2>
        <p className="muted">
          {creator.handle} · {creator.vertical} · {creator.audience}
        </p>
        <p className="muted small">You are the brand; the creator&apos;s agent replies on their side.</p>
      </div>
      <label className="field">
        <span>Brand name</span>
        <input value={brand} onChange={(e) => setBrand(e.target.value)} required maxLength={120} placeholder="Glow Skincare" />
      </label>
      <label className="field">
        <span>Your first message</span>
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          required
          rows={5}
          maxLength={4000}
          placeholder="Hi! We're Glow Skincare and we'd love to work with you. Our budget is $800 for a Reel plus a story set."
        />
      </label>
      {err && (
        <p role="alert" className="notice bad">
          {err}
        </p>
      )}
      <div>
        <button className="primary" disabled={busy || !brand.trim() || !text.trim()}>
          {busy ? 'Sending…' : 'Send'}
        </button>
      </div>
    </form>
  )
}

function Chat({
  conversationId,
  initial,
  onBack,
}: {
  conversationId: string
  initial?: Submitted
  onBack: () => void
}) {
  const qc = useQueryClient()
  const conv = useQuery({
    queryKey: ['conv', conversationId],
    queryFn: () => get<Conversation>(`/api/conversations/${conversationId}`),
    refetchInterval: 4000,
  })
  const [thinking, setThinking] = useState<string | null>(initial ? 'Thinking…' : null)
  const [draft, setDraft] = useState('')
  const [draftSeq, setDraftSeq] = useState<number | null>(null)
  const [text, setText] = useState('')
  const [sending, setSending] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const closer = useRef<(() => void) | null>(null)
  const following = useRef<string | null>(null) // the input whose events this view is reading
  const box = useRef<HTMLDivElement>(null)
  const stick = useRef(true) // keep following new text unless the reader scrolled up

  // Subscribe to the live events of one input (state is only touched from the callbacks).
  function attach(s: Submitted) {
    closer.current?.()
    following.current = s.input_id
    const stop = () => {
      following.current = null
      setThinking(null)
      setDraft('')
      setDraftSeq(null)
    }
    closer.current = follow(s, {
      onStatus: setThinking,
      onDelta: (seq, t) => {
        setDraftSeq(seq)
        setDraft((d) => d + t)
      },
      onSheet: (sheet) =>
        qc.setQueryData<Conversation>(['conv', conversationId], (old) => (old ? { ...old, deal_sheet: sheet } : old)),
      onMessage: () => {
        setDraft('')
        setDraftSeq(null)
        qc.invalidateQueries({ queryKey: ['conv', conversationId] })
      },
      onDone: () => {
        stop()
        qc.invalidateQueries({ queryKey: ['conv', conversationId] })
        qc.invalidateQueries({ queryKey: ['inbox'] })
      },
      onError: (m) => {
        stop()
        setErr(m)
      },
    })
  }
  useEffect(() => {
    if (initial) attach(initial)
    return () => closer.current?.()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // A run is in progress that this view is not following (page reloaded, came back from the
  // creator's side): pick it up where the messages we already have end.
  const active = conv.data?.active_input ?? null
  useEffect(() => {
    if (active && following.current !== active.input_id) {
      attach({ conversation_id: conversationId, input_id: active.input_id, after_seq: active.after_seq })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active?.input_id])

  const label = thinking ?? (active ? 'Thinking…' : null)
  const messages = conv.data?.messages
  const showDraft = draft && !(draftSeq !== null && messages?.some((m) => m.seq === draftSeq))

  useEffect(() => {
    const el = box.current
    if (!el || !stick.current) return
    const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    el.scrollTo({ top: el.scrollHeight, behavior: calm ? 'auto' : 'smooth' })
  }, [messages?.length, draft, label])

  async function send(e: FormEvent) {
    e.preventDefault()
    const t = text.trim()
    if (!t || sending || label) return
    setSending(true)
    setText('')
    setErr(null)
    try {
      const s = await post<Submitted>(`/api/conversations/${conversationId}/messages`, { text: t })
      await qc.invalidateQueries({ queryKey: ['conv', conversationId] })
      setThinking('Thinking…')
      attach(s)
    } catch (ex) {
      setErr(explain(ex, 'Could not send your message.'))
      setText((current) => current || t) // never overwrite what was typed meanwhile
    } finally {
      setSending(false)
    }
  }

  return (
    <>
      <section className="panel flush chat" aria-label="Conversation">
        <Query q={conv}>
          {(c) => (
            <>
              <header>
                <button type="button" className="ghost small back" onClick={onBack}>
                  ← Conversations
                </button>
                <h2>{c.brand_name}</h2>
                <Badge tone={toneOf(c.status)}>{brandStatusLabel(c.status)}</Badge>
                {c.awaiting_creator && <span className="muted small">Waiting for {c.creator.name.split(' ')[0]} to decide</span>}
              </header>
              <div
                className="messages"
                ref={box}
                onScroll={(e) => {
                  const el = e.currentTarget
                  stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 120
                }}
                aria-live="polite"
              >
                {c.messages.map((m) => (
                  <div key={m.id} className={`bubble ${m.role} ${m.kind === 'wait' ? 'wait' : ''}`}>
                    <p>{m.content}</p>
                    {m.card && <OfferCard card={m.card} />}
                    <time dateTime={m.created_at}>{when(m.created_at)}</time>
                  </div>
                ))}
                {showDraft && (
                  <div className="bubble agent">
                    <p>{draft}</p>
                  </div>
                )}
                {label && <Thinking label={label} />}
              </div>
              <div>
                {c.agreement && (
                  <p className="notice good dealbar">
                    Deal closed at ${Number(c.agreement.total).toLocaleString('en-US', { minimumFractionDigits: 2 })}
                  </p>
                )}
                {err && (
                  <p role="alert" className="notice bad dealbar">
                    {err}
                  </p>
                )}
              </div>
              <form onSubmit={send} className="composer">
                <input
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  aria-label="Your message"
                  placeholder={c.status === 'closed' ? 'Ask for a change after the deal…' : 'Reply as the brand…'}
                  maxLength={4000}
                />
                <button className="primary" disabled={!text.trim() || sending || !!label}>
                  Send
                </button>
              </form>
            </>
          )}
        </Query>
      </section>
      {conv.data ? <DealSheetPanel conv={conv.data} /> : <Empty title="" />}
    </>
  )
}
