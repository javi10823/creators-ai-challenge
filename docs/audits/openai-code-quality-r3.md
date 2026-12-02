# OpenAI code-quality audit (gpt-5.5)

## 1. Scores

| Criterion | Score | Justification |
|---|---:|---|
| Simplicity and readability | **19/25** | The pure domain and service code is mostly clear, but `agent/graph.py::build_graph` remains a very large nested, stringly-typed control-flow closure that is hard to read locally. |
| Design and separation of concerns | **22/25** | The domain/services/agent/API/UI layering is strong, and profile-version rendering is now much better, but the graph still mixes orchestration, persistence, staging, and reply generation in one place. |
| Correctness and robustness of the design | **12/15** | The transaction/locking/authorization design is good, but creator-answer resume idempotency, invalid quantity coercion, and SSE reconnect behavior remain real robustness gaps. |
| Consistency | **12/15** | Money and API error conventions are consistent, but status strings, API contracts, and post-close answer semantics are still manually duplicated or overloaded across layers. |
| Duplication and dead code | **8/10** | There is little obvious dead code, but status knowledge and frontend/backend schema knowledge are duplicated in several places. |
| Testability | **8/10** | The pure domain layer and scripted LLM seam are very testable, but the nested graph node bodies are still awkward to unit-test in isolation. |

**Total: 81/100.**

---

## 2. Findings

### HIGH — `backend/app/agent/runner.py`, `AgentRunner._creator_answer` / `_validate_answer`

**What is wrong:** `_validate_answer()` still rejects any escalation whose status is not `"pending"`, even if the same durable creator-answer input already applied the approval/rejection before a crash left the LangGraph checkpoint at the interrupt.

**Why it matters:** Your architecture intentionally separates domain transactions from checkpoint writes; if the process dies after `grant_approval()` or `mark_answered()` commits but before the checkpoint advances, reconcile can fail the input instead of resuming idempotently.

**Concrete fix:** Allow `esc.status == "answered"` when `esc.answer["decision"]` matches the incoming payload decision; reject only mismatched answered decisions, then let `apply_answer()` continue idempotently. Add a regression test for “approval committed, checkpoint still at interrupt.”

---

### MEDIUM — `backend/app/agent/graph.py`, `reply`

**What is wrong:** Human relay text bypasses the guard entirely: when `kind == "relay"` and `extra_text` does not match `LEAK`, `reply()` renders `relay_note` into `text` and skips the `run_guard()` loop via `range(0 if text else 3)`.

**Why it matters:** This breaks the stated invariant that every brand-bound message passes deterministic checks plus verifier. A creator-written post-close note can still leak another active brand, promise extras, or otherwise create confusing unrecorded obligations in prose.

**Concrete fix:** Do not skip the guard for relays. Treat the rendered relay note as the draft, call `run_guard(..., plan_kind="relay", extra_text=own)`, and only send it if the guard passes; otherwise fall back to the safe relay template or ask the creator to edit.

---

### MEDIUM — `backend/app/agent/graph.py`, `build_graph`

**What is wrong:** `build_graph()` still contains almost the entire agent implementation as nested functions: understanding, routing, DB writes, reply drafting, guard fallback, commits, escalation creation, interrupt resume, and answer application.

**Why it matters:** This is the most important behavior in the product, and the current shape makes local reasoning, typing, reuse, and focused unit tests harder than they need to be.

**Concrete fix:** Keep `build_graph()` as wiring and move node bodies to module-level functions or a small `GraphNodes` class with explicit dependencies. Start with `reply`, `apply_answer`, and `understand`, because they carry the most side effects.

---

### MEDIUM — `backend/app/agent/schemas.py`, `draft_to_terms`; `backend/app/agent/toolbox.py`, `_price_terms`

**What is wrong:** Invalid model/tool quantities are silently coerced with `max(1, x.quantity)`, and `LineDraft.quantity` has no `ge`/`le` constraints.

**Why it matters:** The code says malformed model output is rejected in code, but `0` or negative quantities are silently converted into a real deliverable quantity. That is the wrong failure mode for binding deal terms.

**Concrete fix:** Change `LineDraft.quantity` to `quantity: int = Field(default=1, ge=1, le=1000)`, import `Field`, and remove both `max(1, x.quantity)` calls.

---

### MEDIUM — `frontend/src/api.ts`, `follow`; `frontend/src/Brand.tsx`, `Chat`

**What is wrong:** Native EventSource `"error"` closes the stream permanently, and `Chat`’s reattach effect depends only on `active?.input_id`, so it usually will not reattach when the same input is still active.

**Why it matters:** A transient network interruption loses live progress despite the comment saying the view will pick the run back up from `active_input`.

**Concrete fix:** Either let EventSource perform its built-in reconnect by not closing on native `"error"`, or set explicit reconnect state and recreate `follow()` after a short backoff. Include the connection attempt/reconnect token in the effect dependency if you choose explicit reconnects.

---

### LOW — `frontend/src/Creator.tsx`, `Request`; `backend/app/agent/graph.py`, `apply_answer`

**What is wrong:** A post-close “send reply” posts `answer('reject', text)`, and the backend stores that as a rejection even though the creator is simply providing brand-facing text.

**Why it matters:** The persisted escalation answer and trace become semantically misleading: a positive post-close reply can be recorded as `"decision": "reject"`.

**Concrete fix:** Add a distinct post-close decision such as `"reply"` to `AnswerRequest` and `AgentRunner._validate_answer`, or create a separate post-close reply endpoint that does not overload approve/reject.

---

### LOW — `frontend/src/api.ts`, API interfaces; `frontend/src/tone.ts`, `toneOf`; `frontend/src/DealSheet.tsx`, `NEXT`; backend status constants

**What is wrong:** Frontend API types and status behavior are still manually duplicated from backend schemas and status strings.

**Why it matters:** One previous drift is fixed, but the pattern remains: new backend fields/statuses can silently become missing or inconsistently rendered in the UI.

**Concrete fix:** Generate TypeScript types from FastAPI’s OpenAPI schema, and centralize conversation statuses in one backend enum-like module plus one generated/frontend mapping.

---

### LOW — `backend/app/services/views.py`, `metrics`

**What is wrong:** `metrics()` computes `commit_rejections` and `guard_rewrites` by selecting every matching `AgentEvent.output` and counting in Python.

**Why it matters:** The Inspector metrics endpoint becomes unbounded as traces accumulate, even though Postgres can count these JSONB predicates directly.

**Concrete fix:** Replace the Python loops with SQL counts over JSONB fields, e.g. count commit events whose `output["ok"]` is false and guard events whose `output["ok"]` is false.

---

## Earlier audit status

**Fixed:**

- `services/views.py::conversation_detail`, `services/views.py::agreements`, and `services/deal_sheet.py::public_sheet` now render persisted agent offers/agreements using `profile_version` through `Profiles.get(...)`.
- `backend/app/schemas.py::AnswerRequest` now strips NULs from `note`.
- The post-close UI hint now says the creator’s words are sent after a short intro, matching `templates.render("relay_note", ...)`.
- `backend/app/agent/llm.py::LLMs._structured` now validates against the requested schema, and `backend/app/agent/scripted.py::ScriptedChat.with_structured_output` asserts the scripted item is an instance of that schema.
- `frontend/src/api.ts::Escalation` now includes `answer`.

**Not fixed or only partially fixed:**

- `AgentRunner._creator_answer` / `_validate_answer` is still not idempotent across the “domain write committed, checkpoint not advanced” crash window.
- `agent/graph.py::build_graph` remains oversized and hard to test in isolation.
- Invalid draft quantities are still silently coerced to `1`.
- Native SSE error handling still closes permanently rather than reconnecting.
- Frontend/backend API and status contracts are still manual, even though the specific `Escalation.answer` drift was fixed.

---

## 3. What would raise the score

1. **Fix creator-answer resume idempotency across checkpoint/domain crash windows** — **+3 points**.
2. **Extract graph node bodies out of `build_graph()` into typed, independently testable functions/classes** — **+4 points**.
3. **Run the guard on human relay messages instead of bypassing it** — **+2 points**.
4. **Reject invalid quantities instead of coercing them** — **+2 points**.
5. **Fix SSE reconnect behavior for native EventSource errors** — **+2 points**.
6. **Generate frontend API types and centralize status mappings** — **+2 points**.

---

## 4. What is genuinely good

- The pure `domain/` layer is well separated, readable, and easy to test.
- `services/commit.py` is a strong central write barrier for offers and agreements.
- The locking and re-authorization model is much better than typical take-home code.
- The guard design is thoughtful, even though relay handling currently violates the invariant.
- Observability through `agent_events` is excellent.
- The scripted LLM seam is a good testing strategy.
- Profile-versioned rendering is now materially improved from the previous audit.
