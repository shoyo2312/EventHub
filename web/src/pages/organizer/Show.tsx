import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { memo, useCallback, useMemo, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { api, ApiError, body, explain, fieldError, type Schemas } from '../../api/client'
import { NotFound } from '../../components/Layout'
import {
  ConfirmButton,
  Failure,
  Field,
  Loading,
  More,
  Notice,
  SeatMapPicture,
  Submit,
  Tabs,
} from '../../components/ui'
import { serverNow } from '../../lib/clock'
import { clock, date, dateTime, duration, fromInput, money, seatName, toInput } from '../../lib/format'
import { useEvent, useOpenSection, usePages } from '../../lib/hooks'
import { letters, sections, withStatus, type SeatMap } from '../../lib/seats'

type Event = Schemas['EventDetail']
type Show = Schemas['ShowOut']
const TABS = { sales: 'Bán vé', seats: 'Ghế và khách mời', settings: 'Cài đặt' }

export function ManageShow() {
  const { eventId = '', showId = '' } = useParams()
  const [params, setParams] = useSearchParams()
  const event = useEvent(eventId, 'no-store')
  if (event.error instanceof ApiError && [404, 422].includes(event.error.status)) return <NotFound />
  if (!event.data)
    return event.error ? (
      <div className="page py-16">
        <Failure error={event.error} retry={event.refetch} />
      </div>
    ) : (
      <Loading />
    )
  const show = event.data.shows.find((s) => s.id === showId)
  if (!show) return <NotFound />
  const wanted = params.get('tab') ?? ''
  const tab = wanted in TABS ? (wanted as keyof typeof TABS) : 'sales'
  return (
    <div className="page max-w-5xl pt-8">
      <title>{`${event.data.title} | Ban tổ chức`}</title>
      <Link to={`/organizer/events/${eventId}`} className="link">
        ← {event.data.title}
      </Link>
      <h1 className="mt-4 text-2xl font-bold">{dateTime(show.starts_at)}</h1>
      <p className="mt-1 text-muted">
        {show.venue.name}, {show.venue.city}
      </p>
      {show.cancelled_at && (
        <div className="mt-4">
          <Notice tone="bad">Suất diễn này đã bị huỷ.</Notice>
        </div>
      )}
      <div className="mt-6">
        <Tabs
          label="Mục"
          tabs={TABS}
          value={tab}
          onChange={(id) => setParams({ tab: id }, { replace: true, preventScrollReset: true })}
        />
      </div>
      <div className="mt-8">
        {tab === 'seats' ? (
          <Seats event={event.data} show={show} />
        ) : tab === 'settings' ? (
          <Settings event={event.data} show={show} />
        ) : (
          <Sales show={show} />
        )}
      </div>
    </div>
  )
}

// ---------- sales ----------

const cell = 'py-3 text-right tabular-nums'

/** `gate`: false for admins, who may not read who came in. */
export function Sales({ show, gate: atGate = true }: { show: Show; gate?: boolean }) {
  const path = { params: { path: { show_id: show.id } } }
  const every = { refetchInterval: 60_000 }
  const revenue = useQuery({
    queryKey: ['revenue', show.id],
    queryFn: () => body(api.GET('/api/v1/shows/{show_id}/revenue', path)),
    ...every,
  })
  const funnel = useQuery({
    queryKey: ['funnel', show.id],
    queryFn: () => body(api.GET('/api/v1/shows/{show_id}/funnel', path)),
    ...every,
  })
  const gate = useQuery({
    queryKey: ['check-ins', show.id],
    queryFn: () => body(api.GET('/api/v1/shows/{show_id}/check-ins/summary', path)),
    enabled: atGate,
    ...every,
  })
  const error = revenue.error ?? funnel.error ?? gate.error
  if (!revenue.data || !funnel.data || (atGate && !gate.data))
    return error ? <Failure error={error} /> : <Loading />
  const [r, f] = [revenue.data, funnel.data]
  const share = (pct: number | null, of: string) =>
    pct == null ? '' : `${pct.toLocaleString('vi-VN')}% ${of}`
  const wait = (s: number | null) => (s == null ? 'Chưa có' : duration(s))
  const steps: [string, string, string][] = [
    ['Khách vào phòng chờ', f.queue_joined.toLocaleString('vi-VN'), 'Bị xoá một ngày sau suất diễn'],
    ['Khách đã giữ ghế', f.customers.toLocaleString('vi-VN'), ''],
    ['Lượt giữ ghế', f.holds.toLocaleString('vi-VN'), 'Một khách có thể giữ nhiều lượt'],
    ['Đơn hàng', f.checkouts.toLocaleString('vi-VN'), share(f.hold_to_checkout_pct, 'lượt giữ ghế')],
    ['Đơn đã trả tiền', f.paid.toLocaleString('vi-VN'), share(f.checkout_to_paid_pct, 'đơn hàng')],
    ['Thời gian chọn ghế', wait(f.median_choosing_seconds), 'Một nửa số khách nhanh hơn mức này'],
    ['Thời gian trả tiền', wait(f.median_paying_seconds), 'Một nửa số khách nhanh hơn mức này'],
  ]
  return (
    <div className="space-y-8">
      <Failure error={error} />
      {f.waiting_for_admin > 0 && (
        <Notice tone="warn">{f.waiting_for_admin} đơn đang chờ quản trị xử lý tiền.</Notice>
      )}
      {/* Wider than a phone: focusable, so the keyboard can scroll it too. */}
      <section className="card overflow-x-auto" aria-label="Doanh thu" tabIndex={0}>
        <h2 className="mb-3 text-xl font-bold">Doanh thu</h2>
        <table className="w-full min-w-md">
          <thead className="text-sm text-muted">
            <tr>
              <th className="py-2 text-left font-normal">Hạng vé</th>
              <th className="py-2 text-right font-normal">Doanh thu</th>
              <th className="py-2 text-right font-normal">Đã bán</th>
              <th className="py-2 text-right font-normal">Vé mời</th>
              {gate.data && <th className="py-2 text-right font-normal">Đã vào cổng</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {r.categories.map((c) => (
              <tr key={c.category_id}>
                <th className="py-3 text-left font-medium">{c.name}</th>
                <td className={cell}>{money(c.revenue)}</td>
                <td className={cell}>{c.tickets_sold.toLocaleString('vi-VN')}</td>
                <td className={cell}>{c.invitations.toLocaleString('vi-VN')}</td>
                {gate.data && (
                  <td className={cell}>
                    {(
                      gate.data.categories.find((g) => g.category_id === c.category_id)?.checked_in ?? 0
                    ).toLocaleString('vi-VN')}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
          <tfoot className="border-t-2 border-line font-bold">
            <tr>
              <th className="py-3 text-left">Tổng</th>
              <td className={cell}>{money(r.total_revenue)}</td>
              <td className={cell}>{r.total_tickets_sold.toLocaleString('vi-VN')}</td>
              <td className={cell}>{r.total_invitations.toLocaleString('vi-VN')}</td>
              {gate.data && (
                <td className={cell}>{gate.data.checked_in.toLocaleString('vi-VN')}</td>
              )}
            </tr>
          </tfoot>
        </table>
      </section>
      <section className="card">
        <h2 className="mb-3 text-xl font-bold">Khách mua tới bước nào</h2>
        <table className="w-full">
          <tbody className="divide-y divide-line">
            {steps.map(([label, value, note]) => (
              <tr key={label}>
                <th className="py-3 text-left font-medium">
                  {label}
                  {note && <span className="block text-sm font-normal text-muted">{note}</span>}
                </th>
                <td className={`${cell} font-semibold`}>{value}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  )
}

// ---------- seats and guests ----------

const LOOK: Record<string, { label: string; style: string }> = {
  A: { label: 'Đang bán', style: 'border-2 border-good text-good enabled:hover:bg-good-wash' },
  B: { label: 'Đã khoá', style: 'bg-muted text-white' },
  I: { label: 'Khách mời', style: 'bg-brand-wash text-brand' },
  H: { label: 'Khách đang giữ', style: 'bg-warn-wash text-warn' },
  S: { label: 'Đã bán', style: 'bg-line text-muted' },
}
const MAX_AT_ONCE = 1000 // seats in one request
const STATUS = { A: 'AVAILABLE', B: 'BLOCKED', I: 'INVITED' } as const

function Seats({ event, show }: { event: Event; show: Show }) {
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
      <section>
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
            <div className="mt-5 overflow-x-auto rounded-3xl border border-line p-4">
              <div className="mx-auto w-max space-y-1.5">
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
              </div>
            </div>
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
            <p className="mr-auto" aria-live="polite">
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
        className="sticky left-0 z-[1] h-9 w-12 shrink-0 rounded-lg bg-white text-sm font-semibold text-muted hover:bg-wash"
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

function Guests(props: {
  event: Event
  show: Show
  seat: { id: string; name: string } | null
  onInvited: (seatId: string) => void
  onWithdrawn: (seatId: string) => void
}) {
  const { event, show, seat, onInvited, onWithdrawn } = props
  const client = useQueryClient()
  const path = { show_id: show.id }
  const { query, items } = usePages<Schemas['InvitationOut']>(['guests', show.id], (cursor) =>
    body(
      api.GET('/api/v1/shows/{show_id}/invitations', {
        params: { path, query: { limit: 50, cursor } },
      }),
    ),
  )
  const refresh = () => client.invalidateQueries({ queryKey: ['guests', show.id] })
  const invite = useMutation({
    mutationFn: (f: FormData) =>
      body(
        api.POST('/api/v1/shows/{show_id}/invitations', {
          params: { path },
          body: {
            seat_id: seat!.id,
            email: String(f.get('email')).trim(),
            full_name: String(f.get('full_name')).trim(),
          },
        }),
      ),
    onSuccess: (guest) => {
      onInvited(guest.seat_id)
      refresh()
    },
  })
  const resend = useMutation({
    mutationFn: (invitation_id: string) =>
      api.POST('/api/v1/shows/{show_id}/invitations/{invitation_id}/resend', {
        params: { path: { ...path, invitation_id } },
      }),
  })
  const withdraw = useMutation({
    mutationFn: (guest: Schemas['InvitationOut']) =>
      api.DELETE('/api/v1/shows/{show_id}/invitations/{invitation_id}', {
        params: { path: { ...path, invitation_id: guest.id } },
      }),
    onSuccess: (_, guest) => {
      onWithdrawn(guest.seat_id)
      refresh()
    },
  })
  const closed =
    event.status !== 'PUBLISHED'
      ? 'Mời khách được sau khi sự kiện được duyệt, vì email mời không lấy lại được.'
      : show.cancelled_at
        ? 'Suất diễn đã huỷ nên không mời thêm khách được.'
        : null
  return (
    <section>
      <h2 className="text-xl font-bold">Khách mời</h2>
      {closed ? (
        <p className="mt-2 text-muted">{closed}</p>
      ) : seat ? (
        <form
          key={seat.id}
          className="card mt-4 space-y-4"
          onSubmit={(e) => {
            e.preventDefault()
            invite.mutate(new FormData(e.currentTarget))
          }}
        >
          <p className="font-semibold">Mời khách vào {seat.name}</p>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field
              label="Họ và tên khách"
              name="full_name"
              maxLength={200}
              required
              problem={fieldError(invite.error, 'full_name')}
            />
            <Field
              label="Email khách"
              name="email"
              type="email"
              required
              hint="Vé kèm mã QR được gửi ngay tới địa chỉ này."
              problem={fieldError(invite.error, 'email')}
            />
          </div>
          <Failure error={invite.error} />
          <Submit busy={invite.isPending}>Gửi vé mời</Submit>
        </form>
      ) : (
        <p className="mt-2 text-muted">Chọn đúng một ghế đã khoá ở trên để mời khách vào ghế đó.</p>
      )}
      <div className="mt-4 space-y-3 empty:hidden">
        {invite.isSuccess && !seat && (
          <Notice tone="good">Đã gửi vé mời tới {invite.data.guest_email}.</Notice>
        )}
        <Failure error={query.error ?? resend.error ?? withdraw.error} />
      </div>
      <ul className="mt-4 divide-y divide-line">
        {items.map((g) => (
          <li key={g.id} className="flex flex-wrap items-center justify-between gap-3 py-4">
            <div>
              <p className="font-medium">{g.guest_name}</p>
              <p className="text-sm break-all text-muted">{g.guest_email}</p>
              <p className="text-sm">
                {seatName(g.seat)}, {g.category}
              </p>
            </div>
            {g.checked_in_at ? (
              <span className="text-sm text-good">
                Đã vào cổng {clock(g.checked_in_at)}, {date(g.checked_in_at)}
              </span>
            ) : (
              !show.cancelled_at && (
                <div className="flex flex-wrap items-center gap-5">
                  <button
                    type="button"
                    className="link"
                    disabled={resend.isPending}
                    onClick={() => resend.mutate(g.id)}
                  >
                    {resend.isSuccess && resend.variables === g.id ? 'Đã gửi lại' : 'Gửi lại vé'}
                  </button>
                  <ConfirmButton
                    label="Thu hồi"
                    question="Khách được báo qua email và vé hết dùng được."
                    busy={withdraw.isPending}
                    onConfirm={() => withdraw.mutate(g)}
                  />
                </div>
              )
            )}
          </li>
        ))}
      </ul>
      <More query={query} />
    </section>
  )
}

// ---------- settings ----------

function Settings({ event, show }: { event: Event; show: Show }) {
  const client = useQueryClient()
  const navigate = useNavigate()
  const editable = event.status === 'DRAFT' || event.status === 'REJECTED'
  const onSale =
    event.status === 'PUBLISHED' &&
    (!show.sale_starts_at || Date.parse(show.sale_starts_at) <= serverNow())
  const keep = useKeepShow(event.id)
  const save = useMutation({
    mutationFn: (f: FormData) => {
      const starts = String(f.get('starts_at'))
      const sale = f.get('sale_starts_at') // absent when the field is disabled
      return body(
        api.PATCH('/api/v1/shows/{show_id}', {
          params: { path: { show_id: show.id } },
          body: {
            queue_enabled: f.has('queue_enabled'),
            // Only what was changed: the server refuses to move some times, even by nothing.
            ...(starts !== toInput(show.starts_at) && { starts_at: fromInput(starts) }),
            ...(sale !== null &&
              sale !== (show.sale_starts_at ? toInput(show.sale_starts_at) : '') && {
                sale_starts_at: sale ? fromInput(String(sale)) : null,
              }),
          },
        }),
      )
    },
    onSuccess: keep,
  })
  const remove = useMutation({
    mutationFn: () =>
      api.DELETE('/api/v1/shows/{show_id}', { params: { path: { show_id: show.id } } }),
    onSuccess: async () => {
      // First away from here: without its show, this page is "not found".
      await navigate(`/organizer/events/${event.id}`, { replace: true })
      client.setQueryData<Event>(
        ['event', event.id],
        (old) => old && { ...old, shows: old.shows.filter((s) => s.id !== show.id) },
      )
    },
  })
  if (show.cancelled_at) return <p className="text-muted">Suất diễn đã huỷ không sửa được nữa.</p>
  return (
    <div className="max-w-2xl space-y-6">
      <form
        className="card space-y-4"
        onSubmit={(e) => {
          e.preventDefault()
          save.mutate(new FormData(e.currentTarget))
        }}
        onInput={() => save.isSuccess && save.reset()}
      >
        <h2 className="text-xl font-bold">Thời gian</h2>
        <Field
          label="Giờ diễn"
          name="starts_at"
          type="datetime-local"
          required
          defaultValue={toInput(show.starts_at)}
          hint="Giờ Việt Nam. Khi đã có người mua hoặc khách mời, chỉ quản trị đổi được."
          problem={fieldError(save.error, 'starts_at')}
        />
        <Field
          label="Giờ mở bán"
          name="sale_starts_at"
          type="datetime-local"
          disabled={onSale}
          defaultValue={show.sale_starts_at ? toInput(show.sale_starts_at) : ''}
          hint={onSale ? 'Đã mở bán nên không đổi được nữa.' : 'Để trống thì bán ngay khi được duyệt.'}
          problem={fieldError(save.error, 'sale_starts_at')}
        />
        <label className="flex items-center gap-3">
          <input
            type="checkbox"
            name="queue_enabled"
            defaultChecked={show.queue_enabled}
            className="size-5 accent-brand"
          />
          Bật phòng chờ
        </label>
        <Failure error={save.error} />
        {save.isSuccess && <Notice tone="good">Đã lưu.</Notice>}
        <Submit busy={save.isPending}>Lưu thời gian</Submit>
      </form>

      <Prices event={event} show={show} editable={editable} />

      {editable && (
        <section className="card space-y-3">
          <h2 className="text-xl font-bold">Xoá suất diễn</h2>
          <Failure error={remove.error} />
          <ConfirmButton
            label="Xoá suất diễn"
            question="Xoá rồi không lấy lại được."
            busy={remove.isPending}
            onConfirm={() => remove.mutate()}
          />
        </section>
      )}
    </div>
  )
}

/** Writes a show from the server's answer: a published event is read from a copy some seconds old. */
export function useKeepShow(eventId: string) {
  const client = useQueryClient()
  return (saved: Partial<Show> & { id: string }) =>
    client.setQueryData<Event>(
      ['event', eventId],
      (old) =>
        old && { ...old, shows: old.shows.map((s) => (s.id === saved.id ? { ...s, ...saved } : s)) },
    )
}

export function Prices(props: { event: Event; show: Show; editable: boolean; admin?: boolean }) {
  const { event, show, editable, admin } = props
  const client = useQueryClient()
  const keep = useKeepShow(event.id)
  const category = useMutation({
    mutationFn: ({ id, ...patch }: { id: string; name: string; price?: number }) => {
      const sent = { params: { path: { category_id: id } }, body: patch }
      return body(
        admin
          ? api.PATCH('/api/v1/admin/ticket-categories/{category_id}', sent)
          : api.PATCH('/api/v1/ticket-categories/{category_id}', sent),
      )
    },
    onSuccess: (saved) => {
      keep({ id: show.id, categories: show.categories.map((c) => (c.id === saved.id ? saved : c)) })
      client.invalidateQueries({ queryKey: ['admin-log', saved.id] })
    },
  })
  return (
    <section className="card">
      <h2 className="mb-4 text-xl font-bold">Hạng vé</h2>
      <ul className="space-y-5">
        {show.categories.map((c) => (
          <li key={c.id}>
            <form
              className="grid items-end gap-3 sm:grid-cols-[1fr_1fr_auto]"
              onSubmit={(e) => {
                e.preventDefault()
                const f = new FormData(e.currentTarget)
                category.mutate({
                  id: c.id,
                  name: String(f.get('name')).trim(),
                  ...(editable && { price: Number(f.get('price')) }),
                })
              }}
              onInput={() => category.isSuccess && category.reset()}
            >
              <Field label="Tên" name="name" maxLength={100} required defaultValue={c.name} />
              <Field
                label="Giá (đồng)"
                name="price"
                type="number"
                min={1}
                max={1e12}
                required
                disabled={!editable}
                defaultValue={c.price}
              />
              <button className="btn btn-quiet" disabled={category.isPending}>
                {category.isSuccess && category.variables.id === c.id ? 'Đã lưu' : 'Lưu'}
              </button>
            </form>
          </li>
        ))}
      </ul>
      {!editable && (
        <p className="mt-4 text-sm text-muted">Giá vé chỉ quản trị đổi được sau khi đã gửi duyệt.</p>
      )}
      {category.error && (
        <div className="mt-4">
          <Notice tone="bad">
            {category.error instanceof ApiError && category.error.code === 'VALIDATION_ERROR'
              ? 'Suất diễn này đã có hạng vé cùng tên.'
              : explain(category.error)}
          </Notice>
        </div>
      )}
    </section>
  )
}
