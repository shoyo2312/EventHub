import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router'
import { api, ApiError, body, fieldError, type Schemas } from '../../api/client'
import { NotFound } from '../../components/Layout'
import {
  Badge,
  ConfirmButton,
  Failure,
  Field,
  Loading,
  More,
  Notice,
  Tabs,
} from '../../components/ui'
import { serverNow } from '../../lib/clock'
import { date, dateTime, fromInput, GENRES, money, toInput } from '../../lib/format'
import { useEvent, usePages } from '../../lib/hooks'
import { Details, Picture, Section } from '../organizer/Event'
import { EVENT_STATUS } from '../organizer/Events'
import { Sales } from '../organizer/Sales'
import { Prices, useKeepShow } from '../organizer/Settings'
import { History, NoteAction, useChanged, UserName } from './parts'

type Event = Schemas['EventDetail']
type Show = Schemas['ShowOut']
const STATUSES = {
  PENDING_REVIEW: 'Chờ duyệt',
  PUBLISHED: 'Đã duyệt',
  REJECTED: 'Đã trả lại',
  DRAFT: 'Bản nháp',
}
type Status = keyof typeof STATUSES

export function Events() {
  const [params, setParams] = useSearchParams()
  const wanted = params.get('status') ?? ''
  const status = wanted in STATUSES ? (wanted as Status) : 'PENDING_REVIEW'
  const { query, items } = usePages<Schemas['EventOut']>(['admin-events', status], (cursor) =>
    body(api.GET('/api/v1/admin/events', { params: { query: { status, cursor } } })),
  )
  return (
    <>
      <title>Sự kiện | Quản trị</title>
      <h1 className="mb-4 text-2xl font-bold">Sự kiện</h1>
      <Tabs
        label="Trạng thái"
        tabs={STATUSES}
        value={status}
        onChange={(s) => setParams({ status: s }, { replace: true })}
      />
      <div className="mt-6">
        {query.isPending && <Loading />}
        <Failure error={query.error} retry={query.refetch} />
        {query.data && !items.length && (
          <p className="py-10 text-center text-muted">
            {status === 'PENDING_REVIEW'
              ? 'Không có sự kiện nào chờ duyệt.'
              : 'Chưa có sự kiện nào.'}
          </p>
        )}
        <ul className="space-y-3">
          {items.map((e) => (
            <li key={e.id} className="relative rounded-2xl border border-line p-5 hover:bg-wash">
              <Link
                to={`/admin/events/${e.id}`}
                className="font-semibold after:absolute after:inset-0"
              >
                {e.title}
              </Link>
              <p className="mt-1 text-sm text-muted">
                {GENRES[e.genre]}, tạo {date(e.created_at)}
              </p>
            </li>
          ))}
        </ul>
        <More query={query} />
        {status === 'PUBLISHED' && (
          <p className="mt-6 text-sm text-muted">
            Cũ nhất ở trên. Tìm nhanh: gõ tên ở ô tìm kiếm phía trên, mở sự kiện, rồi bấm “Quản trị
            sự kiện này”.
          </p>
        )}
      </div>
    </>
  )
}

/** The event of this address, or what to show instead. */
function useEventPage() {
  const { eventId = '' } = useParams()
  const event = useEvent(eventId, 'no-store')
  if (event.data) return { event: event.data }
  if (event.error instanceof ApiError && [404, 422].includes(event.error.status))
    return { instead: <NotFound /> }
  return {
    instead: event.error ? <Failure error={event.error} retry={event.refetch} /> : <Loading />,
  }
}

export function EventReview() {
  const { event, instead } = useEventPage()
  const [editing, setEditing] = useState(false)
  if (!event) return instead
  const status = EVENT_STATUS[event.status]
  const theirs = event.status === 'DRAFT' || event.status === 'REJECTED'
  return (
    <div className="space-y-6">
      <title>{`${event.title} | Quản trị`}</title>
      <div>
        <Link to="/admin/events" className="link">
          ← Sự kiện
        </Link>
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-bold">{event.title}</h1>
          <Badge tone={status?.tone}>{status?.label ?? event.status}</Badge>
        </div>
        <p className="mt-2 text-muted">
          Ban tổ chức: <UserName id={event.organizer_id} />
        </p>
        {event.status === 'PUBLISHED' && (
          <Link to={`/events/${event.id}`} className="link mt-2 inline-block">
            Xem trang bán vé
          </Link>
        )}
      </div>
      {event.reject_reason && <Notice tone="bad">Lý do đã trả lại: {event.reject_reason}</Notice>}
      {event.status === 'PENDING_REVIEW' && <Review event={event} />}
      <Details key={`${editing}`} event={event} editable={editing} admin />
      {theirs ? (
        <p className="text-sm text-muted">
          Ban tổ chức đang sửa sự kiện này, nên quản trị chưa sửa được.
        </p>
      ) : (
        <button
          type="button"
          className="btn btn-quiet min-h-11"
          onClick={() => setEditing(!editing)}
        >
          {editing ? 'Xong' : 'Sửa nội dung'}
        </button>
      )}
      <Section title="Ảnh">
        <div className="grid gap-8 sm:grid-cols-2">
          <Picture event={event} kind="poster" editable={false} />
          <Picture event={event} kind="seat-map" editable={false} />
        </div>
      </Section>
      <Section title="Suất diễn">
        {!event.shows.length && <p className="text-muted">Chưa có suất diễn nào.</p>}
        <ul className="divide-y divide-line">
          {event.shows.map((s) => (
            <li
              key={s.id}
              className="flex flex-wrap items-start justify-between gap-3 py-4 first:pt-0"
            >
              <div className="space-y-1">
                <p className="font-semibold">{dateTime(s.starts_at)}</p>
                <p className="text-sm text-muted">
                  {s.venue.name}, {s.venue.address}, {s.venue.city}
                </p>
                <p className="text-sm">
                  {s.categories.map((c) => `${c.name} ${money(c.price)}`).join(', ')}
                </p>
                <p className="text-sm text-muted">
                  {s.sale_starts_at ? `Mở bán ${dateTime(s.sale_starts_at)}` : 'Bán ngay khi duyệt'}
                  , {s.queue_enabled ? 'có phòng chờ' : 'không có phòng chờ'}
                </p>
                {s.cancelled_at && <Badge tone="bad">Đã huỷ</Badge>}
              </div>
              <Link
                to={`/admin/events/${event.id}/shows/${s.id}`}
                className="btn btn-quiet min-h-11"
              >
                Quản lý
              </Link>
            </li>
          ))}
        </ul>
      </Section>
      <History targets={[event.id]} />
    </div>
  )
}

function Review({ event }: { event: Event }) {
  const client = useQueryClient()
  const changed = useChanged('admin-events')
  const path = { params: { path: { event_id: event.id } } }
  const onSuccess = (saved: Schemas['EventOut']) => {
    client.setQueryData<Event>(['event', event.id], (old) => old && { ...old, ...saved })
    return changed()
  }
  const approve = useMutation({
    mutationFn: () => body(api.POST('/api/v1/admin/events/{event_id}/approve', path)),
    onSuccess,
  })
  const reject = useMutation({
    mutationFn: (reason: string) =>
      body(api.POST('/api/v1/admin/events/{event_id}/reject', { ...path, body: { reason } })),
    onSuccess,
  })
  const over = event.shows.every((s) => Date.parse(s.starts_at) <= serverNow())
  const missing = [
    !event.poster_url && 'poster',
    !event.description.trim() && 'mô tả',
    !event.seat_map_url && 'sơ đồ chỗ ngồi',
  ].filter(Boolean)
  return (
    <Section title="Duyệt">
      <p className="max-w-prose leading-7">
        Hãy xem nội dung, ảnh, giờ diễn và giá vé bên dưới. Sau khi duyệt, ban tổ chức không tự sửa
        được giá và nội dung.
      </p>
      {missing.length > 0 && <p className="mt-2 text-warn">Chưa có {missing.join(', ')}.</p>}
      {over && <p className="mt-2 text-bad">Mọi suất diễn đã qua giờ, nên không duyệt được nữa.</p>}
      <div className="mt-4 space-y-4">
        <Failure error={approve.error} />
        <div className="flex flex-wrap items-center gap-4">
          {!over && (
            <ConfirmButton
              main
              label="Duyệt sự kiện"
              question="Sự kiện sẽ hiện công khai và bán vé theo giờ mở bán."
              busy={approve.isPending}
              onConfirm={() => approve.mutate()}
            />
          )}
          <NoteAction
            label="Trả lại để sửa"
            what="Ban tổ chức đọc được lý do này, sửa rồi gửi duyệt lại."
            note="Cần sửa gì"
            action={reject}
          />
        </div>
      </div>
    </Section>
  )
}

export function ShowAdmin() {
  const { showId } = useParams()
  const { event, instead } = useEventPage()
  if (!event) return instead
  const show = event.shows.find((s) => s.id === showId)
  if (!show) return <NotFound />
  const live = !show.cancelled_at
  return (
    <div className="space-y-8">
      <title>{`${event.title}, ${dateTime(show.starts_at)} | Quản trị`}</title>
      <div>
        <Link to={`/admin/events/${event.id}`} className="link">
          ← {event.title}
        </Link>
        <h1 className="mt-4 text-2xl font-bold">{dateTime(show.starts_at)}</h1>
        <p className="mt-1 text-muted">
          {show.venue.name}, {show.venue.address}, {show.venue.city}
        </p>
      </div>
      {!live && <Notice tone="bad">Suất diễn này đã bị huỷ.</Notice>}
      <Sales show={show} gate={false} />
      {live && (
        <>
          <Prices event={event} show={show} editable admin />
          <p className="-mt-6 text-sm text-muted">
            Đơn đã đặt giữ nguyên giá cũ. Khách đang giữ ghế trả giá mới khi thanh toán.
          </p>
          <Reschedule event={event} show={show} />
          <Cancel event={event} show={show} />
        </>
      )}
      <History targets={[show.id, ...show.categories.map((c) => c.id)]} />
    </div>
  )
}

function Reschedule({ event, show }: { event: Event; show: Show }) {
  const keep = useKeepShow(event.id)
  const changed = useChanged()
  const [time, setTime] = useState(toInput(show.starts_at))
  const move = useMutation({
    mutationFn: () =>
      body(
        api.PATCH('/api/v1/admin/shows/{show_id}', {
          params: { path: { show_id: show.id } },
          body: { starts_at: fromInput(time) },
        }),
      ),
    onSuccess: (saved) => {
      keep(saved)
      return changed()
    },
  })
  const same = !time || time === toInput(show.starts_at)
  return (
    <Section title="Dời suất diễn">
      <div className="max-w-md space-y-4">
        <Field
          label="Giờ diễn mới"
          type="datetime-local"
          value={time}
          onChange={(e) => {
            setTime(e.target.value)
            move.reset()
          }}
          hint="Giờ Việt Nam. Vé cũ vẫn dùng được cho giờ mới."
          problem={fieldError(move.error, 'starts_at') ?? fieldError(move.error, 'sale_starts_at')}
        />
        <Failure error={move.error} />
        {move.isSuccess && (
          <Notice tone="good">Đã dời. Khách và khách mời nhận email báo giờ mới.</Notice>
        )}
        {!same && (
          <ConfirmButton
            key={time}
            label="Dời suất diễn"
            question={`Dời sang ${dateTime(fromInput(time))} và gửi email cho mọi người có vé?`}
            busy={move.isPending}
            onConfirm={() => move.mutate()}
          />
        )}
      </div>
    </Section>
  )
}

function Cancel({ event, show }: { event: Event; show: Show }) {
  const client = useQueryClient()
  const keep = useKeepShow(event.id)
  const changed = useChanged('admin-orders')
  const cancel = useMutation({
    mutationFn: (reason: string) =>
      body(
        api.POST('/api/v1/admin/shows/{show_id}/cancel', {
          params: { path: { show_id: show.id } },
          body: { reason },
        }),
      ),
    onSuccess: (out) => {
      keep({ id: show.id, cancelled_at: out.cancelled_at })
      client.invalidateQueries({ queryKey: ['revenue', show.id] })
      client.invalidateQueries({ queryKey: ['funnel', show.id] })
      return changed()
    },
  })
  return (
    <Section title="Huỷ suất diễn">
      <NoteAction
        label="Huỷ suất diễn"
        what="Ngừng bán ngay. Mọi đơn đã trả tiền chuyển sang chờ hoàn tiền, khách và khách mời nhận email. Bạn phải tự chuyển trả tiền cho từng đơn, rồi đánh dấu ở trang Đơn hàng."
        note="Lý do huỷ"
        certain="Tôi hiểu suất diễn đã huỷ thì không mở lại được."
        action={cancel}
      />
    </Section>
  )
}
