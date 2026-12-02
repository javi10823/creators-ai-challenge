import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  explain,
  follow,
  get,
  money,
  post,
  statusLabel,
  when,
  type Agreements,
  type Creator,
  type Escalation,
  type Inbox,
  type InboxItem,
  type Interpreted,
  type Submitted,
} from './api'
import ProfileEditor from './ProfileEditor'
import { href } from './route'
import { Badge, OfferCard, Query, Thinking } from './ui'
import { toneOf } from './tone'

type Tab = 'requests' | 'inbox' | 'deals' | 'profile'
const TABS: { id: Tab; label: string }[] = [
  { id: 'requests', label: 'Needs your decision' },
  { id: 'inbox', label: 'Inbox' },
  { id: 'deals', label: 'Closed deals' },
  { id: 'profile', label: 'Rates, rules & voice' },
]

export default function CreatorView({ creator, tab }: { creator: Creator; tab: string | null }) {
  const current: Tab = TABS.some((t) => t.id === tab) ? (tab as Tab) : 'requests'
  const [receipt, setReceipt] = useState<{ brand: string; conversationId: string } | null>(null)
  const pending = useQuery({
    queryKey: ['esc', creator.id],
    queryFn: () => get<Escalation[]>(`/api/creators/${creator.id}/escalations`),
    refetchInterval: 5000,
  })
  return (
    <div className="page">
      <div>
        <h1>{creator.name}</h1>
        <p className="muted">
          {creator.handle} · {creator.vertical} · {creator.audience}
        </p>
      </div>
      <nav className="tabs" aria-label="Creator sections">
        {TABS.map((t) => (
          <a
            key={t.id}
            href={href({ view: 'creator', creator: creator.slug, rest: t.id })}
            aria-current={current === t.id ? 'page' : undefined}
          >
            {t.label}{' '}
            {t.id === 'requests' && pending.data && pending.data.length > 0 && <Badge tone="warn">{pending.data.length}</Badge>}
          </a>
        ))}
      </nav>
      {receipt && (
        <p className="notice good between" role="status">
          <span>
            Your decision on {receipt.brand} was sent and the conversation continued.{' '}
            <a href={href({ view: 'brand', creator: creator.slug, rest: receipt.conversationId })}>See the conversation</a>
          </span>
          <button className="ghost small" onClick={() => setReceipt(null)}>
            Dismiss
          </button>
        </p>
      )}
      {current === 'requests' && (
        <Query
          q={pending}
          empty={(d) => d.length === 0}
          emptyTitle="Nothing needs your decision"
          emptyHint="When a brand asks for something outside your rules, it appears here with the agent's recommendation."
        >
          {(list) => (
            <div className="stack">
              {list.map((e) => (
                // A draft made from your own words keeps the card of the request it came from.
                <Request
                  key={e.derived_from ?? e.id}
                  esc={e}
                  creator={creator}
                  onDecided={() => setReceipt({ brand: e.brand_name, conversationId: e.conversation_id })}
                />
              ))}
            </div>
          )}
        </Query>
      )}
      {current === 'inbox' && <InboxList creator={creator} />}
      {current === 'deals' && <Deals creator={creator} />}
      {current === 'profile' && <ProfileEditor creator={creator} />}
    </div>
  )
}

function Request({ esc, creator, onDecided }: { esc: Escalation; creator: Creator; onDecided: () => void }) {
  const qc = useQueryClient()
  const [mode, setMode] = useState<'idle' | 'instruct'>('idle')
  const [text, setText] = useState('')
  const [question, setQuestion] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const isPostClose = esc.kind === 'post_close'
  const isDraft = esc.derived_from !== null // made from your own words; shown exactly as it would be approved

  function refresh() {
    for (const key of ['esc', 'inbox', 'deals', 'conv']) qc.invalidateQueries({ queryKey: [key] })
  }
  async function answer(decision: 'approve' | 'reject', note?: string) {
    setErr(null)
    setBusy('Sending your decision…')
    try {
      const s = await post<Submitted>(`/api/escalations/${esc.id}/answer`, { decision, note })
      follow(s, {
        onStatus: setBusy,
        onDone: () => {
          setBusy(null)
          onDecided()
          refresh()
        },
        onError: (m) => {
          setBusy(null)
          setErr(m)
          refresh()
        },
      })
    } catch (ex) {
      setBusy(null)
      setErr(explain(ex, 'Could not send your decision.'))
    }
  }
  async function interpret() {
    setErr(null)
    setQuestion(null)
    setBusy('Reading your instruction…')
    try {
      const r = await post<Interpreted>(`/api/escalations/${esc.id}/interpret`, { text })
      if (!r.understood) setQuestion(r.question ?? 'Could you give me the exact terms?')
      else {
        setMode('idle')
        setText('')
        await qc.invalidateQueries({ queryKey: ['esc', creator.id] }) // the draft arrives as this same card
      }
    } catch (ex) {
      setErr(explain(ex, 'Could not read the instruction.'))
    }
    setBusy(null)
  }

  return (
    <section className="panel request" aria-label={`Request from ${esc.brand_name}`}>
      <header>
        <h2>{esc.brand_name}</h2>
        <Badge tone="warn">{isPostClose ? 'After the close' : 'Needs approval'}</Badge>
        <span className="muted small">{when(esc.created_at)}</span>
        <a className="small" href={href({ view: 'brand', creator: creator.slug, rest: esc.conversation_id })}>
          Open conversation
        </a>
      </header>
      <blockquote>{esc.brand_quote}</blockquote>
      {isDraft && esc.instruction && (
        <p className="notice info">
          You said: <em>&ldquo;{esc.instruction}&rdquo;</em>. Check the exact terms below before approving.
        </p>
      )}
      <div>
        <h3>Why I am asking</h3>
        <ul className="why">
          {esc.reasons.map((r, i) => (
            <li key={i}>{r.message}</li>
          ))}
        </ul>
      </div>
      {esc.recommendation && !isDraft && (
        <p>
          <strong>My recommendation:</strong> {esc.recommendation}
        </p>
      )}
      {esc.proposal_card ? (
        <OfferCard
          card={esc.proposal_card}
          title={isDraft ? 'This is exactly what you would approve' : 'What I would offer if you approve'}
        />
      ) : (
        !isPostClose && <p className="notice info">I have no exact proposal yet. Tell me how you want to proceed.</p>
      )}

      {isPostClose ? (
        <div className="stack">
          <label className="field">
            <span>Your reply to the brand</span>
            <textarea rows={3} value={text} disabled={!!busy} onChange={(e) => setText(e.target.value)} />
            <span className="hint">Your words go to the brand exactly as written, after a short intro saying you were consulted. The agreement itself does not change.</span>
          </label>
          <div>
            <button className="primary" disabled={!text.trim() || !!busy} onClick={() => answer('reject', text)}>
              Send reply
            </button>
          </div>
        </div>
      ) : mode === 'idle' ? (
        <div className="actions">
          <button className="primary" disabled={!esc.proposal_card || !!busy} onClick={() => answer('approve')}>
            {isDraft ? 'Confirm and approve' : 'Approve exactly this'}
          </button>
          <button disabled={!!busy} onClick={() => answer('reject')}>
            Decline
          </button>
          <button
            disabled={!!busy}
            onClick={() => {
              setText(esc.instruction ?? '')
              setMode('instruct')
            }}
          >
            {isDraft ? 'Change it' : 'Tell it how to proceed'}
          </button>
        </div>
      ) : (
        <div className="stack">
          <label className="field">
            <span>In your own words</span>
            <textarea
              rows={3}
              value={text}
              disabled={!!busy}
              onChange={(e) => {
                setText(e.target.value)
                setQuestion(null)
              }}
              placeholder="Offer them 1,000 if they add a story"
            />
            <span className="hint">You will see the exact terms before anything is approved.</span>
          </label>
          {question && (
            <p className="notice warn" role="alert">
              {question} Edit your instruction and try again.
            </p>
          )}
          <div className="actions">
            <button className="primary" disabled={!text.trim() || !!busy} onClick={interpret}>
              Show me what you understood
            </button>
            <button className="ghost" disabled={!!busy} onClick={() => setMode('idle')}>
              Back
            </button>
          </div>
        </div>
      )}
      {busy && <Thinking label={busy} />}
      {err && (
        <p className="notice bad" role="alert">
          {err}
        </p>
      )}
    </section>
  )
}

function InboxRow({ c, creator }: { c: InboxItem; creator: Creator }) {
  return (
    <li className="item">
      <span className="meta">
        <strong>
          {c.brand_name} <Badge tone={toneOf(c.status)}>{statusLabel(c.status)}</Badge>
        </strong>
        <span className="muted small">{c.filtered_reason ?? c.priority_reason}</span>
        <span className="muted small">{c.last_message}</span>
      </span>
      <span className="stack small" style={{ textAlign: 'right' }}>
        {c.brand_offer && <span>Offer · {money(c.brand_offer)}</span>}
        {c.our_offer && <span>Ours · {money(c.our_offer)}</span>}
        <a href={href({ view: 'brand', creator: creator.slug, rest: c.id })}>Open</a>
      </span>
    </li>
  )
}

function InboxList({ creator }: { creator: Creator }) {
  const q = useQuery({
    queryKey: ['inbox', creator.id],
    queryFn: () => get<Inbox>(`/api/creators/${creator.id}/inbox`),
    refetchInterval: 6000,
  })
  const groups: { title: string; bucket: InboxItem['bucket'] }[] = [
    { title: 'Needs you', bucket: 'attention' },
    { title: 'In progress', bucket: 'active' },
    { title: 'Done', bucket: 'done' },
  ]
  return (
    <Query
      q={q}
      empty={(d) => d.items.length + d.filtered.length === 0}
      emptyTitle="Your inbox is empty"
      emptyHint="When a brand writes, the agent answers and the conversation shows up here, sorted by priority."
    >
      {(d) => (
        <div className="stack">
          {groups.map(
            (g) =>
              d.items.some((i) => i.bucket === g.bucket) && (
                <section key={g.bucket}>
                  <h3 className="group-title">{g.title}</h3>
                  <ul className="list">
                    {d.items
                      .filter((i) => i.bucket === g.bucket)
                      .map((c) => (
                        <InboxRow key={c.id} c={c} creator={creator} />
                      ))}
                  </ul>
                </section>
              ),
          )}
          {d.filtered.length > 0 && (
            <details>
              <summary>
                Filtered out ({d.filtered.length}): spam and declined by your rules
              </summary>
              <ul className="list">
                {d.filtered.map((c) => (
                  <InboxRow key={c.id} c={c} creator={creator} />
                ))}
              </ul>
            </details>
          )}
        </div>
      )}
    </Query>
  )
}

function Deals({ creator }: { creator: Creator }) {
  const q = useQuery({
    queryKey: ['deals', creator.id],
    queryFn: () => get<Agreements>(`/api/creators/${creator.id}/agreements`),
    refetchInterval: 8000,
  })
  return (
    <Query
      q={q}
      empty={(d) => d.items.length === 0}
      emptyTitle="No closed deals yet"
      emptyHint="Each closed deal shows how much the agent raised the brand's first offer."
    >
      {(d) => (
        <div className="stack">
          <div className="kpis">
            <div className="kpi">
              <strong>{d.aggregate.count}</strong>
              <span>closed deals</span>
            </div>
            <div className="kpi">
              <strong>{d.aggregate.uplift ? `${d.aggregate.uplift}×` : '—'}</strong>
              <span>overall uplift on comparable deals</span>
            </div>
            <div className="kpi">
              <strong>{money(d.aggregate.total_closed)}</strong>
              <span>closed vs {money(d.aggregate.total_first_offers)} first offers</span>
            </div>
          </div>
          <ul className="list">
            {d.items.map((a) => (
              <li key={a.id} className="panel stack">
                <div className="between">
                  <strong>{a.brand_name}</strong>
                  <span className="muted small">{when(a.created_at)}</span>
                </div>
                <div>
                  {a.first_brand_offer ? `Offer ${money(a.first_brand_offer)} → closed ${money(a.total)}` : `Closed ${money(a.total)}`}
                  {a.uplift ? <strong> · {a.uplift}×</strong> : null}
                </div>
                {!a.comparable && a.first_brand_offer && (
                  <p className="muted small">The scope grew during the negotiation, so this deal is not counted in the overall multiple.</p>
                )}
                <details>
                  <summary>Agreed terms</summary>
                  <OfferCard card={a.card} title="Agreed terms" />
                </details>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Query>
  )
}
