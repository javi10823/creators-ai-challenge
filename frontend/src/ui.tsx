import type { ReactNode } from 'react'
import type { UseQueryResult } from '@tanstack/react-query'
import { ApiError, money, type Card } from './api'

/** The three states every data view needs: loading, error (with retry), empty. */
export function Query<T>({
  q,
  empty,
  children,
}: {
  q: UseQueryResult<T>
  empty?: (d: T) => boolean
  children: (d: T) => ReactNode
}) {
  if (q.isLoading) return <p className="muted">Loading…</p>
  if (q.error) {
    const msg = q.error instanceof ApiError ? q.error.message : 'Something went wrong.'
    return (
      <p role="alert" className="error">
        {msg} <button onClick={() => q.refetch()}>Retry</button>
      </p>
    )
  }
  if (q.data === undefined) return null
  if (empty?.(q.data)) return <p className="muted">Nothing here yet.</p>
  return <>{children(q.data)}</>
}

export function Badge({
  children,
  tone = 'neutral',
}: {
  children: ReactNode
  tone?: 'neutral' | 'warn' | 'good' | 'bad'
}) {
  return <span className={`badge ${tone}`}>{children}</span>
}

export function OfferCard({ card, title = 'Offer' }: { card: Card; title?: string }) {
  return (
    <div className="card">
      <strong>{title}</strong>
      <ul>
        {card.deliverables.map((d) => (
          <li key={d.key}>
            {d.quantity > 1 ? `${d.quantity} × ` : ''}
            {d.label}
          </li>
        ))}
      </ul>
      <dl>
        <dt>Content fee</dt>
        <dd>{money(card.content_fee)}</dd>
        {card.usage && (
          <>
            <dt>Paid usage</dt>
            <dd>
              {card.usage.days} days · {money(card.usage.fee)}
            </dd>
          </>
        )}
        {card.exclusivity && (
          <>
            <dt>Exclusivity</dt>
            <dd>
              {card.exclusivity.days} days
              {card.exclusivity.category ? ` (${card.exclusivity.category})` : ''} ·{' '}
              {money(card.exclusivity.fee)}
            </dd>
          </>
        )}
        {card.payment && (
          <>
            <dt>Payment</dt>
            <dd>{card.payment}</dd>
          </>
        )}
        {card.go_live && (
          <>
            <dt>Goes live</dt>
            <dd>{card.go_live}</dd>
          </>
        )}
        <dt>Total</dt>
        <dd>
          <strong>{money(card.total)}</strong>
        </dd>
      </dl>
      <details>
        <summary>What the fee includes</summary>
        <ul>
          {card.standard_terms.map((t) => (
            <li key={t}>{t}</li>
          ))}
        </ul>
      </details>
    </div>
  )
}
