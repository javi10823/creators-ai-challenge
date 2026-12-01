import { useQuery } from '@tanstack/react-query'
import { fetchCreators } from './api'

export default function App() {
  const { data, isLoading, error } = useQuery({ queryKey: ['creators'], queryFn: fetchCreators })

  return (
    <main style={{ maxWidth: 720, margin: '48px auto', padding: '0 16px' }}>
      <h1>AI Talent Agent</h1>
      {isLoading && <p>Loading creators…</p>}
      {error && <p role="alert">Could not load creators: {(error as Error).message}</p>}
      {data && data.length === 0 && <p>No creators yet.</p>}
      <ul>
        {data?.map((c) => (
          <li key={c.id}>
            <strong>{c.name}</strong> ({c.handle}) · {c.vertical} · {c.audience}
          </li>
        ))}
      </ul>
    </main>
  )
}
