import { money, brandStatusLabel, type Conversation } from './api'
import { Badge, OfferCard } from './ui'
import { toneOf } from './tone'

const NEXT: Record<string, string> = {
  new: 'The agent is reading your message.',
  qualifying: 'The agent needs a bit more information from you.',
  negotiating: 'The agent is working on a counter.',
  awaiting_brand: 'The ball is in your court: accept, counter or walk away.',
  awaiting_creator: 'The creator is deciding. You can keep writing; it will be read when she answers.',
  closed: 'Agreed. A change now goes to the creator, not to the agent.',
  declined: 'The creator declined this one.',
  lost: 'The conversation ended.',
  spam: 'The creator declined this one.',
}

/** The deal sheet beside the chat: two cards built from structured data (never HTML). */
export default function DealSheetPanel({ conv }: { conv: Conversation }) {
  const { brand_card: asked, offer } = conv.deal_sheet
  return (
    <aside className="panel stack sheet" aria-label="Deal sheet">
      <div className="between">
        <h3>Deal sheet</h3>
        <Badge tone={toneOf(conv.status)}>{brandStatusLabel(conv.status)}</Badge>
      </div>
      <p className="muted small">{NEXT[conv.status] ?? ''}</p>

      {conv.agreement ? (
        <div className="notice good">
          <strong>Agreed: {money(conv.agreement.total)}</strong>
          {conv.agreement.first_brand_offer && (
            <div className="small">
              Your first offer {money(conv.agreement.first_brand_offer)}
              {conv.agreement.uplift ? ` → ${conv.agreement.uplift}×` : ''}
            </div>
          )}
        </div>
      ) : null}

      <section>
        <h3 className="group-title">What you asked for</h3>
        {asked ? (
          <OfferCard card={asked} title="Your ask so far" includes={false} />
        ) : (
          <p className="muted small">Nothing specific yet. It fills in as you write.</p>
        )}
      </section>

      <section>
        <h3 className="group-title">Our current offer</h3>
        {offer ? (
          <OfferCard card={offer.card} title="On the table" />
        ) : (
          <p className="muted small">No offer yet.</p>
        )}
      </section>
    </aside>
  )
}
