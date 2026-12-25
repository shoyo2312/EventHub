import { useMutation, useQuery } from '@tanstack/react-query'
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, ApiError, body, explain, retry, type Schemas } from '../api/client'
import { SeatGrid } from '../components/SeatGrid'
import { Countdown, Failure, Loading, Notice, SeatMapPicture } from '../components/ui'
import { money, seatName } from '../lib/format'
import { seatMap, useLanding, useOpenSection } from '../lib/hooks'
import { letters, lost, MAX_SEATS, sections, type PickedSeat } from '../lib/seats'
import type { Admission } from './Buy'

type Event = Schemas['EventDetail']
type Show = Schemas['ShowOut']

const COLORS = ['#d63a12', '#0b6e99', '#7a4fbf', '#0b7a43', '#a15c00', '#b3246b', '#3d5a80', '#5c6b1f']

export function SeatPicker(props: {
  event: Event
  show: Show
  admission: Admission | null
  onHeld: (holdId: string, why?: string) => void
  onExpelled: (why: string) => void
  recheck: () => void
}) {
  const { event, show, admission, onHeld, onExpelled, recheck } = props
  const map = useQuery(seatMap(show.id))
  const live = useQuery({
    queryKey: ['seat-status', show.id],
    queryFn: () =>
      body(
        api.GET('/api/v1/shows/{show_id}/seats/status', { params: { path: { show_id: show.id } } }),
      ),
    refetchInterval: 3000,
    enabled: !!map.data,
    staleTime: 0,
  })
  const [open, openSection, closeSection] = useOpenSection()
  const head = useLanding<HTMLDivElement>(map.data && (open ?? ''), !!open)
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
      if (error.code === 'SHOW_CANCELLED' || error.code === 'INVALID_STATE') recheck()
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
    <div ref={head}>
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
      {!section && !picked.size && list.every((s) => !s.free) && (
        <div className="mt-4">
          <Notice tone="warn">
            Hiện không còn ghế trống. Ghế có người giữ mà không thanh toán thì được bán lại: cứ mở trang
            này, trang tự cập nhật.
          </Notice>
        </div>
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

      <div className="sticky bottom-0 z-10 -mx-4 mt-8 border-y border-line bg-white shadow-[0_-8px_24px_rgb(0_0_0/0.06)] sm:-mx-6 xl:bottom-4 xl:rounded-3xl xl:border-x">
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
            <div className={`min-w-0 flex-1 ${picked.size ? 'basis-64' : ''}`}>
              {picked.size ? (
                <ul className="-m-1 flex max-h-34 flex-wrap gap-2 overflow-y-auto p-1">
                  {[...picked.values()].map((s) => (
                    <li key={s.seat_id}>
                      <button
                        type="button"
                        className="min-h-9 rounded-full bg-wash px-3 text-sm font-medium hover:bg-line"
                        aria-label={`${s.section}-${s.row_label}-${s.number} ✕, bỏ ${seatName(s)}`}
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
              {full && (
                <p role="status" className="mt-2 text-sm text-muted">
                  Đã đủ {MAX_SEATS} ghế.
                </p>
              )}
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
      <SeatGrid color={color} rows={section.rows}>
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
      </SeatGrid>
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
        className="sticky left-0 z-[1] flex h-9 w-(--label,2.5rem) shrink-0 items-center justify-center bg-white text-center text-sm leading-4 font-semibold wrap-anywhere text-muted"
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
            tabIndex={-1}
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
