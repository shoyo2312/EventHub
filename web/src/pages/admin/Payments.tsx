import { useMutation } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router'
import { api, body, type Schemas } from '../../api/client'
import { Badge, Failure, Loading, More, Notice, Tabs, type Tone } from '../../components/ui'
import { dateTime, money } from '../../lib/format'
import { usePages } from '../../lib/hooks'
import { orderSearch, OrderState } from './Orders'
import { History, NoteAction, useChanged } from './parts'

type Payment = Schemas['AdminPaymentOut']

const OUTCOMES: Record<string, { label: string; tone: Tone }> = {
  CONFIRMED: { label: 'Khớp đơn', tone: 'good' },
  LATE_CONFIRMED: { label: 'Khớp đơn, trả muộn', tone: 'good' },
  UNDERPAID: { label: 'Chuyển thiếu', tone: 'warn' },
  AMOUNT_MISMATCH: { label: 'Chưa đủ tiền khi hết hạn', tone: 'warn' },
  NEEDS_REFUND: { label: 'Cả đơn chờ hoàn tiền', tone: 'warn' },
  UNMATCHED: { label: 'Chưa biết của đơn nào', tone: 'bad' },
  DUPLICATE_PAYMENT: { label: 'Đơn đã trả tiền rồi', tone: 'bad' },
  OVERPAID: { label: 'Chuyển thừa', tone: 'bad' },
}
const VIEWS = { flagged: 'Cần xử lý', all: 'Mọi khoản' }

export function Payments() {
  const [params, setParams] = useSearchParams()
  const view = params.get('view') === 'all' ? 'all' : 'flagged'
  const { query, items } = usePages<Payment>(['admin-payments', view], (cursor) =>
    body(
      api.GET('/api/v1/admin/payments', { params: { query: { flagged: view !== 'all', cursor } } }),
    ),
  )
  return (
    <>
      <title>Khoản chuyển lạc | Quản trị</title>
      <h1 className="text-2xl font-bold">Khoản chuyển lạc</h1>
      <p className="mt-2 mb-4 max-w-prose leading-7 text-muted">
        Tiền đã vào tài khoản nhưng hệ thống không tự xếp được: ghi sai mã, trả hai lần, hoặc chuyển
        thừa.
      </p>
      <Tabs
        label="Khoản nào"
        tabs={VIEWS}
        value={view}
        onChange={(v) => setParams(v === 'all' ? { view: v } : {}, { replace: true })}
      />
      <div className="mt-4">
        {query.isPending && <Loading />}
        <Failure error={query.error} retry={query.refetch} />
        {query.data && !items.length && (
          <p className="py-10 text-center text-muted">Không có khoản nào.</p>
        )}
        <ul className="divide-y divide-line">
          {items.map((p) => (
            <PaymentLine key={p.id} payment={p} linked />
          ))}
        </ul>
        <More query={query} />
      </div>
    </>
  )
}

/** One transfer, with what can be done about it while it is flagged. */
export function PaymentLine({ payment: p, linked }: { payment: Payment; linked?: boolean }) {
  const changed = useChanged('admin-payments', 'admin-order', 'admin-orders')
  const resolve = useMutation({
    mutationFn: (note: string) =>
      body(
        api.POST('/api/v1/admin/payments/{payment_id}/resolve', {
          params: { path: { payment_id: p.id } },
          body: { note },
        }),
      ),
    onSuccess: changed,
  })
  const open = p.refund_amount !== null && !p.resolved_at
  const outcome = OUTCOMES[p.outcome ?? '']
  return (
    <li className="space-y-3 py-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-lg font-semibold tabular-nums">{money(p.amount)}</p>
          <p className="text-sm text-muted">{dateTime(p.received_at)}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          {outcome && <Badge tone={outcome.tone}>{outcome.label}</Badge>}
          {p.resolved_at && <Badge>Đã xử lý</Badge>}
        </div>
      </div>
      <p className="text-sm break-words">
        Nội dung: <span className="font-medium">{p.transfer_content || 'trống'}</span>
        <span className="block text-muted">Mã giao dịch: {p.provider_transaction_id}</span>
      </p>
      {p.resolution_note && (
        <p className="text-sm break-words whitespace-pre-line text-muted">{p.resolution_note}</p>
      )}
      {linked && p.order_id && (
        <Link to={`/admin/orders/${p.order_id}`} className="link">
          Xem đơn hàng
        </Link>
      )}
      {open && (
        <div className="flex flex-wrap items-start gap-3">
          {p.outcome === 'UNMATCHED' && <Apply payment={p} />}
          <NoteAction
            label="Đánh dấu đã xử lý"
            what={`Nút này không chuyển tiền. Nếu phải trả lại, hãy chuyển ${money(p.refund_amount!)} cho khách bằng ngân hàng trước.`}
            note="Đã xử lý thế nào"
            action={resolve}
          />
        </div>
      )}
      <History targets={[p.id]} folded />
    </li>
  )
}

/** For a mistyped reference: find the order first, so its numbers can be compared. */
function Apply({ payment }: { payment: Payment }) {
  const changed = useChanged('admin-payments', 'admin-order', 'admin-orders')
  const find = useMutation({
    mutationFn: (q: string) =>
      body(
        api.GET('/api/v1/admin/orders', { params: { query: { ...orderSearch(q), limit: 50 } } }),
      ),
  })
  const apply = useMutation({
    mutationFn: ({ order_id, note }: { order_id: string; note: string }) =>
      body(
        api.POST('/api/v1/admin/payments/{payment_id}/apply', {
          params: { path: { payment_id: payment.id } },
          body: { order_id, note },
        }),
      ),
    onSuccess: changed,
  })
  return (
    <div className="w-full space-y-3">
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          find.mutate(String(new FormData(e.currentTarget).get('q')).trim())
        }}
      >
        <label className="min-w-56 flex-1">
          <span className="mb-1.5 block font-medium">
            Của đơn nào? Mã đúng, hoặc email của khách
          </span>
          <input name="q" className="input" required maxLength={320} />
        </label>
        <button className="btn btn-quiet" disabled={find.isPending}>
          Tìm đơn
        </button>
      </form>
      <Failure error={find.error} />
      {find.data && !find.data.items.length && <Notice>Không tìm thấy đơn nào.</Notice>}
      <ul className="space-y-3">
        {find.data?.items.map((o) => {
          const due = o.total - o.amount_received
          return (
            <li key={o.id} className="space-y-3 rounded-2xl border border-line p-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <Link to={`/admin/orders/${o.id}`} className="link">
                  {o.payment_reference}
                </Link>
                <OrderState status={o.status} />
              </div>
              <p className="text-sm">
                {dateTime(o.created_at)}. Tổng {money(o.total)}, còn thiếu {money(Math.max(due, 0))}
                .
              </p>
              {due !== payment.amount && (
                <p className="text-sm text-warn">
                  Khoản chuyển {money(payment.amount)} khác với số còn thiếu của đơn này.
                </p>
              )}
              <NoteAction
                label="Gắn vào đơn này"
                what={`${money(payment.amount)} được tính cho đơn ${o.payment_reference}, giống như khách đã ghi đúng mã. Nếu đủ tiền và ghế còn trống, khách nhận vé ngay.`}
                note="Vì sao là đơn này"
                action={{
                  mutate: (note) => apply.mutate({ order_id: o.id, note }),
                  isPending: apply.isPending,
                  error: apply.error,
                }}
              />
            </li>
          )
        })}
      </ul>
    </div>
  )
}
