import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import {
  Link,
  Navigate,
  NavLink,
  Outlet,
  ScrollRestoration,
  useLocation,
  useNavigate,
  useRouteError,
  useSearchParams,
} from 'react-router'
import { api, body, explain } from '../api/client'
import { signOut, siteConfig, useLanding, useMe } from '../lib/hooks'
import { isPartMissing, reload, reloadIn } from '../lib/outdated'
import { report } from '../lib/report'
import { useToken } from '../lib/session'
import { Loading } from './ui'

export function Layout() {
  const { pathname } = useLocation()
  const [params] = useSearchParams()
  const page = useLanding<HTMLElement>(`${pathname}?${params.get('q') ?? ''}`)
  return (
    <div className="flex min-h-dvh flex-col">
      <a href="#main" className="sr-only focus:not-sr-only focus:p-4">
        Tới nội dung chính
      </a>
      <Header />
      <AccountNotices />
      <main ref={page} id="main" tabIndex={-1} className="flex-1">
        <Outlet />
      </main>
      <Footer />
      <ScrollRestoration />
    </div>
  )
}

function Header() {
  const [params] = useSearchParams()
  const { pathname } = useLocation()
  const navigate = useNavigate()
  const q = (pathname === '/' && params.get('q')) || '' // admins search with a q of their own
  return (
    <header className="top-0 z-20 sm:sticky border-b border-line bg-white">
      <div className="page flex flex-wrap items-center gap-x-6 gap-y-2 py-3">
        <Link to="/" className="text-xl font-bold tracking-tight">
          Event<span className="text-brand">Hub</span>
        </Link>
        <form
          role="search"
          className="order-last w-full sm:order-none sm:mx-auto sm:w-auto sm:flex-1 sm:max-w-md"
          onSubmit={(e) => {
            e.preventDefault()
            const typed = String(new FormData(e.currentTarget).get('q')).trim()
            navigate(typed ? `/?${new URLSearchParams({ q: typed })}` : '/')
          }}
        >
          <input
            key={q}
            type="search"
            name="q"
            defaultValue={q}
            maxLength={100}
            aria-label="Tìm sự kiện"
            placeholder="Tìm kiếm sự kiện"
            className="min-h-11 w-full rounded-full border border-transparent bg-wash px-5"
          />
        </form>
        <div className="ml-auto sm:ml-0">
          <Menu />
        </div>
      </div>
    </header>
  )
}

function Menu() {
  const token = useToken()
  const { data: me } = useMe()
  const { pathname } = useLocation()
  const menu = useRef<HTMLDetailsElement>(null)
  useEffect(() => {
    if (menu.current) menu.current.open = false
  }, [pathname])
  useEffect(() => {
    // A press or the focus somewhere else closes it. `blur` would not do: Safari does not focus a
    // link that is pressed, and the menu would be gone before the press counts.
    const leave = (e: Event) => {
      if (menu.current && !menu.current.contains(e.target as Node)) menu.current.open = false
    }
    document.addEventListener('click', leave)
    document.addEventListener('focusin', leave)
    return () => {
      document.removeEventListener('click', leave)
      document.removeEventListener('focusin', leave)
    }
  }, [])

  if (!token)
    return (
      <nav aria-label="Tài khoản" className="flex items-center gap-4">
        <Link to="/register" className="hidden font-medium sm:block">
          Đăng ký
        </Link>
        <Link to="/login" className="btn btn-primary min-h-11 px-5">
          Đăng nhập
        </Link>
      </nav>
    )
  const item = 'block w-full rounded-xl px-4 py-2.5 text-left hover:bg-wash aria-[current]:font-semibold'
  return (
    <details
      ref={menu}
      className="relative"
      onKeyDown={(e) => {
        if (e.key !== 'Escape') return
        e.currentTarget.open = false
        e.currentTarget.querySelector('summary')!.focus()
      }}
    >
      <summary className="flex min-h-11 max-w-48 list-none items-center rounded-full border border-line px-5 font-medium">
        <span className="truncate">{me?.full_name ?? 'Tài khoản'}</span>
      </summary>
      <nav className="absolute right-0 mt-2 w-56 rounded-2xl border border-line bg-white p-2 shadow-xl">
        <NavLink to="/tickets" className={item}>
          Vé của tôi
        </NavLink>
        <NavLink to="/orders" end className={item}>
          Đơn hàng
        </NavLink>
        {me?.role === 'organizer' && (
          <>
            <NavLink to="/organizer" className={item}>
              Ban tổ chức
            </NavLink>
            <NavLink to="/gate" className={item}>
              Soát vé
            </NavLink>
          </>
        )}
        {me?.role === 'admin' && (
          <NavLink to="/admin" className={item}>
            Quản trị
          </NavLink>
        )}
        <NavLink to="/account" className={item}>
          Tài khoản
        </NavLink>
        <button type="button" className={item} onClick={signOut}>
          Đăng xuất
        </button>
      </nav>
    </details>
  )
}

/** What this account has to do before it can buy, or before emails reach it. */
function AccountNotices() {
  const { data: me } = useMe()
  const client = useQueryClient()
  const [sent, setSent] = useState(false)
  const refresh = () => client.invalidateQueries({ queryKey: ['me'] })
  const resend = useMutation({
    mutationFn: () => api.POST('/api/v1/auth/verify-email/resend'),
    onSuccess: () => setSent(true),
  })
  const accept = useMutation({
    mutationFn: async () => {
      const { terms_version } = await client.fetchQuery(siteConfig)
      return body(api.POST('/api/v1/me/terms', { body: { terms_version } }))
    },
    onSuccess: refresh,
  })
  const unverified = !!me && !me.email_verified && me.role === 'customer' // the others buy nothing
  if (!me || (!unverified && !me.email_undeliverable && !me.terms_outdated)) return null
  const bar = 'border-b border-line bg-warn-wash text-warn'
  const row = 'page flex flex-wrap items-center gap-x-4 gap-y-1 py-2.5 text-sm'
  const action = 'min-h-8 font-semibold underline underline-offset-4 disabled:opacity-60'
  return (
    <aside aria-label="Việc cần làm với tài khoản">
      {unverified && (
        <div className={bar}>
          <p className={row}>
            {sent
              ? `Đã gửi lại link xác minh tới ${me.email}.`
              : `Hãy mở link trong email gửi tới ${me.email} để mua được vé.`}
            {!sent && (
              <button className={action} disabled={resend.isPending} onClick={() => resend.mutate()}>
                Gửi lại email
              </button>
            )}
            {resend.error && <span role="alert">{explain(resend.error)}</span>}
          </p>
        </div>
      )}
      {me.email_undeliverable && (
        <div className={bar}>
          <p className={row}>
            Email gửi tới {me.email} bị trả lại, nên vé chỉ xem được ở trang Vé của tôi.
            <Link to="/account" className={action}>
              Đổi email
            </Link>
          </p>
        </div>
      )}
      {me.terms_outdated && (
        <div className={bar}>
          <p className={row}>
            <span>
              Điều khoản sử dụng đã thay đổi.{' '}
              <Link to="/terms" className="underline">
                Đọc điều khoản
              </Link>
            </span>
            <button className={action} disabled={accept.isPending} onClick={() => accept.mutate()}>
              Tôi đồng ý
            </button>
            {accept.error && <span role="alert">{explain(accept.error)}</span>}
          </p>
        </div>
      )}
    </aside>
  )
}

function Footer() {
  const support = useQuery(siteConfig).data?.support_email
  return (
    <footer className="mt-20 border-t border-line bg-wash">
      <div className="page flex flex-wrap items-center justify-between gap-4 py-8 text-sm text-muted">
        <p>EventHub, nền tảng bán vé sự kiện</p>
        <nav aria-label="Cuối trang" className="flex flex-wrap gap-6">
          {support && (
            <a href={`mailto:${support}`} className="hover:underline">
              Hỗ trợ: {support}
            </a>
          )}
          {/* For gate staff: their accounts are ordinary ones, so the menu cannot tell. */}
          <Link to="/gate" className="hover:underline">
            Soát vé
          </Link>
          <Link to="/terms" className="hover:underline">
            Điều khoản sử dụng
          </Link>
          <Link to="/privacy" className="hover:underline">
            Chính sách dữ liệu
          </Link>
        </nav>
      </div>
    </footer>
  )
}

export function RequireAuth() {
  const token = useToken()
  const { pathname, search } = useLocation()
  if (!token)
    return <Navigate to={`/login?${new URLSearchParams({ next: pathname + search })}`} replace />
  return <Outlet />
}

export const NotFound = () => (
  <div className="page py-24 text-center">
    <title>Không tìm thấy trang | EventHub</title>
    {/* The server answers every address with this site, so nothing else tells search engines. */}
    <meta name="robots" content="noindex" />
    <h1 className="text-3xl font-bold">Không tìm thấy trang này</h1>
    <p className="mt-3 text-muted">Link có thể đã cũ, hoặc sự kiện không còn mở bán.</p>
    <Link to="/" className="btn btn-primary mt-8">
      Xem các sự kiện
    </Link>
  </div>
)

/** In place of a page that failed: it broke, or its part of the site could not be loaded. */
export function Crashed() {
  const error = useRouteError()
  const [wait, setWait] = useState(reloadIn)
  const [offline, setOffline] = useState(() => isPartMissing() && !navigator.onLine)
  useEffect(() => {
    console.error(error)
    if (!isPartMissing()) report(error)
  }, [error])
  useEffect(() => {
    if (wait === undefined) return
    const id = setTimeout(
      () =>
        reload().catch(() => {
          setWait(undefined)
          setOffline(true)
        }),
      wait,
    )
    return () => clearTimeout(id)
  }, [wait])
  useEffect(() => {
    if (!offline) return
    const back = () => setWait(0)
    window.addEventListener('online', back)
    return () => window.removeEventListener('online', back)
  }, [offline])

  if (wait !== undefined) return <Loading label="Đang tải lại trang…" />
  return (
    <div className="page py-24 text-center" role="alert">
      <title>Trang gặp lỗi | EventHub</title>
      <h1 className="text-3xl font-bold">{offline ? 'Chưa tải được trang này' : 'Trang gặp lỗi'}</h1>
      <p className="mt-3 text-muted">
        {offline
          ? 'Kiểm tra mạng của bạn. Có mạng lại thì trang tự mở.'
          : 'Đơn hàng và vé của bạn không bị ảnh hưởng.'}
      </p>
      <button className="btn btn-primary mt-8" onClick={() => setWait(0)}>
        Tải lại trang
      </button>
    </div>
  )
}
