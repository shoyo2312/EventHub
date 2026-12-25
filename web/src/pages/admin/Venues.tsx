import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, ApiError, body } from '../../api/client'
import { ConfirmButton, Failure, Field, Loading, Notice, Submit } from '../../components/ui'
import { venueSections, type RowGroup } from '../../lib/venues'

export function Venues() {
  const client = useQueryClient()
  const [adding, setAdding] = useState<boolean>()
  const venues = useQuery({ queryKey: ['venues'], queryFn: () => body(api.GET('/api/v1/venues')) })
  const refresh = () => client.invalidateQueries({ queryKey: ['venues'] })
  const remove = useMutation({
    mutationFn: (venue_id: string) =>
      api.DELETE('/api/v1/admin/venues/{venue_id}', { params: { path: { venue_id } } }),
    onSuccess: refresh,
  })
  return (
    <>
      <title>Địa điểm | Quản trị</title>
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-bold">Địa điểm</h1>
        {!adding && (
          <button
            type="button"
            autoFocus={adding === false}
            className="btn btn-primary min-h-11"
            onClick={() => setAdding(true)}
          >
            Thêm địa điểm
          </button>
        )}
      </div>
      {adding && (
        <NewVenue
          onDone={() => {
            setAdding(false)
            refresh()
          }}
          onClose={() => setAdding(false)}
        />
      )}
      {venues.isPending && <Loading />}
      <Failure error={venues.error} retry={venues.refetch} />
      <ul className="divide-y divide-line">
        {venues.data?.map((v) => (
          <li key={v.id} className="space-y-2 py-5">
            <p className="font-semibold">{v.name}</p>
            <p className="text-sm text-muted">
              {v.address}, {v.city}
            </p>
            <p className="text-sm">
              {v.total_seats.toLocaleString('vi-VN')} ghế:{' '}
              {v.sections
                .map((s) => `khu ${s.section} ${s.seats.toLocaleString('vi-VN')}`)
                .join(', ')}
            </p>
            <ConfirmButton
              label="Xoá"
              question="Xoá địa điểm này cùng sơ đồ ghế?"
              busy={remove.isPending}
              onConfirm={() => remove.mutate(v.id)}
            />
            {remove.variables !== v.id ? null : remove.error instanceof ApiError &&
              remove.error.code === 'INVALID_STATE' ? (
              <Notice tone="bad">Địa điểm này đang có suất diễn, nên không xoá được.</Notice>
            ) : (
              <Failure error={remove.error} />
            )}
          </li>
        ))}
      </ul>
    </>
  )
}

function NewVenue({ onDone, onClose }: { onDone: () => void; onClose: () => void }) {
  const [groups, setGroups] = useState<RowGroup[]>([
    { section: 'A', from: '1', to: '10', seats: '20' },
  ])
  const { sections, total, problem } = venueSections(groups)
  const set = (i: number, patch: Partial<RowGroup>) =>
    setGroups(groups.map((g, n) => (n === i ? { ...g, ...patch } : g)))
  const create = useMutation({
    mutationFn: (f: FormData) =>
      body(
        api.POST('/api/v1/admin/venues', {
          body: {
            name: String(f.get('name')).trim(),
            address: String(f.get('address')).trim(),
            city: String(f.get('city')).trim(),
            sections,
          },
        }),
      ),
    onSuccess: onDone,
  })
  return (
    <form
      className="card mb-8 space-y-5"
      onSubmit={(e) => {
        e.preventDefault()
        create.mutate(new FormData(e.currentTarget))
      }}
    >
      <h2 className="text-xl font-bold">Địa điểm mới</h2>
      <Field label="Tên" name="name" autoFocus required maxLength={200} />
      <div className="grid gap-5 sm:grid-cols-[1fr_14rem]">
        <Field label="Địa chỉ" name="address" required maxLength={500} />
        <Field label="Thành phố" name="city" required maxLength={100} />
      </div>
      <fieldset className="space-y-4">
        <legend className="mb-1 font-bold">Sơ đồ ghế</legend>
        <p className="text-sm leading-6 text-muted">
          Mỗi dòng là các hàng có cùng số ghế. Khu có hàng dài ngắn khác nhau thì thêm nhiều dòng
          cùng tên khu. Hàng đánh số (1 đến 10) hoặc đánh chữ (A đến F).
        </p>
        {groups.map((g, i) => (
          <div
            key={i}
            role="group"
            aria-label={`Nhóm hàng ${i + 1}`}
            className="grid grid-cols-2 items-end gap-3 sm:grid-cols-[1fr_1fr_1fr_1fr_auto]"
          >
            <Field
              label="Khu"
              value={g.section}
              required
              maxLength={20}
              onChange={(e) => set(i, { section: e.target.value })}
            />
            <Field
              label="Từ hàng"
              value={g.from}
              required
              maxLength={20}
              onChange={(e) => set(i, { from: e.target.value })}
            />
            <Field
              label="Đến hàng"
              value={g.to}
              maxLength={20}
              onChange={(e) => set(i, { to: e.target.value })}
            />
            <Field
              label="Ghế mỗi hàng"
              type="number"
              min={1}
              max={500}
              required
              value={g.seats}
              onChange={(e) => set(i, { seats: e.target.value })}
            />
            <button
              type="button"
              className="btn btn-quiet"
              disabled={groups.length === 1}
              onClick={() => setGroups(groups.filter((_, n) => n !== i))}
            >
              Bỏ
            </button>
          </div>
        ))}
        <button
          type="button"
          className="btn btn-quiet min-h-11"
          onClick={() => setGroups([...groups, { ...groups.at(-1)!, from: '', to: '' }])}
        >
          Thêm nhóm hàng
        </button>
      </fieldset>
      <p role="status" className={problem ? 'text-warn' : 'font-medium'}>
        {problem ?? `${sections.length} khu, ${total.toLocaleString('vi-VN')} ghế.`}
      </p>
      <p className="text-sm text-muted">Tạo xong không sửa được. Nhập sai thì xoá rồi tạo lại.</p>
      <Failure error={create.error} />
      <div className="flex flex-wrap gap-3">
        <div className="min-w-48 flex-1">
          <Submit busy={create.isPending} disabled={create.isPending || !!problem}>
            Tạo địa điểm
          </Submit>
        </div>
        <button type="button" className="btn btn-quiet" onClick={onClose}>
          Thôi
        </button>
      </div>
    </form>
  )
}
