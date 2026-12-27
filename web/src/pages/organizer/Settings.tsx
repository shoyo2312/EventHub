import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { useNavigate } from 'react-router'
import { api, ApiError, body, explain, fieldError, type Schemas } from '../../api/client'
import { ConfirmButton, Failure, Field, Notice, Submit } from '../../components/ui'
import { serverNow } from '../../lib/clock'
import { fromInput, toInput } from '../../lib/format'
import { useRefresh } from './Event'

type Event = Schemas['EventDetail']
type Show = Schemas['ShowOut']

export function Settings({ event, show }: { event: Event; show: Show }) {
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
    onSuccess: () => {
      removed.current = true
      return navigate(`/organizer/events/${event.id}`, { replace: true })
    },
  })
  // Only once this page is gone: without its show it is "not found", which a slow phone would show
  // until the next page is ready.
  const removed = useRef(false)
  const refresh = useRefresh(event.id)
  useEffect(
    () => () => {
      if (!removed.current) return
      client.setQueryData<Event>(
        ['event', event.id],
        (old) => old && { ...old, shows: old.shows.filter((s) => s.id !== show.id) },
      )
      refresh() // a rejected event is a draft again
    },
    [client, event.id, show.id],
  )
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
  const refresh = useRefresh(eventId)
  return (saved: Partial<Show> & { id: string }) => {
    const event = client.setQueryData<Event>(
      ['event', eventId],
      (old) =>
        old && { ...old, shows: old.shows.map((s) => (s.id === saved.id ? { ...s, ...saved } : s)) },
    )
    if (event?.status === 'REJECTED') refresh() // corrected, so a draft again
  }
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
