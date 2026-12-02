import { useEffect, useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, explain, get, post, type Creator } from './api'
import Brand from './Brand'
import CreatorView from './Creator'
import Inspector from './Inspector'
import { go, href, useRoute } from './route'
import { ErrorBox, Loading, Query } from './ui'

// The conversation each creator's brand view was last showing, so "I am the brand" returns to it.
const lastConversation: Record<string, string> = {}

function Login({ onDone }: { onDone: () => void }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  async function submit(e: FormEvent) {
    e.preventDefault()
    setErr(null)
    setBusy(true)
    try {
      await post('/api/auth/login', { username, password })
      onDone()
    } catch (ex) {
      setErr(explain(ex, 'Could not sign in.'))
      setBusy(false)
    }
  }
  return (
    <form onSubmit={submit} className="panel stack login">
      <div>
        <h1>AI Talent Agent</h1>
        <p className="muted">Sign in to the demo.</p>
      </div>
      <label className="field">
        <span>Username</span>
        <input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" required autoFocus />
      </label>
      <label className="field">
        <span>Password</span>
        <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required />
      </label>
      {err && (
        <p role="alert" className="notice bad">
          {err}
        </p>
      )}
      <button className="primary" disabled={busy}>
        {busy ? 'Signing in…' : 'Sign in'}
      </button>
    </form>
  )
}

function Shell({ onLogout, isAdmin }: { onLogout: () => void; isAdmin: boolean }) {
  const parsed = useRoute()
  // A brand-role login only has the brand screen, whatever the URL says.
  const route = isAdmin ? parsed : { ...parsed, view: 'brand' as const }
  const creators = useQuery({ queryKey: ['creators'], queryFn: () => get<Creator[]>('/api/creators') })
  const list = creators.data ?? []
  const current = list.find((c) => c.slug === route.creator) ?? list[0]
  useEffect(() => {
    if (route.view === 'brand' && route.creator && route.rest && route.rest !== 'new') {
      lastConversation[route.creator] = route.rest
    }
  }, [route.view, route.creator, route.rest])
  const navItem = (view: 'brand' | 'creator' | 'inspector', label: string) => (
    <a
      href={href({
        view,
        creator: current?.slug ?? null,
        rest: view === 'brand' && current ? (lastConversation[current.slug] ?? null) : null,
      })}
      aria-current={route.view === view ? 'page' : undefined}
    >
      {label}
    </a>
  )
  return (
    <>
      <header className="top">
        <span className="logo">AI Talent Agent</span>
        <nav aria-label="Views">
          {navItem('brand', 'I am the brand')}
          {isAdmin && navItem('creator', 'I am the creator')}
          {isAdmin && navItem('inspector', 'Inspector')}
        </nav>
        <div className="who">
          {route.view !== 'inspector' && list.length > 0 && (
            <select
              aria-label="Creator"
              value={current?.slug}
              onChange={(e) => go({ view: route.view, creator: e.target.value, rest: null })}
            >
              {list.map((c) => (
                <option key={c.id} value={c.slug}>
                  {c.name}
                </option>
              ))}
            </select>
          )}
          <button className="ghost small" onClick={onLogout}>
            Sign out
          </button>
        </div>
      </header>
      <Query q={creators} empty={(d) => d.length === 0} emptyTitle="No creators found">
        {() =>
          route.view === 'inspector' ? (
            <Inspector creators={list} selected={route.rest} />
          ) : route.view === 'creator' ? (
            <CreatorView key={current.id} creator={current} tab={route.rest} />
          ) : (
            <Brand key={current.id} creator={current} selected={route.rest} canList={isAdmin} />
          )
        }
      </Query>
    </>
  )
}

export default function App() {
  const qc = useQueryClient()
  const me = useQuery({
    queryKey: ['me'],
    queryFn: () => get<{ username: string; role: string }>('/api/auth/me'),
    retry: false,
  })
  if (me.isLoading) {
    return (
      <div className="pad">
        <Loading />
      </div>
    )
  }
  if (me.error instanceof ApiError && me.error.status === 401) {
    return <Login onDone={() => qc.invalidateQueries({ queryKey: ['me'] })} />
  }
  if (me.error) {
    return (
      <div className="pad">
        <ErrorBox error={me.error} onRetry={() => me.refetch()} />
      </div>
    )
  }
  return (
    <Shell
      isAdmin={me.data?.role === 'admin'}
      onLogout={async () => {
        await post('/api/auth/logout')
        qc.clear()
        qc.invalidateQueries({ queryKey: ['me'] })
      }}
    />
  )
}
