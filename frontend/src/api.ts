export interface CreatorSummary {
  id: string
  slug: string
  name: string
  handle: string
  vertical: string
  audience: string
  profile_version: number
}

export async function fetchCreators(): Promise<CreatorSummary[]> {
  const res = await fetch('/api/creators')
  if (!res.ok) throw new Error(`Request failed (${res.status})`)
  return res.json()
}
