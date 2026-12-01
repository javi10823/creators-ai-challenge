import type { ReactNode } from 'react'
import type { UseQueryResult } from '@tanstack/react-query'
import { explain, languageName, money, type Card } from './api'
import type { Tone } from './tone'

export function Loading() {
  return (
    <div className="skeleton" aria-busy="true" aria-label="Loading">
      <i />
      <i />
      <i />
    </div>
  )
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <strong>{title}</strong>
      {children && <span>{children}</span>}
    </div>
  )
}

export function ErrorBox({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  return (
    <div role="alert" className="notice bad between">
      <span>{explain(error, 'Something went wrong loading this.')}</span>
      {onRetry && (
        <button className="small" onClick={onRetry}>
          Retry
        </button>
      )}
    </div>
  )
}

/** The three states every data view needs: loading, error (with retry) and empty. */
export function Query<T>({
  q,
  empty,
  emptyTitle = 'Nothing here yet',
  emptyHint,
  children,
}: {
  q: UseQueryResult<T>
  empty?: (d: T) => boolean
  emptyTitle?: string
  emptyHint?: ReactNode
  children: (d: T) => ReactNode
}) {
  if (q.isLoading) return <Loading />
  if (q.data === undefined) return q.error ? <ErrorBox error={q.error} onRetry={() => q.refetch()} /> : null
  // A failed refresh must not wipe what the user is working on: keep it and warn.
  const warning = q.error ? <ErrorBox error={q.error} onRetry={() => q.refetch()} /> : null
  if (empty?.(q.data)) {
    return (
      <>
        {warning}
        <Empty title={emptyTitle}>{emptyHint}</Empty>
      </>
    )
  }
  return (
    <>
      {warning}
      {children(q.data)}
    </>
  )
}

export function Badge({
  children,
  tone = 'neutral',
}: {
  children: ReactNode
  tone?: Tone
}) {
  return <span className={`badge ${tone === 'neutral' ? '' : tone}`}>{children}</span>
}

export function Thinking({ label }: { label: string }) {
  return (
    <div className="thinking" role="status" aria-live="polite">
      <span className="dots" aria-hidden="true">
        <i />
        <i />
        <i />
      </span>
      {label}
    </div>
  )
}

/** The structured terms of an offer (built from data, never from HTML sent by the server). */
export function OfferCard({
  card,
  title = 'Offer',
  includes = true,
}: {
  card: Card
  title?: string
  includes?: boolean
}) {
  return (
    <div className="card">
      <h4>{title}</h4>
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
        {card.content_language && (
          <>
            <dt>Content language</dt>
            <dd>{languageName(card.content_language)}</dd>
          </>
        )}
      </dl>
      <div className="total">
        <strong>Total {money(card.total)}</strong>
      </div>
      {includes && card.standard_terms && (
        <details>
          <summary>What the fee includes</summary>
          <ul>
            {card.standard_terms.map((t) => (
              <li key={t}>{t}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  )
}
