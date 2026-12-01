import { useSyncExternalStore } from 'react'

/** Where the user is, kept in the URL hash so a refresh (or a shared link) lands in the same place.
 *   #/brand/<creator>/<conversation?>   #/creator/<creator>/<tab?>   #/inspector/<conversation?> */
export interface Route {
  view: 'brand' | 'creator' | 'inspector'
  creator: string | null
  rest: string | null
}

export function parse(hash: string): Route {
  const [view, a, b] = hash.replace(/^#\/?/, '').split('/')
  if (view === 'inspector') return { view: 'inspector', creator: null, rest: a || null }
  if (view === 'creator') return { view: 'creator', creator: a || null, rest: b || null }
  return { view: 'brand', creator: a || null, rest: b || null }
}

export function href(r: Route): string {
  if (r.view === 'inspector') return `#/inspector${r.rest ? `/${r.rest}` : ''}`
  return `#/${r.view}/${r.creator ?? ''}${r.rest ? `/${r.rest}` : ''}`
}

const subscribe = (cb: () => void) => {
  window.addEventListener('hashchange', cb)
  return () => window.removeEventListener('hashchange', cb)
}

export function useRoute(): Route {
  const hash = useSyncExternalStore(subscribe, () => window.location.hash)
  return parse(hash)
}

export function go(r: Route) {
  window.location.hash = href(r)
}
