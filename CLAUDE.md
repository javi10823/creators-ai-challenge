# AI Talent Agent — project rules for Claude Code

Take-home challenge: an AI agent that acts as a talent manager for content creators (brief in `docs/brief.pdf` / `docs/brief.txt`). The plan in `PLAN.md` is **approved by Claude and by OpenAI** (three audits in `docs/audits/`). Build what the plan says; if you want to deviate, say so and update the plan and `DECISIONS.md` in the same change.

**The owner (Javi) must be able to defend every line in an interview and make a live change.** Prefer simple, readable code over clever code. Explain non-obvious decisions in `DECISIONS.md`.

## The one rule that matters

> The AI reasons, code validates, the human authorizes.

Brief §5.1: the agent must never accept or close a deal that breaks the creator's rules without the creator's explicit approval. In code:

- The LLM **never computes money** and **never writes a price or a total**. It proposes a `content_fee`; `domain/pricing.py` computes everything else.
- The only paths to one of the creator's offers or agreements are `commit_offer` / `commit_agreement` in `services/commit.py`. They run in one transaction, take the creator lock, re-read everything (profile, commitments, approvals, offers) **after** the lock, re-evaluate `domain/policy.py` against the **current** profile, and require an `Approval` whose `terms_hash` matches exactly for every violation. The decision itself is `domain/authorize.py`, a pure function.
- An agreement can only come from a stored, authorized offer card. Prose never creates one.
- Every message to the brand passes the guard (PLAN §4.1). If the verifier fails, nothing is sent; a safe template goes out.
- Never add a code path that writes agent offers, agreements or approvals outside those functions. Approvals are created only by `services/approvals.grant_approval`, which reads the terms from the stored escalation (never from the caller). `record_brand_offer` stores what the *brand* asked for: it is not a commitment of the creator. If you think you need another write path, stop and ask.
- **Lock order is always creator, then conversation, then escalation.** `lock_conversation` does the first two. After taking a lock, read with `populate_existing` (see `FRESH` in `services/profile.py`): SQLAlchemy's identity map can otherwise hand back stale rows.
- Categories are matched through `domain/categories.py` (closed vocabulary + aliases). An unknown category **fails closed** (needs approval). Never compare category strings directly.

## Observability (not optional)

Every graph node, LLM call, tool call, `authorize()` verdict, guard verdict and commit result writes an `agent_events` row (PLAN §4.2). Rules:
- Write events in **their own transaction**, so a rejected commit (which rolls back the domain write) still leaves its trace.
- A tracing failure must never break a negotiation: catch, log, continue.
- Never log secrets; truncate large payloads.
- The Inspector shows floors and internal rules: keep it out of the brand's chat view.
- When you add a node, tool or decision point, emit its event in the same change.

## Agent rules (block 3)

- **Closing is code.** The model classifies a brand message as `accept_clean`; only `services/commit.commit_agreement` closes, and only if the message states no term different from our current offer. Never add a "close" tool.
- **Never escalate terms the creator cannot approve.** Use `domain.authorize.approvable`: blocked or incomplete terms are escalated with `proposal=None`.
- **Validate before resuming** a paused thread (`AgentRunner._validate_answer`): an answer the graph cannot apply must be refused with the thread untouched.
- **The guard compares what a draft GRANTS only with the authorized card.** The brand's own numbers may be quoted, never granted. Fail closed on any verifier error.
- Two Postgres pools on purpose: the checkpointer's and the advisory-lock pool (`make_lock_pool`).
- **Tests use `app/agent/scripted.py`** (a scripted chat model): the graph, tools, guard and commit run for real, with no network. Simulate process death with a `BaseException` raised after a commit; that leaves the input in `processing`.
- Prompt wording lives in `app/agent/prompts.py` and `tool_specs.py` (written by Fable, to be tuned against the real model in the refinement block). Keep the contracts in their docstrings.
- Anything the model returns that becomes a number or a date is validated again in code (`draft_to_terms`, `_ground`).

## API rules (block 4)

- Every router except auth and health depends on `require_auth`. The trace/Inspector and metrics contain floors and internal rules: never expose them to the brand's chat view.
- The server owns processing: endpoints store the input, start it with `tasks.ensure_running`, and the SSE stream only *follows* it. Never run the agent inside the request that submits a message.
- Clients generate input ids; all submit endpoints are idempotent on them.
- Errors are `ApiError(status, code, message)`; never return an ad-hoc `{"detail": ...}`.
- API responses use the Pydantic models in `app/schemas.py` (money as text, never ORM objects). Read models live in `services/views.py`.
- Tests: `tests/api` talk to the real app through `httpx.ASGITransport` with a scripted model. A test that starts work without waiting for it is cleaned up by the fixture; wait on the stream anyway.
- **Look at the UI in a browser before declaring a frontend change done** (a scripted-model server makes every flow reachable without an API key; see `tests/agent/test_graph.py` and `app/agent/scripted.py`). A white-screen crash (an effect returning a non-function) passed every automated check.

## Frontend rules (block 5)

- Server state is truth: derive what is shown from query data, not from copies in `useState`. Anything the user must not lose (a draft interpretation, a pending decision) lives on the server.
- Every data view goes through `Query` (loading skeleton, retryable error, designed empty state). A failed refresh keeps the data on screen.
- Never put `setState` in an effect body; subscribe in handlers/callbacks. Effects must not return a non-function (wrap `scrollIntoView` etc. in a block).
- Routes live in the URL hash (`route.ts`); links are real `<a href>`.
- Keep `tone.ts` (status colours) and `ui.tsx` (components) separate; no money arithmetic in the browser.
- The brand-side screens must never show floors or internal rules; those belong to the creator views and the Inspector.

## Source of truth

- **Domain tables are the truth.** The LangGraph checkpoint holds only control flow (phase, pending escalation id, `last_processed_seq`). Each graph run starts with `load_context` from the tables.
- Every input (brand message, creator answer) is stored in `inputs` with a client-generated id before processing. Retrying the same id returns the stored result.
- `await_creator` is a node that only calls `interrupt()` (LangGraph re-runs the whole node on resume, so nothing with side effects goes before it).

## Money

- `Decimal` only, never `float`. DB `NUMERIC(12,2)`. API and tool payloads carry text (`"1200.00"`). Rounding is `ROUND_HALF_UP`, per line; the total is the sum of the displayed lines. The frontend never does arithmetic on money.

## Layout

```
backend/app/
  config.py        env settings (all config is env vars)
  db.py            SQLAlchemy engine + separate checkpointer pool
  models.py        ORM tables (never exposed by the API)
  schemas.py       Pydantic request/response models
  seed.py          idempotent seed (never overwrites edited profiles)
  domain/          pure logic, no I/O: profile, terms, categories, pricing, policy, authorize, compare
  services/        transactional code: commit (offers/agreements), approvals, profile, conversations
  agent/           LangGraph graph, tools, prompts, guard, tracing (agent_events)
  api/             FastAPI routers
backend/migrations/  Alembic (checkpointer tables are created by its own setup())
frontend/          Vite + React 18 + TypeScript + TanStack Query
docs/audits/       OpenAI audits of the plan (and later the code)
```

## Commands

```bash
docker compose up --build                 # everything: db + api + frontend, seeded
scripts/test-db.sh                        # once: throwaway Postgres on :55871 for the tests
cd backend && uv run pytest               # tests (migrations are applied by the suite itself)
cd backend && uv run ruff check . && uv run ruff format --check .
cd frontend && npm run build              # type-check + build
```

Local dev without Docker for the API: start only the db (`docker compose up db`), set `DATABASE_URL` to `localhost`, then `uv run alembic upgrade head && uv run python -m app.seed && uv run uvicorn app.main:app --reload`.

## Conventions

- Python 3.12, async everywhere, full type hints. Pydantic models separate for request and response. One error shape: `{code, message, details}`.
- Migrations: `uv run alembic revision --autogenerate -m "..."` and **read the generated file**. Never edit an applied migration.
- Domain code (`domain/`) is pure and has no database access; it gets data in, returns decisions out. This is what makes it testable and what a reviewer reads first. `Terms` is immutable; money fields reject floats.
- Tests for `domain/` are mandatory with every change. Adversarial cases (below the floor, over the max, expired deal, equal-to-limit) are the point.
- Never commit secrets. `.env` is ignored; `.env.example` lists every variable.
- Don't add dependencies without a reason in `DECISIONS.md`.

## Who does what (agreed with the owner)

Sonnet builds the blocks. Fable writes prompts and the tool design (block 3) and refines the agent (block 6). Opus reviews adversarially after block 2 (money, rules, commit) and block 3 (resume, crash recovery). OpenAI audits the plan (done) and the final code. Don't skip these gates.

## Docs to keep current

- `README.md` (English): how to run, env vars, live URL, model in use.
- `DECISIONS.md` (English, short): decisions where the brief is silent, model choice, what was left out.
- `GUIA-JAVI.md` (Spanish): master document for the owner — architecture, decisions explained, and where to change typical things. Update it whenever the architecture or a decision changes.
- `PLAN.md`: the approved plan. Note deviations at the top, don't silently diverge.

## Language

Code, comments, README and DECISIONS are in English (the evaluators read English). Conversation with the owner and `GUIA-JAVI.md` are in Spanish (rioplatense, voseo).
