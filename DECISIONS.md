# Decisions

Short on purpose. Where the brief is silent, this records the call, the alternative and the trade-off. Sections marked _(pending)_ are filled in as the blocks land.

## 1. The one rule (§5.1): enforced in code, not in the prompt
Every offer and agreement goes through a single commit function that re-evaluates the creator's rules inside one transaction and requires an approval bound to the exact terms (hash). The LLM never computes money and never writes a price. **Alternative:** rely on the system prompt plus an output check — rejected: a prompt is not a guarantee.

## 2. The binding object is a structured offer card, not the chat text
The agent's prose is conversational; the card (built by code) is what binds. An agreement can only be created from a stored, authorized card. **Residual risk, stated plainly:** the prose is checked by a verifier model that extracts what the draft promises, and code compares it with the authorized terms. A model can miss a promise; if the verifier fails or errors, nothing is sent and a safe template goes out. **Alternative:** fully templated prose — rejected because negotiation quality and voice are the top evaluation criteria.

## 3. State: domain tables are the truth, the checkpoint is control flow only
Each graph run starts by loading the conversation from the tables. Inputs are stored durably with a client id before processing; a reconciler resumes anything left half-done. **Alternative:** keep everything in the checkpoint — rejected: two sources of truth that can disagree on money.

## 4. Approvals cover one exact proposal
No reusable permissions or ranges. An approval is created from the *stored* proposal of an escalation (terms and hash read from the row, never from the caller), is single-use, and is bound to the hash of those exact terms. Changing any term invalidates it; rejecting voids it. Free-text answers from the creator are interpreted into a persisted draft the creator confirms by id. An approval records which violation codes it covers; it is not re-validated if the creator later edits their rules, because it is an explicit decision on those exact terms.

**Block violations are never coverable** (blocked category, clash with a live commitment): the creator already decided; to change that they edit their rules.

## 4b. Categories fail closed
Rule 5.1 cannot depend on the model typing the exact string. Categories resolve through a closed vocabulary with aliases and a parent relation in code (`weight-loss supplements` is also a `dietary supplement`; `beer` is `alcohol`; `isotonic beverages` is `sports drinks`). A category the system does not recognise **needs the creator's approval** instead of being allowed. A blank category cannot be committed. Trade-off: unusual brands escalate more often than strictly necessary; for a manager that touches money and reputation that is the right side to err on.

## 4c. Clashes are symmetric and include exclusivity and paid usage
What a new deal would lock (its exclusivity window in the exclusivity category, and the campaign plus paid-usage window in the brand's category) is compared with everything already locked (seeded deals and agreements closed in the app, with the same derivation). An exclusive deal in a category the creator has not already entered also blocks later brands in it.

## 5. A low offer is worked, not escalated
Escalation is for positions still outside the rules after negotiating, or requests that need approval by themselves. List price is the opening, not a ceiling; the agent never counters worse than the brand's current offer.

## 6. Changes after close
The agreement is immutable. The agent tells the brand it is checking, asks the creator, relays the answer and stops. No amendments: reopening a closed deal is the easiest way to give value away.

## 7. Creator profile is versioned JSON
Rate card, rules, standard terms and voice live in one append-only versioned row; offers and agreements record the version they were checked against.

## 8. Dates
"Mid-January" = 2027-01-15 inclusive; "end of December" = 2026-12-31 (year inferred from the brief's date). Conflicts are interval overlaps against seeded deals **and** agreements closed in the app.

## 9. Streaming
SSE read with `fetch`. Text is validated and recorded before it is streamed, so a commitment is never retracted; live progress steps are streamed meanwhile.

## 10. Model _(pending, block 6)_
Starting point: Claude Sonnet 5.5, medium effort; one small model for verification. The final choice and the comparison table go here.

## 11. Money
- `Decimal` end to end, `NUMERIC(12,2)` in the DB, text (`"1200.00"`) in the API and in model tool payloads. Rounding is `ROUND_HALF_UP`, applied once per money line; the total is the sum of the displayed lines, so it always adds up.
- **Content fee** = what the brand and agent agree for the deliverables. The rate card gives the range: list (opening, not a ceiling) down to the floor (sum of per-deliverable floors, quantities included).
- **Usage and exclusivity surcharge** = `content_fee x rate% x ceil(days / 30)`. Simple, not compounding; the two surcharges are added, never multiplied together. Computed on the *negotiated* fee, so a better fee raises the surcharge too. **31 days is two blocks** (conservative for the creator).
- **Bundle** (Lucía, 3+ units, up to 10% off list): it is a lever the agent may offer, not a new limit: the floors already sit below list minus 10%, and a bundle price is clamped to the floor. A "set of 3 stories" counts as one unit.
- **Waiving or discounting a surcharge is a rule violation** (needs approval), same as going under the floor.
- A deliverable that is not on the rate card has no price and no floor: the creator prices it.
- The agent cannot write a price. It proposes a content fee; code computes the rest and validates it.

### Classification of the creators' rules
| Rule | Treated as |
|---|---|
| Blocked category; clash with an active deal or a closed agreement | **Block**: the creator already decided, so the agent declines and does not ask. An approval cannot override it (if the creator changes their mind they edit their rules). |
| Under the floor; usage/exclusivity over the maximum or under rate; net longer than max; dietary supplement; dedicated video; goes live in under 7 days (Tomás); content in English (Tomás); gifting; unpriced deliverable; anything outside the standard terms | **Needs approval**, bound to the exact terms. |

Judgment calls: Lucía's "six months, but ask me first" means usage above 90 days (up to and beyond 180) needs her approval. "I don't really do English content" is about *content*, not chat: the agent may still answer a brand in English. Category matching is normalised string equality over a closed vocabulary (the model maps a brand to the creator's categories); an unknown category falls through as allowed, which is why the vocabulary is given to the model and conflicts are also checked by date.

## 12. Left out, and why
Proactive pitching and post-close work (excluded by the brief); amendments; an API-key settings screen (own key is used); an event bus between views (polling instead); multi-currency; real email.
