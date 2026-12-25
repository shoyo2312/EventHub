import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { useRef } from 'react'
import { Link, useSearchParams } from 'react-router'
import { api, body, type Schemas } from '../api/client'
import { Badge, Failure, Loading, Poster } from '../components/ui'
import { date, GENRES, isGenre, money, today } from '../lib/format'

type Show = Schemas['ShowListItem']

export function Home() {
  const [params, setParams] = useSearchParams()
  const q = params.get('q') ?? ''
  const city = params.get('city') ?? ''
  const genre = params.get('genre')
  const from = params.get('from') ?? ''
  const to = params.get('to') ?? ''
  const filtered = !!(q || city || genre || from || to)

  const query = {
    limit: 24,
    ...(q && { q }),
    ...(city && { city }),
    ...(isGenre(genre) && { genre }),
    // Left out from today on: the CDN keeps one copy per URL, and the server starts at now anyway.
    ...(from > today() && { from: `${from}T00:00:00+07:00` }),
    ...(to > '2000' && { to: `${to}T23:59:00+07:00` }), // while a year is typed, it is 0002 at first
  }
  const shows = useInfiniteQuery({
    queryKey: ['shows', query],
    queryFn: ({ pageParam }) =>
      body(
        api.GET('/api/v1/shows', {
          params: { query: { ...query, ...(pageParam && { cursor: pageParam }) } },
        }),
      ),
    initialPageParam: '',
    getNextPageParam: (page) => page.next_cursor,
  })
  const cities = useQuery({
    queryKey: ['cities'],
    queryFn: () => body(api.GET('/api/v1/cities')),
    staleTime: 3_600_000,
  })
  const items = shows.data?.pages.flatMap((p) => p.items) ?? []

  const change = (name: string, value: string) =>
    setParams(
      (old) => {
        const next = new URLSearchParams(old)
        if (value) next.set(name, value)
        else next.delete(name)
        return next
      },
      { replace: true, preventScrollReset: true },
    )

  return (
    <>
      <title>{q ? `Kết quả cho “${q}” | EventHub` : 'EventHub | Mua vé concert và sự kiện'}</title>
      {!filtered && <Featured shows={items} />}
      <div className="page pt-10">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <h1 className="text-2xl font-bold">
            {q ? `Kết quả cho “${q}”` : 'Sự kiện sắp diễn ra'}
          </h1>
          <div className="grid w-full grid-cols-2 gap-3 sm:flex sm:w-auto">
            <label className="col-span-2 text-sm">
              <span className="mb-1 block text-muted">Thành phố</span>
              <select
                className="input min-h-11 min-w-40"
                value={city}
                onChange={(e) => change('city', e.target.value)}
              >
                <option value="">Tất cả</option>
                {/* Kept while the list loads, or when a link names a city no venue is in. */}
                {[...new Set([...(city ? [city] : []), ...(cities.data ?? [])])].map((c) => (
                  <option key={c}>{c}</option>
                ))}
              </select>
            </label>
            <label className="text-sm">
              <span className="mb-1 block text-muted">Từ ngày</span>
              <input
                type="date"
                className="input min-h-11 px-3"
                min={today()}
                max={to || undefined}
                value={from}
                onChange={(e) => change('from', e.target.value)}
              />
            </label>
            <label className="text-sm">
              <span className="mb-1 block text-muted">Đến ngày</span>
              <input
                type="date"
                className="input min-h-11 px-3"
                min={from || today()}
                value={to}
                onChange={(e) => change('to', e.target.value)}
              />
            </label>
          </div>
        </div>

        <div className="mt-6 flex gap-1 overflow-x-auto border-b border-line" role="group" aria-label="Thể loại">
          {[['', 'Tất cả'] as const, ...Object.entries(GENRES)].map(([value, label]) => {
            const active = value === (genre ?? '')
            return (
              <button
                key={value}
                type="button"
                aria-pressed={active}
                className={`min-h-12 shrink-0 border-b-2 px-3 ${active ? 'border-brand font-semibold' : 'border-transparent text-muted hover:text-ink'}`}
                onClick={() => change('genre', value)}
              >
                {label}
              </button>
            )
          })}
        </div>

        <div className="mt-8">
          {shows.isPending && <Loading />}
          {!items.length && <Failure error={shows.error} retry={shows.refetch} />}
          {shows.data && !items.length && (
            <div role="status" className="py-16 text-center">
              <p className="text-lg font-medium">
                {filtered ? 'Không có suất diễn nào khớp.' : 'Chưa có suất diễn nào đang mở bán.'}
              </p>
              {filtered && (
                <Link to="/" className="btn btn-quiet mt-6">
                  Bỏ bộ lọc
                </Link>
              )}
            </div>
          )}
          <ul className="grid gap-x-6 gap-y-10 sm:grid-cols-2 lg:grid-cols-3">
            {items.map((s) => (
              <li key={s.show_id}>
                <Card show={s} />
              </li>
            ))}
          </ul>
          {shows.hasNextPage && (
            <div className="mt-12 text-center">
              <button
                className="btn btn-quiet"
                disabled={shows.isFetchingNextPage}
                onClick={() => shows.fetchNextPage()}
              >
                {shows.isFetchingNextPage ? 'Đang tải…' : 'Xem thêm sự kiện'}
              </button>
            </div>
          )}
        </div>
      </div>
    </>
  )
}

const eventPath = (s: Show) => `/events/${s.event.id}?show=${s.show_id}`

const Card = ({ show }: { show: Show }) => (
  <article className="group relative">
    <Poster url={show.event.poster_url} className="rounded-2xl" />
    <h2 className="mt-4 font-semibold group-hover:underline">
      <Link to={eventPath(show)} className="after:absolute after:inset-0">
        {show.event.title}
      </Link>
    </h2>
    <p className="mt-1.5 text-sm">{date(show.starts_at)}</p>
    <p className="mt-0.5 text-sm text-muted">
      {show.venue.name}, {show.venue.city}
    </p>
    <div className="mt-3 flex flex-wrap items-center gap-2">
      <Badge>{GENRES[show.event.genre]}</Badge>
      {show.available_seats === 0 ? (
        <Badge tone="bad">Hết vé</Badge>
      ) : (
        show.min_price !== null && <span className="text-sm">Từ {money(show.min_price)}</span>
      )}
    </div>
  </article>
)

/** The next events that have a poster. There is no way to pick them by hand yet. */
function Featured({ shows }: { shows: Show[] }) {
  const strip = useRef<HTMLUListElement>(null)
  const first = new Map<string, Show>()
  for (const s of shows)
    if (s.event.poster_url && !first.has(s.event.id)) first.set(s.event.id, s)
  const featured = [...first.values()].slice(0, 6)
  if (!featured.length) return null
  const slide = (direction: number) =>
    strip.current?.scrollBy({ left: direction * strip.current.clientWidth })
  return (
    <section aria-label="Sự kiện nổi bật" className="bg-ink py-8 text-white">
      <div className="page">
        <ul
          ref={strip}
          className="flex snap-x snap-mandatory [scrollbar-width:none] gap-6 overflow-x-auto scroll-smooth"
        >
          {featured.map((s, i) => (
            <li key={s.event.id} className="w-full shrink-0 snap-center">
              <Link to={eventPath(s)} className="grid items-center gap-6 md:grid-cols-[3fr_2fr]">
                <Poster url={s.event.poster_url} first={!i} className="rounded-3xl" />
                <div>
                  <p className="text-white/70">{date(s.starts_at)}</p>
                  <p className="mt-2 text-3xl font-bold text-balance">{s.event.title}</p>
                  <p className="mt-3 text-white/70">
                    {s.venue.name}, {s.venue.city}
                  </p>
                  <span className="btn btn-primary mt-6">Xem vé</span>
                </div>
              </Link>
            </li>
          ))}
        </ul>
        {featured.length > 1 && (
          <div className="mt-5 flex justify-end gap-2">
            {([[-1, '←', 'Sự kiện trước'], [1, '→', 'Sự kiện sau']] as const).map(([d, arrow, label]) => (
              <button
                key={d}
                type="button"
                aria-label={label}
                className="grid size-11 place-items-center rounded-full bg-white/15 hover:bg-white/25"
                onClick={() => slide(d)}
              >
                {arrow}
              </button>
            ))}
          </div>
        )}
      </div>
    </section>
  )
}
