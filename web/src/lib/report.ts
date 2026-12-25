import { ApiError } from '../api/client'

/** What to tell the server about an error. Null: it is not ours, or the page has shown it. */
export function describeError(error: unknown, origin: string) {
  // "Script error." and "ResizeObserver loop" come without an Error.
  if (!(error instanceof Error) || error instanceof ApiError) return null
  // The first place with an address. Extensions, and the browsers inside other apps, run scripts of
  // their own here. A part of the site that cannot be loaded has no place at all.
  const place = error.stack?.split('\n').find((line) => /(^\s*at .*|@)[\w-]+:\/\//.test(line))
  if (!place?.includes(`${origin}/assets/`)) return null
  // Some messages quote what was read, which may be what someone typed.
  const message = `${error.name}: ${error.message}`
    .replace(/"[^"]*"/g, '"…"')
    .replace(/\S+@\S+/g, '…')
  return { message: message.slice(0, 300), where: place.trim().replace(origin, '').slice(0, 300) }
}

const told = new Set<string>()

/** Nobody would know otherwise that a page breaks on other people's devices. */
export function report(error: unknown) {
  const what = describeError(error, location.origin)
  if (!what || told.has(what.message) || told.size === 5) return
  told.add(what.message)
  fetch('/api/v1/page-errors', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...what, page: location.pathname }),
    keepalive: true, // also when the page is being left
  }).catch(() => {})
}
