import { useInfiniteQuery, type UseInfiniteQueryResult } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { api, body, type Schemas } from '../api/client'
import { TicketCard } from '../components/Ticket'
import { Badge, Failure, Loading } from '../components/ui'
import { dateTime, money } from '../lib/format'
import { useToken } from '../lib/session'
import { ORDER_STATUS } from './Order'

type Page<T> = { items: T[]; next_cursor?: string | null }

function usePages<T>(name: string, load: (cursor?: string) => Promise<Page<T>>) {
  const token = useToken()
  const query = useInfiniteQuery({
    queryKey: [name, token],
    queryFn: ({ pageParam }) => load(pageParam || undefined),
    initialPageParam: '',
    getNextPageParam: (page) => page.next_cursor,
  })
  return { query, items: query.data?.pages.flatMap((p) => p.items) ?? [] }
}

function List(props: {
  title: string
  empty: string
  count: number
  query: Pick<
    UseInfiniteQueryResult,
    'isPending' | 'error' | 'refetch' | 'hasNextPage' | 'isFetchingNextPage' | 'fetchNextPage'
  >
  children: ReactNode
}) {
  const { query } = props
  return (
    <div className="page max-w-4xl pt-10">
      <title>{`${props.title} | EventHub`}</title>
      <h1 className="mb-8 text-3xl font-bold">{props.title}</h1>
      {query.isPending && <Loading />}
      <Failure error={query.error} retry={() => query.refetch()} />
      {!query.isPending && !query.error && !props.count && (
        <div className="py-12 text-center">
          <p className="text-muted">{props.empty}</p>
          <Link to="/" className="btn btn-primary mt-6">
            Xem các sự kiện
          </Link>
        </div>
      )}
      {props.children}
      {query.hasNextPage && (
        <button
          className="btn btn-quiet mx-auto mt-8 flex"
          disabled={query.isFetchingNextPage}
          onClick={() => query.fetchNextPage()}
        >
          Xem thêm
        </button>
      )}
    </div>
  )
}

export function MyTickets() {
  const { query, items } = usePages<Schemas['MyTicketOut']>('my-tickets', (cursor) =>
    body(api.GET('/api/v1/me/tickets', { params: { query: { limit: 50, cursor } } })),
  )
  const shows = new Map<string, typeof items>()
  for (const t of items) shows.set(t.show_id, [...(shows.get(t.show_id) ?? []), t])
  return (
    <List title="Vé của tôi" empty="Bạn chưa có vé nào." count={items.length} query={query}>
      <div className="space-y-10">
        {[...shows].map(([id, tickets]) => {
          const show = tickets[0]!
          return (
            <section key={id}>
              <h2 className="text-xl font-bold">{show.event_title}</h2>
              <p className="mt-1 text-muted">
                {dateTime(show.starts_at)}, {show.venue_name}
              </p>
              <ul className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                {tickets.map((t) => (
                  <li key={t.id}>
                    <TicketCard ticket={t} cancelled={!!t.cancelled_at} />
                  </li>
                ))}
              </ul>
            </section>
          )
        })}
      </div>
    </List>
  )
}

export function MyOrders() {
  const { query, items } = usePages<Schemas['MyOrderOut']>('my-orders', (cursor) =>
    body(api.GET('/api/v1/me/orders', { params: { query: { limit: 20, cursor } } })),
  )
  return (
    <List title="Đơn hàng" empty="Bạn chưa có đơn hàng nào." count={items.length} query={query}>
      <ul className="space-y-3">
        {items.map((o) => {
          const status = ORDER_STATUS[o.status]
          return (
            <li key={o.id} className="relative rounded-2xl border border-line p-5 hover:bg-wash">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <Link to={`/orders/${o.id}`} className="font-semibold after:absolute after:inset-0">
                    {o.event_title}
                  </Link>
                  <p className="mt-1 text-sm text-muted">
                    {dateTime(o.starts_at)}, {o.venue_name}
                  </p>
                  <p className="mt-1 text-sm text-muted">Đặt lúc {dateTime(o.created_at)}</p>
                </div>
                <div className="text-right">
                  <Badge tone={status?.tone}>{status?.label ?? o.status}</Badge>
                  <p className="mt-2 font-semibold tabular-nums">{money(o.total)}</p>
                </div>
              </div>
            </li>
          )
        })}
      </ul>
    </List>
  )
}
