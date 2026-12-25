import type { UseInfiniteQueryResult } from '@tanstack/react-query'
import {
  useEffect,
  useEffectEvent,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ComponentProps,
  type ReactNode,
} from 'react'
import { explain } from '../api/client'
import { duration } from '../lib/format'
import { useNow } from '../lib/hooks'

const TONES = {
  good: 'bg-good-wash text-good',
  warn: 'bg-warn-wash text-warn',
  bad: 'bg-bad-wash text-bad',
  plain: 'bg-wash text-muted',
}
export type Tone = keyof typeof TONES

export function Notice({ tone = 'plain', children }: { tone?: Tone; children: ReactNode }) {
  return (
    <div role={tone === 'bad' ? 'alert' : 'status'} className={`rounded-2xl px-4 py-3 ${TONES[tone]}`}>
      {children}
    </div>
  )
}

export const Badge = ({ tone = 'plain', children }: { tone?: Tone; children: ReactNode }) => (
  <span className={`inline-block rounded-lg px-2.5 py-1 text-sm font-medium ${TONES[tone]}`}>
    {children}
  </span>
)

export function Failure({ error, retry }: { error: unknown; retry?: () => unknown }) {
  const [busy, setBusy] = useState(false)
  if (!error) return null
  return (
    <Notice tone="bad">
      {explain(error)}{' '}
      {retry && (
        <button
          type="button"
          className="font-semibold underline disabled:no-underline"
          disabled={busy}
          onClick={async () => {
            setBusy(true)
            await retry()
            setBusy(false)
          }}
        >
          {busy ? 'Đang thử lại…' : 'Thử lại'}
        </button>
      )}
    </Notice>
  )
}

export const Loading = ({ label = 'Đang tải…' }: { label?: string }) => (
  <p role="status" className="py-16 text-center text-muted">
    {label}
  </p>
)

/** The button under a list that has another page. */
export const More = ({
  query,
}: {
  query: Pick<UseInfiniteQueryResult, 'hasNextPage' | 'isFetchingNextPage' | 'fetchNextPage'>
}) =>
  query.hasNextPage ? (
    <button
      type="button"
      className="btn btn-quiet mx-auto mt-8 flex"
      disabled={query.isFetchingNextPage}
      onClick={() => query.fetchNextPage()}
    >
      Xem thêm
    </button>
  ) : null

/** Buttons, not ARIA tabs: they work with Tab and Enter like everything else. */
export function Tabs<T extends string>(props: {
  label: string
  tabs: Record<T, string>
  value: T
  onChange: (tab: T) => void
}) {
  return (
    <div className="flex gap-1 overflow-x-auto border-b border-line" role="group" aria-label={props.label}>
      {(Object.entries(props.tabs) as [T, string][]).map(([id, label]) => (
        <button
          key={id}
          type="button"
          aria-pressed={id === props.value}
          className={`min-h-12 shrink-0 border-b-2 px-3 ${id === props.value ? 'border-brand font-semibold' : 'border-transparent text-muted hover:text-ink'}`}
          onClick={() => props.onChange(id)}
        >
          {label}
        </button>
      ))}
    </div>
  )
}

type FieldProps = ComponentProps<'input'> & { label: string; hint?: string; problem?: string }

export function Field({ label, hint, problem, ...input }: FieldProps) {
  const id = useId()
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block font-medium">
        {label}
      </label>
      <input
        id={id}
        className="input"
        aria-invalid={!!problem}
        aria-describedby={problem || hint ? `${id}-note` : undefined}
        {...input}
      />
      {(problem || hint) && (
        <p
          key={problem} // a new one, or a screen reader says nothing
          id={`${id}-note`}
          role={problem ? 'alert' : undefined}
          className={`mt-1.5 text-sm ${problem ? 'text-bad' : 'text-muted'}`}
        >
          {problem ?? hint}
        </p>
      )}
    </div>
  )
}

export function Submit({ busy, children, ...button }: ComponentProps<'button'> & { busy: boolean }) {
  return (
    <button type="submit" className="btn btn-primary w-full" disabled={busy} {...button}>
      {busy ? 'Đang xử lý…' : children}
    </button>
  )
}

/** For what cannot be taken back: the first press only asks, and the focus goes to the way out. */
export function ConfirmButton(props: {
  label: string
  question: string
  busy?: boolean
  /** The page's main action: a button from the start, not a link. */
  main?: boolean
  onConfirm: () => void
}) {
  const [asking, setAsking] = useState<boolean>() // at first not even false: nothing to go back to
  if (!asking)
    return (
      <button
        type="button"
        autoFocus={asking === false}
        className={props.main ? 'btn btn-primary min-h-11' : 'link'}
        disabled={props.busy}
        onClick={() => setAsking(true)}
      >
        {props.label}
      </button>
    )
  return (
    <span role="group" aria-label={props.question} className="flex flex-wrap items-center gap-3">
      <span>{props.question}</span>
      <span className="flex flex-wrap gap-3">
        <button
          type="button"
          className="btn btn-primary min-h-10 px-4"
          disabled={props.busy}
          onClick={() => {
            setAsking(false)
            props.onConfirm()
          }}
        >
          {props.label}
        </button>
        <button
          type="button"
          autoFocus
          className="btn btn-quiet min-h-10 px-4"
          onClick={() => setAsking(false)}
        >
          Thôi
        </button>
      </span>
    </span>
  )
}

/**
 * Counts down to `until`. The server decides when time is really up: `onEnd` should ask it. Not
 * called when it is up from the start, or a page that asks and gets the same answer never stops.
 */
export function Countdown({ until, onEnd }: { until: string; onEnd?: () => void }) {
  const left = (Date.parse(until) - useNow()) / 1000
  const over = left <= 0
  const [fromStart] = useState(over)
  const end = useEffectEvent(() => onEnd?.())
  useEffect(() => {
    if (over && !fromStart) end()
  }, [over, fromStart])
  return (
    <span role="timer" className={`font-semibold tabular-nums ${left < 60 ? 'text-bad' : ''}`}>
      {duration(left)}
    </span>
  )
}

/** Resolves to whether it worked. */
export async function copy(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    // The browsers inside Zalo or Facebook refuse the clipboard, and still do it the old way.
    const before = document.activeElement as HTMLElement | null
    const area = document.createElement('textarea')
    area.value = text
    area.readOnly = true // or a phone shows its keyboard
    area.className = 'fixed top-0 opacity-0'
    document.body.append(area)
    area.select()
    const done = document.execCommand('copy')
    area.remove()
    before?.focus()
    return done
  }
}

export function CopyButton({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false)
  useEffect(() => {
    if (!copied) return
    const id = setTimeout(() => setCopied(false), 2000)
    return () => clearTimeout(id)
  }, [copied])
  return (
    <button
      type="button"
      className="min-h-9 shrink-0 rounded-full border border-line px-3 text-sm font-medium hover:bg-wash"
      aria-label={`${copied ? 'Đã chép' : 'Sao chép'} ${label}`}
      onClick={async () => setCopied(await copy(text))} // else the text is there to select by hand
    >
      {copied ? 'Đã chép' : 'Sao chép'}
    </button>
  )
}

/** The browser's own dialog: it traps focus and closes on Escape by itself. */
export function Dialog(props: {
  title: string
  small?: boolean
  onClose: () => void
  children: ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const id = useId()
  // A layout effect ends while the dialog is still on the page. Closed later than that, it does not
  // give the focus back to the button that opened it.
  useLayoutEffect(() => {
    const dialog = ref.current
    dialog?.showModal()
    return () => dialog?.close()
  }, [])
  return (
    <dialog
      ref={ref}
      aria-labelledby={id}
      className={`m-auto max-h-[90dvh] w-[min(56rem,calc(100vw-2rem))] rounded-3xl p-0 backdrop:bg-black/70 ${props.small ? 'max-w-md' : ''}`}
      onCancel={(e) => {
        e.preventDefault()
        props.onClose()
      }}
      onClick={(e) => e.target === e.currentTarget && props.onClose()}
    >
      <div className="p-5">
        <div className="mb-4 flex items-center justify-between gap-4">
          <h2 id={id} className="text-lg font-semibold">
            {props.title}
          </h2>
          <button type="button" className="btn btn-quiet min-h-10 px-4" onClick={props.onClose}>
            Đóng
          </button>
        </div>
        {props.children}
      </div>
    </dialog>
  )
}

/** The organizer's picture of the stage: fits the dialog, or full size to scroll around in. */
export function SeatMapPicture({ url, onClose }: { url: string; onClose: () => void }) {
  const [large, setLarge] = useState(false)
  return (
    <Dialog title="Sơ đồ chỗ ngồi" onClose={onClose}>
      <div className="max-h-[65dvh] overflow-auto rounded-2xl bg-wash">
        <img
          src={url}
          alt="Sơ đồ sân khấu và các khu ghế do ban tổ chức cung cấp"
          className={large ? 'max-w-none min-w-[160%]' : 'mx-auto max-h-[65dvh]'}
        />
      </div>
      <button type="button" className="btn btn-quiet mt-4" onClick={() => setLarge(!large)}>
        {large ? 'Thu nhỏ' : 'Phóng to'}
      </button>
    </Dialog>
  )
}

/** `first`: the one people look at first. It loads before the others, which wait until they are near. */
export function Poster(props: { url: string | null; first?: boolean; className?: string }) {
  const { url, first, className = '' } = props
  return url ? (
    <img
      src={url}
      alt=""
      loading={first ? 'eager' : 'lazy'}
      fetchPriority={first ? 'high' : 'auto'}
      className={`aspect-video w-full object-cover ${className}`}
    />
  ) : (
    <div
      aria-hidden
      className={`grid aspect-video w-full place-items-center bg-linear-to-br from-ink to-brand text-2xl font-bold text-white/80 ${className}`}
    >
      EventHub
    </div>
  )
}
