import { useMutation, useQuery } from '@tanstack/react-query'
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { api, ApiError, body, explain, retry, type Schemas } from '../api/client'
import { NotFound } from '../components/Layout'
import { Countdown, Failure, Loading, Notice, SeatMapPicture } from '../components/ui'
import { dateTime, money, seatName } from '../lib/format'
import { useEvent, useIsPast, useMe, useOpenSection } from '../lib/hooks'
import { letters, lost, MAX_SEATS, sections, type PickedSeat } from '../lib/seats'
import { onDevice } from '../lib/session'

type Event = Schemas['EventDetail']
type Show = Schemas['ShowOut']
type Admission = { token: string; until: string }

/**
 * Waiting room, then seats, then checkout, on one address. The hold is in the address
 * (`?hold=`), so reloading the page or opening it again goes on where the customer was.
 */
export function Buy() {
  const { eventId = '', showId = '' } = useParams()
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  const event = useEvent(eventId)
  const me = useMe()
  const [admission, setAdmission] = useState<Admission | null>(null)
  const [notice, setNotice] = useState('')
  // Also kept on the device: someone who leaves and comes back would otherwise find their own
  // seats marked as taken.
  const holdKey = `eventhub.hold.${showId}`
  const holdId = params.get('hold') ?? onDevice.get(holdKey)

  const openHold = useCallback(
    (id: string | null, why = '') => {
      onDevice.set(holdKey, id)
      setNotice(why)
      setParams(id ? { hold: id } : {}, { replace: true })
    },
    [setParams, holdKey],
  )
  const openOrder = useCallback(
    (id: string) => {
      onDevice.set(holdKey, null)
      navigate(`/orders/${id}`, { replace: true })
    },
    [navigate, holdKey],
  )

  const show = event.data?.shows.find((s) => s.id === showId)
  const begun = useIsPast(show?.starts_at)
  const opened = useIsPast(show?.sale_starts_at)

  if (event.error instanceof ApiError && [404, 422].includes(event.error.status)) return <NotFound />
  // Only while there is nothing to show: a lost connection must not cost anyone the seats they picked.
  if (!event.data || !me.data) {
    const error = event.error ?? me.error
    return error ? (
      <div className="page py-16">
        <Failure error={error} retry={() => Promise.all([event.refetch(), me.refetch()])} />
      </div>
    ) : (
      <Loading />
    )
  }
  if (!show) return <NotFound />

  return (
    <div className="page pt-8">
      <title>{`Mua vé ${event.data.title} | EventHub`}</title>
      <Link to={`/events/${eventId}?show=${showId}`} className="link">
        ← Về trang sự kiện
      </Link>
      <h1 className="mt-4 text-2xl font-bold">{event.data.title}</h1>
      <p className="mt-1 text-muted">
        {dateTime(show.starts_at)}, {show.venue.name}
      </p>
      {notice && (
        <div className="mt-6">
          <Notice tone="warn">{notice}</Notice>
        </div>
      )}
      <div className="mt-8">
        {show.cancelled_at ? (
          <Notice tone="bad">Suất diễn này đã bị huỷ.</Notice>
        ) : me.data.role !== 'customer' ? (
          <Notice tone="warn">
            Tài khoản ban tổ chức và quản trị không mua vé được. Hãy dùng một tài khoản khách.
          </Notice>
        ) : !me.data.email_verified ? (
          <Unverified email={me.data.email} recheck={me.refetch} />
        ) : holdId ? (
          <Checkout holdId={holdId} leave={openHold} onOrder={openOrder} />
        ) : begun ? (
          <Notice tone="warn">Suất diễn này đã bắt đầu, nên không bán vé nữa.</Notice>
        ) : show.queue_enabled && !admission ? (
          <WaitingRoom show={show} onAdmitted={setAdmission} />
        ) : show.sale_starts_at && !opened ? (
          <div className="card max-w-xl">
            <h2 className="text-xl font-bold">Chưa mở bán</h2>
            <p className="mt-3 leading-7">
              Mở bán lúc {dateTime(show.sale_starts_at)}. Đến giờ, trang này tự chuyển sang chọn ghế.
            </p>
            <p className="mt-5 text-4xl">
              <Countdown until={show.sale_starts_at} />
            </p>
          </div>
        ) : (
          <SeatPicker
            event={event.data}
            show={show}
            admission={admission}
            onHeld={openHold}
            onExpelled={(why) => {
              setNotice(why)
              setAdmission(null)
            }}
          />
        )}
      </div>
    </div>
  )
}

const Unverified = ({ email, recheck }: { email: string; recheck: () => void }) => (
  <div className="card max-w-xl">
    <h2 className="text-xl font-bold">Xác minh email trước đã</h2>
    <p className="mt-2 leading-7">
      Vé được gửi qua email, nên hãy mở link xác minh đã gửi tới <strong>{email}</strong>. Không thấy
      thư thì xem mục thư rác, hoặc bấm “Gửi lại email” ở đầu trang.
    </p>
    <button className="btn btn-primary mt-6" onClick={recheck}>
      Tôi đã xác minh
    </button>
  </div>
)

// ---------- waiting room ----------

function WaitingRoom(props: { show: Show; onAdmitted: (a: Admission) => void }) {
  const { show, onAdmitted } = props
  const opened = useIsPast(show.sale_starts_at)
  const early = !!show.sale_starts_at && !opened
  // Joining again gives the same place, so a reloaded page simply joins.
  const place = useQuery({
    queryKey: ['queue-join', show.id],
    queryFn: () =>
      body(
        api.POST('/api/v1/shows/{show_id}/queue', { params: { path: { show_id: show.id } } }),
      ),
    staleTime: Infinity,
    gcTime: 0,
  })
  const token = place.data?.queue_token
  const poll = useQuery({
    // The token stays the same when someone joins again, but the old answer is no longer true.
    queryKey: ['queue', token, place.dataUpdatedAt],
    queryFn: () =>
      body(
        api.GET('/api/v1/queue/{queue_token}', { params: { path: { queue_token: token! } } }),
      ),
    enabled: !!token,
    // The server says when to ask again, and asking sooner only slows everyone down.
    refetchInterval: ({ state }) => {
      if (state.error instanceof ApiError)
        return state.error.temporary ? (state.error.retryAfter ?? 5) * 1000 : false
      return state.data?.status === 'WAITING' ? (state.data.poll_after_ms ?? 5000) : false
    },
    refetchIntervalInBackground: true, // people wait in another tab
    // A locked phone stops the interval, and someone's turn may have come meanwhile.
    refetchOnWindowFocus: ({ state }) =>
      state.data?.status === 'WAITING' &&
      Date.now() - state.dataUpdatedAt > (state.data.poll_after_ms ?? 5000) &&
      'always',
    refetchOnReconnect: false,
    staleTime: Infinity,
    gcTime: 0,
    retry: false, // the interval above is the retry
  })

  const status = poll.data
  useEffect(() => {
    if (status?.status === 'ADMITTED')
      onAdmitted({ token: status.admission_token!, until: status.admission_expires_at! })
  }, [status, onAdmitted])

  const again = (
    <button className="btn btn-primary mt-6" disabled={place.isFetching} onClick={() => place.refetch()}>
      Xếp hàng lại
    </button>
  )
  if (place.error) return <Failure error={place.error} retry={place.refetch} />
  // The server lost the queue: joining again is the only way on.
  if (poll.error instanceof ApiError && poll.error.code === 'NOT_FOUND')
    return (
      <div className="card max-w-xl">
        <h2 className="text-xl font-bold">Mất chỗ trong hàng chờ</h2>
        <p className="mt-2">Hệ thống vừa khởi động lại hàng chờ. Hãy xếp hàng lại.</p>
        {again}
      </div>
    )
  if (poll.error instanceof ApiError && !poll.error.temporary) return <Failure error={poll.error} />
  if (status?.status === 'EXPIRED')
    return (
      <div className="card max-w-xl">
        <h2 className="text-xl font-bold">Lượt vào của bạn đã hết</h2>
        <p className="mt-2">Mỗi lượt có 10 phút để chọn ghế. Xếp hàng lại thì bạn ở cuối hàng.</p>
        {again}
      </div>
    )

  const position = status?.position
  // The server asks for the next poll at about half the expected wait, up to a minute.
  const pollMs = status?.poll_after_ms ?? 0
  const wait = pollMs >= 60_000 ? 'Hơn 2 phút' : `Khoảng ${Math.max(5, Math.ceil(pollMs / 500))} giây`
  return (
    <div className="card max-w-xl" aria-live="polite">
      <h2 className="text-xl font-bold">Bạn đang ở phòng chờ</h2>
      {early && position == null ? (
        <>
          <p className="mt-3 leading-7">
            Mở bán lúc {dateTime(show.sale_starts_at!)}. Đến giờ, thứ tự được bốc thăm ngẫu nhiên giữa
            mọi người đang chờ, nên vào sớm hơn không được ưu tiên hơn.
          </p>
          <p className="mt-5 text-4xl">
            <Countdown until={show.sale_starts_at!} />
          </p>
        </>
      ) : position != null ? (
        <dl className="mt-5 grid grid-cols-2 gap-4">
          <div>
            <dt className="text-sm text-muted">Số người trước bạn</dt>
            <dd className="text-4xl font-bold tabular-nums">{position.toLocaleString('vi-VN')}</dd>
          </div>
          <div>
            <dt className="text-sm text-muted">Thời gian chờ</dt>
            <dd className="pt-2 text-xl font-semibold">{wait}</dd>
          </div>
        </dl>
      ) : (
        <p className="mt-3 text-muted">Đang lấy số thứ tự…</p>
      )}
      <p className="mt-6 text-sm leading-6 text-muted">
        Hãy giữ trang này mở, tới lượt trang sẽ tự chuyển. Tải lại trang không làm mất chỗ.
      </p>
      {poll.error && <p className="mt-3 text-sm text-warn">Mất kết nối, đang thử lại…</p>}
    </div>
  )
}

// ---------- seats ----------

const COLORS = ['#d63a12', '#0b6e99', '#7a4fbf', '#0b7a43', '#a15c00', '#b3246b', '#3d5a80', '#5c6b1f']

function SeatPicker(props: {
  event: Event
  show: Show
  admission: Admission | null
  onHeld: (holdId: string, why?: string) => void
  onExpelled: (why: string) => void
}) {
  const { event, show, admission, onHeld, onExpelled } = props
  const path = { params: { path: { show_id: show.id } } }
  // The whole map once, 2.7 MB for a stadium. After that only the statuses, 20 KB.
  const map = useQuery({
    queryKey: ['seats', show.id],
    queryFn: () => body(api.GET('/api/v1/shows/{show_id}/seats', path)),
    staleTime: Infinity,
  })
  const live = useQuery({
    queryKey: ['seat-status', show.id],
    queryFn: () => body(api.GET('/api/v1/shows/{show_id}/seats/status', path)),
    refetchInterval: 3000,
    enabled: !!map.data,
    staleTime: 0,
  })
  const [open, openSection, closeSection] = useOpenSection()
  const [picked, setPicked] = useState<ReadonlyMap<string, PickedSeat>>(new Map())
  const [taken, setTaken] = useState('')
  const [picture, setPicture] = useState(false)
  // One key per attempt, kept while the answer is unknown: asking again then gets the hold the first
  // request may have made, instead of ACTIVE_HOLD_EXISTS.
  const attempt = useRef<{ seats: string; key: string } | null>(null)

  const status = useMemo(
    () => live.data?.status ?? (map.data ? letters(map.data) : ''),
    [live.data?.status, map.data],
  )
  const list = useMemo(() => (map.data ? sections(map.data, status) : []), [map.data, status])

  const drop = useCallback((gone: Set<string>) => {
    if (!gone.size) return
    setPicked((old) => new Map([...old].filter(([id]) => !gone.has(id))))
    setTaken(`${gone.size} ghế bạn chọn vừa có người khác giữ, nên đã được bỏ ra.`)
  }, [])
  useEffect(() => {
    // While a hold has no answer yet, whoever took these seats may well be this customer.
    if (map.data && !attempt.current) drop(lost(map.data, status, picked.keys()))
  }, [map.data, status, picked, drop])

  const hold = useMutation({
    mutationFn: () => {
      const seat_ids = [...picked.keys()].sort()
      const seats = seat_ids.join()
      if (attempt.current?.seats !== seats)
        attempt.current = { seats, key: crypto.randomUUID() }
      return body(
        api.POST('/api/v1/holds', {
          params: {
            header: {
              'idempotency-key': attempt.current.key,
              ...(admission && { 'admission-token': admission.token }),
            },
          },
          body: { show_id: show.id, seat_ids },
        }),
      )
    },
    retry,
    onSuccess: (h) => {
      attempt.current = null
      onHeld(h.id)
    },
    onError: (error) => {
      if (!(error instanceof ApiError)) return
      if (error.status !== 0 && error.status < 500) attempt.current = null
      if (error.code === 'SEAT_UNAVAILABLE') {
        drop(new Set(error.details.seat_ids))
        live.refetch()
      }
      if (error.code === 'ACTIVE_HOLD_EXISTS' && error.details.hold_id)
        onHeld(error.details.hold_id, 'Bạn đang giữ sẵn các ghế này. Thanh toán, hoặc bỏ giữ để chọn lại.')
      if (error.code === 'NOT_ADMITTED') onExpelled(explain(error))
    },
  })

  const toggle = useCallback((seat: PickedSeat) => {
    setTaken('')
    setPicked((old) => {
      const next = new Map(old)
      if (!next.delete(seat.seat_id) && next.size < MAX_SEATS) next.set(seat.seat_id, seat)
      return next
    })
  }, [])

  if (map.error && !map.data) return <Failure error={map.error} retry={map.refetch} />
  if (!map.data) return <Loading label="Đang tải sơ đồ ghế…" />
  const section = list.find((s) => s.name === open)
  const total = [...picked.values()].reduce((sum, s) => sum + s.price, 0)
  const full = picked.size >= MAX_SEATS
  // More than the minute that asking too often costs: seats kept again and again without paying.
  const benched =
    hold.error instanceof ApiError && hold.error.code === 'RATE_LIMITED' ? hold.error.retryAfter : null

  return (
    <div className="pb-48">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-xl font-bold">{section ? `Khu ${section.name}` : 'Chọn khu'}</h2>
        <div className="flex flex-wrap items-center gap-4">
          {admission && (
            <p className="w-full text-sm sm:w-auto">
              Thời gian chọn ghế còn{' '}
              <Countdown
                until={admission.until}
                onEnd={() => onExpelled('Đã hết 10 phút chọn ghế, nên bạn được xếp lại vào cuối hàng.')}
              />
            </p>
          )}
          {event.seat_map_url && (
            <button type="button" className="btn btn-quiet min-h-11" onClick={() => setPicture(true)}>
              Xem sơ đồ
            </button>
          )}
          {section && (
            <button type="button" className="btn btn-quiet min-h-11" onClick={closeSection}>
              Đổi khu
            </button>
          )}
        </div>
      </div>
      {picture && event.seat_map_url && (
        <SeatMapPicture url={event.seat_map_url} onClose={() => setPicture(false)} />
      )}
      {live.isError && (
        <p className="mt-3 text-sm text-warn">Trạng thái ghế có thể đã cũ, đang kết nối lại…</p>
      )}

      {section ? (
        <SectionGrid
          section={section}
          status={status}
          picked={picked}
          full={full}
          color={COLORS[(section.category?.index ?? 0) % COLORS.length]!}
          onToggle={toggle}
        />
      ) : (
        <ul className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {list.map((s) => {
            const mine = [...picked.values()].filter((p) => p.section === s.name).length
            return (
              <li key={s.name}>
                <button
                  type="button"
                  disabled={!s.free && !mine}
                  className="flex w-full items-center gap-4 rounded-2xl border border-line p-4 text-left enabled:hover:bg-wash disabled:text-muted"
                  onClick={() => openSection(s.name)}
                >
                  <span
                    aria-hidden
                    className="h-12 w-2 shrink-0 rounded-full"
                    style={{ background: COLORS[(s.category?.index ?? 0) % COLORS.length] }}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="block font-semibold">Khu {s.name}</span>
                    <span className="block truncate text-sm text-muted">
                      {s.category?.name}
                      {mine > 0 && `, đã chọn ${mine}`}
                    </span>
                  </span>
                  <span className="text-right text-sm">
                    <span className="block font-semibold tabular-nums">
                      {s.category && money(s.category.price)}
                    </span>
                    <span className="text-muted">{s.free ? `Còn ${s.free}` : 'Hết ghế'}</span>
                  </span>
                </button>
              </li>
            )
          })}
        </ul>
      )}

      <div className="fixed inset-x-0 bottom-0 z-10 border-t border-line bg-white shadow-[0_-8px_24px_rgb(0_0_0/0.06)]">
        <div className="page space-y-3 py-4">
          {taken && <Notice tone="warn">{taken}</Notice>}
          {!taken &&
            (benched && benched > 60 ? (
              <Notice tone="bad">
                Bạn đã giữ ghế nhiều lần mà chưa thanh toán. Vui lòng thử lại sau{' '}
                {Math.ceil(benched / 60)} phút.
              </Notice>
            ) : (
              <Failure error={hold.error} />
            ))}
          {hold.isPending && hold.failureCount > 0 && (
            <Notice tone="warn">Mạng hoặc hệ thống đang chậm, đang thử lại…</Notice>
          )}
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div className="min-w-0 flex-1 basis-64">
              {picked.size ? (
                <ul className="flex flex-wrap gap-2">
                  {[...picked.values()].map((s) => (
                    <li key={s.seat_id}>
                      <button
                        type="button"
                        className="min-h-9 rounded-full bg-wash px-3 text-sm font-medium hover:bg-line"
                        aria-label={`Bỏ ${seatName(s)}`}
                        onClick={() => toggle(s)}
                      >
                        {s.section}-{s.row_label}-{s.number} ✕
                      </button>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-muted">Chọn tối đa {MAX_SEATS} ghế.</p>
              )}
              {full && <p className="mt-2 text-sm text-muted">Đã đủ {MAX_SEATS} ghế.</p>}
            </div>
            <div className="ml-auto flex items-center gap-5">
              <p className="text-right" aria-live="polite">
                <span className="block text-sm text-muted">{picked.size} ghế</span>
                <span className="text-lg font-bold tabular-nums">{money(total)}</span>
              </p>
              <button
                className="btn btn-primary"
                disabled={!picked.size || hold.isPending}
                onClick={() => hold.mutate()}
              >
                {hold.isPending ? 'Đang giữ ghế…' : 'Giữ ghế'}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}

type Section = ReturnType<typeof sections>[number]

function SectionGrid(props: {
  section: Section
  status: string
  picked: ReadonlyMap<string, PickedSeat>
  full: boolean
  color: string
  onToggle: (seat: PickedSeat) => void
}) {
  const { section, status, picked, full, color, onToggle } = props
  return (
    <>
      <ul className="mt-4 flex flex-wrap gap-x-5 gap-y-2 text-sm text-muted">
        <li className="flex items-center gap-2">
          <span className="size-4 rounded border-2" style={{ borderColor: color }} /> Còn trống,{' '}
          {section.category && money(section.category.price)}
        </li>
        <li className="flex items-center gap-2">
          <span className="size-4 rounded" style={{ background: color }} /> Bạn chọn
        </li>
        <li className="flex items-center gap-2">
          <span className="size-4 rounded bg-line" /> Không còn
        </li>
      </ul>
      <div className="mt-5 overflow-x-auto rounded-3xl border border-line p-4" style={{ color }}>
        <div className="mx-auto w-max space-y-1.5">
          {section.rows.map((row) => (
            <Row
              key={row.row_label}
              row={row}
              section={section.name}
              category={section.category}
              status={status.slice(row.start, row.start + row.seats.length)}
              // A string, so a row draws again only when one of its own seats changes.
              mine={row.seats.map((s) => (picked.has(s.seat_id) ? '1' : '0')).join('')}
              full={full}
              onToggle={onToggle}
            />
          ))}
        </div>
      </div>
    </>
  )
}

const Row = memo(function Row(props: {
  row: Section['rows'][number]
  section: string
  category: Section['category']
  status: string
  mine: string
  full: boolean
  onToggle: (seat: PickedSeat) => void
}) {
  const { row, section, category, status, mine, full, onToggle } = props
  return (
    <div role="group" aria-label={`Hàng ${row.row_label}`} className="flex items-center gap-1.5">
      <span
        aria-hidden
        className="sticky left-0 z-[1] w-10 shrink-0 self-stretch bg-white text-center text-sm leading-9 font-semibold text-muted"
      >
        {row.row_label}
      </span>
      {row.seats.map((s, i) => {
        const selected = mine[i] === '1'
        const free = status[i] === 'A'
        const name = seatName({ section, row_label: row.row_label, number: s.number })
        return (
          <button
            key={s.seat_id}
            type="button"
            aria-pressed={selected}
            aria-label={free ? name : `${name}, không còn`}
            disabled={!free || (full && !selected)}
            className={
              'size-9 shrink-0 rounded-lg text-xs font-semibold tabular-nums ' +
              (selected
                ? 'bg-current'
                : free
                  ? 'border-2 border-current enabled:hover:bg-wash disabled:opacity-40'
                  : 'bg-line')
            }
            onClick={() =>
              onToggle({
                seat_id: s.seat_id,
                section,
                row_label: row.row_label,
                number: s.number,
                price: category?.price ?? 0,
                category: category?.name ?? '',
              })
            }
          >
            <span className={selected ? 'text-white' : free ? '' : 'text-muted'}>{s.number}</span>
          </button>
        )
      })}
    </div>
  )
})

// ---------- checkout ----------

function Checkout(props: {
  holdId: string
  leave: (id: null, why?: string) => void
  onOrder: (id: string) => void
}) {
  const { holdId, leave, onOrder } = props
  const path = { params: { path: { hold_id: holdId } } }
  const hold = useQuery({
    queryKey: ['hold', holdId],
    queryFn: () => body(api.GET('/api/v1/holds/{hold_id}', path)),
    staleTime: 0,
  })
  const order = useMutation({
    mutationFn: () =>
      body(
        api.POST('/api/v1/orders', {
          // One hold makes one order, so its ID is the key: a retry, a reload or a second tab
          // all get the same order back.
          params: { header: { 'idempotency-key': holdId } },
          body: { hold_id: holdId },
        }),
      ),
    retry,
    onSuccess: (o) => onOrder(o.id),
    onError: (error) => {
      if (!(error instanceof ApiError)) return
      if (error.code === 'ORDER_ALREADY_EXISTS') onOrder(error.details.order_id!)
      if (error.code === 'HOLD_EXPIRED' || error.code === 'HOLD_NOT_ACTIVE') hold.refetch()
    },
  })
  const release = useMutation({
    mutationFn: () => api.DELETE('/api/v1/holds/{hold_id}', path),
    onSuccess: () => leave(null),
    onError: () => hold.refetch(),
  })

  const status = hold.data?.status
  const missing = hold.error instanceof ApiError && [404, 422].includes(hold.error.status)
  const { mutate: checkOut, isIdle } = order
  useEffect(() => {
    // Checked out before, in another tab or before a reload: the same key finds that order.
    if ((status === 'PAYING' || status === 'CONFIRMED') && isIdle) checkOut()
    if (status === 'EXPIRED') leave(null, 'Đã hết thời gian giữ ghế. Vui lòng chọn lại.')
    if (status === 'RELEASED' || missing) leave(null)
  }, [status, missing, isIdle, checkOut, leave])

  if (!hold.data && hold.error && !missing) return <Failure error={hold.error} retry={hold.refetch} />
  if (!hold.data || (status !== 'HELD' && !order.error)) return <Loading />
  return (
    <div className="card max-w-xl">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-xl font-bold">Ghế đang giữ cho bạn</h2>
        <p>
          Còn <Countdown until={hold.data.expires_at} onEnd={hold.refetch} />
        </p>
      </div>
      <ul className="mt-5 divide-y divide-line">
        {hold.data.seats.map((s) => (
          <li key={s.seat_id} className="flex justify-between gap-4 py-3">
            <span>
              {seatName(s)}
              <span className="block text-sm text-muted">{s.category}</span>
            </span>
            <span className="font-medium tabular-nums">{money(s.price)}</span>
          </li>
        ))}
      </ul>
      <p className="flex justify-between border-t border-line pt-4 text-lg font-bold">
        <span>Tổng cộng</span>
        <span className="tabular-nums">{money(hold.data.estimated_total)}</span>
      </p>
      <p className="mt-4 text-sm leading-6 text-muted">
        Sau khi bấm thanh toán, bạn có 5 phút để chuyển khoản bằng mã QR.
      </p>
      <div className="mt-5 space-y-3">
        <Failure error={order.error ?? release.error} />
        <button
          className="btn btn-primary w-full"
          disabled={order.isPending || release.isPending}
          onClick={() => order.mutate()}
        >
          {order.isPending ? 'Đang tạo đơn…' : 'Thanh toán'}
        </button>
        <button
          className="btn btn-quiet w-full"
          disabled={order.isPending || release.isPending}
          onClick={() => release.mutate()}
        >
          Bỏ giữ và chọn ghế khác
        </button>
      </div>
    </div>
  )
}

