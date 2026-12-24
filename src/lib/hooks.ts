import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { api, body } from '../api/client'
import { useToken } from './session'

/** The signed-in user. Keyed by token, so another account never sees the last one's answer. */
export function useMe() {
  const token = useToken()
  return useQuery({
    queryKey: ['me', token],
    queryFn: () => body(api.GET('/api/v1/me')),
    enabled: !!token,
  })
}

export function useEvent(eventId: string) {
  return useQuery({
    queryKey: ['event', eventId],
    queryFn: () =>
      body(api.GET('/api/v1/events/{event_id}', { params: { path: { event_id: eventId } } })),
  })
}

/** The time now, read again every second. */
export function useNow() {
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(id)
  }, [])
  return now
}
