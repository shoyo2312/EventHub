import { useQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import { api, ApiError, body, type Schemas } from '../api/client'
import { Countdown, Failure } from '../components/ui'
import { dateTime } from '../lib/format'
import { useIsPast } from '../lib/hooks'
import type { Admission } from './Buy'

type Show = Schemas['ShowOut']

export function WaitingRoom(props: {
  title: string
  show: Show
  onAdmitted: (a: Admission) => void
  recheck: () => void
}) {
  const { title, show, onAdmitted, recheck } = props
  const opened = useIsPast(show.sale_starts_at)
  const early = !!show.sale_starts_at && !opened
  // Joining again gives the same place, so a reloaded page simply joins.
  const place = useQuery({
    queryKey: ['queue-join', show.id],
    queryFn: () =>
      body(
        api.POST('/api/v1/shows/{show_id}/queue', { params: { path: { show_id: show.id } } }),
      ),
    staleTime: Infinity,
    gcTime: 0,
  })
  const token = place.data?.queue_token
  const poll = useQuery({
    // The token stays the same when someone joins again, but the old answer is no longer true.
    queryKey: ['queue', token, place.dataUpdatedAt],
    queryFn: () =>
      body(
        api.GET('/api/v1/queue/{queue_token}', { params: { path: { queue_token: token! } } }),
      ),
    enabled: !!token,
    // The server says when to ask again, and asking sooner only slows everyone down.
    refetchInterval: ({ state }) => {
      if (state.error instanceof ApiError)
        return state.error.temporary ? (state.error.retryAfter ?? 5) * 1000 : false
      return state.data?.status === 'WAITING' ? (state.data.poll_after_ms ?? 5000) : false
    },
    refetchIntervalInBackground: true, // people wait in another tab
    // A locked phone stops the interval, and someone's turn may have come meanwhile.
    refetchOnWindowFocus: ({ state }) =>
      state.data?.status === 'WAITING' &&
      Date.now() - state.dataUpdatedAt > (state.data.poll_after_ms ?? 5000) &&
      'always',
    refetchOnReconnect: false,
    staleTime: Infinity,
    gcTime: 0,
    retry: false, // the interval above is the retry
  })

  const status = poll.data
  useEffect(() => {
    if (status?.status === 'ADMITTED')
      onAdmitted({ token: status.admission_token!, until: status.admission_expires_at! })
  }, [status, onAdmitted])

  const again = (
    <button className="btn btn-primary mt-6" disabled={place.isFetching} onClick={() => place.refetch()}>
      Xếp hàng lại
    </button>
  )
  if (place.error) {
    // The waiting room may have been turned off, so the show is asked for again too.
    const retry = () => Promise.all([recheck(), place.refetch()])
    return <Failure error={place.error} retry={retry} />
  }
  // The server lost the queue: joining again is the only way on.
  if (poll.error instanceof ApiError && poll.error.code === 'NOT_FOUND')
    return (
      <div className="card max-w-xl">
        <h2 className="text-xl font-bold">Mất chỗ trong hàng chờ</h2>
        <p className="mt-2">Hệ thống vừa khởi động lại hàng chờ. Hãy xếp hàng lại.</p>
        {again}
      </div>
    )
  if (poll.error instanceof ApiError && !poll.error.temporary) return <Failure error={poll.error} />
  if (status?.status === 'EXPIRED')
    return (
      <div className="card max-w-xl">
        <h2 className="text-xl font-bold">Lượt vào của bạn đã hết</h2>
        <p className="mt-2">Mỗi lượt có 10 phút để chọn ghế. Xếp hàng lại thì bạn ở cuối hàng.</p>
        {again}
      </div>
    )

  if (status?.status === 'SOLD_OUT')
    return (
      <div className="card max-w-xl">
        <title>{`Đã hết vé: ${title} | EventHub`}</title>
        <h2 className="text-xl font-bold">Suất diễn này đã hết vé</h2>
        <p className="mt-2 leading-7">
          Bạn không cần chờ nữa. Nếu sau này có ghế được bán lại, bạn vẫn giữ nguyên chỗ trong hàng.
        </p>
        <button className="btn btn-primary mt-6" disabled={poll.isFetching} onClick={() => poll.refetch()}>
          Kiểm tra lại
        </button>
      </div>
    )

  const position = status?.position
  // The server asks for the next poll at about half the expected wait, up to a minute.
  const pollMs = status?.poll_after_ms ?? 0
  const wait = pollMs >= 60_000 ? 'Hơn 2 phút' : `Khoảng ${Math.max(5, Math.ceil(pollMs / 500))} giây`
  return (
    <div className="card max-w-xl">
      {/* Of two titles the browser shows the one drawn last, so this one and not the page's. */}
      <title>
        {`${position == null ? 'Phòng chờ' : `Còn ${position.toLocaleString('vi-VN')} người trước bạn`}: ${title} | EventHub`}
      </title>
      <h2 className="text-xl font-bold">Bạn đang ở phòng chờ</h2>
      {early && position == null ? (
        <>
          <p className="mt-3 leading-7">
            Mở bán lúc {dateTime(show.sale_starts_at!)}. Đến giờ, thứ tự được bốc thăm ngẫu nhiên giữa
            mọi người đang chờ, nên vào sớm hơn không được ưu tiên hơn.
          </p>
          <p className="mt-5 text-4xl">
            <Countdown until={show.sale_starts_at!} />
          </p>
        </>
      ) : position != null ? (
        <dl className="mt-5 grid grid-cols-2 gap-4">
          <div>
            <dt className="text-sm text-muted">Số người trước bạn</dt>
            <dd className="text-4xl font-bold tabular-nums">{position.toLocaleString('vi-VN')}</dd>
          </div>
          <div>
            <dt className="text-sm text-muted">Thời gian chờ</dt>
            <dd className="pt-2 text-xl font-semibold">{wait}</dd>
          </div>
        </dl>
      ) : (
        <p className="mt-3 text-muted">Đang lấy số thứ tự…</p>
      )}
      {status?.only_held_left && (
        <p className="mt-5 leading-7">
          Các ghế còn lại đều đang có người giữ. Ai không thanh toán kịp thì ghế được bán lại, nên bạn
          vẫn có thể có vé.
        </p>
      )}
      <p className="mt-6 text-sm leading-6 text-muted">
        Hãy giữ trang này mở, tới lượt trang sẽ tự chuyển. Tải lại trang không làm mất chỗ.
      </p>
      {poll.error && <p className="mt-3 text-sm text-warn">Mất kết nối, đang thử lại…</p>}
    </div>
  )
}
