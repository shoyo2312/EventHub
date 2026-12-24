import { useSyncExternalStore } from 'react'

// The API takes a bearer token and no cookie, so the token has to live where scripts can read it.
const KEY = 'eventhub.token'
const listeners = new Set<() => void>()

export const getToken = () => localStorage.getItem(KEY)

export function setToken(token: string | null) {
  if (token) localStorage.setItem(KEY, token)
  else localStorage.removeItem(KEY)
  listeners.forEach((l) => l())
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  window.addEventListener('storage', listener) // signing in or out in another tab
  return () => {
    listeners.delete(listener)
    window.removeEventListener('storage', listener)
  }
}

export const useToken = () => useSyncExternalStore(subscribe, getToken)
