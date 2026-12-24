import { useEffect, useEffectEvent, useRef } from 'react'

const SCRIPT = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit'

type Api = {
  render(el: HTMLElement, options: Record<string, unknown>): string
  remove(id: string): void
}
declare global {
  interface Window {
    turnstile?: Api
  }
}

let loading: Promise<Api> | undefined
const load = () =>
  (loading ??= new Promise((resolve, reject) => {
    const script = document.createElement('script')
    script.src = SCRIPT
    script.onload = () => resolve(window.turnstile!)
    script.onerror = () => {
      loading = undefined
      reject(new Error('Turnstile did not load'))
    }
    document.head.append(script)
  }))

/**
 * Cloudflare's "are you human" widget. A token works once: change `key` after every attempt to
 * get a new one.
 */
export function Turnstile(props: {
  siteKey: string
  action: 'register' | 'password-reset'
  onToken: (token: string) => void
}) {
  const box = useRef<HTMLDivElement>(null)
  const onToken = useEffectEvent(props.onToken)
  const { siteKey, action } = props
  useEffect(() => {
    let id: string | undefined
    let gone = false
    load().then(
      (turnstile) => {
        if (gone || !box.current) return
        id = turnstile.render(box.current, {
          sitekey: siteKey,
          action,
          language: 'vi',
          callback: (token: string) => onToken(token),
          'expired-callback': () => onToken(''),
          'error-callback': () => onToken(''),
        })
      },
      () => {
        if (box.current)
          box.current.textContent = 'Không tải được bước xác nhận. Hãy tắt chặn quảng cáo rồi tải lại trang.'
      },
    )
    return () => {
      gone = true
      if (id) window.turnstile?.remove(id)
    }
  }, [siteKey, action])
  return <div ref={box} aria-live="polite" className="min-h-16 text-sm text-bad" />
}
