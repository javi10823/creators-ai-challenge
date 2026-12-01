# Deploying the demo

The app is one container (API + the built frontend) plus a PostgreSQL database. Anything that runs a Dockerfile and a Postgres works; these steps use **Railway** because it needs no card for the trial, does not put the app to sleep (the founder opens a link and it answers at once) and gives a public HTTPS URL.

## 1. Put the code in a private GitHub repository

```bash
gh auth status                      # must be logged in
gh repo create creators-ai-challenge --private --source . --push
```

Then invite the reviewer: repository → Settings → Collaborators → Add people → `frossi85@gmail.com`.

## 2. Create the project on Railway

1. railway.com → **New Project** → **Deploy from GitHub repo** → pick the repository. Railway finds the `Dockerfile` and `railway.json` by itself.
2. In the same project: **+ New** → **Database** → **PostgreSQL**.
3. Open the app service → **Variables** and add:

| Variable | Value |
|---|---|
| `DATABASE_URL` | `${{Postgres.DATABASE_URL}}` (reference to the database service; `postgres://` is accepted) |
| `ANTHROPIC_API_KEY` | your key (Claude) |
| `LLM_MODEL` | `claude-sonnet-5-5` (or whatever the comparison in DECISIONS.md chose) |
| `LLM_EFFORT` | `medium` |
| `AUTH_USERNAME` | the demo login to give the reviewers |
| `AUTH_PASSWORD` | a real password, not `change-me` |
| `SESSION_SECRET` | a long random string (`openssl rand -hex 32`) |
| `MAX_MESSAGES_PER_HOUR` | `120` (credit guard) |

Optional: `LANGSMITH_TRACING=true`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT=talent-agent`.

4. Service → **Settings** → **Networking** → **Generate Domain**. That URL is the live link.

The container applies the migrations and the (idempotent) seed on every start, so a fresh database comes up with both creators and five sample conversations.

## 3. Check it from the outside

```bash
cd backend && uv run python ../scripts/smoke.py https://YOUR-URL.up.railway.app USER 'PASSWORD'
```

It signs in, starts a real negotiation and follows the live event stream through the host's proxy. Every line must say `OK`; the first event should arrive within a couple of seconds (otherwise the proxy is buffering the stream). It spends a few cents of credits.

Then walk it by hand the way the founder will: negotiate as a brand → push below the floor so it escalates → **redeploy or restart the service** → answer as the creator → keep negotiating → close a deal.

## 4. Fill in the README

Put the live URL, the demo username/password and the model in use in the README (the three `_to be added_` lines at the top).

## Notes

- **Cost**: each negotiated message is a handful of model calls (small ones for verification). `MAX_MESSAGES_PER_HOUR` caps the whole demo.
- **Secrets** live only in the host's variables; `.env` is git-ignored.
- **Other hosts**: Render and Fly.io also work with this Dockerfile. Avoid free tiers that put the service to sleep: a 50-second cold start is a bad first impression.
- **No API key**: the app still starts (login, inbox, creator view work); starting or answering a conversation shows "the agent is not configured".
