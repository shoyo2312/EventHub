import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { api, body, fieldError, type Schemas } from '../../api/client'
import { Failure, Field, Loading, Notice, Submit } from '../../components/ui'
import { fromInput, money } from '../../lib/format'
import { pricedSections, type Category } from '../../lib/shows'

export function NewShow() {
  const { eventId = '' } = useParams()
  const navigate = useNavigate()
  const client = useQueryClient()
  const venues = useQuery({ queryKey: ['venues'], queryFn: () => body(api.GET('/api/v1/venues')) })
  const [venueId, setVenueId] = useState('')
  const [categories, setCategories] = useState<Category[]>([{ name: '', price: '' }])
  /** Section name to the index of its category. Not listed: the first one. */
  const [chosen, setChosen] = useState<Record<string, number>>({})

  const create = useMutation({
    mutationFn: (show: Schemas['ShowIn']) =>
      body(
        api.POST('/api/v1/events/{event_id}/shows', {
          params: { path: { event_id: eventId } },
          body: show,
        }),
      ),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['event', eventId] })
      navigate(`/organizer/events/${eventId}`)
    },
  })

  if (!venues.data)
    return venues.error ? (
      <div className="page py-16">
        <Failure error={venues.error} retry={venues.refetch} />
      </div>
    ) : (
      <Loading />
    )
  const venue = venues.data.find((v) => v.id === venueId)
  const change = (i: number, patch: Partial<Category>) =>
    setCategories(categories.map((c, at) => (at === i ? { ...c, ...patch } : c)))
  const priced = pricedSections(categories, venue?.sections.map((s) => s.section) ?? [], chosen)

  return (
    <div className="page max-w-3xl pt-8">
      <title>Thêm suất diễn | Ban tổ chức</title>
      <Link to={`/organizer/events/${eventId}`} className="link">
        ← Về sự kiện
      </Link>
      <h1 className="mt-4 mb-8 text-2xl font-bold">Thêm suất diễn</h1>
      <form
        className="space-y-8"
        onSubmit={(e) => {
          e.preventDefault()
          if (priced.problem) return
          const f = new FormData(e.currentTarget)
          const sale = String(f.get('sale_starts_at'))
          create.mutate({
            venue_id: venueId,
            starts_at: fromInput(String(f.get('starts_at'))),
            sale_starts_at: sale ? fromInput(sale) : null,
            queue_enabled: f.has('queue_enabled'),
            categories: priced.categories,
          })
        }}
      >
        <div className="card space-y-4">
          <label className="block">
            <span className="mb-1.5 block font-medium">Địa điểm</span>
            <select
              className="input"
              required
              value={venueId}
              onChange={(e) => {
                setVenueId(e.target.value)
                setChosen({})
              }}
            >
              <option value="">Chọn địa điểm</option>
              {venues.data.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.name}, {v.city} ({v.total_seats.toLocaleString('vi-VN')} ghế)
                </option>
              ))}
            </select>
            <span className="mt-1.5 block text-sm text-muted">
              Không có địa điểm bạn cần thì liên hệ quản trị để thêm.
            </span>
          </label>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field
              label="Giờ diễn"
              name="starts_at"
              type="datetime-local"
              required
              hint="Giờ Việt Nam."
              problem={fieldError(create.error, 'starts_at')}
            />
            <Field
              label="Giờ mở bán"
              name="sale_starts_at"
              type="datetime-local"
              hint="Để trống thì bán ngay khi được duyệt."
              problem={fieldError(create.error, 'sale_starts_at')}
            />
          </div>
          <label className="flex items-start gap-3">
            <input type="checkbox" name="queue_enabled" defaultChecked className="mt-1 size-5 shrink-0 accent-brand" />
            <span>
              Bật phòng chờ
              <span className="block text-sm text-muted">
                Nên bật: lúc đông người, khách vào lần lượt thay vì tranh ghế cùng lúc.
              </span>
            </span>
          </label>
        </div>

        <fieldset className="card space-y-4">
          <legend className="float-left mb-4 w-full text-xl font-bold">Hạng vé</legend>
          {categories.map((c, i) => (
            <div key={i} className="clear-both grid items-start gap-3 sm:grid-cols-[1fr_1fr_auto]">
              <Field
                label={`Tên hạng ${i + 1}`}
                value={c.name}
                maxLength={100}
                required
                placeholder="VIP"
                onChange={(e) => change(i, { name: e.target.value })}
              />
              <Field
                label={`Giá hạng ${i + 1} (đồng)`}
                value={c.price}
                type="number"
                inputMode="numeric"
                min={1}
                max={1e12}
                step={1}
                required
                hint={Number(c.price) > 0 ? money(Number(c.price)) : undefined}
                onChange={(e) => change(i, { price: e.target.value })}
              />
              {categories.length > 1 && (
                <button
                  type="button"
                  className="btn btn-quiet sm:mt-7.5"
                  aria-label={`Bỏ hạng ${i + 1}`}
                  onClick={() => {
                    setCategories(categories.filter((_, at) => at !== i))
                    // Sections of the removed category go back to the first one.
                    setChosen(
                      Object.fromEntries(
                        Object.entries(chosen)
                          .filter(([, at]) => at !== i)
                          .map(([s, at]) => [s, at > i ? at - 1 : at]),
                      ),
                    )
                  }}
                >
                  Bỏ
                </button>
              )}
            </div>
          ))}
          {categories.length < 20 && (
            <button
              type="button"
              className="btn btn-quiet"
              onClick={() => setCategories([...categories, { name: '', price: '' }])}
            >
              Thêm hạng vé
            </button>
          )}
        </fieldset>

        {venue && (
          <fieldset className="card">
            <legend className="float-left mb-4 w-full text-xl font-bold">Khu nào thuộc hạng nào</legend>
            <ul className="clear-both grid gap-3 sm:grid-cols-2">
              {venue.sections.map((s) => (
                <li key={s.section}>
                  <label className="flex items-center gap-3">
                    <span className="flex-1">
                      Khu {s.section}
                      <span className="block text-sm text-muted">{s.seats} ghế</span>
                    </span>
                    <select
                      className="input w-44"
                      value={chosen[s.section] ?? 0}
                      onChange={(e) => setChosen({ ...chosen, [s.section]: Number(e.target.value) })}
                    >
                      {categories.map((c, i) => (
                        <option key={i} value={i}>
                          {c.name || `Hạng ${i + 1}`}
                        </option>
                      ))}
                    </select>
                  </label>
                </li>
              ))}
            </ul>
          </fieldset>
        )}

        <div className="space-y-3">
          {venue && priced.problem && <Notice tone="warn">{priced.problem}</Notice>}
          <Failure error={create.error} />
          <Submit busy={create.isPending} disabled={create.isPending || !!priced.problem}>
            Thêm suất diễn
          </Submit>
        </div>
      </form>
    </div>
  )
}
