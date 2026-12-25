import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { memo, useCallback, useMemo, useState } from 'react'
import { api, ApiError, body, type Schemas } from '../../api/client'
import { SeatGrid } from '../../components/SeatGrid'
import { Failure, Loading, Notice, SeatMapPicture } from '../../components/ui'
import { seatName } from '../../lib/format'
import { useLanding, useOpenSection } from '../../lib/hooks'
import { letters, sections, withStatus, type SeatMap } from '../../lib/seats'
import { Guests } from './Guests'

type Event = Schemas['EventDetail']
type Show = Schemas['ShowOut']

// Borders differ too, for people who do not see the colours apart.
const LOOK: Record<string, { label: string; style: string }> = {
  A: { label: 'Đang bán', style: 'border-2 border-good text-good enabled:hover:bg-good-wash' },
  B: { label: 'Đã khoá', style: 'bg-muted text-white' },
  I: { label: 'Khách mời', style: 'border-4 border-double border-brand bg-brand-wash text-brand' },
  H: { label: 'Khách đang giữ', style: 'border-2 border-dashed border-warn bg-warn-wash text-warn' },
  S: { label: 'Đã bán', style: 'bg-line text-muted' },
}
const MAX_AT_ONCE = 1000 // seats in one request
const STATUS = { A: 'AVAILABLE', B: 'BLOCKED', I: 'INVITED' } as const

export function Seats({ event, show }: { event: Event; show: Show }) {
  const client = useQueryClient()
  const key = ['organizer-seats', show.id]
  const map = useQuery({
    queryKey: key,
    queryFn: async () => {
      const sent = { params: { path: { show_id: show.id } } }
      // Once on sale the browser keeps the map a minute (2.7 MB for a stadium), so its statuses
      // may be that old. The newest come separately.
      const seats = await body(api.GET('/api/v1/shows/{show_id}/seats', sent))
      if (event.status !== 'PUBLISHED') return seats
      const { status } = await body(
        api.GET('/api/v1/shows/{show_id}/seats/status', { ...sent, cache: 'no-store' }),
      )
      return withStatus(seats, status)
    },
    staleTime: Infinity, // read again only when asked to
  })
  const [open, openSection, closeSection] = useOpenSection()
  const head = useLanding<HTMLElement>(map.data && (open ?? ''), !!open)
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set())
  const [picture, setPicture] = useState(false)
  const [conflict, setConflict] = useState('')

  const status = useMemo(() => (map.data ? letters(map.data) : ''), [map.data])
  const list = useMemo(() => (map.data ? sections(map.data, status) : []), [map.data, status])
  const byId = useMemo(() => {
    const seats = new Map<string, { letter: string; name: string }>()
    for (const s of list)
      for (const r of s.rows)
        r.seats.forEach((x, i) =>
          seats.set(x.seat_id, {
            letter: status[r.start + i]!,
            name: seatName({ section: s.name, row_label: r.row_label, number: x.number }),
          }),
        )
    return seats
  }, [list, status])

  /** The server answers from a copy a few seconds old, so what just changed is written here. */
  const mark = (ids: Iterable<string>, letter: keyof typeof STATUS) => {
    const changed = new Set(ids)
    client.setQueryData<SeatMap>(
      key,
      (old) =>
        old && {
          ...old,
          sections: old.sections.map((s) => ({
            ...s,
            rows: s.rows.map((r) => ({
              ...r,
              seats: r.seats.map((x) =>
                changed.has(x.seat_id) ? { ...x, status: STATUS[letter] } : x,
              ),
            })),
          })),
        },
    )
    setPicked(new Set())
  }

  // Free seats can be blocked and blocked ones opened, never both in one go.
  const mode = byId.get([...picked][0] ?? '')?.letter
  const toggle = useCallback(
    (ids: string[]) => {
      setConflict('')
      setPicked((old) => {
        const kind = (id: string) => byId.get(id)?.letter
        const now = kind([...old][0] ?? '') ?? (ids.some((id) => kind(id) === 'A') ? 'A' : 'B')
        const able = ids.filter((id) => kind(id) === now)
        const next = new Set(old)
        if (able.every((id) => old.has(id))) able.forEach((id) => next.delete(id))
        else able.forEach((id) => next.size < MAX_AT_ONCE && next.add(id))
        return next
      })
    },
    [byId],
  )

  const move = useMutation({
    mutationFn: async (to: 'A' | 'B') => {
      const seat_ids = [...picked]
      const sent = { params: { path: { show_id: show.id } }, body: { seat_ids } }
      await (to === 'B'
        ? api.POST('/api/v1/shows/{show_id}/seats/block', sent)
        : api.POST('/api/v1/shows/{show_id}/seats/unblock', sent))
      return { seat_ids, to }
    },
    onSuccess: ({ seat_ids, to }) => mark(seat_ids, to),
    onError: (error) => {
      if (!(error instanceof ApiError) || error.code !== 'SEAT_UNAVAILABLE') return
      const gone = new Set(error.details.seat_ids)
      setPicked(new Set([...picked].filter((id) => !gone.has(id))))
      setConflict(
        `${gone.size} ghế vừa đổi trạng thái (có khách giữ hoặc đã bán) nên được bỏ ra. Chưa ghế nào thay đổi, hãy bấm lại.`,
      )
      map.refetch()
      // A seat taken just now may still look free: the server keeps its answer for 2 seconds.
      setTimeout(map.refetch, 4000)
    },
  })

  if (!map.data)
    return map.error ? (
      <Failure error={map.error} retry={map.refetch} />
    ) : (
      <Loading label="Đang tải sơ đồ ghế…" />
    )
  const section = list.find((s) => s.name === open)
  const only = picked.size === 1 && mode === 'B' ? [...picked][0] : undefined
  const count = (from: number, size: number, letter: string) =>
    [...status.slice(from, from + size)].filter((l) => l === letter).length

  return (
    <div className="space-y-10">
      <section ref={head}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-xl font-bold">{section ? `Khu ${section.name}` : 'Ghế'}</h2>
          <div className="flex flex-wrap gap-3">
            {event.seat_map_url && (
              <button type="button" className="btn btn-quiet min-h-11" onClick={() => setPicture(true)}>
                Xem sơ đồ
              </button>
            )}
            <button
              type="button"
              className="btn btn-quiet min-h-11"
              disabled={map.isFetching}
              onClick={() => map.refetch()}
            >
              {map.isFetching ? 'Đang tải…' : 'Tải lại'}
            </button>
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
        <p className="mt-2 max-w-prose leading-7 text-muted">
          Khoá ghế để không bán, ví dụ ghế khuất tầm nhìn, chỗ đặt máy quay hay ghế tặng. Muốn mời khách,
          hãy khoá ghế trước, rồi chọn đúng ghế đó. Bấm vào số hàng để chọn cả hàng.
        </p>
        {section ? (
          <>
            <ul className="mt-4 flex flex-wrap gap-x-5 gap-y-2 text-sm text-muted">
              {Object.entries(LOOK).map(([letter, { label, style }]) => (
                <li key={letter} className="flex items-center gap-2">
                  <span className={`size-4 rounded ${style}`} /> {label}
                </li>
              ))}
            </ul>
            <SeatGrid rows={section.rows}>
              {section.rows.map((row) => (
                <Row
                  key={row.row_label}
                  row={row}
                  section={section.name}
                  status={status.slice(row.start, row.start + row.seats.length)}
                  mine={row.seats.map((s) => (picked.has(s.seat_id) ? '1' : '0')).join('')}
                  onToggle={toggle}
                />
              ))}
            </SeatGrid>
          </>
        ) : (
          <ul className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {list.map((s) => {
              const start = s.rows[0]?.start ?? 0
              const n = (letter: string) => count(start, s.total, letter)
              return (
                <li key={s.name}>
                  <button
                    type="button"
                    className="w-full rounded-2xl border border-line p-4 text-left hover:bg-wash"
                    onClick={() => openSection(s.name)}
                  >
                    <span className="block font-semibold">
                      Khu {s.name}, {s.category?.name}
                    </span>
                    <span className="mt-1 block text-sm text-muted">
                      {s.total} ghế: {s.free} đang bán, {n('S')} đã bán, {n('H')} đang giữ, {n('B')} đã
                      khoá, {n('I')} khách mời
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
        )}
        <div className="sticky bottom-0 z-10 mt-4 space-y-3 border-t border-line bg-white py-4">
          {conflict && <Notice tone="warn">{conflict}</Notice>}
          {!conflict && <Failure error={move.error} />}
          <div className="flex flex-wrap items-center gap-3">
            <p className="mr-auto max-sm:w-full" aria-live="polite">
              {picked.size ? `Đã chọn ${picked.size} ghế` : 'Chưa chọn ghế nào'}
              {picked.size >= MAX_AT_ONCE && ' (tối đa cho một lần)'}
            </p>
            {picked.size > 0 && (
              <button type="button" className="btn btn-quiet" onClick={() => setPicked(new Set())}>
                Bỏ chọn
              </button>
            )}
            <button
              type="button"
              className="btn btn-primary"
              disabled={!picked.size || move.isPending}
              onClick={() => move.mutate(mode === 'B' ? 'A' : 'B')}
            >
              {mode === 'B' ? 'Mở khoá ghế' : 'Khoá ghế'}
            </button>
          </div>
        </div>
      </section>
      <Guests
        event={event}
        show={show}
        seat={only ? { id: only, name: byId.get(only)!.name } : null}
        onInvited={(id) => mark([id], 'I')}
        onWithdrawn={(id) => mark([id], 'B')}
      />
    </div>
  )
}

type Section = ReturnType<typeof sections>[number]

const Row = memo(function Row(props: {
  row: Section['rows'][number]
  section: string
  status: string
  mine: string
  onToggle: (ids: string[]) => void
}) {
  const { row, section, status, mine, onToggle } = props
  return (
    <div role="group" aria-label={`Hàng ${row.row_label}`} className="flex items-center gap-1.5">
      <button
        type="button"
        tabIndex={-1}
        className="sticky left-0 z-[1] h-9 w-(--label,3rem) shrink-0 rounded-lg bg-white text-sm leading-4 font-semibold wrap-anywhere text-muted hover:bg-wash"
        aria-label={`Chọn cả hàng ${row.row_label}`}
        onClick={() => onToggle(row.seats.map((s) => s.seat_id))}
      >
        {row.row_label}
      </button>
      {row.seats.map((s, i) => {
        const letter = status[i]!
        const selected = mine[i] === '1'
        return (
          <button
            key={s.seat_id}
            type="button"
            tabIndex={-1}
            aria-pressed={selected}
            aria-label={`${seatName({ section, row_label: row.row_label, number: s.number })}, ${LOOK[letter]?.label}`}
            disabled={letter !== 'A' && letter !== 'B'}
            className={`size-9 shrink-0 rounded-lg text-xs font-semibold tabular-nums ${LOOK[letter]?.style} ${selected ? 'outline-3 outline-offset-1 outline-brand' : ''}`}
            onClick={() => onToggle([s.seat_id])}
          >
            {s.number}
          </button>
        )
      })}
    </div>
  )
})
