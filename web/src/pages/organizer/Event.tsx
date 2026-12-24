import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { Link, useParams } from 'react-router'
import { api, ApiError, body, fieldError, type Schemas } from '../../api/client'
import { NotFound } from '../../components/Layout'
import {
  Badge,
  ConfirmButton,
  CopyButton,
  Failure,
  Field,
  Loading,
  Notice,
  Submit,
} from '../../components/ui'
import { dateTime, GENRES, money, type Genre } from '../../lib/format'
import { useEvent } from '../../lib/hooks'
import { shrink } from '../../lib/pictures'
import { inTab } from '../../lib/session'
import { EVENT_STATUS, GenreSelect } from './Events'

type Event = Schemas['EventDetail']
const MAX_PICTURE = 5 * 1024 * 1024

export const Section = ({ title, children }: { title: string; children: ReactNode }) => (
  <section className="card">
    <h2 className="mb-5 text-xl font-bold">{title}</h2>
    {children}
  </section>
)

export function EditEvent() {
  const { eventId = '' } = useParams()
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
  const e = event.data
  const status = EVENT_STATUS[e.status]
  const editable = e.status === 'DRAFT' || e.status === 'REJECTED'
  return (
    <div className="page max-w-4xl space-y-6 pt-8">
      <title>{`${e.title} | Ban tổ chức`}</title>
      <div>
        <Link to="/organizer" className="link">
          ← Sự kiện của tôi
        </Link>
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-bold">{e.title}</h1>
          <Badge tone={status?.tone}>{status?.label ?? e.status}</Badge>
        </div>
        {e.status === 'PUBLISHED' && (
          <Link to={`/events/${e.id}`} className="link mt-2 inline-block">
            Xem trang bán vé
          </Link>
        )}
      </div>
      {e.reject_reason && <Notice tone="bad">Lý do cần sửa lại: {e.reject_reason}</Notice>}
      {!editable && (
        <Notice tone={status?.tone}>
          {e.status === 'PENDING_REVIEW'
            ? 'Quản trị đang xem sự kiện này. Trong lúc chờ, nội dung và giá vé không sửa được.'
            : 'Sự kiện đã duyệt. Muốn sửa nội dung, ảnh hay giá vé, hãy liên hệ quản trị.'}
        </Notice>
      )}
      <Details event={e} editable={editable} />
      <Section title="Ảnh">
        <div className="grid gap-8 sm:grid-cols-2">
          <Picture event={e} kind="poster" editable={editable} />
          <Picture event={e} kind="seat-map" editable={editable} />
        </div>
      </Section>
      <Shows event={e} editable={editable} />
      {editable && <SendToReview event={e} />}
      <Staff eventId={e.id} />
    </div>
  )
}

const useRefresh = (eventId: string) => {
  const client = useQueryClient()
  return () => {
    client.invalidateQueries({ queryKey: ['my-events'] })
    return client.invalidateQueries({ queryKey: ['event', eventId] })
  }
}

export function Details(props: { event: Event; editable: boolean; admin?: boolean }) {
  const { event, editable, admin } = props
  const client = useQueryClient()
  // Kept while the tab is open: leaving the page, or a session that ends, would lose a long text.
  const draftKey = `eventhub.draft.${event.id}`
  const [draft, setDraft] = useState<Pick<Event, 'title' | 'genre' | 'description'> | null>(() =>
    JSON.parse(inTab.get(draftKey) ?? 'null'),
  )
  const [form, setForm] = useState(0) // changes when the fields must be filled in again
  const dropDraft = () => {
    inTab.set(draftKey, null)
    setDraft(null)
  }
  const save = useMutation({
    mutationFn: (f: FormData) => {
      const sent = {
        params: { path: { event_id: event.id } },
        body: {
          title: String(f.get('title')).trim(),
          genre: f.get('genre') as Genre,
          description: String(f.get('description')),
        },
      }
      return body(
        admin
          ? api.PATCH('/api/v1/admin/events/{event_id}', sent)
          : api.PATCH('/api/v1/events/{event_id}', sent),
      )
    },
    // From the answer: a published event is read from a copy some seconds old.
    onSuccess: (saved) => {
      dropDraft()
      client.setQueryData<Event>(['event', event.id], (old) => old && { ...old, ...saved })
      client.invalidateQueries({ queryKey: ['my-events'] })
      client.invalidateQueries({ queryKey: ['admin-log', event.id] })
    },
  })
  if (!editable)
    return (
      <Section title="Nội dung">
        <Badge>{GENRES[event.genre]}</Badge>
        <p className="mt-4 max-w-prose leading-7 break-words whitespace-pre-line">
          {event.description || 'Chưa có mô tả.'}
        </p>
      </Section>
    )
  const { title, genre, description } = draft ?? event
  return (
    <Section title="Nội dung">
      {draft && (
        <div className="mb-4">
          <Notice tone="warn">
            Đây là nội dung bạn gõ lần trước, chưa lưu.{' '}
            <button
              type="button"
              className="font-semibold underline"
              onClick={() => {
                dropDraft()
                setForm(form + 1)
              }}
            >
              Dùng bản đã lưu
            </button>
          </Notice>
        </div>
      )}
      <form
        key={form}
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault()
          save.mutate(new FormData(e.currentTarget))
        }}
        onInput={(e) => {
          inTab.set(draftKey, JSON.stringify(Object.fromEntries(new FormData(e.currentTarget))))
          if (save.isSuccess) save.reset()
        }}
      >
        <Field
          label="Tên sự kiện"
          name="title"
          maxLength={200}
          defaultValue={title}
          required
          problem={fieldError(save.error, 'title')}
        />
        <label className="block">
          <span className="mb-1.5 block font-medium">Thể loại</span>
          <GenreSelect value={genre} />
        </label>
        <label className="block">
          <span className="mb-1.5 block font-medium">Mô tả</span>
          <textarea
            name="description"
            rows={8}
            maxLength={10_000}
            defaultValue={description}
            className="input py-3 leading-7"
          />
        </label>
        <Failure error={save.error} />
        {save.isSuccess && <Notice tone="good">Đã lưu.</Notice>}
        <Submit busy={save.isPending}>Lưu nội dung</Submit>
      </form>
    </Section>
  )
}

export function Picture(props: { event: Event; kind: 'poster' | 'seat-map'; editable: boolean }) {
  const { event, kind, editable } = props
  const refresh = useRefresh(event.id)
  const upload = useMutation({
    mutationFn: async (chosen: File) => {
      // The seats' picture has small print, and people zoom in on it.
      const file = await shrink(chosen, kind === 'poster' ? 1600 : 2400)
      if (file.size > MAX_PICTURE) throw new ApiError(422, 'FILE_TOO_LARGE', '')
      const sent = {
        params: { path: { event_id: event.id } },
        body: { file: '' }, // replaced by the form below
        bodySerializer: () => {
          const form = new FormData()
          form.set('file', file, 'picture')
          return form
        },
      }
      await (kind === 'poster'
        ? api.POST('/api/v1/events/{event_id}/poster', sent)
        : api.POST('/api/v1/events/{event_id}/seat-map', sent))
    },
    onSuccess: refresh,
  })
  const url = kind === 'poster' ? event.poster_url : event.seat_map_url
  const title = kind === 'poster' ? 'Poster' : 'Sơ đồ chỗ ngồi'
  return (
    <div>
      <h3 className="font-medium">{title}</h3>
      <p className="mt-1 text-sm text-muted">
        {kind === 'poster'
          ? 'Hiện ở trang chủ và trang sự kiện. Nên là ảnh ngang 16:9.'
          : 'Ảnh sân khấu và các khu, để khách biết khu nào ở đâu.'}
      </p>
      {url ? (
        <img
          src={url}
          alt={`${title} hiện tại`}
          className={`mt-3 aspect-video w-full rounded-2xl bg-wash ${kind === 'poster' ? 'object-cover' : 'object-contain'}`}
        />
      ) : (
        <p className="mt-3 grid aspect-video w-full place-items-center rounded-2xl bg-wash text-muted">
          Chưa có ảnh
        </p>
      )}
      {editable && (
        <label className="btn btn-quiet mt-3 min-h-11 cursor-pointer has-focus-visible:outline-2 has-focus-visible:outline-brand">
          {upload.isPending ? 'Đang tải lên…' : url ? 'Đổi ảnh' : 'Chọn ảnh'}
          <input
            type="file"
            aria-label={`Chọn ảnh ${title.toLowerCase()}`}
            accept="image/jpeg,image/png,image/webp"
            className="sr-only"
            disabled={upload.isPending}
            onChange={(e) => {
              const file = e.target.files?.[0]
              if (file) upload.mutate(file)
              e.target.value = '' // the same file can be chosen again after a failure
            }}
          />
        </label>
      )}
      <div className="mt-3 empty:hidden">
        <Failure error={upload.error} />
      </div>
    </div>
  )
}

function Shows({ event, editable }: { event: Event; editable: boolean }) {
  return (
    <Section title="Suất diễn">
      {!event.shows.length && <p className="text-muted">Chưa có suất diễn nào.</p>}
      <ul className="divide-y divide-line">
        {event.shows.map((s) => (
          <li key={s.id} className="flex flex-wrap items-start justify-between gap-3 py-4 first:pt-0">
            <div>
              <p className="font-semibold">{dateTime(s.starts_at)}</p>
              <p className="text-sm text-muted">
                {s.venue.name}, {s.venue.city}
              </p>
              <p className="mt-1 text-sm">
                {s.categories.map((c) => `${c.name} ${money(c.price)}`).join(', ')}
              </p>
              {s.cancelled_at && <Badge tone="bad">Đã huỷ</Badge>}
            </div>
            <Link to={`/organizer/events/${event.id}/shows/${s.id}`} className="btn btn-quiet min-h-11">
              Quản lý
            </Link>
          </li>
        ))}
      </ul>
      {editable && (
        <Link to={`/organizer/events/${event.id}/shows/new`} className="btn btn-primary mt-4">
          Thêm suất diễn
        </Link>
      )}
    </Section>
  )
}

function SendToReview({ event }: { event: Event }) {
  const refresh = useRefresh(event.id)
  const send = useMutation({
    mutationFn: () =>
      api.POST('/api/v1/events/{event_id}/submit', { params: { path: { event_id: event.id } } }),
    onSuccess: refresh,
  })
  const missing = [
    !event.shows.length && 'suất diễn',
    !event.poster_url && 'poster',
    !event.description.trim() && 'mô tả',
  ].filter(Boolean)
  return (
    <Section title="Gửi duyệt">
      <p className="leading-7">
        Quản trị xem nội dung, giá vé và sơ đồ rồi mới mở bán. Sau khi gửi, bạn không sửa được nữa cho
        tới khi có kết quả.
      </p>
      {event.status === 'REJECTED' && (
        <p className="mt-2 leading-7">Hãy sửa và lưu lại ít nhất một chỗ trước khi gửi lần nữa.</p>
      )}
      {missing.length > 0 && <p className="mt-2 text-warn">Còn thiếu: {missing.join(', ')}.</p>}
      <div className="mt-4 space-y-3">
        <Failure error={send.error} />
        <button
          className="btn btn-primary"
          // The server only insists on a show. The rest is advice.
          disabled={!event.shows.length || event.status !== 'DRAFT' || send.isPending}
          onClick={() => send.mutate()}
        >
          {send.isPending ? 'Đang gửi…' : 'Gửi duyệt'}
        </button>
      </div>
    </Section>
  )
}

function Staff({ eventId }: { eventId: string }) {
  const client = useQueryClient()
  const path = { event_id: eventId }
  const staff = useQuery({
    queryKey: ['staff', eventId],
    queryFn: () => body(api.GET('/api/v1/events/{event_id}/staff', { params: { path } })),
  })
  const refresh = () => client.invalidateQueries({ queryKey: ['staff', eventId] })
  const add = useMutation({
    mutationFn: (email: string) =>
      api.POST('/api/v1/events/{event_id}/staff', { params: { path }, body: { email } }),
    onSuccess: refresh,
  })
  const remove = useMutation({
    mutationFn: (user_id: string) =>
      api.DELETE('/api/v1/events/{event_id}/staff/{user_id}', {
        params: { path: { ...path, user_id } },
      }),
    onSuccess: refresh,
  })
  const link = `${location.origin}/gate`
  return (
    <Section title="Nhân viên soát vé">
      <p className="leading-7">
        Họ quét vé bằng tài khoản của chính họ và không xem được doanh thu hay khách hàng. Gửi cho họ
        link này: <strong className="break-all">{link}</strong> <CopyButton text={link} label="link soát vé" />
      </p>
      <ul className="mt-4 divide-y divide-line">
        {staff.data?.map((s) => (
          <li key={s.user_id} className="flex flex-wrap items-center justify-between gap-3 py-3">
            <span className="break-all">{s.email}</span>
            <ConfirmButton
              label="Bỏ quyền"
              question="Người này sẽ không quét vé được nữa."
              busy={remove.isPending}
              onConfirm={() => remove.mutate(s.user_id)}
            />
          </li>
        ))}
      </ul>
      <form
        className="mt-4 flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          const form = e.currentTarget
          add.mutate(String(new FormData(form).get('email')).trim(), { onSuccess: () => form.reset() })
        }}
      >
        <div className="flex-1 basis-64">
          <Field
            label="Email nhân viên"
            name="email"
            type="email"
            required
            problem={
              fieldError(add.error, 'email') && 'Chưa có tài khoản nào đã xác minh email này.'
            }
          />
        </div>
        <button className="btn btn-primary" disabled={add.isPending}>
          Thêm
        </button>
      </form>
      <div className="mt-3 empty:hidden">
        <Failure
          error={staff.error ?? remove.error ?? (fieldError(add.error, 'email') ? null : add.error)}
        />
      </div>
    </Section>
  )
}
