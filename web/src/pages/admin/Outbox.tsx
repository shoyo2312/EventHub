import { api, body, type Schemas } from '../../api/client'
import { Failure, Loading, More } from '../../components/ui'
import { usePages } from '../../lib/hooks'
import { Job } from './parts'

export function Outbox() {
  const { query, items } = usePages<Schemas['OutboxOut']>(['admin-outbox'], (cursor) =>
    body(api.GET('/api/v1/admin/outbox', { params: { query: { cursor } } })),
  )
  return (
    <>
      <title>Email lỗi | Quản trị</title>
      <h1 className="text-2xl font-bold">Email lỗi</h1>
      <p className="mt-2 mb-4 max-w-prose leading-7 text-muted">
        Email và lượt phát hành vé mà máy chủ đã thử 15 lần không được. Sửa nguyên nhân trước, rồi
        chạy lại.
      </p>
      {query.isPending && <Loading />}
      <Failure error={query.error} retry={query.refetch} />
      {query.data && !items.length && (
        <p className="py-10 text-center text-muted">Không có gì bị lỗi.</p>
      )}
      <ul className="divide-y divide-line">
        {items.map((j) => (
          <Job key={j.id} job={j} linked />
        ))}
      </ul>
      <More query={query} />
    </>
  )
}
