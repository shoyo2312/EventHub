import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import { api, body, type Schemas } from '../../api/client'
import { Badge, Failure, Loading } from '../../components/ui'
import { dateTime, GENRES, money } from '../../lib/format'
import { useLanding } from '../../lib/hooks'

/** An action whose reason is kept in the log: the first press opens a form for it. */
export function NoteAction(props: {
  label: string
  /** What will happen, before it does. */
  what: string
  note?: string
  /** A box to tick first, for what cannot be taken back. */
  certain?: string
  action: { mutate: (note: string) => void; isPending: boolean; error: unknown }
}) {
  const { label, what, note = 'Ghi chú', certain, action } = props
  const [open, setOpen] = useState<boolean>()
  if (!open)
    return (
      <button
        type="button"
        autoFocus={open === false}
        className="btn btn-quiet min-h-11"
        onClick={() => setOpen(true)}
      >
        {label}
      </button>
    )
  return (
    <form
      className="w-full space-y-4 rounded-2xl bg-wash p-5"
      onSubmit={(e) => {
        e.preventDefault()
        action.mutate(String(new FormData(e.currentTarget).get('note')).trim())
      }}
    >
      <p className="max-w-prose leading-7">{what}</p>
      <label className="block">
        <span className="mb-1.5 block font-medium">{note}</span>
        <textarea
          name="note"
          rows={2}
          maxLength={1000}
          required
          autoFocus
          className="input py-3 leading-7"
        />
      </label>
      {certain && (
        <label className="flex items-start gap-3">
          <input type="checkbox" required className="mt-0.5 size-5 shrink-0 accent-brand" />
          {certain}
        </label>
      )}
      <Failure error={action.error} />
      <div className="flex flex-wrap gap-3">
        <button className="btn btn-primary min-h-11" disabled={action.isPending}>
          {action.isPending ? 'Đang xử lý…' : label}
        </button>
        <button type="button" className="btn btn-quiet min-h-11" onClick={() => setOpen(false)}>
          Thôi
        </button>
      </div>
    </form>
  )
}

/** Who an ID in the log or on an event is. */
export function UserName({ id }: { id: string }) {
  const user = useQuery({
    queryKey: ['admin-user', id],
    queryFn: () =>
      body(api.GET('/api/v1/admin/users/{user_id}', { params: { path: { user_id: id } } })),
    staleTime: 600_000,
  })
  if (!user.data) return <>{id.slice(0, 8)}</>
  return (
    <span className="break-all">
      {user.data.full_name} ({user.data.email})
    </span>
  )
}

// ---------- what admins did ----------

const ACTIONS: Record<string, string> = {
  approve_event: 'Duyệt sự kiện',
  reject_event: 'Trả lại sự kiện',
  edit_event: 'Sửa nội dung',
  edit_category: 'Sửa hạng vé',
  cancel_show: 'Huỷ suất diễn',
  reschedule_show: 'Dời suất diễn',
  create_venue: 'Tạo địa điểm',
  delete_venue: 'Xoá địa điểm',
  set_role: 'Đổi quyền',
  refund_order: 'Đánh dấu đã hoàn tiền',
  resolve_order: 'Đóng đơn',
  cancel_order: 'Huỷ đơn',
  accept_order: 'Chấp nhận đơn thiếu tiền',
  resend_tickets: 'Gửi lại vé',
  resolve_payment: 'Đóng khoản chuyển',
  apply_payment: 'Gắn khoản chuyển vào đơn',
  retry_event: 'Chạy lại',
  undo_check_in: 'Hoàn tác lượt quét',
}
export const ROLES = { customer: 'Khách', organizer: 'Ban tổ chức', admin: 'Quản trị' }

const WORDS: Record<string, string> = {
  starts_at: 'Giờ diễn',
  reason: 'Lý do',
  note: 'Ghi chú',
  title: 'Tên',
  description: 'Mô tả',
  genre: 'Thể loại',
  name: 'Tên',
  price: 'Giá',
  role: 'Quyền',
  amount: 'Số tiền',
  short: 'Còn thiếu',
  orders_to_refund: 'Đơn phải hoàn tiền',
  orders_expired: 'Đơn hết hạn',
  order_id: 'Đơn',
}
const NAMES: Record<string, string> = { ...ROLES, ...GENRES }

function line(key: string, value: unknown, when = '') {
  const text = ['price', 'amount', 'short'].includes(key)
    ? money(Number(value))
    : key === 'starts_at'
      ? dateTime(String(value))
      : ['role', 'genre'].includes(key)
        ? (NAMES[String(value)] ?? value)
        : value
  return `${WORDS[key] ?? key}${when}: ${text}`
}

/** One line per detail, and for an edit what each field was, then what it became. */
function lines({ before, after, ...rest }: Record<string, unknown>) {
  // Moving a show has one field only, and the log holds it without its name.
  const fields = (x: unknown) =>
    (typeof x === 'string' ? { starts_at: x } : (x ?? {})) as typeof rest
  const old = fields(before)
  return [
    ...Object.entries(rest).map(([key, value]) => line(key, value)),
    ...Object.entries(fields(after)).flatMap(([key, value]) => [
      line(key, old[key], ' trước'),
      line(key, value, ' sau'),
    ]),
  ]
}

/** ponytail: the newest 50 per target, enough for one order or event; page through if it is not. */
export function History({ targets, folded }: { targets: string[]; folded?: boolean }) {
  const [open, setOpen] = useState(!folded)
  const section = useLanding<HTMLElement>(open)
  const logs = useQueries({
    queries: targets.map((target_id) => ({
      queryKey: ['admin-log', target_id],
      queryFn: () =>
        body(api.GET('/api/v1/admin/actions', { params: { query: { target_id, limit: 50 } } })),
      enabled: open,
      staleTime: 0,
    })),
  })
  if (!open)
    return (
      <button type="button" className="link" onClick={() => setOpen(true)}>
        Nhật ký
      </button>
    )
  const actions = logs
    .flatMap((l) => l.data?.items ?? [])
    .sort((a, b) => b.created_at.localeCompare(a.created_at))
  return (
    <section ref={section} className={folded ? 'mt-4 w-full' : 'card'}>
      <h2 className={`mb-3 font-bold ${folded ? '' : 'text-xl'}`}>Nhật ký quản trị</h2>
      <Failure error={logs.find((l) => l.error)?.error} />
      {logs.some((l) => l.isPending) && <Loading />}
      {logs.every((l) => l.data) && !actions.length && (
        <p className="text-muted">Chưa quản trị nào làm gì ở đây.</p>
      )}
      <ul className="divide-y divide-line">
        {actions.map((a) => (
          <li key={a.id} className="py-3">
            <p className="font-medium">{ACTIONS[a.action] ?? a.action}</p>
            <p className="text-sm text-muted">
              {dateTime(a.created_at)}, <UserName id={a.admin_id} />
            </p>
            {lines(a.details).map((text) => (
              <p key={text} className="mt-1 line-clamp-4 text-sm break-words whitespace-pre-line">
                {text}
              </p>
            ))}
          </li>
        ))}
      </ul>
    </section>
  )
}

/** After an action: its line in the log, and whatever list it changes. */
export function useChanged(...keys: string[]) {
  const client = useQueryClient()
  return () =>
    Promise.all(['admin-log', ...keys].map((key) => client.invalidateQueries({ queryKey: [key] })))
}

// ---------- work the server does by itself ----------

const EVENTS: Record<string, string> = {
  OrderPaid: 'Phát hành vé',
  TicketsIssued: 'Email gửi vé',
  InvitationIssued: 'Email vé mời',
  InvitationCancelled: 'Email thu hồi vé mời',
  ShowChanged: 'Email báo dời suất diễn',
  ShowCancelled: 'Email báo huỷ suất diễn cho khách mời',
  MoneyToReturn: 'Email báo sẽ hoàn tiền',
  OrderRefunded: 'Email báo đã hoàn tiền',
  PasswordResetRequested: 'Email đặt lại mật khẩu',
  EmailVerificationRequested: 'Email xác minh tài khoản',
  EmailChangeRequested: 'Email xác nhận địa chỉ mới',
  EmailChanged: 'Email báo đã đổi địa chỉ',
  PasswordChanged: 'Email báo đã đổi mật khẩu',
}
const OF_ORDERS = ['OrderPaid', 'TicketsIssued', 'MoneyToReturn', 'OrderRefunded']

export function Job({ job, linked }: { job: Schemas['OutboxOut']; linked?: boolean }) {
  const retry = useMutation({
    mutationFn: () =>
      api.POST('/api/v1/admin/outbox/{event_id}/retry', { params: { path: { event_id: job.id } } }),
    onSuccess: useChanged('admin-outbox', 'admin-order'),
  })
  return (
    <li className="py-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="font-medium">{EVENTS[job.event_type] ?? job.event_type}</p>
          <p className="text-sm text-muted">{dateTime(job.created_at)}</p>
        </div>
        {job.failed_at ? (
          <Badge tone="bad">Đã bỏ cuộc sau {job.attempts} lần</Badge>
        ) : job.processed_at ? (
          <Badge tone="good">Xong</Badge>
        ) : (
          <Badge tone="warn">
            {job.attempts ? `Đang thử lại, lần ${job.attempts}` : 'Đang chờ'}
          </Badge>
        )}
      </div>
      {job.last_error && !job.processed_at && (
        <p className="mt-2 rounded-xl bg-wash p-3 font-mono text-sm break-words">
          {job.last_error}
        </p>
      )}
      <div className="mt-2 flex flex-wrap gap-x-5 gap-y-2 empty:hidden">
        {job.failed_at && (
          <button className="link" disabled={retry.isPending} onClick={() => retry.mutate()}>
            {retry.isPending ? 'Đang xử lý…' : 'Chạy lại'}
          </button>
        )}
        {linked && OF_ORDERS.includes(job.event_type) && (
          <Link to={`/admin/orders/${job.aggregate_id}`} className="link">
            Xem đơn hàng
          </Link>
        )}
      </div>
      <Failure error={retry.error} />
    </li>
  )
}
