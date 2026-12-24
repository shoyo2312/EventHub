import { useMutation } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router'
import { api, ApiError, body, fieldError, type Schemas } from '../../api/client'
import { Badge, Failure, Field, Loading, Notice, Submit, type Tone } from '../../components/ui'
import { date, GENRES, type Genre } from '../../lib/format'
import { usePages } from '../../lib/hooks'

export const EVENT_STATUS: Record<string, { label: string; tone: Tone }> = {
  DRAFT: { label: 'Bản nháp', tone: 'plain' },
  PENDING_REVIEW: { label: 'Đang chờ duyệt', tone: 'warn' },
  PUBLISHED: { label: 'Đã duyệt', tone: 'good' },
  REJECTED: { label: 'Cần sửa lại', tone: 'bad' },
}

export function MyEvents() {
  const navigate = useNavigate()
  const { query, items } = usePages<Schemas['EventOut']>(['my-events'], (cursor) =>
    body(api.GET('/api/v1/me/events', { params: { query: { cursor } } })),
  )
  const create = useMutation({
    mutationFn: (f: FormData) =>
      body(
        api.POST('/api/v1/events', {
          body: { title: String(f.get('title')).trim(), genre: f.get('genre') as Genre, description: '' },
        }),
      ),
    onSuccess: (e) => navigate(`/organizer/events/${e.id}`),
  })
  const outsider = query.error instanceof ApiError && query.error.code === 'FORBIDDEN'
  return (
    <div className="page max-w-4xl pt-10">
      <title>Ban tổ chức | EventHub</title>
      <h1 className="text-3xl font-bold">Sự kiện của tôi</h1>
      <div className="mt-8">
        {query.isPending && <Loading />}
        {outsider ? (
          <Notice tone="warn">
            Tài khoản này chưa được mở quyền ban tổ chức. Hãy liên hệ EventHub để được cấp quyền.
          </Notice>
        ) : (
          <Failure error={query.error} retry={query.refetch} />
        )}
      </div>
      {query.data && (
        <>
          <form
            className="card grid items-end gap-4 sm:grid-cols-[1fr_14rem_auto]"
            onSubmit={(e) => {
              e.preventDefault()
              create.mutate(new FormData(e.currentTarget))
            }}
          >
            <Field
              label="Tên sự kiện mới"
              name="title"
              maxLength={200}
              required
              problem={fieldError(create.error, 'title')}
            />
            <label>
              <span className="mb-1.5 block font-medium">Thể loại</span>
              <GenreSelect />
            </label>
            <Submit busy={create.isPending}>Tạo sự kiện</Submit>
            <div className="sm:col-span-3 empty:hidden">
              <Failure error={create.error} />
            </div>
          </form>
          <ul className="mt-8 space-y-3">
            {items.map((e) => (
              <li key={e.id} className="relative rounded-2xl border border-line p-5 hover:bg-wash">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <Link
                      to={`/organizer/events/${e.id}`}
                      className="font-semibold after:absolute after:inset-0"
                    >
                      {e.title}
                    </Link>
                    <p className="mt-1 text-sm text-muted">
                      {GENRES[e.genre]}, tạo {date(e.created_at)}
                    </p>
                  </div>
                  <Badge tone={EVENT_STATUS[e.status]?.tone}>
                    {EVENT_STATUS[e.status]?.label ?? e.status}
                  </Badge>
                </div>
              </li>
            ))}
          </ul>
          {!items.length && <p className="py-10 text-center text-muted">Bạn chưa có sự kiện nào.</p>}
          {query.hasNextPage && (
            <button
              className="btn btn-quiet mx-auto mt-8 flex"
              disabled={query.isFetchingNextPage}
              onClick={() => query.fetchNextPage()}
            >
              Xem thêm
            </button>
          )}
        </>
      )}
    </div>
  )
}

export const GenreSelect = ({ value }: { value?: Genre }) => (
  <select name="genre" className="input" defaultValue={value ?? 'MUSIC'}>
    {Object.entries(GENRES).map(([id, label]) => (
      <option key={id} value={id}>
        {label}
      </option>
    ))}
  </select>
)
