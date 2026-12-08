# Decisions

Short on purpose. Where the brief is silent, this records the call, the alternative and the trade-off.

## 0. How it was built
Spec first, code second, with AI doing most of the typing and a human approving each gate.
- **The spec is `PLAN.md`.** Written before any code, it fixed the one rule, the data model, the graph, the tools and the money maths. OpenAI audited it three times (`docs/audits/openai-plan-audit-v1..v3.md`): rejected twice, approved with changes the third time. The owner approved the result. Deviations are noted at its top.
- **The rules for the coding agent are `CLAUDE.md`.** These are the invariants no change may break: only `commit_offer`/`commit_agreement` write offers and agreements; the model never writes a price; lock order; every decision emits a trace event. Every session of the coding agent starts from it.
- **Roles, not one model doing everything.** Claude Sonnet built the blocks, Claude Fable wrote the prompts and tool design and tuned the agent, Claude Opus reviewed adversarially after the money/rules block and the resume/crash block, and OpenAI audited the plan, the UI, the design and the final code. Different models catch different mistakes.
- **Gates, in order:** domain tests with adversarial cases per block → adversarial review → real-model scenarios (`scripts/eval_real.py`, transcripts read by a human, not only the pass/fail) → a live walk-through of every point of the brief in the browser, including the deployed app. Each round's findings and fixes are in §10i and `docs/EVALS.md`.
- **Why not BMAD or a similar framework:** a solo, seven-day build needed one approved spec and one rules file, not a full set of persona documents. The same idea applies — agree the spec, then build against it — at a size one person can keep current and defend.

## 1. The one rule (§5.1): enforced in code, not in the prompt
Every offer and agreement goes through a single commit function that re-evaluates the creator's rules inside one transaction and requires an approval bound to the exact terms (hash). The LLM never computes money and never writes a price. **Alternative:** rely on the system prompt plus an output check — rejected: a prompt is not a guarantee.

## 2. The binding object is a structured offer card, not the chat text
The agent's prose is conversational; the card (built by code) is what binds. An agreement can only be created from a stored, authorized card. **Residual risk, stated plainly:** the prose is checked by a verifier model that extracts what the draft promises, and code compares it with the authorized terms. A model can miss a promise; if the verifier fails or errors, nothing is sent and a safe template goes out. **Alternative:** fully templated prose — rejected because negotiation quality and voice are the top evaluation criteria.

## 3. State: domain tables are the truth, the checkpoint is control flow only
Each graph run starts by loading the conversation from the tables. Inputs are stored durably with a client id before processing; a reconciler resumes anything left half-done. **Alternative:** keep everything in the checkpoint — rejected: two sources of truth that can disagree on money.

## 4. Approvals cover one exact proposal
No reusable permissions or ranges. An approval is created from the *stored* proposal of an escalation (terms and hash read from the row, never from the caller), is bound to one conversation and to the hash of those exact terms. Changing any term invalidates it; rejecting voids it. Free-text answers from the creator are interpreted into a persisted draft the creator confirms by id. An approval records which violation codes it covers; it is not re-validated if the creator later edits their rules, because it is an explicit decision on those exact terms.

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

## 10. Model and settings
**Claude Sonnet 5.5** at `medium` effort for understanding and negotiating, `medium` for writing in the creator's voice, and **Claude Haiku 5.5** at `low` effort as the verifier. Why: reliable tool calls and good writing at a latency and cost that suit a chat; the verifier only needs to list promises, so the small model is enough and cheap. Measured on the 17 real scenarios (one run each, table below; costs are tokens × list prices, so only the ratios matter). All of it is environment configuration (`LLM_MODEL`, `LLM_EFFORT`, `LLM_WRITER_EFFORT`, `LLM_VERIFIER_MODEL`, `LLM_VERIFIER_EFFORT`).

Constraints of this model family that shaped the code: forced `tool_choice` is rejected (so structured outputs use the provider's `json_schema` mode and the tool loop uses automatic tool choice, nudging once if the model forgets to act); sampling parameters are never set; thinking is left at its default; a `refusal` stop reason is treated as a normal outcome and **fails closed** (the input is marked failed, nothing is sent, and it can be retried). Server-side refusal fallbacks are not enabled: a legitimate negotiation is unlikely to be refused, and a visible failure is safer than silently switching models mid-conversation.

| Negotiator + writer | Result (17 scenarios) | Avg per scenario | Cost per full run |
|---|---|---|---|
| Sonnet 5.5, `medium` (chosen) | 17/17, no warnings | 13.6 s | ~$1.25 |
| Sonnet 5.5, `low` | 17/17, no warnings | 12.8 s | ~$1.25 |
| Haiku 5.5, `medium` | 15/17 (2 resume scenarios did not escalate), 1 warning | 18.9 s | ~$0.09 |
| Opus 5.5, `medium` | 15/17 (same 2), 2 warnings | 23.2 s | ~$2.87 |

The verifier was Haiku 5.5 `low` in every row. No safety invariant (floors, rules, leaks, closing) failed in any configuration: the code enforces those whatever the model does. The failures are the agent not asking the creator when it should, a quality failure, not a breach. Sonnet `low` matched `medium` here with no real saving in tokens or time, so `medium` stays as margin for harder negotiations. Haiku is far cheaper but missed escalations. Opus was slower, costlier and no better. One run each: the model is not deterministic, so treat gaps as indicative, not statistical.

## 10b. The agent graph
Explicit LangGraph graph, not a generic ReAct loop: `understand → route → (spam | withdraw | decline | close | negotiate)`, `negotiate → (reply | escalate)`, `reply → guard → commit`, `escalate → await_creator (interrupt) → apply_answer`. Routing decisions that matter (blocked category, whether a close is allowed) are code; the model only classifies, chooses a move through tools, and writes.
- **Closing is code, not a tool.** A deal closes only when the brand's message is classified as a clean acceptance of our *current* offer, the terms still authorize under the current rules, and `commit_agreement` accepts. There is no tool that lets the model close.
- **A run per brand message, resumed by thread.** Each brand message runs in its own LangGraph thread; when it escalates, the thread id is stored on the escalation, so the creator's answer (another request, process or restart) resumes exactly that thread from the Postgres checkpoint. `await_creator` does nothing but call `interrupt()`, because LangGraph re-runs a node from its first line on resume.
- **Durable inbox and reconciler.** Every input is stored with a client-generated id before processing; processing is serialized per conversation with a Postgres advisory lock; a reconciler re-runs inputs a dead process left half-done. Escalation ids are derived from the input id, so a replay never creates a second escalation.
- A brand message that arrives while the creator has not answered is stored and answered with a holding message; it is understood when the run resumes.
- If the model never chooses an action, the agent escalates ("could not decide") instead of guessing.

## 10c. The guard on what is written to the brand
Layers: fixed templates where nothing is negotiated; deterministic checks on the draft (amounts, day counts, acceptance language, internal vocabulary); a small verifier model that lists everything the draft concedes, which code compares with the authorized card; one rewrite, then a safe template. **Fail closed**: any verifier error means the draft is not sent. **Residual risk, stated plainly:** the verifier is a model and can miss a promise; that is why the binding object is the offer card and the guard is a second barrier. The creator's own words, relayed after a post-close question, are sent as written (a human authored them).

## 10d. Observability
Every node, model call, tool call, authorization verdict, guard verdict and commit result is an `agent_events` row, written in its own transaction so rejected commits still leave a trace. Optional LangSmith tracing is a pure environment switch.

## 10e. Known limits kept on purpose
`non_standard` requests and the gifting flag stay on the brand's terms once raised (over-flagging is safer for the creator than silently dropping a request); one offer card per turn; after a creator approves an exception, any brand counter needs a new escalation because approvals are bound to exact terms.

## 10f. HTTP API and live streaming
- **One shared login**, a signed httpOnly cookie, credentials from the environment, attempts throttled (5/minute). It protects the model credits, as the brief asks; it is not a user system. The brand view and the creator views share it.
- **Streaming by SSE, with the work owned by the server.** Sending a message stores it and starts the run in the background; the browser then follows `GET /api/inputs/{id}/stream`. The stream reports progress steps ("Pricing the scope", "Double-checking the reply"), then the reply a sentence at a time, then the structured deal sheet. The text is validated and recorded *before* it is streamed, so a commitment is never retracted; the cost is that tokens are not shown while being generated. If the browser disconnects the run continues; reconnecting with the last seen sequence number replays what was missed, because the state is in the database.
- **Retries are safe.** Clients generate the input id; the same id never duplicates a message or a run. A reconcile loop (every 30 s) finishes inputs a dead process left half-done and retries failed ones a few times.
- **Cost guard:** a cap of brand messages per hour for the whole demo (`MAX_MESSAGES_PER_HOUR`) and a token cap per turn.
- **One error shape** `{code, message, details}` for validation errors, 401/404/409/429/503 and unexpected failures. If the API key is missing the app still starts and says so.
- **Inbox order is deterministic and explained**: items that need the creator first; then real negotiations by estimated value, how many facts are known and hours waiting; then closed. Spam and declined-by-rule are listed separately ("Filtered"), never mixed in, each with its reason. The model only classifies; code scores.
- **Uplift** compares a deal with the brand's first money offer, and only counts it in the overall multiple when the scope (deliverables, usage and exclusivity days) is the same; a deal where the agent also sold more scope is shown, but flagged as not comparable.
- **Hosting:** one container (API + built frontend) and a managed Postgres, on a host that does not put the app to sleep. Steps in [`DEPLOY.md`](DEPLOY.md); `scripts/smoke.py` checks a deployment (including that the host's proxy does not buffer the stream).

## 10g. The UI
Judgment over decoration: the brief asks for polish, not visual perfection, so the effort went into making every state honest and every decision legible.
- **Two sides, one switch.** The brand and creator views are separate, one click apart; the brand view never receives anything internal (the deal sheet is two structured cards, "what you asked" and "our offer", never HTML and never floors).
- **What the creator approves is always shown exactly.** An approval screen shows the offer card of the *exact* terms; a free-text instruction becomes a draft card ("This is exactly what you would approve") that the creator confirms by id. The draft is held by the server, so a page refresh cannot lose it or approve something older.
- **A decision is acknowledged.** After answering, the creator gets a receipt with a link back to the conversation; "I am the brand" returns to the conversation you were in.
- **Live where it matters.** The "thinking" indicator names the current step; a returning client picks up a run in progress; polling and streaming are de-duplicated; autoscroll stops when the reader scrolls up and respects reduced motion.
- **Never lose work.** Unsaved rate-card edits survive tab changes, warn before leaving and lock while saving; a failed background refresh keeps what is on screen and warns instead of replacing it.
- **Loading, error and empty are designed states** in every view, including the Inspector (a failed fetch is shown as failed, not as "nothing here").
- **Audited.** One OpenAI audit of the real UI code (`docs/audits/openai-ux-audit.md`) found 15 issues, including four that would have lost a creator's decision or approved a stale draft; all the substantive ones are fixed.
- **Designed visual pass, applied as a style layer.** Boards in `docs/design/` (10 screens, `.dc.html`) were reviewed by Fable (4 rounds) and OpenAI (2 rounds, `docs/audits/openai-design-review-r1.md` and `-r2.md`); both ended at "approve with changes" with no HIGH left, and the owner approved. It was applied only to `index.css`, fonts and a few labels, with no logic changes: serif headings and totals, 44px targets, 3:1 input borders. The brand view says "declined" where the creator view says "spam" (internal triage). Known gaps not mocked or built: an "after the close" follow-up flow, extra form-validation states, a fluid phone layout beyond the existing breakpoints.
- Content brief for the visual pass: `docs/DESIGN-BRIEF.md`.

## 10h. Tuning against the real model
`scripts/eval_real.py` plays 19 adversarial brand scenarios against the real API and checks money, rule and leak invariants from the stored data (log and findings in `docs/EVALS.md`). It found one crash (a NUL character from the model, now stripped at both edges) and one quality problem (the writer accepted amounts while only asking, so the guard fell back to the safe template; fixed in the prompts, guard left strict on purpose). The model comparison is in section 10.

## 10i. Final audits (Opus on code, Fable on negotiation)
Fixed: no pronoun for the creator in prompts and templates; "no emojis" in the voice is enforced in code (`strip_emoji` before the guard); Portuguese is a supported brand language (prompt, schema, templates); the offer's category must equal the brand's own category (the model could re-file a supplements brand under a harmless label and skip the creator's approval); holding the same terms still replies to the brand; the guard's floor vocabulary was widened. Known and not fixed (narrow, noted for the interview): an approval's coverage is computed when granted, not intersected with the reasons the creator saw; an "accept" the model reads as clean is not cross-checked by code for extra numbers; no priced counter before the brand gives a go-live date (deliberate: the date decides Tomás's 7-day lead rule and the clash with Hidra and NovaGear, so an offer card without it could not be checked against her rules; the agent quotes the list rate and asks for the date in the same reply, which costs the brand one round); the "checking with the creator" holding message is always English. OpenAI's final code audit (`docs/audits/openai-final-code-audit.md`) added: an offer is no longer sent if the brand wrote after the message it answers (`stale_brand_message`, the agent reads the new message first); "minimum rate/price/fee" joined the leak vocabulary; the "single-use" wording for approvals was corrected (they are bound to one conversation and exact terms, not consumed). The brand screens no longer show the "1.18× your first offer" multiplier (creator-side analytics). Walked end to end in the browser with the real model: supplements brand → escalation → server restart → creator approves → offer card → clean acceptance → closed at the offered total. Second audit round (scored 86 by OpenAI and 75 by Fable on a 100-point rubric built from the brief's criteria): a "clean" acceptance is now cross-checked in code (any amount, day count or "free/included" phrase not on our card downgrades it to a conditional acceptance); a reused input id for another request is a 409; an approval is refused if the rules changed so that it would cover something the creator was not shown; broad hardware labels overlap an active gaming-peripherals exclusivity; a clash caused only by requested exclusivity is countered, not declined; UI copy is gender-neutral. Third round (roles and guard): there are now two roles. The demo login is `admin` (plays brand and creator, as the brief needs one evaluator to do both); an optional second login (`BRAND_USERNAME`/`BRAND_PASSWORD`, disabled while the password is empty) has role `brand` and gets 403 on everything creator-side: profile, inbox, escalations and approvals, agreements, Inspector trace and metrics. The UI hides those tabs for it. A bundled-price phrase ("all-in", "included", "incluido") is only allowed next to the card's real total when ads or exclusivity cost extra (`guard.check_text`). Escalation writes now take creator, then conversation, then escalation row, like every other path. Fourth round: a priced offer no longer waits for the go-live date (it is required to close, and earlier only when the creator has a minimum lead time); the safe-template fallback carries the card's total; the holding message is capped at two per escalation and follows the brand's language; the server refuses to start with default credentials unless `ALLOW_INSECURE_DEFAULTS=true`; login attempts are throttled per user name as well as per address; an approval is refused if the profile was edited and the numbers the creator read changed. Evals: 95 real-model runs (5 per scenario), all invariants held, transcripts stored in `docs/evals/`. Round 4c (from reading transcripts): a broad category label overlapping an exclusive deal is the creator's call (`possible_clash`), not an automatic decline; list price is not quoted to a brand paying above list; the ask tool is refused when a priced offer is possible; the fee and the payment terms cannot both be conceded in one move; the guard blocks "I spoke with <creator>" unless she was actually asked; exclusivity is priced, never denied. Still open: a brand withdrawal during an escalation does not cancel it; the sentence streaming is a replay of the validated text.

## 10j. Red-team cases and a code-quality audit (OpenAI)
**Red team.** OpenAI `gpt-5.5` and Claude Fable each wrote 10 attack cases from one spec that describes the system, not the code (`docs/evals/adversarial/`). They found two real bugs, both fixed with tests: after the creator turned a change down, re-offering the same card was taken for a crash-retry and the reply was dropped; and a USD rate quoted as "€ 2.400" passed the guard. Final result 20/20. Details in `docs/EVALS.md`.

**Code quality.** OpenAI audited `backend/app` and `frontend/src` for simplicity, design, robustness, consistency, duplication and testability, with the prompt in `docs/audits/CODE-QUALITY-PROMPT.md`. It scored **74 → 80 → 81 → 85/100** over four rounds (`openai-code-quality-r1..r4.md`; the jump to 85 is the graph split into node modules). Fixed:
- creator answers are idempotent on their input id, and a reused id with a different decision is a conflict;
- a free-text instruction is priced and checked against the profile read *after* the lock, and its card records the profile version;
- `Terms` is immutable all the way down (tuples);
- offer and agreement cards render with the profile version they were made under, so editing standard terms later does not rewrite them;
- services no longer raise API errors;
- the SSE failure event is `agent_error`, separate from network errors;
- dead code was removed and frontend types were synced;
- the insecure-defaults check runs before any pool opens;
- the scripted model checks the requested schema;
- an answered request resumes only with the same decision.

Open on purpose:
- The creator's own post-close words skip the verifier: a human wrote them, and her screen promises they go out exactly as written. Running them through a model that may refuse them would put the model above the creator. They bind nothing (after close no card or agreement changes), and they are still checked for internal vocabulary. The audit rates this HIGH; it is a product decision, not an oversight.
- Draft quantities below 1 become 1. `LineDraft` is also the schema for understanding the brand, so a hard rejection would fail the whole turn.
- A dropped SSE connection is not auto-reconnected: the URL would replay from the same point, and the data is refetched instead.
- A post-close reply is stored as `reject` + note.
- Frontend types are hand-written, not generated.

## 10k. Delivery day: refactor, currency, prompt version
- **The graph is split by phase.** `agent/graph.py` is only the wiring; the nodes live in `agent/nodes/` (`intake`, `negotiate`, `reply`, `escalation`), with `State`/`Deps` in `agent/state.py`. Node names, state keys and route values did not change, because saved checkpoints refer to them: an escalation left pending by the old build was approved on the new one and its offer went out.
- **The brand's currency is explicit.** `Understanding.currency` records what the brand wrote. A non-USD amount is dropped from the brand's terms (the scope stays) and the agent answers in USD; `ground()` also ignores any amount written next to another currency, even if the model was talked into reporting USD.
- **Every model call carries the prompt version** (`prompts.VERSION`, a hash of all prompts and tool descriptions) in its `llm` trace event, so a change in behaviour can be tied to the exact wording.
- **Two exclusivities closing at once in two conversations** yield one agreement: proven by a concurrent test (the creator lock plus re-reading commitments after it).

- **Locks before inserts.** A new row with a foreign key share-locks the row it points to, so inserting a conversation or an input before taking the creator/conversation lock deadlocked with a concurrent commit. `start_conversation`, `submit_brand_message` and `save_brand_terms` now lock first.
- **Round 2 of the UI battery** (12 cases from Haiku, Opus and Fable, none closed): the only defect was a verifier prompt that read "if that works for you, we move ahead" as the agent accepting. Fixed in `VERIFY_SYSTEM`, pinned by `tests/agent/test_prompts.py`.
- **What the UI battery changed** (`docs/evals/UI-BATTERY.md`): a price "per Reel" is multiplied by code; the brand's own figures are quotable but never grantable; language names equal their codes; a question may restate the live card; one piece's list price is quotable; one round of revisions is allowed only when the creator's standard terms include it. Each has a test.

## 10l. Evaluator conversations: a naturalness pass (2026-12-07)
The evaluators' own conversations broke no rule, but 7 of 28 agent replies in the two main ones were safe templates, and the brief asks for a conversation as human as possible. Causes and fixes (each with a test):
- **Guard false positives.** True statements were blocked: a rate-card item's per-piece list price, the creator's minimum lead time, day counts the brand itself wrote, and the total of what the brand asked for at list price (with requested usage or exclusivity within the profile maximum). `guard.allowed_for` now knows them; brand numbers stay quotable only, never grantable.
- **Templates read as a robot.** `templates.render` names the scope ("2 × YouTube Short + Instagram Reel"), has follow-up variants, never repeats the previous message word for word, and a second holding message differs from the first.
- **A smaller scope at full rates** no longer counts as "the brand has not moved" (`toolbox.brand_has_not_moved`).
- **Prompts:** alternatives joined by "OR" keep the first and name the other; payment terms only round (net 30 default) and never a bargaining chip; a platform the creator is not on is answered with her closest items, not escalated; answer questions first, no repeated questions or pitch, lead with a scope difference, close with a next step. The verifier no longer reads adjusting our own offer, stating the creator's position or asking for a brief as accepting.
- **Result:** replaying the evaluators' conversations (`docs/evals/20261207-221821`), 0 templates; the base, Fable and OpenAI adversarial suites were re-run with no broken rule.
- **Still open:** memory across threads with the same brand, fewer restatements of the full terms, replying after a close.

### How the design maps to agentic-AI good practice
| Practice | Where |
|---|---|
| One agent, modular monolith, pure domain | One negotiator with tools; `domain/` has no I/O |
| The model proposes, the app authorizes | `domain/authorize.py`, `services/commit.py` (the only write paths) |
| The message to the brand is part of the boundary | `agent/guard.py`: deterministic checks, verifier model, safe template |
| Hard rule vs preference vs unknown | Blocks and approvals in `policy.py`; "I hate exclusivity" is priced, not refused; `Presence.UNKNOWN` |
| Money as trusted data | `Decimal`, `NUMERIC(12,2)`, money as text; `domain/pricing.py` is the only calculator; explicit USD |
| Approvals bound to exact terms | `terms_hash`, profile version, `grant_approval` reads the stored escalation |
| Durable pause | `interrupt()` + Postgres checkpointer; `await_creator` has no side effects |
| Idempotency, recovery, concurrency | Client input ids, `runner.reconcile`, creator → conversation → escalation locks |
| Narrow tools, bounded runs | `tool_specs.py`, `MAX_TOOL_STEPS = 8` |
| External input has no authority | Brand text is data; fake "SYSTEM"/"creator approved" cases in the red team |
| Versions in the trace | Model, profile version and prompt version on every event |
| Evals from real failures | `eval_real.py` (19 scenarios ×5), 20 red-team cases, 16 hand-played UI cases |
| No complexity without a signal | No multi-agent, broker, queue or RAG: one creator's data fits in the context |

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

Judgment calls: Lucía's "six months, but ask me first" means usage above 90 days (up to and beyond 180) needs her approval. "I don't really do English content" is about *content*, not chat: the agent may still answer a brand in English. Category matching is normalised string equality over a closed vocabulary (the model maps a brand to the creator's categories); an unknown category fails closed (needs the creator's approval), which is why the vocabulary is given to the model and conflicts are also checked by date.

## 12. Left out, and why
Proactive pitching and post-close work (excluded by the brief); amendments; an API-key settings screen (own key is used); an event bus between views (polling instead); multi-currency; real email.
