import { useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useEffectEvent, useRef, useState } from 'react'
import { Link, useParams } from 'react-router'
import { api, ApiError, body, explain } from '../api/client'
import { ConfirmButton, Failure, Loading, Notice } from '../components/ui'
import { clockSeconds, dateTime, seatName } from '../lib/format'
import { useMe } from '../lib/hooks'
import { once, qrReader } from '../lib/scan'
import { useToken } from '../lib/session'

const useGateShows = () => {
  const token = useToken()
  return useQuery({
    queryKey: ['gate-shows', token],
    queryFn: () => body(api.GET('/api/v1/me/gate-shows')),
  })
}

export function GateShows() {
  const shows = useGateShows()
  return (
    <div className="page max-w-2xl pt-10">
      <title>Soát vé | EventHub</title>
      <h1 className="mb-6 text-3xl font-bold">Soát vé</h1>
      {shows.isPending && <Loading />}
      <Failure error={shows.error} retry={shows.refetch} />
      {shows.data && !shows.data.length && (
        <Notice>
          Chưa có suất diễn nào để soát vé. Suất diễn hiện ở đây từ 24 giờ trước giờ diễn, khi ban
          tổ chức đã thêm email của bạn.
        </Notice>
      )}
      <ul className="space-y-3">
        {shows.data?.map((s) => (
          <li key={s.show_id} className="relative rounded-2xl border border-line p-5 hover:bg-wash">
            <Link to={`/gate/${s.show_id}`} className="font-semibold after:absolute after:inset-0">
              {s.event_title}
            </Link>
            <p className="mt-1 text-sm text-muted">
              {dateTime(s.starts_at)}, {s.venue_name}
            </p>
          </li>
        ))}
      </ul>
    </div>
  )
}

const REASONS: Record<string, [string, string]> = {
  ALREADY_CHECKED_IN: ['Vé đã dùng', ''],
  WRONG_SHOW: ['Sai suất diễn', 'Vé này của suất diễn khác. Vé vẫn còn dùng được cho suất của nó.'],
  SHOW_CANCELLED: ['Suất diễn đã huỷ', ''],
  TOO_EARLY: ['Chưa tới giờ mở cổng', 'Quét được từ 6 giờ trước giờ diễn.'],
  TOO_LATE: ['Suất diễn đã qua', 'Vé hết quét được 12 giờ sau giờ diễn.'],
}
const REFUSED: Record<string, [string, string]> = {
  NOT_FOUND: ['Không có vé này', 'Mã sai, hoặc vé mời đã bị thu hồi.'],
  VALIDATION_ERROR: ['Không phải mã vé', ''],
  FORBIDDEN: ['Vé của sự kiện khác', ''],
}

type Result = {
  code: string
  tone: 'good' | 'bad' | 'unknown' | 'past'
  title: string
  detail: string
  scanned: boolean // the ticket counts as used, so its scan can be undone
}

export function Gate() {
  const { showId = '' } = useParams()
  const { data: me } = useMe()
  const shows = useGateShows()
  const show = shows.data?.find((s) => s.show_id === showId)
  const [camera, setCamera] = useState(false)
  const [result, setResult] = useState<Result | null>(null)
  /** A code whose answer never arrived: the server may have let it in already. */
  const unsure = useRef('')
  /** Whether a code came while another was being checked. It was not sent. */
  const [skipped, setSkipped] = useState(false)
  const field = useRef<HTMLInputElement>(null)
  const byHand = useRef(false) // typed, or read by a scanner that types
  const summary = useQuery({
    queryKey: ['check-ins', showId],
    queryFn: () =>
      body(
        api.GET('/api/v1/shows/{show_id}/check-ins/summary', {
          params: { path: { show_id: showId } },
        }),
      ),
    refetchInterval: 15_000, // other gates scan too
  })

  const scan = useMutation({
    mutationFn: (code: string) =>
      body(
        api.POST('/api/v1/check-ins', {
          body: { code, show_id: showId },
          signal: AbortSignal.timeout(8000), // a queue is waiting: say so rather than hang
        }),
      ),
    onSuccess: (r, code) => {
      navigator.vibrate?.(r.valid ? 100 : [200, 100, 200])
      if (r.valid)
        setResult({
          code,
          tone: 'good',
          title: 'Mời vào',
          detail: `${r.seat ? seatName(r.seat) : ''}${r.category ? `, ${r.category}` : ''}`,
          scanned: true,
        })
      else {
        const [title, detail] = REASONS[r.reason ?? ''] ?? ['Không hợp lệ', '']
        const used = r.reason === 'ALREADY_CHECKED_IN' && r.checked_in_at
        setResult({
          code,
          tone: 'bad',
          title,
          detail: used
            ? `Đã vào lúc ${clockSeconds(r.checked_in_at!)}.${
                unsure.current === code
                  ? ' Lần quét trước bị mất mạng, nên có thể chính là lần đó: hãy xem giờ.'
                  : ''
              }`
            : detail,
          scanned: !!used,
        })
      }
      unsure.current = ''
      summary.refetch()
    },
    onError: (error, code) => {
      navigator.vibrate?.([200, 100, 200])
      const known = error instanceof ApiError ? REFUSED[error.code] : undefined
      if (known)
        return setResult({ code, tone: 'bad', title: known[0], detail: known[1], scanned: false })
      if (error instanceof ApiError && error.temporary) unsure.current = code
      setResult({
        code,
        tone: 'unknown',
        title: 'Chưa kiểm tra được',
        detail: `${explain(error)} Chưa cho khách vào.`,
        scanned: false,
      })
    },
  })
  const undo = useMutation({
    mutationFn: (code: string) => api.POST('/api/v1/check-ins/undo', { body: { code } }),
    onSuccess: () => {
      dismiss()
      summary.refetch()
    },
  })

  // A refusal stays until someone has seen it. A valid ticket makes way for the next one, and does
  // not stay long: whoever comes next, with a ticket that cannot be read, is not the one welcomed.
  const waiting = scan.isPending || result?.tone === 'bad' || result?.tone === 'unknown'
  useEffect(() => {
    if (result?.tone !== 'good') return
    const id = setTimeout(() => setResult({ ...result, tone: 'past' }), 5000)
    return () => clearTimeout(id)
  }, [result])
  const dismiss = () => {
    setResult(null)
    setSkipped(false)
    // Where a scanner types. Not after the camera: a phone would open its keyboard.
    if (byHand.current) field.current?.focus()
  }
  const [fresh] = useState(once)
  const send = (code: string) => {
    undo.reset()
    setSkipped(false)
    scan.mutate(code)
  }
  const onCode = (code: string) => {
    if (!fresh(code, Date.now(), waiting)) return
    byHand.current = false
    send(code)
  }

  if (summary.error instanceof ApiError && [404, 422].includes(summary.error.status))
    return (
      <div className="page max-w-2xl py-16">
        <title>Soát vé | EventHub</title>
        <Notice tone="warn">Tài khoản này không soát vé cho suất diễn này.</Notice>
        <Link to="/gate" className="btn btn-primary mt-6">
          Xem các suất diễn của tôi
        </Link>
      </div>
    )
  return (
    <div className="page max-w-2xl pt-6">
      <title>{`${show ? `Soát vé: ${show.event_title}` : 'Soát vé'} | EventHub`}</title>
      <Link to="/gate" className="link">
        ← Đổi suất diễn
      </Link>
      <h1 className="mt-3 text-xl font-bold">{show?.event_title ?? 'Soát vé'}</h1>
      <p className="text-muted">
        {show && `${dateTime(show.starts_at)}, ${show.venue_name}. `}
        {summary.data && (
          <strong className="text-ink">
            Đã vào {summary.data.checked_in.toLocaleString('vi-VN')}/
            {summary.data.tickets.toLocaleString('vi-VN')}
          </strong>
        )}
      </p>

      <div className="relative mt-4 overflow-hidden rounded-3xl bg-ink">
        {camera ? (
          <Camera onCode={onCode} onFail={() => setCamera(false)} />
        ) : (
          <div
            className={`grid aspect-square justify-items-center sm:aspect-video ${result ? 'items-start pt-8' : 'items-center'}`}
          >
            <button className="btn btn-primary" onClick={() => setCamera(true)}>
              Bật camera
            </button>
          </div>
        )}
        {/* Over the picture: below it, a small phone would not show it without scrolling. */}
        <div aria-live="assertive" className="absolute inset-x-3 bottom-3 space-y-2">
          {skipped && !scan.isPending && (
            <p className="rounded-2xl bg-warn p-4 font-semibold text-white">
              Vé quét sau chưa được kiểm tra, vì vé trước còn đang chờ. Hãy quét lại vé đó.
            </p>
          )}
          {scan.isPending ? (
            <p className="rounded-2xl bg-wash p-4 text-xl font-semibold">Đang kiểm tra…</p>
          ) : result?.tone === 'past' ? (
            <p className="rounded-2xl bg-wash px-4 py-2">Vé trước: {result.detail}</p>
          ) : (
            result && (
              <div
                className={`rounded-2xl p-4 text-white ${result.tone === 'good' ? 'bg-good' : result.tone === 'bad' ? 'bg-bad' : 'bg-warn'}`}
              >
                <p className="text-3xl font-bold">{result.title}</p>
                {result.detail && <p className="mt-2 text-lg">{result.detail}</p>}
                {result.tone !== 'good' && (
                  <div className="mt-3 flex flex-wrap gap-3">
                    {result.tone === 'unknown' && (
                      <button className="btn btn-quiet" onClick={() => send(result.code)}>
                        Kiểm tra lại
                      </button>
                    )}
                    <button className="btn btn-quiet" onClick={dismiss}>
                      Quét vé tiếp
                    </button>
                  </div>
                )}
              </div>
            )
          )}
        </div>
      </div>
      {/* Whoever undoes a scan can let two people in with one ticket: organizers only. */}
      {result?.scanned && !scan.isPending && me?.role === 'organizer' && (
        <div className="mt-4 space-y-3">
          <Failure error={undo.error} />
          <ConfirmButton
            label="Hoàn tác lượt quét"
            question="Vé sẽ vào cổng được lần nữa. Việc này được ghi lại."
            busy={undo.isPending}
            onConfirm={() => undo.mutate(result.code)}
          />
        </div>
      )}

      <form
        className="mt-6 flex items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          const code = String(new FormData(e.currentTarget).get('code')).trim()
          e.currentTarget.reset()
          if (!code) return
          byHand.current = true
          if (scan.isPending) setSkipped(true)
          else send(code)
        }}
      >
        <label className="flex-1">
          <span className="mb-1.5 block text-sm text-muted">
            Nhập mã, hoặc dùng máy quét cầm tay
          </span>
          <input
            ref={field}
            name="code"
            className="input"
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
          />
        </label>
        <button className="btn btn-quiet">Kiểm tra</button>
      </form>

      {summary.data && summary.data.categories.length > 1 && (
        <dl className="mt-8 grid grid-cols-2 gap-y-2 text-sm">
          {summary.data.categories.map((c) => (
            <div key={c.category_id} className="col-span-2 flex justify-between">
              <dt className="text-muted">{c.name}</dt>
              <dd className="font-medium tabular-nums">
                {c.checked_in.toLocaleString('vi-VN')}/{c.tickets.toLocaleString('vi-VN')}
              </dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  )
}

function Camera({ onCode, onFail }: { onCode: (code: string) => void; onFail: () => void }) {
  const video = useRef<HTMLVideoElement>(null)
  const [problem, setProblem] = useState('')
  const [turn, setTurn] = useState(0)
  const seen = useEffectEvent(onCode)

  useEffect(() => {
    let stopped = false
    let stream: MediaStream | undefined
    let awake: WakeLockSentinel | undefined
    // A call or a locked phone takes the camera away, and the picture stays black. So it starts
    // again whenever the page is back in view.
    const again = () => document.visibilityState === 'visible' && setTurn((n) => n + 1)
    // The screen would go dark between two guests. Given up by itself when the page is hidden.
    const stayAwake = async () => {
      awake = await navigator.wakeLock?.request('screen').catch(() => undefined)
      if (stopped) awake?.release()
    }
    const run = async () => {
      // First, so that a camera is never on for nothing. iPhones load it from the server.
      const read = await qrReader().catch(() => null)
      if (stopped) return
      if (!read)
        return setProblem(
          'Không tải được bộ đọc mã QR. Hãy kiểm tra mạng rồi tải lại trang, hoặc nhập mã ở dưới.',
        )
      stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: 'environment', width: { ideal: 1280 } },
      })
      if (stopped) return stream.getTracks().forEach((t) => t.stop())
      stream.getVideoTracks()[0]!.addEventListener('ended', again)
      video.current!.srcObject = stream
      await video.current!.play()
      while (!stopped) {
        const code = await read(video.current!).catch(() => null)
        if (code && !stopped) seen(code)
        await new Promise((r) => setTimeout(r, 120))
      }
    }
    run().catch((error) => {
      if (stopped) return
      setProblem(
        error?.name === 'NotAllowedError'
          ? 'Trình duyệt chưa được phép dùng camera. Hãy cho phép trong cài đặt của trang này rồi thử lại.'
          : 'Không mở được camera. Hãy đóng ứng dụng khác đang dùng camera, hoặc nhập mã ở dưới.',
      )
    })
    stayAwake()
    document.addEventListener('visibilitychange', again)
    return () => {
      stopped = true
      stream?.getTracks().forEach((t) => t.stop())
      awake?.release()
      document.removeEventListener('visibilitychange', again)
    }
  }, [turn])

  if (problem)
    return (
      <div className="space-y-4 bg-white pb-2">
        <Notice tone="bad">{problem}</Notice>
        <button className="btn btn-quiet" onClick={onFail}>
          Thử lại
        </button>
      </div>
    )
  return (
    <video
      ref={video}
      muted
      playsInline
      aria-label="Hình từ camera"
      className="aspect-square w-full object-cover sm:aspect-video"
    />
  )
}
