import { useQuery } from '@tanstack/react-query'
import { api, body, type Schemas } from '../../api/client'
import { Failure, Loading, Notice } from '../../components/ui'
import { duration, money } from '../../lib/format'

type Show = Schemas['ShowOut']

const cell = 'py-3 text-right tabular-nums'

/** `gate`: false for admins, who may not read who came in. */
export function Sales({ show, gate: atGate = true }: { show: Show; gate?: boolean }) {
  const path = { params: { path: { show_id: show.id } } }
  const every = { refetchInterval: 60_000 }
  const revenue = useQuery({
    queryKey: ['revenue', show.id],
    queryFn: () => body(api.GET('/api/v1/shows/{show_id}/revenue', path)),
    ...every,
  })
  const funnel = useQuery({
    queryKey: ['funnel', show.id],
    queryFn: () => body(api.GET('/api/v1/shows/{show_id}/funnel', path)),
    ...every,
  })
  const gate = useQuery({
    queryKey: ['check-ins', show.id],
    queryFn: () => body(api.GET('/api/v1/shows/{show_id}/check-ins/summary', path)),
    enabled: atGate,
    ...every,
  })
  const error = revenue.error ?? funnel.error ?? gate.error
  if (!revenue.data || !funnel.data || (atGate && !gate.data))
    return error ? <Failure error={error} /> : <Loading />
  const [r, f] = [revenue.data, funnel.data]
  const share = (pct: number | null, of: string) =>
    pct == null ? '' : `${pct.toLocaleString('vi-VN')}% ${of}`
  const wait = (s: number | null) => (s == null ? 'Chưa có' : duration(s))
  const steps: [string, string, string][] = [
    ['Khách vào phòng chờ', f.queue_joined.toLocaleString('vi-VN'), 'Bị xoá một ngày sau suất diễn'],
    ['Khách đã giữ ghế', f.customers.toLocaleString('vi-VN'), ''],
    ['Lượt giữ ghế', f.holds.toLocaleString('vi-VN'), 'Một khách có thể giữ nhiều lượt'],
    ['Đơn hàng', f.checkouts.toLocaleString('vi-VN'), share(f.hold_to_checkout_pct, 'lượt giữ ghế')],
    ['Đơn đã trả tiền', f.paid.toLocaleString('vi-VN'), share(f.checkout_to_paid_pct, 'đơn hàng')],
    ['Thời gian chọn ghế', wait(f.median_choosing_seconds), 'Một nửa số khách nhanh hơn mức này'],
    ['Thời gian trả tiền', wait(f.median_paying_seconds), 'Một nửa số khách nhanh hơn mức này'],
  ]
  return (
    <div className="space-y-8">
      <Failure error={error} />
      {f.waiting_for_admin > 0 && (
        <Notice tone="warn">{f.waiting_for_admin} đơn đang chờ quản trị xử lý tiền.</Notice>
      )}
      {/* Wider than a phone: focusable, so the keyboard can scroll it too. */}
      <section className="card overflow-x-auto" aria-label="Doanh thu" tabIndex={0}>
        <h2 className="mb-3 text-xl font-bold">Doanh thu</h2>
        <table className="w-full min-w-md">
          <thead className="text-sm text-muted">
            <tr>
              <th className="py-2 text-left font-normal">Hạng vé</th>
              <th className="py-2 text-right font-normal">Doanh thu</th>
              <th className="py-2 text-right font-normal">Đã bán</th>
              <th className="py-2 text-right font-normal">Vé mời</th>
              {gate.data && <th className="py-2 text-right font-normal">Đã vào cổng</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {r.categories.map((c) => (
              <tr key={c.category_id}>
                <th className="py-3 text-left font-medium">{c.name}</th>
                <td className={cell}>{money(c.revenue)}</td>
                <td className={cell}>{c.tickets_sold.toLocaleString('vi-VN')}</td>
                <td className={cell}>{c.invitations.toLocaleString('vi-VN')}</td>
                {gate.data && (
                  <td className={cell}>
                    {(
                      gate.data.categories.find((g) => g.category_id === c.category_id)?.checked_in ?? 0
                    ).toLocaleString('vi-VN')}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
          <tfoot className="border-t-2 border-line font-bold">
            <tr>
              <th className="py-3 text-left">Tổng</th>
              <td className={cell}>{money(r.total_revenue)}</td>
              <td className={cell}>{r.total_tickets_sold.toLocaleString('vi-VN')}</td>
              <td className={cell}>{r.total_invitations.toLocaleString('vi-VN')}</td>
              {gate.data && (
                <td className={cell}>{gate.data.checked_in.toLocaleString('vi-VN')}</td>
              )}
            </tr>
          </tfoot>
        </table>
      </section>
      <section className="card">
        <h2 className="mb-3 text-xl font-bold">Khách mua tới bước nào</h2>
        <table className="w-full">
          <tbody className="divide-y divide-line">
            {steps.map(([label, value, note]) => (
              <tr key={label}>
                <th className="py-3 text-left font-medium">
                  {label}
                  {note && <span className="block text-sm font-normal text-muted">{note}</span>}
                </th>
                <td className={`${cell} font-semibold`}>{value}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  )
}
