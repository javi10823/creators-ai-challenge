import { useMemo } from 'react'
import { useQueries, useQuery } from '@tanstack/react-query'
import { get, statusLabel, type Creator, type Inbox, type InboxItem, type Metrics, type TraceEvent } from './api'
import { go } from './route'
import { Badge, Empty, ErrorBox, Query } from './ui'
import { toneOf, type Tone } from './tone'

function toneFor(e: TraceEvent): Tone {
  const ok = (e.output as { ok?: boolean } | null)?.ok
  if (e.error) return 'bad'
  if (e.kind === 'guard' || e.kind === 'commit') return ok === false ? 'bad' : 'good'
  if (e.kind === 'decision') return 'warn'
  if (e.kind === 'llm') return 'info'
  return 'neutral'
}

function Kpi({ value, label }: { value: string | number; label: string }) {
  return (
    <div className="kpi">
      <strong>{value}</strong>
      <span>{label}</span>
    </div>
  )
}

function MetricsPanel() {
  const q = useQuery({ queryKey: ['metrics'], queryFn: () => get<Metrics>('/api/metrics'), refetchInterval: 8000 })
  return (
    <Query q={q}>
      {(m) => (
        <div className="kpis" aria-label="Aggregate metrics">
          <Kpi value={Object.values(m.conversations_by_status).reduce((a, b) => a + b, 0)} label="conversations" />
          <Kpi value={m.agreements} label="deals closed" />
          <Kpi value={m.escalations} label="asked the creator" />
          <Kpi value={m.commit_rejections} label="commits refused by the rules" />
          <Kpi value={m.guard_rewrites} label="drafts blocked by the guard" />
          <Kpi value={m.safe_template_fallbacks} label="safe-template fallbacks" />
          <Kpi value={m.llm_calls} label="model calls" />
          <Kpi value={`${(m.tokens_in / 1000).toFixed(1)}k / ${(m.tokens_out / 1000).toFixed(1)}k`} label="tokens in / out" />
          <Kpi value={m.avg_run_ms ? `${(m.avg_run_ms / 1000).toFixed(1)}s` : '—'} label="avg reply step" />
        </div>
      )}
    </Query>
  )
}

/** Every step the agent took, per conversation: nodes, model calls, tools, rule checks. */
export default function Inspector({ creators, selected }: { creators: Creator[]; selected: string | null }) {
  const inboxes = useQueries({
    queries: creators.map((c) => ({
      queryKey: ['inbox', c.id],
      queryFn: () => get<Inbox>(`/api/creators/${c.id}/inbox`),
      refetchInterval: 8000,
    })),
  })
  const convs = useMemo(() => {
    const out: (InboxItem & { creator: string })[] = []
    inboxes.forEach((q, i) => {
      for (const c of [...(q.data?.items ?? []), ...(q.data?.filtered ?? [])]) out.push({ ...c, creator: creators[i].name.split(' ')[0] })
    })
    return out.sort((a, b) => b.updated_at.localeCompare(a.updated_at))
  }, [inboxes, creators])
  const loading = inboxes.some((q) => q.isLoading)
  const failed = inboxes.find((q) => q.error)

  const trace = useQuery({
    queryKey: ['trace', selected],
    queryFn: () => get<TraceEvent[]>(`/api/conversations/${selected}/trace`),
    enabled: !!selected,
    refetchInterval: 4000,
  })

  return (
    <div className="page">
      <div>
        <h1>Inspector</h1>
        <p className="muted">What the agent did, step by step. This view shows internal numbers and rules: it is for you, not for the brand.</p>
      </div>
      <MetricsPanel />
      <div className="split">
        <aside className="stack" aria-label="Conversations">
          {failed && (
            <ErrorBox error={failed.error} onRetry={() => inboxes.forEach((q) => q.error && q.refetch())} />
          )}
          {loading ? (
            <p className="muted small">Loading…</p>
          ) : convs.length === 0 && !failed ? (
            <Empty title="No conversations yet" />
          ) : (
            <ul className="list">
              {convs.map((c) => (
                <li key={c.id}>
                  <button className="item" aria-current={selected === c.id} onClick={() => go({ view: 'inspector', creator: null, rest: c.id })}>
                    <span className="meta">
                      <strong>{c.brand_name}</strong>
                      <span className="muted small">with {c.creator}</span>
                    </span>
                    <Badge tone={toneOf(c.status)}>{statusLabel(c.status)}</Badge>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </aside>
        <section aria-label="Timeline">
          {!selected ? (
            <Empty title="Pick a conversation" >It shows every node, model call, tool call, rule check and commit, with timings and tokens.</Empty>
          ) : (
            <Query q={trace} empty={(d) => d.length === 0} emptyTitle="No steps recorded for this conversation">
              {(events) => <Timeline events={events} />}
            </Query>
          )}
        </section>
      </div>
    </div>
  )
}

function Timeline({ events }: { events: TraceEvent[] }) {
  const runs = useMemo(() => {
    const map = new Map<string, TraceEvent[]>()
    for (const e of events) map.set(e.run_id, [...(map.get(e.run_id) ?? []), e])
    return [...map.values()]
  }, [events])
  const llm = events.filter((e) => e.kind === 'llm')
  const failed = events.filter((e) => e.error || (e.output as { ok?: boolean } | null)?.ok === false)
  return (
    <div className="stack">
      <div className="kpis">
        <Kpi value={runs.length} label="runs" />
        <Kpi value={llm.length} label="model calls" />
        <Kpi value={llm.reduce((a, e) => a + (e.tokens_in ?? 0) + (e.tokens_out ?? 0), 0).toLocaleString()} label="tokens" />
        <Kpi value={failed.length} label="refusals or errors" />
      </div>
      {runs.map((run, n) => {
        const t0 = new Date(run[0].started_at).getTime()
        return (
          <div key={run[0].run_id}>
            <h3 className="run-title">
              Run {n + 1} · {new Date(run[0].started_at).toLocaleString()}
            </h3>
            <div className="timeline">
              {run.map((e) => (
                <details key={e.id} className={`ev ${e.error ? 'fail' : ''}`}>
                  <summary>
                    <span className="nums at">+{((new Date(e.started_at).getTime() - t0) / 1000).toFixed(1)}s</span>
                    <Badge tone={toneFor(e)}>{e.kind}</Badge>
                    <span className="name">{e.name}</span>
                    <span className="nums meta">
                      {e.duration_ms != null ? `${e.duration_ms} ms` : ''}
                      {e.tokens_in != null ? ` · ${e.tokens_in}→${e.tokens_out ?? 0} tok` : ''}
                      {e.model ? ` · ${e.model}` : ''}
                    </span>
                  </summary>
                  <pre>{JSON.stringify({ input: e.input, output: e.output, error: e.error }, null, 2)}</pre>
                </details>
              ))}
            </div>
          </div>
        )
      })}
    </div>
  )
}
