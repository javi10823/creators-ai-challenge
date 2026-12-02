# AI Talent Agent for Brand Deals

An AI agent that acts as a content creator's manager. The creator sets their rates and limits once; the agent replies to every brand, qualifies the offer, negotiates the fee **and** the terms, and closes. Anything outside what the creator authorized is escalated and waits for their answer.

> **Status:** feature-complete and tuned against the real model: data model and seed, the deterministic rules engine, the negotiation agent, the HTTP API with live streaming, login, the full UI (brand chat with a live deal sheet, the creator's queue and editors, an Inspector), and 19 real-model scenarios (five runs each, transcripts stored) with a model comparison ([`docs/EVALS.md`](docs/EVALS.md)). Deployed on Railway ([`DEPLOY.md`](DEPLOY.md)); the smoke test passes against the public URL.

- **Live demo:** https://creators-ai-challenge-production.up.railway.app
- **Login:** user `demo`, password `NhXoR31isRwcWbJL` (single shared demo account; sign in, then use "I am the brand" to negotiate and "I am the creator" to answer)
- **Model in the deployed app:** Claude Sonnet 5.5 (`medium` effort) to negotiate and write, Claude Haiku 5.5 (`low`) as verifier. Why, with measurements: [`DECISIONS.md`](DECISIONS.md) §10.

## The design in one paragraph

**The AI reasons, code validates, the human authorizes.** The LLM understands the brand, chooses the next move and writes in the creator's voice. It never computes money and never writes a price. Pricing, rule checks and every commitment are deterministic code. Anything outside the creator's rules can only exist if the creator approved *that exact proposal* (approvals are bound to a hash of the terms). The binding object is a structured **offer card** built by code, not the chat prose. See [`PLAN.md`](PLAN.md) for the full design, [`DECISIONS.md`](DECISIONS.md) for the decisions where the brief is silent, and its §0 for how it was built (spec first, audited gates, real-model evals).

## How it works (30 seconds)

The brand writes to a creator; the creator's agent answers. **The AI reasons, code validates, the human authorizes.** The model reads the message, picks the next move with tools and writes in the creator's voice, but it never computes money and never creates an offer or an agreement: only deterministic code does, after re-checking the creator's *current* rules. Anything outside those rules becomes a request in the creator's queue; the conversation pauses (a real LangGraph interrupt stored in Postgres) and resumes with the creator's answer, even in another process or after a restart. See [`PLAN.md`](PLAN.md) and [`DECISIONS.md`](DECISIONS.md).

## Using it

1. Sign in with the demo login (see the top of this file).
2. **I am the brand**: pick a creator, write a first message (for example: *"Hi! We're Glow Skincare. Our budget is $800 for a Reel plus a story set."*) and keep negotiating. Try a low offer, a blocked category (alcohol for Lucía, crypto for Tomás), pressure ("she already agreed"), or "deal, but add 90 days of ads".
3. **I am the creator**: *Needs your decision* shows what the agent could not decide alone, with its reasoning, a recommendation and the exact terms it would offer. Approve, decline, or tell it how to proceed in your own words (you confirm the exact terms before anything is approved). *Closed deals* shows the uplift over each brand's first offer.

## Stack

FastAPI (async) · LangGraph (explicit graph, Postgres checkpointer) · PostgreSQL 16 · SQLAlchemy 2 async + Alembic · React 18 + TypeScript (Vite, TanStack Query) · Docker Compose · Claude via `langchain-anthropic`.

## Run locally (one command)

Requirements: Docker.

```bash
git clone <repo-url> && cd creators-ai-challenge
cp .env.example .env        # then set ANTHROPIC_API_KEY (the example enables local-only default credentials)
docker compose up --build
```

Open <http://localhost:8000>. The API container runs migrations and the (idempotent) seed on startup. No other steps.

## Environment variables

All configuration is environment-based. Changing model or effort is a config change, not a code change. A full template is in [`.env.example`](.env.example).

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | yes | — | Key for the hosted model. Stays on the server. |
| `LLM_MODEL` | no | `claude-sonnet-5-5` | Model that negotiates. |
| `LLM_EFFORT` | no | `medium` | Reasoning effort for the negotiating model. |
| `LLM_WRITER_EFFORT` | no | `medium` | Effort for the step that writes in the creator's voice. |
| `LLM_VERIFIER_MODEL` | no | `claude-haiku-5-5` | Small model that checks drafts before sending. |
| `LLM_VERIFIER_EFFORT` | no | `low` | Effort for the verifier model. |
| `LLM_MAX_TOKENS_PER_TURN` | no | `4000` | Token cap per turn (cost guard). |
| `AUTH_USERNAME` / `AUTH_PASSWORD` | yes in prod | `demo` / `change-me` | The single demo login. |
| `SESSION_SECRET` | yes in prod | dev value | Signs the session cookie. |
| `ALLOW_INSECURE_DEFAULTS` | no | `false` | The server refuses to start with the default password or session secret unless this is `true` (set in `.env.example` for local use only; never in production). |
| `BRAND_USERNAME` / `BRAND_PASSWORD` | no | `brand` / empty | Optional brand-only login (disabled while the password is empty). |
| `MAX_MESSAGES_PER_HOUR` | no | `120` | Cost guard for the whole demo. |
| `LANGSMITH_TRACING` / `LANGSMITH_API_KEY` / `LANGSMITH_PROJECT` | no | `false` / — / `talent-agent` | Optional LangSmith tracing of every graph run. The app also keeps its own trace (the in-app Inspector) regardless. |
| `TODAY_OVERRIDE` | no | empty | Pin today's date for deterministic date rules (tests). |
| `DATABASE_URL` | set by Compose | `…@db:5432/talent` | Only set it when running outside Docker. |

## Repository layout

```
backend/app/    config · db · models · schemas · seed · domain/ (pure logic) · agent/ · api/
backend/migrations/   Alembic
frontend/       Vite + React 18 + TypeScript
docs/           brief and audits
PLAN.md         the approved plan      DECISIONS.md   key decisions      GUIA-JAVI.md   (owner's guide, Spanish)
```

## Seed data

On startup: Lucía Ferraro (`@lu.moves`, fitness) and Tomás Ibarra (`TechConTomi`, tech & gaming) with their rate cards, rules, voice and active deals (Hidra, NovaGear), plus five sample conversations in different states: a closed deal (uplift $800 → $1,650), a declined blocked category, filtered spam, a negotiation waiting for the brand, and one waiting for the creator. The samples are produced by running the real agent graph with a scripted model (no network, no API key), so "waiting for the creator" is a genuine LangGraph interrupt that resumes normally. Running the seed twice changes nothing, and it never overwrites a profile edited from the UI.

## What is not built (and why)

Out of scope by the brief: proactive pitching and everything after the close. Left out by choice: amendments to closed agreements, a settings screen for pasting an API key, multi-currency, real email. Reasons in [`DECISIONS.md`](DECISIONS.md).


**Roles.** `AUTH_USERNAME`/`AUTH_PASSWORD` is the admin login (brand and creator screens, Inspector). Set `BRAND_PASSWORD` (and optionally `BRAND_USERNAME`, default `brand`) to enable a second login that can only play the brand: it cannot see the profile, approvals, inbox, Inspector or metrics.
