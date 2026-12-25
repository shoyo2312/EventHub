import { useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router'
import { ApiError, type Schemas } from '../api/client'
import { NotFound } from '../components/Layout'
import {
  Badge,
  copy,
  Countdown,
  Failure,
  Loading,
  Poster,
  SeatMapPicture,
  type Tone,
} from '../components/ui'
import { clock, date, dateTime, GENRES, money } from '../lib/format'
import { useEvent, useMe, useNow } from '../lib/hooks'

type Show = Schemas['ShowOut']

/** Whether a show can be bought now, in the order the server checks it. */
function saleState(show: Show, now: number): { label: string; tone: Tone; open: boolean } {
  if (show.cancelled_at) return { label: 'Đã huỷ', tone: 'bad', open: false }
  if (Date.parse(show.starts_at) <= now) return { label: 'Đã diễn ra', tone: 'plain', open: false }
  if (show.sale_starts_at && Date.parse(show.sale_starts_at) > now)
    // The waiting room takes customers in before the sale starts.
    return { label: 'Sắp mở bán', tone: 'warn', open: show.queue_enabled }
  // Still open: seats on hold that are not paid for go on sale again.
  if (show.available_seats === 0) return { label: 'Hết vé', tone: 'bad', open: true }
  return { label: 'Đang mở bán', tone: 'good', open: true }
}

export function EventPage() {
  const { eventId = '' } = useParams()
  const [params, setParams] = useSearchParams()
  const [mapOpen, setMapOpen] = useState(false)
  const event = useEvent(eventId)
  const now = useNow()
  const { data: me } = useMe()

  if (event.isPending) return <Loading />
  // 422: the ID in the address is not an ID.
  if (event.error instanceof ApiError && [404, 422].includes(event.error.status)) return <NotFound />
  if (!event.data)
    return (
      <div className="page py-16">
        <Failure error={event.error} retry={event.refetch} />
      </div>
    )

  const { title, description, poster_url, seat_map_url, genre, shows } = event.data
  const show =
    shows.find((s) => s.id === params.get('show')) ??
    shows.find((s) => saleState(s, now).open && s.available_seats > 0) ??
    shows.find((s) => saleState(s, now).open) ??
    shows[0]
  const state = show && saleState(show, now)
  const buyPath = show && `/events/${eventId}/buy/${show.id}`
  const upcoming = show?.sale_starts_at && Date.parse(show.sale_starts_at) > now
  const soldOut = !upcoming && show?.available_seats === 0
  const buyLabel = upcoming ? 'Vào phòng chờ' : soldOut ? 'Xem ghế được trả lại' : 'Mua vé ngay'

  return (
    <div>
      <title>{`${title} | EventHub`}</title>
      <div className="page grid gap-8 pt-8 lg:grid-cols-[minmax(0,1fr)_24rem]">
        <Poster url={poster_url} first className="rounded-3xl" />

        <aside className="card self-start shadow-sm lg:sticky lg:top-24 lg:row-span-2">
          <div className="flex items-start justify-between gap-3">
            {state && <Badge tone={state.tone}>{state.label}</Badge>}
            <ShareButton title={title} />
          </div>
          <h1 className="mt-4 text-2xl font-bold">{title}</h1>
          {me?.role === 'admin' && (
            <Link to={`/admin/events/${eventId}`} className="link mt-2 inline-block">
              Quản trị sự kiện này
            </Link>
          )}
          {show ? (
            <>
              {shows.length > 1 && (
                <label className="mt-4 block">
                  <span className="mb-1.5 block font-medium">Suất diễn</span>
                  <select
                    className="input"
                    value={show.id}
                    onChange={(e) =>
                      setParams({ show: e.target.value }, { replace: true, preventScrollReset: true })
                    }
                  >
                    {shows.map((s) => (
                      <option key={s.id} value={s.id}>
                        {dateTime(s.starts_at)}, {s.venue.city}
                        {s.cancelled_at ? ' (đã huỷ)' : s.available_seats === 0 ? ' (hết vé)' : ''}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              <dl className="mt-5 space-y-4">
                <div>
                  <dt className="text-sm text-muted">Thời gian</dt>
                  <dd className="font-medium">
                    {date(show.starts_at)}, {clock(show.starts_at)}
                  </dd>
                </div>
                <div>
                  <dt className="text-sm text-muted">Địa điểm</dt>
                  <dd className="font-medium">{show.venue.name}</dd>
                  <dd className="text-sm text-muted">
                    {show.venue.address}, {show.venue.city}
                  </dd>
                </div>
                {upcoming && show.sale_starts_at && (
                  <div>
                    <dt className="text-sm text-muted">Mở bán</dt>
                    <dd className="font-medium">
                      {dateTime(show.sale_starts_at)} (còn <Countdown until={show.sale_starts_at} />)
                    </dd>
                  </div>
                )}
              </dl>
              {/* Above the prices: a stadium has more of them than fit on a screen. */}
              {state?.open && buyPath ? (
                <>
                  <Link to={buyPath} className="btn btn-primary mt-6 w-full max-lg:hidden">
                    {buyLabel}
                  </Link>
                  {soldOut && (
                    <p className="mt-3 text-sm leading-6 text-muted">
                      Ghế có người giữ mà không thanh toán thì được bán lại, nên đôi khi vẫn còn chỗ.
                    </p>
                  )}
                </>
              ) : (
                <button type="button" className="btn btn-primary mt-6 w-full" disabled>
                  {state?.label}
                </button>
              )}
              <dl className="mt-6">
                <dt className="text-sm text-muted">Hạng vé</dt>
                {show.categories.map((c) => (
                  <dd key={c.id} className="mt-1 flex justify-between gap-4">
                    <span>{c.name}</span>
                    <span className="font-medium tabular-nums">{money(c.price)}</span>
                  </dd>
                ))}
              </dl>
            </>
          ) : (
            <p className="mt-4 text-muted">Sự kiện chưa có suất diễn.</p>
          )}
        </aside>

        <div className="space-y-12">
          {seat_map_url && (
            <section>
              <h2 className="text-xl font-bold">Sơ đồ chỗ ngồi</h2>
              <button type="button" className="btn btn-quiet mt-4" onClick={() => setMapOpen(true)}>
                Xem sơ đồ
              </button>
              {mapOpen && <SeatMapPicture url={seat_map_url} onClose={() => setMapOpen(false)} />}
            </section>
          )}
          <section>
            <h2 className="text-xl font-bold">Về sự kiện</h2>
            <p className="mt-2">
              <Badge>{GENRES[genre]}</Badge>
            </p>
            <p className="mt-4 max-w-prose leading-7 break-words whitespace-pre-line">
              {description || 'Ban tổ chức chưa có mô tả.'}
            </p>
          </section>
          <section>
            <h2 className="text-xl font-bold">Lưu ý khi mua vé</h2>
            <ul className="mt-4 max-w-prose list-disc space-y-2 pl-5 leading-7">
              <li>Mỗi người mua tối đa 8 vé cho một suất diễn.</li>
              <li>Ghế được giữ 10 phút. Sau khi bấm thanh toán, bạn có 5 phút để chuyển khoản.</li>
              <li>Mỗi mã QR chỉ quét được một lần ở cổng. Đừng đăng ảnh vé lên mạng.</li>
            </ul>
          </section>
        </div>
      </div>

      {show && state?.open && buyPath && (
        <div className="sticky bottom-0 z-10 mt-8 border-y border-line bg-white p-3 lg:hidden">
          <div className="mx-auto flex max-w-xl items-center justify-between gap-4">
            <p className="text-sm font-medium">
              {date(show.starts_at)}, {clock(show.starts_at)}
            </p>
            <Link to={buyPath} className="btn btn-primary shrink-0">
              {buyLabel}
            </Link>
          </div>
        </div>
      )}
    </div>
  )
}

function ShareButton({ title }: { title: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <button
      type="button"
      className="link ml-auto text-sm"
      onClick={async () => {
        const url = location.href
        if (navigator.share) navigator.share({ title, url }).catch(() => {}) // closed again
        else setCopied(await copy(url))
      }}
    >
      {copied ? 'Đã chép link' : 'Chia sẻ'}
    </button>
  )
}
