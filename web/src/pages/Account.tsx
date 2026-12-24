import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { FormEvent, ReactNode } from 'react'
import { api, body, fieldError } from '../api/client'
import { Failure, Field, Loading, Notice, Submit } from '../components/ui'
import { useMe, useSignOut } from '../lib/hooks'
import { setToken } from '../lib/session'

const Section = ({ title, children }: { title: string; children: ReactNode }) => (
  <section className="card">
    <h2 className="mb-5 text-xl font-bold">{title}</h2>
    {children}
  </section>
)

const read = (e: FormEvent<HTMLFormElement>) => {
  e.preventDefault()
  return Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>
}

export function Account() {
  const me = useMe()
  const client = useQueryClient()
  const rename = useMutation({
    mutationFn: (f: Record<string, string>) =>
      body(api.PATCH('/api/v1/me', { body: { full_name: f.full_name!.trim() } })),
    onSuccess: () => client.invalidateQueries({ queryKey: ['me'] }),
  })
  const changeEmail = useMutation({
    mutationFn: (f: Record<string, string>) =>
      api.POST('/api/v1/me/email', {
        body: { email: f.email!.trim(), current_password: f.current_password! },
      }),
  })
  const changePassword = useMutation({
    mutationFn: (f: Record<string, string>) =>
      body(
        api.POST('/api/v1/me/password', {
          body: { current_password: f.current_password!, new_password: f.new_password! },
        }),
      ),
    // The old token stopped working just now, on this device too.
    onSuccess: ({ access_token }) => setToken(access_token),
  })
  const logOutAll = useMutation({
    mutationFn: () => api.POST('/api/v1/auth/logout-all'),
    onSuccess: useSignOut(),
  })

  if (!me.data)
    return me.error ? (
      <div className="page py-16">
        <Failure error={me.error} retry={me.refetch} />
      </div>
    ) : (
      <Loading />
    )
  return (
    <div className="page max-w-2xl space-y-6 pt-10">
      <title>Tài khoản | EventHub</title>
      <h1 className="text-3xl font-bold">Tài khoản</h1>

      <Section title="Họ và tên">
        <form
          className="space-y-4"
          onSubmit={(e) => rename.mutate(read(e))}
          onInput={() => rename.isSuccess && rename.reset()}
        >
          <Field
            label="Họ và tên"
            name="full_name"
            autoComplete="name"
            maxLength={200}
            defaultValue={me.data.full_name}
            required
            problem={fieldError(rename.error, 'full_name')}
          />
          <Failure error={rename.error} />
          {rename.isSuccess && <Notice tone="good">Đã lưu.</Notice>}
          <Submit busy={rename.isPending}>Lưu</Submit>
        </form>
      </Section>

      <Section title="Email">
        <p className="mb-4">
          Đang dùng <strong>{me.data.email}</strong>
          {!me.data.email_verified && ' (chưa xác minh)'}
        </p>
        {changeEmail.isSuccess ? (
          <Notice tone="good">
            Đã gửi link tới {changeEmail.variables.email}. Email chỉ đổi sau khi bạn mở link đó.
          </Notice>
        ) : (
          <form className="space-y-4" onSubmit={(e) => changeEmail.mutate(read(e))}>
            <Field
              label="Email mới"
              name="email"
              type="email"
              autoComplete="email"
              required
              problem={fieldError(changeEmail.error, 'email')}
            />
            <Field
              label="Mật khẩu hiện tại"
              name="current_password"
              type="password"
              autoComplete="current-password"
              required
            />
            <Failure error={changeEmail.error} />
            <Submit busy={changeEmail.isPending}>Đổi email</Submit>
          </form>
        )}
      </Section>

      <Section title="Mật khẩu">
        {changePassword.isSuccess ? (
          <Notice tone="good">Đã đổi mật khẩu. Các thiết bị khác đã được đăng xuất.</Notice>
        ) : (
          <form className="space-y-4" onSubmit={(e) => changePassword.mutate(read(e))}>
            <Field
              label="Mật khẩu hiện tại"
              name="current_password"
              type="password"
              autoComplete="current-password"
              required
            />
            <Field
              label="Mật khẩu mới"
              name="new_password"
              type="password"
              autoComplete="new-password"
              minLength={10}
              hint="Ít nhất 10 ký tự."
              required
              problem={fieldError(changePassword.error, 'new_password')}
            />
            <Failure error={changePassword.error} />
            <Submit busy={changePassword.isPending}>Đổi mật khẩu</Submit>
          </form>
        )}
      </Section>

      <Section title="Đăng xuất mọi thiết bị">
        <p className="mb-4 text-muted">Dùng khi bạn mất điện thoại hoặc quên đăng xuất ở máy lạ.</p>
        <Failure error={logOutAll.error} />
        <button
          className="btn btn-quiet"
          disabled={logOutAll.isPending}
          onClick={() => logOutAll.mutate()}
        >
          Đăng xuất mọi thiết bị
        </button>
      </Section>
    </div>
  )
}
