# OpenAI code-quality audit (gpt-5.5)

## 1. Scores

| Criterion | Score | Justification |
|---|---:|---|
| Simplicity and readability | **21/25** | The graph-node extraction made the core flow much easier to read, but the guard, prompt, runner, and tool logic are still dense and stringly typed in places. |
| Design and separation of concerns | **23/25** | The domain/services/agent/API/UI layering is strong and the commit barrier is well designed, but relay handling and duplicated frontend/backend contracts weaken the boundaries. |
| Correctness and robustness of the design | **12/15** | The locking, reauthorization, durable inputs, and profile-version design are solid, but guard bypass for relays, quantity coercion, and SSE reconnect behavior remain real robustness gaps. |
| Consistency | **12/15** | Money, errors, and many backend conventions are consistent, but status strings, post-close decision semantics, and TypeScript API contracts are still manually duplicated or overloaded. |
| Duplication and dead code | **8/10** | There is little obvious dead code, but status labels, API shapes, and some metrics/query logic are repeated instead of centralized or generated. |
| Testability | **9/10** | The pure domain layer, scripted LLM seam, and extracted node modules are highly testable; remaining pain is mostly integration-heavy async/SSE behavior. |

**Total: 85/100.** The project is good and much cleaner than the previous audit, but a few remaining issues violate stated invariants or leave maintainability traps.

---

## 2. Findings

### HIGH — `backend/app/agent/nodes/reply.py`, `_write_safely` / `_creator_words`

**What is wrong:** Creator relay text bypasses `run_guard()` entirely when `_creator_words()` returns a non-leaking note:

```py
if own:
    await tr.emit("decision", "relayed_verbatim", output={"kind": kind})
    return templates.render("relay_note", language, first=ctx.creator_first_name, note=own)
```

**Why it matters:** This violates the stated invariant that every brand-bound message passes deterministic checks plus verifier; a post-close creator note can mention another active brand, include unsafe acceptance language, use foreign-currency amounts, or create confusing unrecorded obligations without any guard event.

**Concrete fix:** Treat the rendered relay note as a draft and call `run_guard(deps.llms, tr, ctx, draft, terms, kind, extra_text=own)` before sending; if it fails, fall back to `templates.render("relay", ...)` or return an escalation/error asking the creator to edit the note.

---

### MEDIUM — `backend/app/agent/schemas.py`, `LineDraft` / `draft_to_terms`; `backend/app/agent/toolbox.py`, `_price_terms`

**What is wrong:** Invalid model/tool quantities are silently coerced to `1`:

```py
LineDraft.quantity: int = 1
...
Line(key=x.key, quantity=max(1, x.quantity))
```

and in `_price_terms`:

```py
lines = [Line(key=x.key, quantity=max(1, x.quantity)) for x in a.lines]
```

**Why it matters:** The code claims model output is validated in code, but `0` or negative quantities become real deliverables instead of being rejected; for binding terms, silent repair is the wrong failure mode.

**Concrete fix:** Change `LineDraft.quantity` to `quantity: int = Field(default=1, ge=1, le=1000)`, import `Field`, and remove the `max(1, ...)` calls in both `draft_to_terms()` and `_price_terms()`.

---

### MEDIUM — `frontend/src/api.ts`, `follow`; `frontend/src/Brand.tsx`, `Chat`

**What is wrong:** Native EventSource `"error"` closes the stream permanently, and `Chat` only reattaches when `active?.input_id` changes:

```ts
es.addEventListener('error', () => {
  if (finished) return
  end()
  h.onError?.('The connection was interrupted.')
})
```

```ts
useEffect(() => {
  if (active && following.current !== active.input_id) {
    attach(...)
  }
}, [active?.input_id])
```

**Why it matters:** A transient network drop loses live progress for the same still-running input, despite the comment saying the view will pick the run back up from `active_input`.

**Concrete fix:** Either let EventSource do its built-in reconnect by not closing on native `"error"`, or implement explicit reconnect state/backoff and include that reconnect token in the `Chat` effect dependency.

---

### LOW — `frontend/src/Creator.tsx`, `Request`; `backend/app/agent/nodes/escalation.py`, `_relay_post_close`; `backend/app/schemas.py`, `AnswerRequest`

**What is wrong:** A post-close “Send reply” submits `answer('reject', text)`, and the backend stores that as a rejection even when the creator is simply providing brand-facing reply text.

```tsx
<button ... onClick={() => answer('reject', text)}>
  Send reply
</button>
```

**Why it matters:** The persisted escalation answer and trace are semantically misleading; a positive post-close response can be recorded as `{"decision": "reject"}`.

**Concrete fix:** Add a distinct post-close decision such as `"reply"` to `AnswerRequest` and `AgentRunner._validate_answer`, store `{"decision": "reply", "note": ...}`, and reserve approve/reject for approval requests.

---

### LOW — `frontend/src/api.ts`, API interfaces; `frontend/src/tone.ts`, `toneOf`; `frontend/src/DealSheet.tsx`, `NEXT`; backend status strings

**What is wrong:** Frontend API shapes and status behavior are manually duplicated from backend schemas/status strings.

**Why it matters:** The previous `Escalation.answer` drift was fixed, but the pattern remains: a backend field or status can change without TypeScript noticing, producing stale labels or missing data in the UI.

**Concrete fix:** Generate TypeScript types from FastAPI’s OpenAPI schema and centralize conversation statuses in one backend enum-like module plus one frontend mapping.

---

### LOW — `backend/app/services/views.py`, `metrics`

**What is wrong:** `metrics()` counts commit rejections and guard failures by selecting every `AgentEvent.output` and filtering in Python.

```py
rejections = len([
    1
    for (out,) in (
        await session.execute(select(AgentEvent.output).where(AgentEvent.kind == "commit"))
    ).all()
    if isinstance(out, dict) and out.get("ok") is False
])
```

**Why it matters:** The Inspector metrics endpoint becomes unbounded as traces accumulate, even though the database can count JSONB predicates directly.

**Concrete fix:** Replace the Python loops with SQL counts over JSONB, e.g. count `AgentEvent.kind == "commit"` where `AgentEvent.output["ok"].as_boolean().is_(False)`.

---

## Earlier audit status

**Fixed:**

- `backend/app/agent/runner.py::AgentRunner._validate_answer` now allows an already-answered escalation when the stored decision matches the incoming durable creator-answer input.
- `backend/app/agent/graph.py::build_graph` is now mostly wiring; node bodies were moved into `backend/app/agent/nodes/*`, which materially improves readability and testability.
- Profile-versioned rendering remains fixed in `services/views.py` and `services/deal_sheet.py`.
- `AnswerRequest.note` NUL stripping remains fixed.
- Structured LLM schema validation and scripted schema assertions remain fixed.
- `frontend/src/api.ts::Escalation` includes `answer`.

**Not fixed:**

- Relay messages still bypass the guard, now in `backend/app/agent/nodes/reply.py::_write_safely`.
- Invalid quantities are still coerced to `1`.
- SSE native error handling still closes permanently instead of reconnecting.
- Post-close replies are still represented as `"reject"`.
- Frontend/backend API and status contracts are still manual.
- Metrics still count some JSONB event fields in Python.

---

## 3. What would raise the score

1. **Run the guard on creator relay messages, with a safe fallback when it fails** — **+3 points**.
2. **Reject invalid quantities instead of coercing them** — **+2 points**.
3. **Fix SSE reconnect behavior for transient EventSource errors** — **+2 points**.
4. **Use a real post-close `"reply"` decision instead of overloading `"reject"`** — **+1 point**.
5. **Generate frontend API types and centralize status mappings** — **+2 points**.
6. **Move metrics JSONB counts into SQL** — **+1 point**.

---

## 4. What is genuinely good

- The pure `domain/` layer is clean, deterministic, and easy to test.
- `services/commit.py` is a strong central write barrier for offers and agreements.
- The transaction/locking/re-read/reauthorize pattern is unusually thoughtful for a take-home.
- The graph is now much better separated into node modules.
- Observability through `agent_events` is excellent.
- The scripted LLM seam is a strong testing strategy.
- Money handling and profile-versioned rendering are handled carefully.
