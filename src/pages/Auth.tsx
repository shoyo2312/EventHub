import { useMutation, useQuery } from '@tanstack/react-query'
import { useState, type FormEvent, type ReactNode } from 'react'
import { Link, Navigate, useNavigate, useSearchParams } from 'react-router'
import { api, ApiError, body, fieldError } from '../api/client'
import { Turnstile } from '../components/Turnstile'
import { Failure, Field, Notice, Submit } from '../components/ui'
import { siteConfig } from '../lib/hooks'
import { safeNext } from '../lib/links'
import { setToken, useToken } from '../lib/session'

export const FormPage = ({ title, children }: { title: string; children: ReactNode }) => (
  <div className="page max-w-md pt-14">
    <title>{`${title} | EventHub`}</title>
    <h1 className="mb-8 text-3xl font-bold">{title}</h1>
    {children}
  </div>
)

const fields = (e: FormEvent<HTMLFormElement>) => {
  e.preventDefault()
  return Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>
}

const logIn = async (username: string, password: string) => {
  const { access_token } = await body(
    api.POST('/api/v1/auth/token', {
      body: { username, password, scope: '' },
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, // JSON otherwise
      bodySerializer: (b) => new URLSearchParams(b as Record<string, string>),
    }),
  )
  setToken(access_token)
}

export function Login() {
  const [params] = useSearchParams()
  const token = useToken()
  const next = safeNext(params.get('next'))
  const login = useMutation({
    mutationFn: (f: Record<string, string>) => logIn(f.email!.trim(), f.password!),
  })
  // Also what moves on after signing in here, or in another tab.
  if (token) return <Navigate to={next} replace />
  return (
    <FormPage title="Đăng nhập">
      <form className="space-y-5" onSubmit={(e) => login.mutate(fields(e))}>
        <Field label="Email" name="email" type="email" autoComplete="email" required />
        <Field
          label="Mật khẩu"
          name="password"
          type="password"
          autoComplete="current-password"
          required
        />
        <Failure error={login.error} />
        <Submit busy={login.isPending}>Đăng nhập</Submit>
      </form>
      <p className="mt-6 flex flex-wrap justify-between gap-3">
        <Link to={`/register?${new URLSearchParams({ next })}`} className="link">
          Tạo tài khoản
        </Link>
        <Link to="/forgot-password" className="link">
          Quên mật khẩu?
        </Link>
      </p>
    </FormPage>
  )
}

/** A CAPTCHA token works once, so every attempt that reached the server needs a new widget. */
function useCaptcha(action: 'register' | 'password-reset') {
  const [token, setCaptcha] = useState('')
  const [attempt, setAttempt] = useState(0)
  const config = useQuery(siteConfig)
  const siteKey = config.data?.turnstile_site_key
  return {
    token,
    missing: !config.data || (!!siteKey && !token),
    renew: () => {
      setCaptcha('')
      setAttempt((n) => n + 1)
    },
    widget: siteKey ? (
      <Turnstile key={attempt} siteKey={siteKey} action={action} onToken={setCaptcha} />
    ) : (
      <Failure error={config.error} retry={config.refetch} />
    ),
  }
}

export function Register() {
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const captcha = useCaptcha('register')
  const { data: config } = useQuery(siteConfig)
  const next = safeNext(params.get('next'))
  const register = useMutation({
    mutationFn: async (f: Record<string, string>) => {
      const email = f.email!.trim()
      await api.POST('/api/v1/auth/register', {
        params: { header: { 'captcha-token': captcha.token } },
        body: {
          email,
          password: f.password!,
          full_name: f.full_name!.trim(),
          terms_version: config!.terms_version,
        },
      })
      // The account exists now: if signing in fails, the login page is the way on, not this form.
      await logIn(email, f.password!).catch(() => {})
    },
    onSuccess: () => navigate(`/login?${new URLSearchParams({ next })}`, { replace: true }),
    onError: captcha.renew,
  })
  const { error } = register
  const problem = (name: string) => fieldError(error, name)
  const taken = error instanceof ApiError && error.code === 'EMAIL_TAKEN'
  return (
    <FormPage title="Tạo tài khoản">
      <form className="space-y-5" onSubmit={(e) => register.mutate(fields(e))}>
        <Field
          label="Họ và tên"
          name="full_name"
          autoComplete="name"
          maxLength={200}
          required
          problem={problem('full_name')}
        />
        <Field
          label="Email"
          name="email"
          type="email"
          autoComplete="email"
          hint="Vé được gửi tới email này."
          required
          problem={problem('email')}
        />
        <Field
          label="Mật khẩu"
          name="password"
          type="password"
          autoComplete="new-password"
          minLength={10}
          hint="Ít nhất 10 ký tự."
          required
          problem={problem('password')}
        />
        <label className="flex items-start gap-3">
          <input type="checkbox" required className="mt-1 size-5 shrink-0 accent-brand" />
          <span>
            Tôi đồng ý với{' '}
            <Link to="/terms" target="_blank" className="link">
              điều khoản sử dụng
            </Link>{' '}
            và{' '}
            <Link to="/privacy" target="_blank" className="link">
              chính sách dữ liệu
            </Link>
            .
          </span>
        </label>
        {captcha.widget}
        {problem('terms_version') ? (
          <Notice tone="bad">{problem('terms_version')}</Notice>
        ) : (
          <Failure error={error} />
        )}
        {taken && (
          <Link to={`/login?${new URLSearchParams({ next })}`} className="link block">
            Đăng nhập bằng email này
          </Link>
        )}
        <Submit busy={register.isPending} disabled={register.isPending || captcha.missing}>
          Tạo tài khoản
        </Submit>
      </form>
      <p className="mt-6">
        Đã có tài khoản?{' '}
        <Link to={`/login?${new URLSearchParams({ next })}`} className="link">
          Đăng nhập
        </Link>
      </p>
    </FormPage>
  )
}

export function ForgotPassword() {
  const captcha = useCaptcha('password-reset')
  const request = useMutation({
    mutationFn: (f: Record<string, string>) =>
      api.POST('/api/v1/auth/password-reset/request', {
        params: { header: { 'captcha-token': captcha.token } },
        body: { email: f.email!.trim() },
      }),
    onError: captcha.renew,
  })
  return (
    <FormPage title="Quên mật khẩu">
      {request.isSuccess ? (
        <Notice tone="good">
          Nếu email này có tài khoản, link đặt lại mật khẩu đang được gửi tới. Link dùng được trong 30
          phút.
        </Notice>
      ) : (
        <form className="space-y-5" onSubmit={(e) => request.mutate(fields(e))}>
          <Field label="Email" name="email" type="email" autoComplete="email" required />
          {captcha.widget}
          <Failure error={request.error} />
          <Submit busy={request.isPending} disabled={request.isPending || captcha.missing}>
            Gửi link đặt lại mật khẩu
          </Submit>
        </form>
      )}
    </FormPage>
  )
}
