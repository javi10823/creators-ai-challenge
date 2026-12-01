import { useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, get, post, type Creator } from './api'
import Brand from './Brand'
import CreatorView from './Creator'
import { Query } from './ui'

type Who = { type: 'brand' } | { type: 'creator' }

function Login({ onDone }: { onDone: () => void }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [err, setErr] = useState<string | null>(null)
  async function submit(e: FormEvent) {
    e.preventDefault()
    setErr(null)
    try {
      await post('/api/auth/login', { username, password })
      onDone()
    } catch (ex) {
      setErr(ex instanceof ApiError ? ex.message : 'Could not sign in.')
    }
  }
  return (
    <form onSubmit={submit} className="login stack">
      <h1>AI Talent Agent</h1>
      <p className="muted">Sign in to the demo.</p>
      <label>
        Username
        <input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" required />
      </label>
      <label>
        Password
        <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required />
      </label>
      {err && <p role="alert" className="error">{err}</p>}
      <button className="primary">Sign in</button>
    </form>
  )
}

function Shell({ onLogout }: { onLogout: () => void }) {
  const creators = useQuery({ queryKey: ['creators'], queryFn: () => get<Creator[]>('/api/creators') })
  const [who, setWho] = useState<Who>({ type: 'brand' })
  const [creatorId, setCreatorId] = useState<string | null>(null)
  return (
    <>
      <header className="top">
        <strong>AI Talent Agent</strong>
        <Query q={creators} empty={(d) => d.length === 0}>
          {(list) => {
            const current = list.find((c) => c.id === creatorId) ?? list[0]
            return (
              <>
                <div className="seg" role="tablist" aria-label="View as">
                  <button role="tab" aria-selected={who.type === 'brand'} className={who.type === 'brand' ? 'active' : ''} onClick={() => setWho({ type: 'brand' })}>
                    I am the brand
                  </button>
                  <button role="tab" aria-selected={who.type === 'creator'} className={who.type === 'creator' ? 'active' : ''} onClick={() => setWho({ type: 'creator' })}>
                    I am the creator
                  </button>
                </div>
                <select value={current.id} onChange={(e) => setCreatorId(e.target.value)} aria-label="Creator">
                  {list.map((c) => (
                    <option key={c.id} value={c.id}>{c.name}</option>
                  ))}
                </select>
              </>
            )
          }}
        </Query>
        <button onClick={onLogout}>Sign out</button>
      </header>
      <Query q={creators}>
        {(list) => {
          const current = list.find((c) => c.id === creatorId) ?? list[0]
          return who.type === 'brand' ? <Brand key={current.id} creator={current} /> : <div className="page"><CreatorView creator={current} /></div>
        }}
      </Query>
    </>
  )
}

export default function App() {
  const qc = useQueryClient()
  const me = useQuery({
    queryKey: ['me'],
    queryFn: () => get<{ username: string }>('/api/auth/me'),
    retry: false,
  })
  if (me.isLoading) return <p className="muted pad">Loading…</p>
  if (me.error instanceof ApiError && me.error.status === 401) return <Login onDone={() => qc.invalidateQueries({ queryKey: ['me'] })} />
  if (me.error) return <p role="alert" className="error pad">The server is not reachable. <button onClick={() => me.refetch()}>Retry</button></p>
  return (
    <Shell
      onLogout={async () => {
        await post('/api/auth/logout')
        qc.clear()
        qc.invalidateQueries({ queryKey: ['me'] })
      }}
    />
  )
}
