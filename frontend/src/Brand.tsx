import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, follow, get, post, type Conversation, type Creator, type Inbox, type Submitted } from './api'
import { Badge, OfferCard, Query } from './ui'

const toneOf = (s: string) =>
  s === 'closed' ? 'good' : s === 'declined' || s === 'spam' || s === 'lost' ? 'bad' : s === 'awaiting_creator' ? 'warn' : 'neutral'

/** The evaluator plays the brand here: pick a creator, start or continue a conversation. */
export default function Brand({ creator }: { creator: Creator }) {
  const [selected, setSelected] = useState<string | 'new'>('new')
  const [started, setStarted] = useState<Submitted | undefined>()
  const inbox = useQuery({ queryKey: ['inbox', creator.id], queryFn: () => get<Inbox>(`/api/creators/${creator.id}/inbox`) })
  const all = inbox.data ? [...inbox.data.items, ...inbox.data.filtered] : []

  return (
    <div className="split">
      <aside>
        <button className="primary" onClick={() => { setSelected('new'); setStarted(undefined) }}>
          New conversation with {creator.name.split(' ')[0]}
        </button>
        <Query q={inbox} empty={() => all.length === 0}>
          {() => (
            <ul className="list">
              {all.map((c) => (
                <li key={c.id}>
                  <button className={selected === c.id ? 'row active' : 'row'} onClick={() => { setSelected(c.id); setStarted(undefined) }}>
                    <span>{c.brand_name}</span>
                    <Badge tone={toneOf(c.status)}>{c.status.replace('_', ' ')}</Badge>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Query>
      </aside>
      <main>
        {selected === 'new' ? (
          <NewConversation creator={creator} onStarted={(s) => { setSelected(s.conversation_id); setStarted(s) }} />
        ) : (
          <Chat key={selected + (started?.input_id ?? '')} conversationId={selected} initial={started} />
        )}
      </main>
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
      setErr(ex instanceof ApiError ? ex.message : 'Could not start the conversation.')
      setBusy(false)
    }
  }
  return (
    <form onSubmit={submit} className="stack">
      <h2>Write to {creator.name}</h2>
      <p className="muted">
        {creator.handle} · {creator.vertical} · {creator.audience}. You are the brand: the creator&apos;s agent replies.
      </p>
      <label>
        Brand name
        <input value={brand} onChange={(e) => setBrand(e.target.value)} required maxLength={120} />
      </label>
      <label>
        Your first message
        <textarea value={text} onChange={(e) => setText(e.target.value)} required rows={5} maxLength={4000} placeholder="Hi! We're … and we'd like to work with you. Our budget is …" />
      </label>
      {err && <p role="alert" className="error">{err}</p>}
      <button className="primary" disabled={busy}>{busy ? 'Sending…' : 'Send'}</button>
    </form>
  )
}

function Chat({ conversationId, initial }: { conversationId: string; initial?: Submitted }) {
  const qc = useQueryClient()
  const conv = useQuery({ queryKey: ['conv', conversationId], queryFn: () => get<Conversation>(`/api/conversations/${conversationId}`), refetchInterval: 4000 })
  const [thinking, setThinking] = useState<string | null>(initial ? 'Thinking…' : null)
  const [draft, setDraft] = useState('')
  const [text, setText] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const closer = useRef<(() => void) | null>(null)
  const bottom = useRef<HTMLDivElement>(null)

  // Subscribe to the live events of one input (handlers only touch state from callbacks).
  function attach(s: Submitted) {
    closer.current?.()
    closer.current = follow(s, {
      onStatus: setThinking,
      onDelta: (_, t) => setDraft((d) => d + t),
      onMessage: () => {
        setDraft('')
        qc.invalidateQueries({ queryKey: ['conv', conversationId] })
      },
      onDone: () => {
        setThinking(null)
        setDraft('')
        qc.invalidateQueries({ queryKey: ['conv', conversationId] })
        qc.invalidateQueries({ queryKey: ['inbox'] })
      },
      onError: (m) => {
        setThinking(null)
        setErr(m)
      },
    })
  }
  function listen(s: Submitted) {
    setErr(null)
    setThinking('Thinking…')
    attach(s)
  }
  useEffect(() => {
    if (initial) attach(initial) // `thinking` already starts as 'Thinking…' for a new conversation
    return () => closer.current?.()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: 'smooth' }) // no return value: React would treat it as a cleanup
  }, [conv.data?.messages.length, draft, thinking])

  async function send(e: FormEvent) {
    e.preventDefault()
    const t = text.trim()
    if (!t) return
    setText('')
    try {
      const s = await post<Submitted>(`/api/conversations/${conversationId}/messages`, { text: t })
      await qc.invalidateQueries({ queryKey: ['conv', conversationId] })
      listen(s)
    } catch (ex) {
      setErr(ex instanceof ApiError ? ex.message : 'Could not send.')
      setText(t)
    }
  }

  return (
    <Query q={conv}>
      {(c) => (
        <div className="chat">
          <header>
            <h2>{c.brand_name}</h2>
            <Badge tone={toneOf(c.status)}>{c.status.replace('_', ' ')}</Badge>
            {c.awaiting_creator && <span className="muted">Waiting for {c.creator.name.split(' ')[0]} to decide</span>}
          </header>
          <div className="messages">
            {c.messages.map((m) => (
              <div key={m.id} className={`bubble ${m.role} ${m.kind === 'wait' ? 'wait' : ''}`}>
                <p>{m.content}</p>
                {m.card && <OfferCard card={m.card} />}
              </div>
            ))}
            {draft && <div className="bubble agent"><p>{draft}</p></div>}
            {thinking && <div className="thinking" aria-live="polite">{thinking}</div>}
            <div ref={bottom} />
          </div>
          {c.agreement && (
            <p className="deal">
              Deal closed at {Number(c.agreement.total).toLocaleString('en-US', { style: 'currency', currency: 'USD' })}
              {c.agreement.uplift ? ` · ${c.agreement.uplift}× your first offer` : ''}
            </p>
          )}
          {err && <p role="alert" className="error">{err}</p>}
          <form onSubmit={send} className="composer">
            <input
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={c.status === 'closed' ? 'Ask for a change after the deal…' : 'Reply as the brand…'}
              maxLength={4000}
            />
            <button className="primary" disabled={!text.trim() || !!thinking}>Send</button>
          </form>
        </div>
      )}
    </Query>
  )
}
