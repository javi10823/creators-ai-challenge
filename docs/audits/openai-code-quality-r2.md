# OpenAI code-quality audit (gpt-5.5)

## 1. Scores

| Criterion | Score | Justification |
|---|---:|---|
| Simplicity and readability | **19/25** | The domain and service code is mostly clear and purposeful, but the central agent flow in `agent/graph.py::build_graph` is still a very large stringly-typed closure that is hard to read locally. |
| Design and separation of concerns | **21/25** | The domain/services/agent/API/UI layering is strong overall, but graph nodes still mix orchestration, persistence and staging, and profile-versioned offers are not consistently rendered from their recorded version. |
| Correctness and robustness of the design | **12/15** | The locking, transaction and authorization model is good, but creator-answer restart idempotency, card/profile drift after edits, and a few validation/sanitization gaps remain. |
| Consistency | **12/15** | Money/API error conventions are generally consistent, but status strings, frontend API types, and “sent exactly as written” behavior still drift between layers. |
| Duplication and dead code | **8/10** | The previous obvious dead helpers are gone, but status/type knowledge is still manually duplicated across backend and frontend. |
| Testability | **8/10** | Pure domain functions and scripted LLM seams are excellent, but the nested graph nodes and a loose structured-output fake weaken isolated tests. |

**Total: 80/100.**

---

## 2. Findings

### HIGH — `backend/app/agent/runner.py`, `AgentRunner._creator_answer` / `_validate_answer`

**What is wrong:** `_validate_answer()` rejects any escalation whose status is no longer `"pending"`, even if it was already answered by the same durable creator input during a previous crashed/resumed run.  
**Why it matters:** Domain writes and LangGraph checkpoints are intentionally separate; if the process crashes after `grant_approval()` or `mark_answered()` commits but before the graph checkpoint advances, reconcile can strand the input as failed instead of resuming idempotently.  
**Concrete fix:** In `_validate_answer()`, allow `esc.status == "answered"` when `esc.answer["decision"]` matches the payload decision, then let `apply_answer()` continue idempotently; block only mismatched answered decisions, and add a regression test for “approval committed, checkpoint still at interrupt”.

---

### MEDIUM — `backend/app/services/views.py`, `conversation_detail` / `agreements`; `backend/app/services/deal_sheet.py`, `public_sheet`

**What is wrong:** Cards for persisted `Offer` and `Agreement` rows are rendered with `get_current_profile()`, even though those rows store `profile_version`.  
**Why it matters:** If the creator edits labels, standard terms, rate-card items, or voice/rules later, old offer/agreement cards can display today’s profile rather than the terms/profile version recorded at the time.  
**Concrete fix:** Add a `get_profile_version(session, creator_id, version)` helper and use `offer.profile_version` / `agreement.profile_version` when rendering agent offers and agreements; for exact legal/display stability, store the rendered standard terms snapshot on the offer/agreement.

---

### MEDIUM — `backend/app/agent/graph.py`, `build_graph`

**What is wrong:** `build_graph()` still defines nearly the whole agent as nested functions inside one large closure, including routing, DB writes, staging, guard fallback, escalation creation, and answer application.  
**Why it matters:** This is the product’s most important behavior, and the current shape makes local reasoning, type checking, and isolated unit testing much harder than necessary.  
**Concrete fix:** Keep `build_graph()` as wiring only and move node bodies to module-level async functions or a small `GraphNodes` class with explicit dependencies, starting with `understand`, `reply`, and `apply_answer`.

---

### MEDIUM — `backend/app/agent/schemas.py`, `draft_to_terms`; `backend/app/agent/toolbox.py`, `_price_terms`

**What is wrong:** Invalid draft quantities are silently coerced with `max(1, x.quantity)`.  
**Why it matters:** The docstring says bad model output is rejected, but `0` or negative quantities become `1`, which silently changes model/tool input into a real term.  
**Concrete fix:** Put `Field(ge=1, le=1000)` on `LineDraft.quantity`, remove both `max(1, ...)` calls, and let Pydantic validation fail closed.

---

### MEDIUM — `frontend/src/api.ts`, `follow`

**What is wrong:** The custom server error event was renamed to `"agent_error"`, but native EventSource `"error"` still closes the stream permanently.  
**Why it matters:** A transient network drop loses the live progress stream; the comment says the view will pick it up again from `active_input`, but the effect depends on the same `active.input_id`, so it often will not reattach automatically.  
**Concrete fix:** Do not close on native `"error"`; either let EventSource perform its normal reconnect or set a “Reconnecting…” state and explicitly recreate `follow(s, handlers)` after a short backoff.

---

### LOW — `backend/app/schemas.py`, `AnswerRequest`

**What is wrong:** `AnswerRequest.note` has no `clean_text` validator, unlike `ConversationCreate.text`, `MessageCreate.text`, and `InterpretRequest.text`.  
**Why it matters:** Creator free text can still contain NUL characters, which PostgreSQL rejects in text/JSONB and which the project explicitly tries to strip at input boundaries.  
**Concrete fix:** Add a `field_validator("note", mode="before")` that applies `clean_text()` to non-null strings.

---

### LOW — `backend/app/agent/graph.py`, `reply`; `frontend/src/Creator.tsx`, `Request`

**What is wrong:** The UI says a post-close creator reply “is sent exactly as you write it,” but `reply()` wraps relay text through `templates.render("relay_note", ...)`, adding `"I checked with {first}: ..."`.  
**Why it matters:** A creator may write a complete brand-facing message, and the brand receives a modified/awkward prefixed version despite the UI promise.  
**Concrete fix:** Either send `extra_text` directly for post-close relay after the leak check, or change the UI hint to say the note is included verbatim inside a short manager intro.

---

### LOW — `backend/app/agent/llm.py`, `LLMs._structured`; `backend/app/agent/scripted.py`, `ScriptedChat.with_structured_output`

**What is wrong:** The scripted structured-output fake accepts any `BaseModel`, and `_structured()` revalidates using the parsed object’s own class rather than the requested `schema`.  
**Why it matters:** Tests can accidentally feed a `Claims` object where an `Understanding` is expected and not fail at the seam where they should.  
**Concrete fix:** In the fake, assert `isinstance(item, schema)`; in `_structured()`, validate with `schema.model_validate(clean_deep(parsed.model_dump()))`.

---

### LOW — `frontend/src/api.ts`, `Escalation`

**What is wrong:** The frontend `Escalation` interface still omits the backend `EscalationOut.answer` field.  
**Why it matters:** Most previous type drift was fixed, but manually maintained API types are still not an exact contract, reducing TypeScript’s usefulness.  
**Concrete fix:** Add `answer: Record<string, unknown> | null` or generate frontend types from FastAPI’s OpenAPI schema.

---

## Earlier audit status

**Fixed:**

- `api/escalations.py::answer` now handles same-`input_id` retries before the normal already-answered rejection.
- `services/inbox.py::submit_creator_answer` now compares `decision` and `note`.
- `agent/interpret.py::interpret_instruction` now re-reads context after locking and stores `profile_version`.
- `domain/terms.py::Terms` now uses tuple collections and is materially immutable.
- `services/views.py` no longer raises/imports API-layer `ApiError`; it uses a service `NotFound`.
- `services/inbox.py::start_conversation` now compares the existing conversation’s `brand_name`.
- The specific frontend type drift called out previously (`priority_score`, `agreement.created_at`, `reasons.kind`) is fixed.
- The server now uses `"agent_error"` instead of overloading SSE `"error"`.
- The unused `default_unknown`, `preview_violations`, and `dumps` findings are fixed.
- `main.py::lifespan` now checks insecure defaults before opening pools.

**Still not fixed or only partially fixed:**

- `agent/graph.py::build_graph` remains oversized and hard to test in isolation.
- SSE native-error reconnect behavior is still not fixed; only the custom application error name changed.
- Frontend/backend API types are still manual and still have at least one drift (`Escalation.answer`).
- Status strings and UI status knowledge remain duplicated across backend/frontend.

---

## 3. What would raise the score

1. **Make creator-answer resume idempotent across the “domain committed, checkpoint not advanced” crash window** — **+3 points**.  
2. **Extract `agent/graph.py` node bodies into typed, independently testable functions/classes** — **+5 points**.  
3. **Render persisted offers/agreements from their recorded profile version or a stored card snapshot** — **+3 points**.  
4. **Tighten validation/sanitization at boundaries: reject invalid quantities and clean `AnswerRequest.note`** — **+2 points**.  
5. **Fix frontend SSE reconnect behavior and generate/synchronize API types** — **+3 points**.

---

## 4. What is genuinely good

- The pure `domain/` layer is well designed and easy to test.
- Centralizing binding writes in `services/commit.py` is the right architecture.
- The guard is thoughtful: deterministic checks first, verifier second, fail-closed fallback.
- The transaction/locking story is much stronger than typical take-home projects.
- Observability via `agent_events` is excellent.
- The scripted LLM seam is a very good testing strategy, even though one schema check should be tightened.
- The previous audit’s concrete correctness issues were mostly addressed rather than papered over.
