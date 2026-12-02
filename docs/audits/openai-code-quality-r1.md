# OpenAI code-quality audit (gpt-5.5)

## Scores

| Criterion | Score | Justification |
|---|---:|---|
| Simplicity and readability | 18/25 | The pure domain and service modules are mostly readable, but `agent/graph.py` is a very large nested state machine with many magic state keys and mixed responsibilities, making the most important code hard to reason about. |
| Design and separation of concerns | 19/25 | The intended layering is mostly well executed, especially `domain/` and commit services, but there are real boundary leaks such as services raising API errors and the graph doing direct persistence/orchestration work in one place. |
| Correctness and robustness of the design | 11/15 | The transaction and authorization design is strong, but creator-answer idempotency, stale profile handling in instruction interpretation, and mutable “immutable” domain terms are meaningful robustness issues. |
| Consistency | 11/15 | Conventions are generally consistent, but API/frontend types drift, statuses and route strings are repeated as plain strings, and several important functions lack useful type annotations. |
| Duplication and dead code | 7/10 | There is not much harmful duplication, but there are unused parameters/helpers and duplicated status/type knowledge across backend and frontend. |
| Testability | 8/10 | Pure domain logic and scripted LLM seams are excellent, but the nested graph nodes and direct database access inside the graph make isolated tests harder than they need to be. |

**Total: 74/100**

---

## Findings

### HIGH — `backend/app/api/escalations.py`, `answer`: creator-answer idempotency is broken

**What is wrong:** `answer()` checks `esc.status != "pending"` before it calls `submit_creator_answer()`, so retrying the same `input_id` after the first answer was applied returns `409 already_answered` instead of returning/reusing the durable input.  
**Why it matters:** The durable inbox contract says client-generated ids make retries safe; this endpoint violates that for creator approvals, which is one of the highest-stakes write paths.  
**Concrete fix:** If `body.input_id` is present, first look up the existing `Input`; if it exists and matches this escalation/conversation, return `Submitted(...)` for that input before checking escalation status.

---

### HIGH — `backend/app/services/inbox.py`, `submit_creator_answer`: idempotency comparison ignores decision and note

**What is wrong:** When an existing creator-answer input is found, the code only checks `escalation_id`; it does not verify that `decision` and `note` match the original request.  
**Why it matters:** Reusing an `input_id` with a different approval/rejection payload silently aliases to the old request, which is dangerous for authorization flows.  
**Concrete fix:** In the existing-input branch, compare `decision` and `note` as well as `escalation_id`, and raise `InputConflict` if any differ.

---

### HIGH — `backend/app/agent/interpret.py`, `interpret_instruction`: derived approvals can be based on stale profile/rules

**What is wrong:** The function loads `ctx`, calls the LLM, then later locks the conversation but evaluates and stores the new escalation using the old `ctx.profile`, `ctx.commitments`, and `ctx.today`; it also does not store `profile_version` in the derived escalation.  
**Why it matters:** A creator can edit floors/rules while the LLM is interpreting free text; the resulting approval card may show stale violations, and `grant_approval()` cannot do its stricter profile-version check because the derived escalation lacks `profile_version`.  
**Concrete fix:** After `await lock_conversation(...)` in the second transaction, call `load_ctx()` again and use that fresh context for `evaluate()`, `offer_card()`, and `upsert_escalation(..., extra={..., "profile_version": ctx.profile_version})`.

---

### HIGH — `backend/app/domain/terms.py`, `Terms`: the supposedly immutable core domain object is still mutable

**What is wrong:** `Terms` is configured with `frozen=True`, but fields such as `lines: list[Line]` and `non_standard: list[str]` remain mutable lists.  
**Why it matters:** The comments and hash-bound approval design rely on exact immutable terms; a list can be mutated after hashing/authorization, making the mental model weaker and creating subtle test and future-maintenance hazards.  
**Concrete fix:** Change immutable domain collections to tuples, e.g. `lines: tuple[Line, ...] = ()` and `non_standard: tuple[str, ...] = ()`, and have validators return tuples while serializers still emit JSON arrays.

---

### MEDIUM — `backend/app/agent/graph.py`, `build_graph`: one oversized nested function owns too much of the system

**What is wrong:** `build_graph()` defines most node implementations inline, mixes routing, persistence, authorization checks, prompt-stage construction, status changes, fallback behavior, and escalation handling in one very large closure.  
**Why it matters:** This is the central behavior of the product, and the current shape makes local reasoning, reuse, and isolated testing unnecessarily difficult.  
**Concrete fix:** Extract the larger nodes into module-level functions or small classes with explicit dependencies, starting with `understand`, `reply`, and `apply_answer`; keep `build_graph()` limited to wiring.

---

### MEDIUM — `backend/app/services/views.py`, `creator_or_404` / `conversation_or_404`: service layer depends on API error types

**What is wrong:** `services/views.py` imports and raises `app.api.errors.ApiError`.  
**Why it matters:** It reverses the dependency direction: services should not know FastAPI/API response shapes, and this makes reuse/tests outside the HTTP layer messier.  
**Concrete fix:** Raise service-level exceptions such as `NotFoundError`, and translate them to `ApiError` in the API layer, or move these `*_or_404` helpers into `backend/app/api/`.

---

### MEDIUM — `backend/app/services/inbox.py`, `start_conversation`: idempotency comparison ignores `brand_name`

**What is wrong:** Retrying an existing `input_id` compares creator and text, but not the original brand name.  
**Why it matters:** A reused id with a different brand name is a different request but currently returns the old conversation, violating the durable input contract.  
**Concrete fix:** Store `brand_name` in `Input.payload` for the first message and compare it in the existing-input branch, or compare against `conv0.brand_name`.

---

### MEDIUM — `frontend/src/api.ts` and backend schemas: manually maintained frontend API types have already drifted

**What is wrong:** `InboxItem` omits `priority_score`, `Conversation.agreement` omits `created_at`, and `Escalation.reasons` omits `kind`, all of which are sent by the backend.  
**Why it matters:** Manual type drift undermines TypeScript’s value and makes future UI changes error-prone because fields appear nonexistent or incorrectly shaped.  
**Concrete fix:** Either generate frontend types from the FastAPI OpenAPI schema, or immediately update `api.ts` to exactly mirror the backend response models.

---

### MEDIUM — `frontend/src/api.ts`, `follow`: custom SSE `"error"` events are conflated with native EventSource errors

**What is wrong:** The code registers `es.addEventListener('error', ...)` and treats the event as a `MessageEvent` with optional `data`, but EventSource also emits native network `error` events that do not have server JSON data.  
**Why it matters:** A transient connection issue closes the stream permanently instead of allowing EventSource reconnect behavior, weakening the “agent keeps working and reconnects” UX.  
**Concrete fix:** Use a custom server event name such as `"agent_error"` for application errors, and let native `"error"` either reconnect or show a reconnecting state without closing immediately.

---

### LOW — `backend/app/agent/schemas.py`, `draft_to_terms`: unused `default_unknown` parameter

**What is wrong:** `draft_to_terms(draft, *, default_unknown: bool = True)` accepts `default_unknown` but never reads it.  
**Why it matters:** Unused parameters make callers wonder about behavior that does not exist and are especially misleading in conversion/validation code.  
**Concrete fix:** Remove the parameter, or implement the alternate behavior if it is actually needed.

---

### LOW — `backend/app/agent/toolbox.py`, `preview_violations`: unused helper

**What is wrong:** `preview_violations()` is defined but not referenced in the provided code.  
**Why it matters:** Dead helpers add noise in a module that is otherwise security-sensitive because it mediates model tool calls.  
**Concrete fix:** Delete it, or move it next to the code that actually uses it if usage exists outside this bundle.

---

### LOW — `backend/app/agent/llm.py`, `dumps`: unused helper

**What is wrong:** `dumps()` wraps `json.dumps()` but is not used.  
**Why it matters:** Small dead utilities accumulate and make it harder to tell what the supported surface area is.  
**Concrete fix:** Delete `dumps()`.

---

### LOW — `backend/app/main.py`, `lifespan`: insecure-default check happens after opening pools

**What is wrong:** The app opens the checkpointer and lock pools and runs checkpoint setup before checking `AUTH_PASSWORD` / `SESSION_SECRET` defaults; if the check raises before the `try/finally`, cleanup is not guaranteed.  
**Why it matters:** Startup failure paths should be simple and leak-free, especially for deployment misconfiguration.  
**Concrete fix:** Move the insecure-default validation to the start of `lifespan()` before creating/opening pools.

---

## What would raise the score

1. **Fix creator-answer idempotency end to end** (`api/escalations.py`, `services/inbox.py`) — **+5 points**.  
2. **Make `Terms` truly immutable by replacing mutable lists with tuples** — **+4 points**.  
3. **Re-read context after locking in `interpret_instruction()` and store `profile_version` on derived escalations** — **+4 points**.  
4. **Extract `agent/graph.py` nodes into typed, independently testable functions/classes** — **+6 points**.  
5. **Remove service-to-API dependency from `services/views.py`** — **+3 points**.  
6. **Generate or synchronize frontend API types from backend schemas** — **+3 points**.  
7. **Delete the small unused helpers/parameters and consolidate duplicated status/type strings** — **+2 points**.

---

## What is genuinely good

- The pure `domain/` layer is a strong design choice and mostly well executed.  
- The commit path re-authorizes under lock and keeps offers/agreements centralized, which is exactly the right safety shape.  
- The guard design is layered, fail-closed, and thoughtfully separates prose from binding terms.  
- Observability is unusually thorough for a take-home project.  
- The scripted LLM seam is excellent for deterministic tests.  
- Money handling with `Decimal` and text serialization is consistently treated as important.
