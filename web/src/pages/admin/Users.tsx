import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useSearchParams } from 'react-router'
import { api, ApiError, body, type Schemas } from '../../api/client'
import { Badge, ConfirmButton, Failure, Loading, Notice } from '../../components/ui'
import { useMe } from '../../lib/hooks'
import { History, ROLES, useChanged } from './parts'

type User = Schemas['UserOut']
type Role = keyof typeof ROLES

export function Users() {
  const [params, setParams] = useSearchParams()
  const email = params.get('email') ?? ''
  const users = useQuery({
    queryKey: ['admin-users', email],
    queryFn: () => body(api.GET('/api/v1/admin/users', { params: { query: { email } } })),
    enabled: !!email,
  })
  return (
    <>
      <title>Người dùng | Quản trị</title>
      <h1 className="mb-4 text-2xl font-bold">Người dùng</h1>
      <form
        key={email}
        role="search"
        aria-label="Tìm người dùng"
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          setParams({ email: String(new FormData(e.currentTarget).get('email')).trim() })
        }}
      >
        <label className="min-w-60 flex-1">
          <span className="mb-1.5 block font-medium">Email, hoặc phần đầu của email</span>
          <input name="email" className="input" defaultValue={email} required maxLength={320} />
        </label>
        <button className="btn btn-primary">Tìm</button>
      </form>
      <div className="mt-6">
        {users.isLoading && <Loading />}
        <Failure error={users.error} retry={users.refetch} />
        {users.data && !users.data.length && (
          <p className="py-10 text-center text-muted">Không có tài khoản nào.</p>
        )}
        <ul className="divide-y divide-line">
          {users.data?.map((u) => (
            <UserLine key={u.id} user={u} />
          ))}
        </ul>
        {users.data?.length === 20 && (
          <p className="mt-4 text-sm text-muted">Chỉ hiện 20 người đầu tiên. Hãy gõ thêm email.</p>
        )}
      </div>
    </>
  )
}

function UserLine({ user }: { user: User }) {
  const { data: me } = useMe()
  const client = useQueryClient()
  const changed = useChanged('admin-users')
  const [role, setRole] = useState(user.role as Role)
  const save = useMutation({
    mutationFn: () =>
      body(
        api.PATCH('/api/v1/admin/users/{user_id}', {
          params: { path: { user_id: user.id } },
          body: { role },
        }),
      ),
    onSuccess: (saved) => {
      client.setQueryData(['admin-user', saved.id], saved)
      return changed()
    },
  })
  const self = me?.id === user.id
  return (
    <li className="space-y-3 py-5">
      <div className="split">
        <div>
          <p className="font-semibold">{user.full_name}</p>
          <p className="text-sm break-all text-muted">{user.email}</p>
          <div className="mt-2 flex flex-wrap gap-2 empty:hidden">
            {!user.email_verified && <Badge tone="warn">Chưa xác minh email</Badge>}
            {user.email_undeliverable && <Badge tone="bad">Email bị trả lại</Badge>}
          </div>
        </div>
        <label>
          <span className="sr-only">Quyền của {user.email}</span>
          <select
            className="input"
            value={role}
            disabled={self || save.isPending}
            onChange={(e) => {
              save.reset()
              setRole(e.target.value as Role)
            }}
          >
            {Object.entries(ROLES).map(([id, label]) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>
        </label>
      </div>
      {self && (
        <p className="text-sm text-muted">Đây là bạn. Chỉ quản trị khác mới đổi được quyền này.</p>
      )}
      {role !== user.role && !save.isSuccess && (
        <div>
          <ConfirmButton
            key={role}
            label={`Đổi thành ${ROLES[role]}`}
            question={
              role === 'admin'
                ? 'Người này sẽ xem được mọi đơn hàng và đổi được quyền của người khác, kể cả của bạn.'
                : role === 'organizer'
                  ? 'Người này sẽ tạo được sự kiện và gửi duyệt.'
                  : 'Người này sẽ mất mọi quyền đang có.'
            }
            busy={save.isPending}
            onConfirm={() => save.mutate()}
          />
        </div>
      )}
      {save.error instanceof ApiError && save.error.code === 'INVALID_STATE' ? (
        <Notice tone="bad">Người này phải xác minh email trước khi nhận quyền này.</Notice>
      ) : (
        <Failure error={save.error} />
      )}
      {save.isSuccess && <Notice tone="good">Đã đổi quyền.</Notice>}
      <History targets={[user.id]} folded />
    </li>
  )
}
