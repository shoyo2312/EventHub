import { queryOptions, useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { useLocation, useNavigate, useSearchParams } from 'react-router'
import { api, body } from '../api/client'
import { serverNow } from './clock'
import { inTab, setToken, useToken } from './session'

/** The signed-in user. Keyed by token, so another account never sees the last one's answer. */
export function useMe() {
  const token = useToken()
  return useQuery({
    queryKey: ['me', token],
    queryFn: () => body(api.GET('/api/v1/me')),
    enabled: !!token,
  })
}

/** Nothing of this account stays for whoever uses this browser next. main.tsx drops the answers. */
export function signOut() {
  setToken(null)
  inTab.clear()
}

/** What staging and production have different: the terms in force, and the key of the bot check. */
export const siteConfig = queryOptions({
  queryKey: ['config'],
  queryFn: () => body(api.GET('/api/v1/config')),
  staleTime: 60_000,
})

/**
 * `cache: 'no-store'` is for the organizer's pages: browsers may show customers a copy up to half a
 * minute old, which after saving looks as if nothing was saved.
 * ponytail: Cloudflare may still answer with its own old copy once; a path it does not cache
 * would end that.
 *
 * Customers keep these pages open until the sale starts, and a show may be moved or cancelled
 * meanwhile: so they ask again every minute, and not the browser's copy.
 */
export function useEvent(eventId: string, cache?: RequestCache) {
  return useQuery({
    queryKey: ['event', eventId],
    queryFn: ({ client, queryKey }) =>
      body(
        api.GET('/api/v1/events/{event_id}', {
          params: { path: { event_id: eventId } },
          cache: cache ?? (client.getQueryData(queryKey) ? 'no-cache' : 'default'),
        }),
      ),
    refetchInterval: cache !== 'no-store' && 60_000,
  })
}

/**
 * The section of a seat map that is open. In the address, so that "back" on a phone goes from the
 * seats to the sections, and not off the page.
 */
export function useOpenSection() {
  const [params, setParams] = useSearchParams()
  const { state } = useLocation()
  const navigate = useNavigate()
  const open = (name: string) =>
    setParams((p) => (p.set('section', name), p), { state: { fromList: true } })
  const close = () =>
    state?.fromList ? navigate(-1) : setParams((p) => (p.delete('section'), p), { replace: true })
  return [params.get('section'), open, close] as const
}

/**
 * For what makes way for something else once it is pressed: a page, a step, a section. When `what`
 * changes, the focus goes to the heading inside, or a keyboard and a screen reader would start again
 * at the top of the site. `undefined` while there is nothing to show yet. `scroll` also brings all of
 * it into sight, or its beginning when the screen is too small.
 */
export function useLanding<T extends HTMLElement>(what: unknown, scroll = false) {
  const ref = useRef<T>(null)
  const before = useRef(what)
  useEffect(() => {
    const changed = before.current !== undefined && before.current !== what
    before.current = what
    const place = ref.current?.querySelector<HTMLElement>('h1, h2') ?? ref.current
    if (!changed || !place) return
    place.tabIndex = -1
    place.focus({ preventScroll: true })
    if (scroll) ref.current!.scrollIntoView({ block: 'nearest' })
  }, [what])
  return ref
}

/** Every seat of a show, once: 440 kB for a stadium. After that only the statuses are asked for. */
export const seatMap = (show_id: string) =>
  queryOptions({
    queryKey: ['seats', show_id],
    queryFn: () => body(api.GET('/api/v1/shows/{show_id}/seats', { params: { path: { show_id } } })),
    staleTime: Infinity,
  })

type Page<T> = { items: T[]; next_cursor?: string | null }

/** A list the server sends in pages, for the signed-in user. */
export function usePages<T>(key: string[], load: (cursor?: string) => Promise<Page<T>>) {
  const token = useToken()
  const query = useInfiniteQuery({
    queryKey: [...key, token],
    queryFn: ({ pageParam }) => load(pageParam || undefined),
    initialPageParam: '',
    getNextPageParam: (page) => page.next_cursor,
  })
  return { query, items: query.data?.pages.flatMap((p) => p.items) ?? [] }
}

const everySecond = (tick: () => void) => {
  const id = setInterval(tick, 1000)
  return () => clearInterval(id)
}

/** The server's time now, read again every second. */
export function useNow() {
  const [now, setNow] = useState(serverNow)
  useEffect(() => everySecond(() => setNow(serverNow())), [])
  return now
}

/** Whether a moment has passed. Unlike `useNow`, draws again only when it does. */
export const useIsPast = (iso: string | null | undefined) =>
  useSyncExternalStore(everySecond, () => !!iso && Date.parse(iso) <= serverNow())
