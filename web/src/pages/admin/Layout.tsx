import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { NavLink, Outlet } from 'react-router'
import { api, ApiError, body } from '../../api/client'
import { Failure, Loading, Notice } from '../../components/ui'
import { useMe } from '../../lib/hooks'

const PAGES = {
  '/admin/events': 'Sự kiện',
  '/admin/orders': 'Đơn hàng',
  '/admin/payments': 'Khoản chuyển lạc',
  '/admin/venues': 'Địa điểm',
  '/admin/users': 'Người dùng',
  '/admin/outbox': 'Email lỗi',
}

const Stop = ({ children }: { children: ReactNode }) => (
  <div className="page max-w-2xl py-16">
    <title>Quản trị | EventHub</title>
    {children}
  </div>
)

export function AdminLayout() {
  const me = useMe()
  const isAdmin = me.data?.role === 'admin'
  const door = useQuery({
    queryKey: ['admin-door'],
    queryFn: () => body(api.GET('/api/v1/admin/events', { params: { query: { limit: 1 } } })),
    enabled: isAdmin,
    staleTime: Infinity,
  })
  if (me.data && !isAdmin)
    return (
      <Stop>
        <Notice tone="warn">Trang này chỉ dành cho quản trị EventHub.</Notice>
      </Stop>
    )
  // On the customers' host name nginx hides the whole admin API.
  if (door.error instanceof ApiError && door.error.status === 404)
    return (
      <Stop>
        <Notice tone="warn">
          Để an toàn, trang quản trị chỉ mở được ở địa chỉ riêng của quản trị (tên miền bắt đầu bằng
          “admin”).
        </Notice>
      </Stop>
    )
  // With the answers at hand, a lost connection must not take away a page someone is writing on.
  if (!me.data || !door.data) {
    const error = me.error ?? door.error
    return error ? (
      <Stop>
        <Failure error={error} retry={() => (me.error ? me : door).refetch()} />
      </Stop>
    ) : (
      <Loading />
    )
  }
  return (
    <div className="page max-w-5xl pt-6">
      <nav aria-label="Quản trị" className="flex flex-wrap gap-x-1 border-b border-line">
        {Object.entries(PAGES).map(([to, label]) => (
          <NavLink
            key={to}
            to={to}
            className="flex min-h-12 shrink-0 items-center border-b-2 border-transparent px-3 text-muted hover:text-ink aria-[current]:border-brand aria-[current]:font-semibold aria-[current]:text-ink"
          >
            {label}
          </NavLink>
        ))}
      </nav>
      <div className="pt-8">
        <Outlet />
      </div>
    </div>
  )
}
