/**
 * The server's time. A phone's own clock can be minutes off, and a deadline read with it would end
 * someone's turn, or hide where to pay, while there is still time.
 */
let start = -Infinity // the server's time when this page was opened

/**
 * From the time in an answer. Always a little early, never late: when this clock says that time is
 * up, it is up on the server too. So the latest of all answers is the best one.
 */
export function learnTime(headers: Headers) {
  // Other answers may have been kept for a while by the browser or by Cloudflare.
  if (!headers.get('Cache-Control')?.includes('no-store')) return
  const sent = Date.parse(headers.get('Date') ?? '')
  if (sent) start = Math.max(start, sent - performance.now())
}

/** Until the server has told: what the device says. */
export const serverNow = () => (start === -Infinity ? Date.now() : start + performance.now())
