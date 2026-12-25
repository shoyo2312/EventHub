/** Sets things up through the backend's own API, and plays the bank and the mailbox. */
import { createHmac, randomUUID } from 'node:crypto'
import { ADMIN_API, API, MAIL } from './where'

export const PASSWORD = 'mat khau dai de thu'

type Options = { token?: string; headers?: Record<string, string>; json?: unknown; body?: BodyInit }

export async function call<T = any>(method: string, path: string, o: Options = {}): Promise<T> {
  const r = await fetch(`${path.startsWith('/admin/') ? ADMIN_API : API}/api/v1${path}`, {
    method,
    headers: {
      ...(o.token && { Authorization: `Bearer ${o.token}` }),
      ...(o.json !== undefined && { 'Content-Type': 'application/json' }),
      ...o.headers,
    },
    body: o.json !== undefined ? JSON.stringify(o.json) : o.body,
  })
  const text = await r.text()
  if (!r.ok) throw new Error(`${method} ${path}: ${r.status} ${text}`)
  return (text ? JSON.parse(text) : null) as T
}

export const newEmail = (who = 'khach') => `${who}-${randomUUID().slice(0, 8)}@example.com`

export async function login(email: string, password = PASSWORD): Promise<string> {
  const body = new URLSearchParams({ username: email, password })
  return (await call('POST', '/auth/token', { body })).access_token
}

/** The link of the newest email to this address whose link contains `path`. */
export async function mailedLink(email: string, path: string): Promise<string> {
  for (let i = 0; i < 60; i++) {
    const query = new URLSearchParams({ query: `to:"${email}"` })
    const { messages } = await (await fetch(`${MAIL}/api/v1/search?${query}`)).json()
    for (const { ID } of messages) {
      const { Text } = await (await fetch(`${MAIL}/api/v1/message/${ID}`)).json()
      const link = (Text as string).match(/https?:\/\/\S+/g)?.find((l) => l.includes(path))
      if (link) return link
    }
    await new Promise((r) => setTimeout(r, 500))
  }
  throw new Error(`no email with ${path} for ${email}: is the worker running?`)
}

export async function newCustomer(email = newEmail(), full_name = 'Nguyễn Thị Lan') {
  // An address of its own: 30 registrations an hour are allowed from each. The API believes the
  // first header, the stack's nginx the second, which Cloudflare sets.
  const ip = `10.${[0, 0, 0].map(() => Math.floor(Math.random() * 256)).join('.')}`
  await call('POST', '/auth/register', {
    headers: { 'X-Forwarded-For': ip, 'CF-Connecting-IP': ip },
    json: { email, password: PASSWORD, full_name, terms_version: 'dev' },
  })
  const link = await mailedLink(email, '/verify-email')
  await call('POST', '/auth/verify-email', { json: { token: link.split('token=')[1] } })
  return { email, token: await login(email) }
}

const inDays = (d: number) => new Date(Date.now() + d * 86_400_000).toISOString()
export const admin = () => login('web-admin@example.com', 'local admin for tests')

export async function newOrganizer() {
  const { email, token } = await newCustomer(newEmail('btc'), 'Ban tổ chức')
  const { id } = await call('GET', '/me', { token })
  await call('PATCH', `/admin/users/${id}`, { token: await admin(), json: { role: 'organizer' } })
  return { email, token: await login(email) }
}
let organizer: ReturnType<typeof newOrganizer> | undefined

export type NewEvent = {
  title: string
  genre?: string
  description?: string
  city?: string
  venue?: string
  days?: number[]
  queue?: boolean
  saleStartsAt?: string
  poster?: Buffer
  seatMap?: Buffer
  sections?: { section: string; rows: { row_label: string; seats: number }[] }[]
  categories?: { name: string; price: number; sections: string[] }[]
  /** Left for an admin to review. */
  pending?: boolean
  /** Why an admin sent it back, instead of approving it. */
  rejected?: string
}

const picture = (data: Buffer) => {
  const form = new FormData()
  form.set('file', new Blob([new Uint8Array(data)]), 'picture.jpg')
  return form
}

export async function newVenue(e: Pick<NewEvent, 'venue' | 'city' | 'sections'> = {}) {
  return call('POST', '/admin/venues', {
    token: await admin(),
    json: {
      name: e.venue ?? 'Nhà hát Thử Nghiệm',
      city: e.city ?? 'Hà Nội',
      address: '1 Tràng Tiền',
      sections: e.sections ?? [
        { section: 'A', rows: [1, 2].map((r) => ({ row_label: `${r}`, seats: 10 })) },
        { section: 'B', rows: [1, 2, 3].map((r) => ({ row_label: `${r}`, seats: 12 })) },
      ],
    },
  })
}

export const approve = async (eventId: string) =>
  call('POST', `/admin/events/${eventId}/approve`, { token: await admin() })

export async function newEvent(e: NewEvent) {
  const { token } = await (organizer ??= newOrganizer())
  const venue = await newVenue(e)
  const { title, genre = 'MUSIC', description = 'Một đêm diễn để thử.' } = e
  const { id } = await call('POST', '/events', { token, json: { title, genre, description } })
  if (e.poster) await call('POST', `/events/${id}/poster`, { token, body: picture(e.poster) })
  if (e.seatMap) await call('POST', `/events/${id}/seat-map`, { token, body: picture(e.seatMap) })
  const shows = []
  for (const d of e.days ?? [200]) // after the demo events, so those stay on the first page
    shows.push(
      await call('POST', `/events/${id}/shows`, {
        token,
        json: {
          venue_id: venue.id,
          starts_at: inDays(d),
          queue_enabled: e.queue ?? false,
          sale_starts_at: e.saleStartsAt,
          categories: e.categories ?? [
            { name: 'VIP', price: 2_500_000, sections: ['A'] },
            { name: 'Thường', price: 800_000, sections: ['B'] },
          ],
        },
      }),
    )
  await call('POST', `/events/${id}/submit`, { token })
  if (e.rejected)
    await call('POST', `/admin/events/${id}/reject`, {
      token: await admin(),
      json: { reason: e.rejected },
    })
  else if (!e.pending) await approve(id)
  return { id: id as string, title, showId: shows[0].id as string, organizer: token }
}

/** Holds these seats, given as "A-1-3". */
async function hold(token: string, showId: string, names: string[]) {
  const map = await call('GET', `/shows/${showId}/seats`)
  const seat_ids = map.sections.flatMap((s: any) =>
    s.rows.flatMap((r: any) =>
      r.seats
        .filter((x: any) => names.includes(`${s.section}-${r.row_label}-${x.number}`))
        .map((x: any) => x.seat_id),
    ),
  )
  return call('POST', '/holds', {
    token,
    headers: { 'Idempotency-Key': randomUUID() },
    json: { show_id: showId, seat_ids },
  })
}

export async function holdAsSomeoneElse(showId: string, names: string[]) {
  const { token } = await newCustomer()
  return { token, id: (await hold(token, showId, names)).id as string }
}

/** A new customer orders these seats and has not paid yet. */
export async function order(showId: string, names: string[]) {
  const { token, email } = await newCustomer()
  const { id: hold_id } = await hold(token, showId, names)
  const order = await call('POST', '/orders', {
    token,
    headers: { 'Idempotency-Key': hold_id },
    json: { hold_id },
  })
  return { token, email, order, reference: order.payment.transfer_content as string }
}

/** A new customer buys these seats. Returns their token and the codes of the tickets. */
export async function buy(showId: string, names: string[]) {
  const { token, email, order: placed, reference } = await order(showId, names)
  await transfer(placed.total, reference)
  for (let i = 0; i < 40; i++) {
    const { tickets } = await call('GET', `/orders/${placed.id}`, { token })
    if (tickets.length)
      return { token, email, reference, codes: tickets.map((t: any) => t.code as string) }
    await new Promise((r) => setTimeout(r, 250))
  }
  throw new Error('no tickets: is the worker running?')
}

/** The bank tells the backend that money arrived, signed the way SePay signs. */
export async function transfer(amount: number, content: string) {
  const body = JSON.stringify({
    id: Math.floor(Math.random() * 1e12),
    gateway: 'MBBank',
    transactionDate: '2026-12-20 19:08:33',
    accountNumber: '0123456789',
    content,
    transferType: 'in',
    transferAmount: amount,
    referenceCode: randomUUID(),
  })
  const at = String(Math.floor(Date.now() / 1000))
  const signature = createHmac('sha256', 'test-webhook-secret').update(`${at}.${body}`).digest('hex')
  await call('POST', '/payments/sepay/webhook', {
    headers: {
      'Content-Type': 'application/json',
      'X-SePay-Timestamp': at,
      'X-SePay-Signature': `sha256=${signature}`,
    },
    body,
  })
}
