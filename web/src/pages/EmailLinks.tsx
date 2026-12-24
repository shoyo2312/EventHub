import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router'
import { api, fieldError } from '../api/client'
import { Failure, Field, Notice, Submit } from '../components/ui'
import { linkToken } from '../lib/links'
import { setToken } from '../lib/session'
import { FormPage } from './Auth'

/** The link's token, taken out of the address bar at once so it is not shared or saved there. */
function useLinkToken() {
  const location = useLocation()
  const navigate = useNavigate()
  const [token] = useState(() => linkToken(location))
  const { pathname, search, hash } = location
  useEffect(() => {
    if (search || hash) navigate(pathname, { replace: true })
  }, [pathname, search, hash, navigate])
  return token
}

const Broken = () => (
  <Notice tone="bad">Link này thiếu mã xác nhận. Hãy mở lại đúng link trong email.</Notice>
)

export function VerifyEmail() {
  const token = useLinkToken()
  const client = useQueryClient()
  const { mutate, ...verify } = useMutation({
    mutationFn: (t: string) => api.POST('/api/v1/auth/verify-email', { body: { token: t } }),
    onSuccess: () => client.invalidateQueries({ queryKey: ['me'] }),
  })
  // Safe to send twice: an email already verified gets the same answer.
  useEffect(() => {
    if (token) mutate(token)
  }, [token, mutate])
  return (
    <FormPage title="Xác minh email">
      {!token && <Broken />}
      {verify.isPending && <Notice>Đang xác minh…</Notice>}
      {verify.isSuccess && (
        <>
          <Notice tone="good">Email đã được xác minh. Bạn mua vé được rồi.</Notice>
          <Link to="/" className="btn btn-primary mt-6 w-full">
            Xem các sự kiện
          </Link>
        </>
      )}
      <Failure error={verify.error} retry={token ? () => mutate(token) : undefined} />
      {verify.isError && (
        <p className="mt-4 text-muted">
          Link hết hạn sau 24 giờ. Đăng nhập rồi bấm “Gửi lại email” ở đầu trang để nhận link mới.
        </p>
      )}
    </FormPage>
  )
}

export function ResetPassword() {
  const token = useLinkToken()
  const reset = useMutation({
    mutationFn: (new_password: string) =>
      api.POST('/api/v1/auth/password-reset/confirm', { body: { token: token!, new_password } }),
    onSuccess: () => setToken(null), // every device was signed out, this one included
  })
  return (
    <FormPage title="Đặt lại mật khẩu">
      {!token ? (
        <Broken />
      ) : reset.isSuccess ? (
        <>
          <Notice tone="good">Đã đổi mật khẩu. Mọi thiết bị đã được đăng xuất.</Notice>
          <Link to="/login" className="btn btn-primary mt-6 w-full">
            Đăng nhập
          </Link>
        </>
      ) : (
        <form
          className="space-y-5"
          onSubmit={(e) => {
            e.preventDefault()
            reset.mutate(String(new FormData(e.currentTarget).get('password')))
          }}
        >
          <Field
            label="Mật khẩu mới"
            name="password"
            type="password"
            autoComplete="new-password"
            minLength={10}
            hint="Ít nhất 10 ký tự."
            required
            problem={fieldError(reset.error, 'new_password')}
          />
          <Failure error={reset.error} />
          <Submit busy={reset.isPending}>Đổi mật khẩu</Submit>
        </form>
      )}
    </FormPage>
  )
}

export function ChangeEmail() {
  const token = useLinkToken()
  const client = useQueryClient()
  // Waits for a click: a mail scanner that opens links must not change the address.
  const confirm = useMutation({
    mutationFn: () => api.POST('/api/v1/auth/change-email/confirm', { body: { token: token! } }),
    onSuccess: () => client.invalidateQueries({ queryKey: ['me'] }),
  })
  return (
    <FormPage title="Đổi email">
      {!token ? (
        <Broken />
      ) : confirm.isSuccess ? (
        <Notice tone="good">Đã đổi email. Từ giờ hãy đăng nhập bằng địa chỉ mới.</Notice>
      ) : (
        <div className="space-y-5">
          <p>Xác nhận dùng địa chỉ vừa nhận email này cho tài khoản của bạn.</p>
          <Failure error={confirm.error} />
          <button
            className="btn btn-primary w-full"
            disabled={confirm.isPending}
            onClick={() => confirm.mutate()}
          >
            Xác nhận đổi email
          </button>
        </div>
      )}
    </FormPage>
  )
}
