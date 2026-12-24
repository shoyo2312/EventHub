/** Where to go after signing in. Only a path of this site: `next` comes from the address bar. */
export function safeNext(next: string | null): string {
  if (!next?.startsWith('/')) return '/'
  const site = 'http://site.invalid'
  try {
    // Parsed as the browser would: `//evil.example` and `/\\evil.example` are other sites.
    const url = new URL(next, site)
    return url.origin === site ? url.pathname + url.search : '/'
  } catch {
    return '/'
  }
}

/**
 * The one-time token of a link in an email. It moves from `?token=` to `#token=`, which browsers
 * never send to a server, so both are read while old emails are still around.
 */
export function linkToken(location: { hash: string; search: string }): string | null {
  return (
    new URLSearchParams(location.hash.slice(1)).get('token') ??
    new URLSearchParams(location.search).get('token')
  )
}
