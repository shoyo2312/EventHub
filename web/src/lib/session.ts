import { useSyncExternalStore } from 'react'

/** Storage that also works, until the page is closed, where the browser forbids it. */
function storage(area: () => Storage) {
  const memory = new Map<string, string>()
  return {
    get(key: string) {
      try {
        return area().getItem(key)
      } catch {
        return memory.get(key) ?? null
      }
    },
    set(key: string, value: string | null) {
      try {
        if (value === null) area().removeItem(key)
        else area().setItem(key, value)
      } catch {
        if (value === null) memory.delete(key)
        else memory.set(key, value)
      }
    },
    clear() {
      try {
        area().clear()
      } catch {
        memory.clear()
      }
    },
  }
}
export const onDevice = storage(() => localStorage)
export const inTab = storage(() => sessionStorage)

// The API takes a bearer token and no cookie, so the token has to live where scripts can read it.
const KEY = 'eventhub.token'
const listeners = new Set<() => void>()

export const getToken = () => onDevice.get(KEY)

export function setToken(token: string | null) {
  onDevice.set(KEY, token)
  listeners.forEach((l) => l())
}

export function subscribe(listener: () => void) {
  listeners.add(listener)
  window.addEventListener('storage', listener) // signing in or out in another tab
  return () => {
    listeners.delete(listener)
    window.removeEventListener('storage', listener)
  }
}

export const useToken = () => useSyncExternalStore(subscribe, getToken)
