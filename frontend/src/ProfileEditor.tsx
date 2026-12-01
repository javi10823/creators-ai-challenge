import { useEffect, useState, type KeyboardEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, explain, get, put, type Creator, type ProfileData, type ProfileResponse } from './api'
import { Query } from './ui'

const MONEY = /^\d+(\.\d{1,2})?$/

// Unsaved edits survive switching tabs or creators within the session (kept per creator).
const drafts = new Map<string, { version: number; data: ProfileData }>()

function problemsOf(d: ProfileData): string[] {
  const out: string[] = []
  for (const r of d.rate_card) {
    if (!MONEY.test(r.list_price) || !MONEY.test(r.floor)) out.push(`${r.label}: prices must be amounts like 1200 or 1200.50.`)
    else if (Number(r.floor) > Number(r.list_price)) out.push(`${r.label}: the floor cannot be higher than the list price.`)
  }
  for (const [name, rule] of [['Usage rights', d.rules.usage], ['Exclusivity', d.rules.exclusivity]] as const) {
    if (!/^\d+(\.\d+)?$/.test(String(rule.rate_pct))) out.push(`${name}: the percentage must be a number.`)
    if (rule.max_days < 0) out.push(`${name}: the maximum days cannot be negative.`)
  }
  if (d.rules.content_languages.length === 0) out.push('Add at least one language you create content in.')
  if (!d.voice.trim()) out.push('Describe your voice: the agent writes with it.')
  return out
}

function TagInput({ label, hint, value, onChange }: { label: string; hint?: string; value: string[]; onChange: (v: string[]) => void }) {
  const [text, setText] = useState('')
  const add = () => {
    const t = text.trim()
    if (t && !value.includes(t)) onChange([...value, t])
    setText('')
  }
  const key = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter' || e.key === ',') {
      e.preventDefault()
      add()
    } else if (e.key === 'Backspace' && !text && value.length) onChange(value.slice(0, -1))
  }
  return (
    <div className="field">
      <span>{label}</span>
      <div className="tags">
        {value.map((t) => (
          <span key={t} className="tag">
            {t}
            <button type="button" aria-label={`Remove ${t}`} onClick={() => onChange(value.filter((x) => x !== t))}>
              ×
            </button>
          </span>
        ))}
        <input value={text} onChange={(e) => setText(e.target.value)} onKeyDown={key} onBlur={add} aria-label={`Add to ${label}`} placeholder="Type and press Enter" />
      </div>
      {hint && <span className="hint">{hint}</span>}
    </div>
  )
}

export default function ProfileEditor({ creator }: { creator: Creator }) {
  const q = useQuery({
    queryKey: ['profile', creator.id],
    queryFn: () => get<ProfileResponse>(`/api/creators/${creator.id}/profile`),
  })
  // The note lives here: the form remounts on every saved version and must not lose it.
  const [note, setNote] = useState<Note | null>(null)
  return <Query q={q}>{(p) => <Form key={p.version} initial={p} creator={creator} note={note} setNote={setNote} />}</Query>
}

type Note = { tone: 'good' | 'bad' | 'warn'; text: string }

function Form({
  initial,
  creator,
  note,
  setNote,
}: {
  initial: ProfileResponse
  creator: Creator
  note: Note | null
  setNote: (n: Note | null) => void
}) {
  const qc = useQueryClient()
  const [d, setD] = useState<ProfileData>(() => {
    const kept = drafts.get(creator.id)
    return structuredClone(kept && kept.version === initial.version ? kept.data : initial.data)
  })
  const [saving, setSaving] = useState(false)
  const dirty = JSON.stringify(d) !== JSON.stringify(initial.data)
  const problems = problemsOf(d)
  const edit = (fn: (draft: ProfileData) => void) =>
    setD((prev) => {
      const next = structuredClone(prev)
      fn(next)
      drafts.set(creator.id, { version: initial.version, data: next })
      return next
    })
  useEffect(() => {
    if (!dirty) return
    const warn = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  async function save() {
    setSaving(true)
    setNote(null)
    try {
      const saved = await put<ProfileResponse>(`/api/creators/${creator.id}/profile`, {
        expected_version: initial.version,
        data: d,
      })
      drafts.delete(creator.id)
      qc.setQueryData(['profile', creator.id], saved)
      qc.invalidateQueries({ queryKey: ['creators'] })
      setNote({
        tone: 'good',
        text: `Saved as version ${saved.version}. New decisions use it from now on; offers already made keep the version they were checked against.`,
      })
    } catch (ex) {
      if (ex instanceof ApiError && ex.code === 'stale_profile') {
        setNote({ tone: 'warn', text: 'A newer version was saved elsewhere. Reload to see it before editing.' })
      } else setNote({ tone: 'bad', text: explain(ex, 'Could not save.') })
    }
    setSaving(false)
  }

  const rules = d.rules
  return (
    <form
      className="stack"
      onSubmit={(e) => {
        e.preventDefault()
        if (!problems.length) save()
      }}
    >
      <p className="muted">
        Version {initial.version}. The agent only ever works inside these numbers; anything outside them comes to you first.
      </p>

      <fieldset className="plain" disabled={saving}>
      <section className="panel stack">
        <h2>Voice</h2>
        <label className="field">
          <span>How the agent writes for you</span>
          <textarea rows={3} value={d.voice} onChange={(e) => edit((x) => void (x.voice = e.target.value))} />
          <span className="hint">Tone and style: &quot;warm and upbeat, short messages, the occasional emoji&quot;.</span>
        </label>
      </section>

      <section className="panel stack">
        <h2>Rate card</h2>
        <table className="grid">
          <thead>
            <tr>
              <th>Deliverable</th>
              <th>List price (USD)</th>
              <th>Floor (USD)</th>
              <th>Needs my approval</th>
            </tr>
          </thead>
          <tbody>
            {d.rate_card.map((r, i) => (
              <tr key={r.key}>
                <td>
                  {r.label} <span className="muted small">· {r.platform}</span>
                </td>
                <td>
                  <input aria-label={`${r.label} list price`} inputMode="decimal" value={r.list_price} onChange={(e) => edit((x) => void (x.rate_card[i].list_price = e.target.value))} />
                </td>
                <td>
                  <input aria-label={`${r.label} floor`} inputMode="decimal" value={r.floor} onChange={(e) => edit((x) => void (x.rate_card[i].floor = e.target.value))} />
                </td>
                <td>
                  <input type="checkbox" aria-label={`${r.label} needs my approval`} checked={r.needs_approval} onChange={(e) => edit((x) => void (x.rate_card[i].needs_approval = e.target.checked))} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="hint">The list price is where the agent starts (and never a ceiling). Below the floor it asks you first.</p>
      </section>

      <section className="panel stack">
        <h2>Usage rights &amp; exclusivity</h2>
        <div className="form-grid">
          <label className="field">
            <span>Usage: % of the fee per 30 days</span>
            <input inputMode="decimal" value={rules.usage.rate_pct} onChange={(e) => edit((x) => void (x.rules.usage.rate_pct = e.target.value))} />
          </label>
          <label className="field">
            <span>Usage: maximum days</span>
            <input type="number" min={0} value={rules.usage.max_days} onChange={(e) => edit((x) => void (x.rules.usage.max_days = Number(e.target.value || 0)))} />
          </label>
          <label className="field">
            <span>Exclusivity: % per 30 days</span>
            <input inputMode="decimal" value={rules.exclusivity.rate_pct} onChange={(e) => edit((x) => void (x.rules.exclusivity.rate_pct = e.target.value))} />
          </label>
          <label className="field">
            <span>Exclusivity: maximum days</span>
            <input type="number" min={0} value={rules.exclusivity.max_days} onChange={(e) => edit((x) => void (x.rules.exclusivity.max_days = Number(e.target.value || 0)))} />
          </label>
        </div>
        <p className="hint">Beyond the maximum, the agent asks you. Setting a maximum of 0 means you never grant it without asking.</p>
      </section>

      <section className="panel stack">
        <h2>Deal terms</h2>
        <div className="form-grid">
          <label className="field">
            <span>Longest payment term (net days)</span>
            <input type="number" min={0} value={rules.max_net_days} onChange={(e) => edit((x) => void (x.rules.max_net_days = Number(e.target.value || 0)))} />
          </label>
          <label className="field">
            <span>Minimum days before it goes live</span>
            <input
              type="number"
              min={0}
              value={rules.min_lead_days ?? ''}
              placeholder="No minimum"
              onChange={(e) => edit((x) => void (x.rules.min_lead_days = e.target.value === '' ? null : Number(e.target.value)))}
            />
          </label>
        </div>
        <label className="check">
          <input
            type="checkbox"
            checked={rules.bundle !== null}
            onChange={(e) => edit((x) => void (x.rules.bundle = e.target.checked ? { min_deliverables: 3, max_discount_pct: '10' } : null))}
          />
          Offer a bundle discount
        </label>
        {rules.bundle && (
          <div className="form-grid">
            <label className="field">
              <span>From how many deliverables</span>
              <input type="number" min={2} value={rules.bundle.min_deliverables} onChange={(e) => edit((x) => void (x.rules.bundle && (x.rules.bundle.min_deliverables = Number(e.target.value || 2))))} />
            </label>
            <label className="field">
              <span>Maximum discount (%)</span>
              <input inputMode="decimal" value={rules.bundle.max_discount_pct} onChange={(e) => edit((x) => void (x.rules.bundle && (x.rules.bundle.max_discount_pct = e.target.value)))} />
            </label>
          </div>
        )}
        <label className="check">
          <input type="checkbox" checked={rules.approve_gifting} onChange={(e) => edit((x) => void (x.rules.approve_gifting = e.target.checked))} />
          Product-only (no fee) deals need my approval
        </label>
      </section>

      <section className="panel stack">
        <h2>Categories &amp; languages</h2>
        <TagInput label="Never work with (blocked categories)" hint="The agent declines these politely, without asking you." value={rules.blocked_categories} onChange={(v) => edit((x) => void (x.rules.blocked_categories = v))} />
        <TagInput label="Ask me first (categories)" hint="Allowed only with your approval." value={rules.approval_categories} onChange={(v) => edit((x) => void (x.rules.approval_categories = v))} />
        <TagInput label="Languages you create content in" hint="Content in another language needs your approval. The agent can still chat in the brand's language." value={rules.content_languages} onChange={(v) => edit((x) => void (x.rules.content_languages = v))} />
        <label className="field">
          <span>Notes for the agent</span>
          <textarea rows={2} value={rules.notes} onChange={(e) => edit((x) => void (x.rules.notes = e.target.value))} />
        </label>
      </section>

      </fieldset>

      <div className="savebar" role="group" aria-label="Save changes">
        <button className="primary" disabled={!dirty || saving || problems.length > 0}>
          {saving ? 'Saving…' : 'Save changes'}
        </button>
        <button type="button" disabled={!dirty || saving} onClick={() => {
            drafts.delete(creator.id)
            setD(structuredClone(initial.data))
            setNote(null)
          }}>
          Revert
        </button>
        <span className="small" role="status" aria-live="polite">
          {problems.length > 0 ? (
            <span className="error">{problems[0]}</span>
          ) : note ? (
            <span className={note.tone === 'bad' ? 'error' : note.tone === 'warn' ? 'warn' : 'good'}>{note.text}</span>
          ) : dirty ? (
            <span className="muted">Unsaved changes</span>
          ) : null}
        </span>
      </div>
    </form>
  )
}
