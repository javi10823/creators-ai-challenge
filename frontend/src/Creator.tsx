import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ApiError,
  follow,
  get,
  money,
  post,
  type Agreements,
  type Creator,
  type Escalation,
  type Inbox,
  type InboxItem,
  type Interpreted,
  type Submitted,
} from './api'
import { Badge, OfferCard, Query } from './ui'

type Tab = 'requests' | 'inbox' | 'deals'

export default function CreatorView({ creator }: { creator: Creator }) {
  const [tab, setTab] = useState<Tab>('requests')
  const pending = useQuery({
    queryKey: ['esc', creator.id],
    queryFn: () => get<Escalation[]>(`/api/creators/${creator.id}/escalations`),
    refetchInterval: 5000,
  })
  return (
    <div className="stack">
      <h2>{creator.name}</h2>
      <nav className="tabs">
        <button className={tab === 'requests' ? 'active' : ''} onClick={() => setTab('requests')}>
          Needs your decision {pending.data?.length ? <Badge tone="warn">{pending.data.length}</Badge> : null}
        </button>
        <button className={tab === 'inbox' ? 'active' : ''} onClick={() => setTab('inbox')}>Inbox</button>
        <button className={tab === 'deals' ? 'active' : ''} onClick={() => setTab('deals')}>Closed deals</button>
      </nav>
      {tab === 'requests' && (
        <Query q={pending} empty={(d) => d.length === 0}>
          {(list) => list.map((e) => <Request key={e.id} esc={e} creatorId={creator.id} />)}
        </Query>
      )}
      {tab === 'inbox' && <InboxList creator={creator} />}
      {tab === 'deals' && <Deals creator={creator} />}
    </div>
  )
}

function Request({ esc, creatorId }: { esc: Escalation; creatorId: string }) {
  const qc = useQueryClient()
  const [mode, setMode] = useState<'idle' | 'instruct'>('idle')
  const [text, setText] = useState('')
  const [draft, setDraft] = useState<Interpreted | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const isPostClose = esc.kind === 'post_close'

  function refresh() {
    qc.invalidateQueries({ queryKey: ['esc', creatorId] })
    qc.invalidateQueries({ queryKey: ['inbox'] })
    qc.invalidateQueries({ queryKey: ['deals', creatorId] })
    qc.invalidateQueries({ queryKey: ['conv'] })
  }
  async function answer(id: string, decision: 'approve' | 'reject', note?: string) {
    setErr(null)
    setBusy('Sending your decision…')
    try {
      const s = await post<Submitted>(`/api/escalations/${id}/answer`, { decision, note })
      follow(s, {
        onStatus: setBusy,
        onDone: () => { setBusy(null); refresh() },
        onError: (m) => { setBusy(null); setErr(m); refresh() },
      })
    } catch (ex) {
      setBusy(null)
      setErr(ex instanceof ApiError ? ex.message : 'Could not send your decision.')
    }
  }
  async function interpret() {
    setErr(null)
    setBusy('Reading your instruction…')
    try {
      setDraft(await post<Interpreted>(`/api/escalations/${esc.id}/interpret`, { text }))
    } catch (ex) {
      setErr(ex instanceof ApiError ? ex.message : 'Could not read the instruction.')
    }
    setBusy(null)
  }

  return (
    <section className="request">
      <header>
        <strong>{esc.brand_name}</strong> <Badge tone="warn">{isPostClose ? 'After the close' : 'Needs approval'}</Badge>
      </header>
      <blockquote>{esc.brand_quote}</blockquote>
      <p><strong>Why I am asking:</strong></p>
      <ul>{esc.reasons.map((r, i) => <li key={i}>{r.message}</li>)}</ul>
      {esc.recommendation && <p><strong>My recommendation:</strong> {esc.recommendation}</p>}
      {esc.proposal_card ? <OfferCard card={esc.proposal_card} title="What I would offer if you approve" /> : !isPostClose && <p className="muted">I have no exact proposal yet. Tell me how to proceed.</p>}

      {isPostClose ? (
        <div className="stack">
          <label>
            Your reply to the brand (it is sent exactly as you write it)
            <textarea rows={3} value={text} onChange={(e) => setText(e.target.value)} />
          </label>
          <button className="primary" disabled={!text.trim() || !!busy} onClick={() => answer(esc.id, 'reject', text)}>Send reply</button>
        </div>
      ) : mode === 'idle' ? (
        <div className="actions">
          <button className="primary" disabled={!esc.proposal_card || !!busy} onClick={() => answer(esc.id, 'approve')}>Approve</button>
          <button disabled={!!busy} onClick={() => answer(esc.id, 'reject')}>Decline</button>
          <button disabled={!!busy} onClick={() => setMode('instruct')}>Tell it how to proceed</button>
        </div>
      ) : (
        <div className="stack">
          <label>
            In your own words (e.g. &quot;offer them 1,000 if they add a story&quot;)
            <textarea rows={3} value={text} onChange={(e) => setText(e.target.value)} />
          </label>
          {!draft && <button className="primary" disabled={!text.trim() || !!busy} onClick={interpret}>Review what I understood</button>}
          {draft && !draft.understood && <p className="error" role="alert">{draft.question}</p>}
          {draft?.understood && draft.card && draft.escalation_id && (
            <>
              <p>{draft.summary}</p>
              <OfferCard card={draft.card} title="This is exactly what you would approve" />
              {draft.needs_approval.length > 0 && <ul>{draft.needs_approval.map((n) => <li key={n}>{n}</li>)}</ul>}
              <div className="actions">
                <button className="primary" disabled={!!busy} onClick={() => answer(draft.escalation_id!, 'approve')}>Confirm and approve</button>
                <button onClick={() => setDraft(null)}>Change it</button>
              </div>
            </>
          )}
          <button onClick={() => { setMode('idle'); setDraft(null) }}>Back</button>
        </div>
      )}
      {busy && <p className="thinking" aria-live="polite">{busy}</p>}
      {err && <p className="error" role="alert">{err}</p>}
    </section>
  )
}

function InboxList({ creator }: { creator: Creator }) {
  const q = useQuery({ queryKey: ['inbox', creator.id], queryFn: () => get<Inbox>(`/api/creators/${creator.id}/inbox`), refetchInterval: 6000 })
  const row = (c: InboxItem) => (
    <li key={c.id} className="inbox-row">
      <div>
        <strong>{c.brand_name}</strong> <Badge tone={c.needs_attention ? 'warn' : c.status === 'closed' ? 'good' : 'neutral'}>{c.status.replace('_', ' ')}</Badge>
        <div className="muted">{c.priority_reason}</div>
        <div className="muted">{c.last_message}</div>
      </div>
      <div className="right">
        {c.brand_offer && <div>Offer · {money(c.brand_offer)}</div>}
        {c.our_offer && <div>Ours · {money(c.our_offer)}</div>}
      </div>
    </li>
  )
  return (
    <Query q={q} empty={(d) => d.items.length + d.filtered.length === 0}>
      {(d) => (
        <>
          <ul className="list">{d.items.map(row)}</ul>
          {d.filtered.length > 0 && (
            <details>
              <summary>Filtered out ({d.filtered.length}): spam and declined by your rules</summary>
              <ul className="list">{d.filtered.map(row)}</ul>
            </details>
          )}
        </>
      )}
    </Query>
  )
}

function Deals({ creator }: { creator: Creator }) {
  const q = useQuery({ queryKey: ['deals', creator.id], queryFn: () => get<Agreements>(`/api/creators/${creator.id}/agreements`), refetchInterval: 8000 })
  return (
    <Query q={q} empty={(d) => d.items.length === 0}>
      {(d) => (
        <>
          <p className="summary">
            {d.aggregate.count} closed · {money(d.aggregate.total_closed)} on comparable deals vs {money(d.aggregate.total_first_offers)} first offers
            {d.aggregate.uplift ? ` · ${d.aggregate.uplift}× overall` : ''}
          </p>
          <ul className="list">
            {d.items.map((a) => (
              <li key={a.id} className="inbox-row">
                <div>
                  <strong>{a.brand_name}</strong>
                  <div>{a.first_brand_offer ? `Offer ${money(a.first_brand_offer)} → closed ${money(a.total)}` : `Closed ${money(a.total)}`}{a.uplift ? ` · ${a.uplift}×` : ''}</div>
                  {!a.comparable && a.first_brand_offer && <div className="muted">The scope changed, so this is not counted in the overall multiple.</div>}
                </div>
                <details><summary>Terms</summary><OfferCard card={a.card} title="Agreed terms" /></details>
              </li>
            ))}
          </ul>
        </>
      )}
    </Query>
  )
}
