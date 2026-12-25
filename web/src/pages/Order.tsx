import { useMutation, useQuery } from '@tanstack/react-query'
import { QRCodeCanvas } from 'qrcode.react'
import { useRef, useState } from 'react'
import { Link, useParams } from 'react-router'
import { api, ApiError, body, type Schemas } from '../api/client'
import { NotFound } from '../components/Layout'
import { TicketCard } from '../components/Ticket'
import { Badge, CopyButton, Countdown, Failure, Loading, Notice, type Tone } from '../components/ui'
import { dateTime, money } from '../lib/format'
import { useNow } from '../lib/hooks'

type Order = Schemas['OrderOut']

export const ORDER_STATUS: Record<string, { label: string; tone: Tone; note?: string }> = {
  PENDING: { label: 'Chờ thanh toán', tone: 'warn' },
  PAID: { label: 'Đã thanh toán', tone: 'good' },
  EXPIRED: {
    label: 'Đã hết hạn',
    tone: 'plain',
    note: 'Đơn đã đóng và ghế đã được trả lại. Nếu bạn vừa chuyển tiền, hãy đợi vài phút: đơn vẫn được xác nhận khi ghế còn trống, nếu không bạn sẽ nhận email về việc hoàn tiền.',
  },
  NEEDS_REVIEW: {
    label: 'Đang kiểm tra',
    tone: 'warn',
    note: 'Số tiền nhận được chưa khớp với đơn. Chúng tôi đang kiểm tra và sẽ báo qua email.',
  },
  NEEDS_REFUND: {
    label: 'Chờ hoàn tiền',
    tone: 'warn',
    note: 'Chúng tôi sẽ hoàn tiền cho đơn này. Hãy trả lời email đã gửi kèm số tài khoản nhận tiền.',
  },
  REFUNDED: { label: 'Đã hoàn tiền', tone: 'plain' },
  RESOLVED: { label: 'Đã xử lý', tone: 'plain' },
}

export function OrderPage() {
  const { orderId = '' } = useParams()
  const path = { params: { path: { order_id: orderId } } }
  const order = useQuery({
    queryKey: ['order', orderId],
    queryFn: () => body(api.GET('/api/v1/orders/{order_id}', path)),
    refetchInterval: ({ state: { data } }) => {
      // Until the money arrives, then until the worker has made the tickets.
      if (data?.status === 'PENDING' || (data?.status === 'PAID' && !data.tickets.length)) return 3000
      return data?.status === 'EXPIRED' && 10_000 // money on its way still counts
    },
    staleTime: 0,
  })
  const cancel = useMutation({
    mutationFn: () => api.POST('/api/v1/orders/{order_id}/cancel', path),
    onSettled: () => order.refetch(),
  })
  const resend = useMutation({
    mutationFn: () => api.POST('/api/v1/orders/{order_id}/resend-tickets', path),
  })

  if (order.error instanceof ApiError && [404, 422].includes(order.error.status)) return <NotFound />
  if (!order.data)
    return order.error ? (
      <div className="page py-16">
        <Failure error={order.error} retry={order.refetch} />
      </div>
    ) : (
      <Loading />
    )
  const o = order.data
  const status = ORDER_STATUS[o.status] ?? { label: o.status, tone: 'plain' as const }

  return (
    <div className="page max-w-3xl pt-10">
      <title>{`${status.label}: ${o.event_title} | EventHub`}</title>
      <div aria-live="polite">
        <Badge tone={status.tone}>{status.label}</Badge>
      </div>
      <h1 className="mt-3 text-2xl font-bold">
        <Link to={`/events/${o.event_id}?show=${o.show_id}`} className="hover:underline">
          {o.event_title}
        </Link>
      </h1>
      <p className="mt-1 text-muted">
        {dateTime(o.starts_at)}, {o.venue_name}
      </p>
      <div className="mt-6 space-y-5">
        {order.error && <Notice tone="warn">Mất kết nối, đang thử lại…</Notice>}
        {o.cancelled_at && <Notice tone="bad">Suất diễn này đã bị huỷ.</Notice>}
        {status.note && <Notice tone={status.tone}>{status.note}</Notice>}
        {o.status === 'EXPIRED' && !o.cancelled_at && (
          <Link to={`/events/${o.event_id}/buy/${o.show_id}`} className="btn btn-primary">
            Chọn ghế khác
          </Link>
        )}

        {o.payment && (
          <Payment
            payment={o.payment}
            received={o.amount_received}
            cancel={
              <CancelOrder
                busy={cancel.isPending}
                error={cancel.error}
                partlyPaid={o.amount_received > 0}
                onConfirm={() => cancel.mutate()}
              />
            }
          />
        )}

        {o.status === 'PAID' && !o.tickets.length && (
          <Notice tone="good">Đã nhận tiền. Vé đang được tạo, chỉ mất vài giây.</Notice>
        )}
        {o.tickets.length > 0 && (
          <>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="text-xl font-bold">Vé của bạn</h2>
              {o.status === 'PAID' && (
                <button
                  className="btn btn-quiet min-h-11"
                  disabled={resend.isPending || resend.isSuccess}
                  onClick={() => resend.mutate()}
                >
                  {resend.isSuccess ? 'Đã gửi lại email' : 'Gửi lại vé qua email'}
                </button>
              )}
            </div>
            <Failure error={resend.error} />
            <ul className="grid gap-4 sm:grid-cols-2">
              {o.tickets.map((t) => (
                <li key={t.id}>
                  <TicketCard ticket={t} cancelled={!!o.cancelled_at} />
                </li>
              ))}
            </ul>
          </>
        )}

        <dl className="card grid grid-cols-2 gap-y-2">
          <dt className="text-muted">Tổng tiền</dt>
          <dd className="text-right font-semibold tabular-nums">{money(o.total)}</dd>
          <dt className="text-muted">Đã nhận</dt>
          <dd className="text-right font-semibold tabular-nums">{money(o.amount_received)}</dd>
          {o.paid_at && (
            <>
              <dt className="text-muted">Thanh toán lúc</dt>
              <dd className="text-right">{dateTime(o.paid_at)}</dd>
            </>
          )}
        </dl>
      </div>
    </div>
  )
}

function Payment(props: {
  payment: NonNullable<Order['payment']>
  received: number
  cancel: React.ReactNode
}) {
  const { payment: p, received, cancel } = props
  const canvas = useRef<HTMLCanvasElement>(null)
  // The first deadline this page saw. The server moves its own a few times, two minutes each, in
  // case money is on its way: that is for people who have paid, not a new chance to pay.
  const [deadline] = useState(p.expires_at)
  if (Date.parse(deadline) <= useNow())
    return (
      <section className="space-y-4" aria-label="Thanh toán">
        <Notice tone="warn">
          Đã hết thời gian thanh toán. Nếu bạn đã chuyển khoản, hãy đợi vài phút để tiền tới. Nếu chưa,
          xin đừng chuyển nữa: hãy huỷ đơn rồi đặt lại.
        </Notice>
        {cancel}
      </section>
    )
  const rows = [
    ['Ngân hàng', p.bank_name, null],
    ['Chủ tài khoản', p.account_name, null],
    ['Số tài khoản', p.account_number, p.account_number],
    ['Số tiền', money(p.amount), String(p.amount)],
    ['Nội dung', p.transfer_content, p.transfer_content],
  ] as const
  return (
    <section className="card" aria-label="Thanh toán">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-xl font-bold">Chuyển khoản để nhận vé</h2>
        <p>
          Còn <Countdown until={deadline} />
        </p>
      </div>
      {received > 0 && (
        <div className="mt-4">
          <Notice tone="warn">
            Đã nhận {money(received)}. Hãy chuyển nốt <strong>{money(p.amount)}</strong> với cùng nội
            dung.
          </Notice>
        </div>
      )}
      <div className="mt-6 grid items-center gap-8 md:grid-cols-[auto_1fr]">
        {p.qr_content && (
          <div className="mx-auto text-center">
            <QRCodeCanvas
              ref={canvas}
              value={p.qr_content}
              size={480}
              marginSize={4}
              style={{ width: 240, height: 240 }}
              className="rounded-2xl border border-line"
              role="img"
              aria-label="Mã VietQR để chuyển khoản"
            />
            {/* On a phone the QR cannot be scanned from its own screen, only opened from a file. */}
            <button
              type="button"
              className="link mt-3"
              onClick={() => savePicture(canvas.current!, `eventhub-${p.reference}.png`)}
            >
              Lưu ảnh QR
            </button>
            <p className="mx-auto mt-2 hidden max-w-60 text-sm leading-6 text-muted pointer-coarse:block">
              Trả tiền trên chính điện thoại này: lưu ảnh hoặc chụp màn hình, rồi mở ảnh đó ở mục quét
              QR của app ngân hàng.
            </p>
          </div>
        )}
        <dl className="divide-y divide-line">
          {rows.map(([label, value, copy]) => (
            <div key={label} className="relative py-2.5 pr-24">
              <dt className="text-sm text-muted">{label}</dt>
              <dd className="font-semibold break-words">
                {value}
                {copy && (
                  <span className="absolute top-1/2 right-0 -translate-y-1/2">
                    <CopyButton text={copy} label={label.toLowerCase()} />
                  </span>
                )}
              </dd>
            </div>
          ))}
        </dl>
      </div>
      <p className="mt-6 text-sm leading-6 text-muted">
        Giữ đúng số tiền và nội dung chuyển khoản. Trang tự cập nhật khi tiền tới, thường trong vài giây.
        Nếu đóng trang, đơn vẫn nằm ở mục Đơn hàng.
      </p>
      <div className="mt-5">{cancel}</div>
    </section>
  )
}

/** Bank apps on an iPhone look for a QR among the photos, where a downloaded file does not go. */
function savePicture(canvas: HTMLCanvasElement, name: string) {
  const url = canvas.toDataURL('image/png')
  if (/iPhone/.test(navigator.userAgent)) {
    // Not `toBlob`: Safari shares only while it still knows about the press.
    const bytes = Uint8Array.from(atob(url.split(',')[1]!), (c) => c.charCodeAt(0))
    const files = [new File([bytes], name, { type: 'image/png' })]
    if (navigator.canShare?.({ files }))
      return void navigator.share({ files }).catch(() => {}) // closed without a choice
  }
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
}

function CancelOrder(props: {
  busy: boolean
  error: unknown
  partlyPaid: boolean
  onConfirm: () => void
}) {
  const [asking, setAsking] = useState<boolean>()
  if (!asking)
    return (
      <button
        type="button"
        autoFocus={asking === false}
        className="link"
        onClick={() => setAsking(true)}
      >
        Huỷ đơn và chọn ghế khác
      </button>
    )
  return (
    <div className="space-y-3">
      <Notice tone="warn">
        Huỷ đơn thì ghế được trả lại ngay và người khác mua được. Nếu bạn đã chuyển tiền, đừng huỷ.
        {props.partlyPaid && ' Phần tiền đã nhận sẽ được hoàn lại sau khi kiểm tra.'}
      </Notice>
      <Failure error={props.error} />
      <div className="flex flex-wrap gap-3">
        <button type="button" className="btn btn-primary" disabled={props.busy} onClick={props.onConfirm}>
          {props.busy ? 'Đang huỷ…' : 'Huỷ đơn'}
        </button>
        <button type="button" autoFocus className="btn btn-quiet" onClick={() => setAsking(false)}>
          Giữ đơn
        </button>
      </div>
    </div>
  )
}
