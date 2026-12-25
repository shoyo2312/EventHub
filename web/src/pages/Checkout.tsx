import { useMutation, useQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import { api, ApiError, body, retry } from '../api/client'
import { Countdown, Failure, Loading } from '../components/ui'
import { money, seatName } from '../lib/format'

export function Checkout(props: {
  holdId: string
  leave: (id: null, why?: string) => void
  onOrder: (id: string) => void
  recheck: () => void
}) {
  const { holdId, leave, onOrder, recheck } = props
  const path = { params: { path: { hold_id: holdId } } }
  const hold = useQuery({
    queryKey: ['hold', holdId],
    queryFn: () => body(api.GET('/api/v1/holds/{hold_id}', path)),
    staleTime: 0,
  })
  const order = useMutation({
    mutationFn: () =>
      body(
        api.POST('/api/v1/orders', {
          // One hold makes one order, so its ID is the key: a retry, a reload or a second tab
          // all get the same order back.
          params: { header: { 'idempotency-key': holdId } },
          body: { hold_id: holdId },
        }),
      ),
    retry,
    onSuccess: (o) => onOrder(o.id),
    onError: (error) => {
      if (!(error instanceof ApiError)) return
      if (error.code === 'ORDER_ALREADY_EXISTS') onOrder(error.details.order_id!)
      if (error.code === 'HOLD_EXPIRED' || error.code === 'HOLD_NOT_ACTIVE') hold.refetch()
      if (error.code === 'SHOW_CANCELLED' || error.code === 'INVALID_STATE') recheck()
    },
  })
  const release = useMutation({
    mutationFn: () => api.DELETE('/api/v1/holds/{hold_id}', path),
    onSuccess: () => leave(null),
    onError: () => hold.refetch(),
  })

  const status = hold.data?.status
  const missing = hold.error instanceof ApiError && [404, 422].includes(hold.error.status)
  const { mutate: checkOut, isIdle } = order
  useEffect(() => {
    // Checked out before, in another tab or before a reload: the same key finds that order.
    if ((status === 'PAYING' || status === 'CONFIRMED') && isIdle) checkOut()
    if (status === 'EXPIRED') leave(null, 'Đã hết thời gian giữ ghế. Vui lòng chọn lại.')
    if (status === 'RELEASED' || missing) leave(null)
  }, [status, missing, isIdle, checkOut, leave])

  if (!hold.data && hold.error && !missing) return <Failure error={hold.error} retry={hold.refetch} />
  if (!hold.data || (status !== 'HELD' && !order.error)) return <Loading />
  return (
    <div className="card max-w-xl">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-xl font-bold">Ghế đang giữ cho bạn</h2>
        <p>
          Còn <Countdown until={hold.data.expires_at} onEnd={hold.refetch} />
        </p>
      </div>
      <ul className="mt-5 divide-y divide-line">
        {hold.data.seats.map((s) => (
          <li key={s.seat_id} className="flex justify-between gap-4 py-3">
            <span>
              {seatName(s)}
              <span className="block text-sm text-muted">{s.category}</span>
            </span>
            <span className="font-medium tabular-nums">{money(s.price)}</span>
          </li>
        ))}
      </ul>
      <p className="flex justify-between border-t border-line pt-4 text-lg font-bold">
        <span>Tổng cộng</span>
        <span className="tabular-nums">{money(hold.data.estimated_total)}</span>
      </p>
      <p className="mt-4 text-sm leading-6 text-muted">
        Sau khi bấm thanh toán, bạn có 5 phút để chuyển khoản bằng mã QR.
      </p>
      <div className="mt-5 space-y-3">
        <Failure error={order.error ?? release.error} />
        <button
          className="btn btn-primary w-full"
          disabled={order.isPending || release.isPending}
          onClick={() => order.mutate()}
        >
          {order.isPending ? 'Đang tạo đơn…' : 'Thanh toán'}
        </button>
        <button
          className="btn btn-quiet w-full"
          disabled={order.isPending || release.isPending}
          onClick={() => release.mutate()}
        >
          Bỏ giữ và chọn ghế khác
        </button>
      </div>
    </div>
  )
}
