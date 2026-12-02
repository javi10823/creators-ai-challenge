## HIGH

1. **Creator-only APIs are exposed to the brand persona**
   - **File/function:** `api/escalations.py::list_escalations`, `answer`; `api/inspector.py`; `api/auth.py::require_auth`
   - **Scenario:** With the shared demo cookie, a brand can call `/api/creators/{id}/escalations`, see pending approval requests and proposal cards, then POST `/api/escalations/{id}/answer` with `{"decision":"approve"}`. That creates a real `Approval`; later `commit_offer`/`commit_agreement` will authorize below-rule terms. The code has a matching approval, but it was not creator authorization. The same shared auth lets a brand call `/trace`.
   - **Fix:** Add role separation or creator-only signed approval links/tokens. At minimum, do not expose creator/escalation/inspector endpoints to the brand-side session.

2. **Trace endpoint leaks floors/internal rules**
   - **File/function:** `api/inspector.py`, `services/views.py::trace`, `agent/toolbox.py::_get_creator_profile`
   - **Scenario:** Tool events record `floor_internal`, `lowest_acceptable_total_internal`, blocked categories, active commitments, and recommendations. Any authenticated brand can fetch `/api/conversations/{id}/trace` and learn the creator’s floor and rules.
   - **Fix:** Make Inspector creator/admin-only; redact internal fields from trace responses; preferably store public and internal traces separately.

3. **Guard does not bind money claims to the card line they came from**
   - **File/function:** `agent/guard.py::check_claims`, `Allowed`
   - **Scenario:** Card: content `$1,650`, usage `$495`, total `$2,145`. Draft says “$1,650 all-in with ads included.” The verifier may emit one `fee=1650.00`; `1650` is in `allowed.money`, so the guard passes even though the prose grants usage for the content fee, contradicting the card.
   - **Fix:** Extend verifier schema to distinguish `content_fee`, `usage_fee`, `exclusivity_fee`, and `total`; compare by field, not by “any authorized amount”. Deterministically reject “total/all-in/including ads” unless equal to card total.

## MEDIUM

4. **Internal-floor language can pass when the amount is otherwise authorized**
   - **File/function:** `agent/guard.py::LEAK`, `check_text`
   - **Scenario:** Offer is legitimately at the floor, e.g. `$950`. Draft says “Her minimum rate is $950.” Amount is allowed because it is on the card; regex catches `floor`/`lowest she can`, but not “minimum rate/price/fee”.
   - **Fix:** Expand leak patterns for “minimum rate/price/fee”, “lowest rate”, “absolute minimum”, Spanish/Portuguese equivalents; consider verifier claims for internal-position language.

5. **Escalation writes do not consistently follow the documented lock order**
   - **File/function:** `agent/graph.py::prepare_escalation`; `services/escalations.py::upsert_escalation`, `mark_answered`
   - **Scenario:** `prepare_escalation` inserts/reads an `Escalation` before taking the conversation lock via `add_message`; `mark_answered` updates without locking conversation/escalation. A replay or concurrent creator answer can observe/modify the escalation while another transaction is sending the wait message and setting `awaiting_creator`.
   - **Fix:** In all escalation mutations: `lock_conversation` first, then `SELECT ... FOR UPDATE` escalation. Make `upsert_escalation` require the caller to hold the lock or take it itself.

6. **Idempotency keys are not validated against the requested operation**
   - **File/function:** `services/inbox.py::{start_conversation, submit_brand_message, submit_creator_answer}`; API submit endpoints
   - **Scenario:** Client reuses an `input_id` from conversation A when posting to conversation B. The service returns the existing input without checking kind/conversation/payload; the API may return B’s `conversation_id` while `ensure_running` processes A’s input. Concurrent same-id inserts can also fail instead of returning the stored result.
   - **Fix:** Require client-provided IDs, store a request fingerprint, and on conflict return only if kind/conversation/payload match; otherwise 409. Use DB `INSERT ... ON CONFLICT` for atomic idempotency.

7. **Offers can be sent after a newer brand message arrives**
   - **File/function:** `agent/graph.py::reply`; `services/commit.py::commit_offer`
   - **Scenario:** Agent drafts an offer for brand message seq 5. Before `commit_offer`, the brand sends seq 6: “Actually we withdraw / change to net 90.” `commit_offer` authorizes terms but does not check that no later brand message exists, so it can send a stale offer.
   - **Fix:** Pass expected `upto_seq`/last brand seq into `commit_offer`; reject if any brand message with higher seq exists, then process the newer input first.

## LOW

8. **Approvals are documented as single-use but never consumed**
   - **File/function:** `domain/authorize.py`, `services/commit.py::commit_agreement`, `models.py::Approval`
   - **Scenario:** `DECISIONS.md` says approvals are single-use. Code records `approval_ids` on the agreement but never marks approvals used/revoked. The same exact approval can authorize repeated re-offers of the same terms.
   - **Fix:** Add `used_at`/`used_by_agreement_id`; have `authorize` ignore used approvals except for the same idempotent agreement retry.

9. **Not every `authorize()` verdict is traced despite the observability rule**
   - **File/function:** `services/commit.py::{commit_offer, commit_agreement}`, `services/approvals.py::grant_approval`
   - **Scenario:** Graph emits some decision/commit events, but the commit service itself calls `authorize()` without emitting a dedicated verdict. A future non-graph caller would silently miss required audit events.
   - **Fix:** Either inject a tracer into commit/approval services or wrap all service calls with mandatory event emission tested at the service boundary.

## Checked and found sound

- I found no code path that creates an **agent** offer or agreement outside `commit_offer` / `commit_agreement`.
- Those functions lock and re-read current profile/commitments/approvals, call `authorize()`, require exact `terms_hash` approval coverage for `NEEDS_APPROVAL`, and never allow `BLOCK`.
- Agreements only close from a current stored agent offer and re-authorize at close time.
- `record_brand_offer` is correctly non-binding.
- Category matching uses aliases/closed vocabulary and unknowns fail closed.
- Money handling is mostly sound: `Decimal`, no floats for money, `NUMERIC(12,2)`, half-up quantization, surcharge math in code, and API money serialization as text.
- Brand public deal sheet excludes floors/internal rules; the leak is through creator/inspector APIs and traces, not `public_sheet`.
- Guard fails closed on verifier errors and blocks unrecognized amounts/days in the deterministic layer.