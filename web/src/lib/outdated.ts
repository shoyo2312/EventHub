import { inTab } from './session'

/**
 * A deploy replaces the site's files, so a page opened before it cannot load its other parts any
 * more. Only a reload helps, and only once: a file missing for another reason would never end it.
 */
const KEY = 'eventhub.reloaded'
let lost = false
window.addEventListener('vite:preloadError', () => (lost = true))

export const isOutdated = () =>
  lost && navigator.onLine && Date.now() - Number(inTab.get(KEY)) > 60_000

export function reload() {
  inTab.set(KEY, String(Date.now()))
  location.reload()
}
