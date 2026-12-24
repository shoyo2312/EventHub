import { inTab } from './session'

/**
 * A deploy replaces the site's files, so a page opened before it cannot load its other parts any
 * more. Only a reload helps. The first one may still get the old release, because the copies of the
 * site are replaced one after the other: so a few, further and further apart. Then no more, or a
 * file missing for another reason would never end it.
 */
const KEY = 'eventhub.reloads'
const WAITS = [0, 3000, 8000]
let missing = false
window.addEventListener('vite:preloadError', () => (missing = true))

const lately = (): number[] =>
  JSON.parse(inTab.get(KEY) ?? '[]').filter((t: number) => Date.now() - t < 60_000)

/** Whether a part of the site could not be loaded: it is not the page that is broken. */
export const isPartMissing = () => missing

/** How long to wait before a reload that may bring the missing part. Undefined: it would not. */
export const reloadIn = () => (missing && navigator.onLine ? WAITS[lately().length] : undefined)

/** Fails when the site cannot be reached: the browser would put its own error page here. */
export async function reload() {
  // A redirect is an answer: Cloudflare Access wants an admin to sign in again, which a reload shows.
  await fetch('/', {
    method: 'HEAD',
    cache: 'no-store',
    redirect: 'manual',
    signal: AbortSignal.timeout(10_000),
  })
  inTab.set(KEY, JSON.stringify([...lately(), Date.now()]))
  location.reload()
}
