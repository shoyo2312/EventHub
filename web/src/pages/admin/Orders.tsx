import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useParams, useSearchParams } from 'react-router'
import { api, ApiError, body, type Schemas } from '../../api/client'
import { NotFound } from '../../components/Layout'
import { Badge, Failure, Loading, More, Notice, Tabs } from '../../components/ui'
import { dateTime, money, seatName } from '../../lib/format'
import { usePages } from '../../lib/hooks'
import { ORDER_STATUS } from '../Order'
import { Section } from '../organizer/Event'
import { History, Job, NoteAction, useChanged } from './parts'
import { PaymentLine } from './Payments'

type Order = Schemas['AdminOrderOut']
const QUEUES = { ALL: 'Tất cả', NEEDS_REVIEW: 'Cần kiểm tra', NEEDS_REFUND: 'Chờ hoàn tiền' }
type Queue = keyof typeof QUEUES

export const OrderState = ({ status }: { status: string }) => (
  <Badge tone={ORDER_STATUS[status]?.tone}>{ORDER_STATUS[status]?.label ?? status}</Badge>
)

/** An address finds a customer's orders, anything else is a payment reference. */
export const orderSearch = (q: string) => (q.includes('@') ? { email: q } : { reference: q })

export function Orders() {
  const [params, setParams] = useSearchParams()
  const q = params.get('q') ?? ''
  const wanted = params.get('status') ?? ''
  const queue = wanted in QUEUES ? (wanted as Queue) : 'ALL'
  const { query, items } = usePages<Order>(['admin-orders', q, queue], (cursor) =>
    body(
      api.GET('/api/v1/admin/orders', {
        params: {
          query: q
            ? { ...orderSearch(q), cursor }
            : { cursor, ...(queue !== 'ALL' && { status: queue }) },
        },
      }),
    ),
  )
  return (
    <>
      <title>Đơn hàng | Quản trị</title>
      <h1 className="mb-4 text-2xl font-bold">Đơn hàng</h1>
      <form
        key={q}
        role="search"
        aria-label="Tìm đơn hàng"
        className="mb-6 flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          const typed = String(new FormData(e.currentTarget).get('q')).trim()
          setParams(typed ? { q: typed } : {})
        }}
      >
        <label className="min-w-60 flex-1">
          <span className="mb-1.5 block font-medium">Mã chuyển khoản, hoặc email của khách</span>
          <input
            name="q"
            className="input"
            defaultValue={q}
            maxLength={320}
            placeholder="EVH7K2P9QX"
          />
        </label>
        <button className="btn btn-primary">Tìm</button>
        {q && (
          <button type="button" className="btn btn-quiet" onClick={() => setParams({})}>
            Bỏ tìm
          </button>
        )}
      </form>
      {!q && (
        <Tabs
          label="Việc cần xử lý"
          tabs={QUEUES}
          value={queue}
          onChange={(s) => setParams(s === 'ALL' ? {} : { status: s }, { replace: true })}
        />
      )}
      <div className="mt-6">
        {query.isPending && <Loading />}
        <Failure error={query.error} retry={query.refetch} />
        {query.data && !items.length && (
          <p className="py-10 text-center text-muted">
            {q ? 'Không tìm thấy đơn nào.' : 'Không có đơn nào cần xử lý.'}
          </p>
        )}
        <ul className="space-y-3">
          {items.map((o) => (
            <li key={o.id} className="relative rounded-2xl border border-line p-5 hover:bg-wash">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <Link
                    to={`/admin/orders/${o.id}`}
                    className="font-semibold after:absolute after:inset-0"
                  >
                    {o.payment_reference}
                  </Link>
                  <p className="mt-1 text-sm text-muted">{dateTime(o.created_at)}</p>
                </div>
                <OrderState status={o.status} />
              </div>
              <p className="mt-2 text-sm">
                Tổng {money(o.total)}, đã nhận {money(o.amount_received)}
              </p>
            </li>
          ))}
        </ul>
        <More query={query} />
      </div>
    </>
  )
}

const Row = ({ label, children }: { label: string; children: React.ReactNode }) => (
  <div className="py-2 sm:grid sm:grid-cols-[12rem_1fr] sm:gap-4">
    <dt className="text-muted">{label}</dt>
    <dd className="break-words">{children}</dd>
  </div>
)

export function OrderAdmin() {
  const { orderId = '' } = useParams()
  const order = useQuery({
    queryKey: ['admin-order', orderId],
    queryFn: () =>
      body(api.GET('/api/v1/admin/orders/{order_id}', { params: { path: { order_id: orderId } } })),
    staleTime: 0,
  })
  if (order.error instanceof ApiError && [404, 422].includes(order.error.status))
    return <NotFound />
  if (!order.data)
    return order.error ? <Failure error={order.error} retry={order.refetch} /> : <Loading />
  const o = order.data
  return (
    <div className="space-y-6">
      <title>{`${o.payment_reference} | Quản trị`}</title>
      <div>
        <Link to="/admin/orders" className="link">
          ← Đơn hàng
        </Link>
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-bold">{o.payment_reference}</h1>
          <OrderState status={o.status} />
        </div>
      </div>
      <Actions order={o} />
      <Section title="Đơn hàng">
        <dl className="divide-y divide-line">
          <Row label="Khách">
            {o.customer.full_name},{' '}
            <Link
              to={`/admin/orders?${new URLSearchParams({ q: o.customer.email })}`}
              className="link"
            >
              {o.customer.email}
            </Link>
            {o.customer.email_undeliverable && (
              <span className="block text-sm text-bad">Email gửi tới địa chỉ này bị trả lại.</span>
            )}
          </Row>
          <Row label="Suất diễn">
            {o.event_title}, {dateTime(o.starts_at)}
          </Row>
          <Row label="Tổng tiền">{money(o.total)}</Row>
          <Row label="Đã nhận">{money(o.amount_received)}</Row>
          <Row label="Đặt lúc">{dateTime(o.created_at)}</Row>
          {o.paid_at && <Row label="Trả tiền lúc">{dateTime(o.paid_at)}</Row>}
          {o.pay_by && <Row label="Hạn thanh toán">{dateTime(o.pay_by)}</Row>}
          {o.resolution_note && <Row label="Ghi chú">{o.resolution_note}</Row>}
        </dl>
      </Section>
      <Section title="Ghế và vé">
        <ul className="divide-y divide-line">
          {o.seats.map((s) => {
            const ticket = o.tickets.find((t) => seatName(t.seat) === seatName(s))
            return (
              <li
                key={seatName(s)}
                className="flex flex-wrap items-start justify-between gap-2 py-3"
              >
                <div>
                  <p className="font-medium">{seatName(s)}</p>
                  <p className="text-sm text-muted">
                    {s.category}, {money(s.price)}
                  </p>
                </div>
                <p className="text-sm text-muted">
                  {!ticket
                    ? 'Không có vé'
                    : ticket.checked_in_at
                      ? `Vào cổng ${dateTime(ticket.checked_in_at)}, ${ticket.checked_in_by ?? 'không rõ ai quét'} quét`
                      : 'Có vé, chưa dùng'}
                </p>
              </li>
            )
          })}
        </ul>
      </Section>
      <Section title="Tiền đã nhận">
        {!o.payments.length && <p className="text-muted">Chưa nhận khoản nào cho đơn này.</p>}
        <ul className="divide-y divide-line">
          {o.payments.map((p) => (
            <PaymentLine key={p.id} payment={p} />
          ))}
        </ul>
      </Section>
      <Section title="Phát hành vé và email">
        {!o.events.length && <p className="text-muted">Không còn bản ghi nào (chỉ giữ 90 ngày).</p>}
        <ul className="divide-y divide-line">
          {o.events.map((e) => (
            <Job key={e.id} job={e} />
          ))}
        </ul>
      </Section>
      <History targets={[o.id]} />
    </div>
  )
}

function Actions({ order: o }: { order: Schemas['AdminOrderDetailOut'] }) {
  const client = useQueryClient()
  const changed = useChanged('admin-order', 'admin-orders')
  const path = { params: { path: { order_id: o.id } } }
  const onSuccess = (saved: Order) => {
    client.setQueryData<Schemas['AdminOrderDetailOut']>(
      ['admin-order', o.id],
      (old) => old && { ...old, ...saved },
    )
    return changed()
  }
  const accept = useMutation({
    mutationFn: (note: string) =>
      body(api.POST('/api/v1/admin/orders/{order_id}/accept', { ...path, body: { note } })),
    onSuccess,
  })
  const refund = useMutation({
    mutationFn: (note: string) =>
      body(api.POST('/api/v1/admin/orders/{order_id}/refund', { ...path, body: { note } })),
    onSuccess,
  })
  const resolve = useMutation({
    mutationFn: (note: string) =>
      body(api.POST('/api/v1/admin/orders/{order_id}/resolve', { ...path, body: { note } })),
    onSuccess,
  })
  const cancel = useMutation({
    mutationFn: (note: string) =>
      body(api.POST('/api/v1/admin/orders/{order_id}/cancel', { ...path, body: { note } })),
    onSuccess,
  })
  const resend = useMutation({
    mutationFn: () => api.POST('/api/v1/admin/orders/{order_id}/resend-tickets', path),
    onSuccess: changed,
  })
  const review = o.status === 'NEEDS_REVIEW'
  const short = o.total - o.amount_received
  if (!review && o.status !== 'NEEDS_REFUND' && o.status !== 'PAID') return null
  return (
    <Section title="Xử lý">
      <div className="flex flex-wrap items-start gap-3">
        {review && short > 0 && (
          <NoteAction
            label="Chấp nhận đơn"
            what={`Khách chuyển thiếu ${money(short)}. Chấp nhận thì khách vẫn nhận đủ ghế và vé, nếu ghế còn trống.`}
            note="Vì sao chấp nhận"
            action={accept}
          />
        )}
        {(review || o.status === 'NEEDS_REFUND') && (
          <NoteAction
            label="Đánh dấu đã hoàn tiền"
            what={`Nút này không chuyển tiền. Hãy chuyển trả ${money(o.amount_received)} cho khách bằng ngân hàng trước. Sau khi bấm, khách nhận email báo tiền đã được gửi.`}
            note="Mã giao dịch hoàn tiền"
            certain={`Tôi đã chuyển trả ${money(o.amount_received)}.`}
            action={refund}
          />
        )}
        {review && (
          <NoteAction
            label="Đóng đơn"
            what="Đóng đơn mà không hoàn tiền và không phát vé. Khách không nhận email nào."
            note="Đã xử lý thế nào"
            action={resolve}
          />
        )}
        {o.status === 'PAID' && (
          <>
            <button
              type="button"
              className="btn btn-quiet min-h-11"
              disabled={resend.isPending || !o.tickets.length}
              onClick={() => resend.mutate()}
            >
              Gửi lại vé
            </button>
            <NoteAction
              label="Huỷ đơn"
              what={`Vé bị thu hồi, ghế bán lại ngay, và khách nhận email báo sẽ được trả ${money(o.amount_received)}. Sau đó bạn chuyển tiền rồi đánh dấu đã hoàn tiền.`}
              note="Lý do huỷ"
              certain="Tôi hiểu vé đã huỷ thì không khôi phục được."
              action={cancel}
            />
          </>
        )}
      </div>
      <div className="mt-4 empty:hidden">
        <Failure error={resend.error} />
        {resend.isSuccess && (
          <Notice tone="good">Vé sẽ được gửi lại tới {o.customer.email}.</Notice>
        )}
      </div>
    </Section>
  )
}
