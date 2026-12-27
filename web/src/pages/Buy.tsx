import { useQuery } from '@tanstack/react-query'
import { useCallback, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { ApiError } from '../api/client'
import { NotFound } from '../components/Layout'
import { Countdown, Failure, Loading, Notice } from '../components/ui'
import { dateTime } from '../lib/format'
import { seatMap, useEvent, useIsPast, useLanding, useMe } from '../lib/hooks'
import { onDevice } from '../lib/session'
import { Checkout } from './Checkout'
import { SeatPicker } from './SeatPicker'
import { WaitingRoom } from './WaitingRoom'

/** A turn in the waiting room, with the time it ends. */
export type Admission = { token: string; until: string }

/**
 * Waiting room, then seats, then checkout, on one address. The hold is in the address
 * (`?hold=`), so reloading the page or opening it again goes on where the customer was.
 */
export function Buy() {
  const { eventId = '', showId = '' } = useParams()
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  // Not the browser's own copy: what the organizer changes during the sale counts here.
  const event = useEvent(eventId, 'no-cache')
  const me = useMe()
  const [admission, setAdmission] = useState<Admission | null>(null)
  // It may also end while the seats are held: whoever loses them then needs another one.
  const turnOver = useIsPast(admission?.until)
  const turn = turnOver ? null : admission
  const [notice, setNotice] = useState('')
  // Also kept on the device: someone who leaves and comes back would otherwise find their own
  // seats marked as taken.
  const holdKey = `eventhub.hold.${showId}`
  const holdId = params.get('hold') ?? onDevice.get(holdKey)

  const openHold = useCallback(
    (id: string | null, why = '') => {
      onDevice.set(holdKey, id)
      setNotice(why)
      setParams(id ? { hold: id } : {}, { replace: true })
    },
    [setParams, holdKey],
  )
  const openOrder = useCallback(
    (id: string) => {
      onDevice.set(holdKey, null)
      navigate(`/orders/${id}`, { replace: true })
    },
    [navigate, holdKey],
  )

  const show = event.data?.shows.find((s) => s.id === showId)
  const begun = useIsPast(show?.starts_at)
  const opened = useIsPast(show?.sale_starts_at)
  // Already while waiting for the sale or for a turn: a stadium's map takes seconds on a slow phone.
  useQuery({ ...seatMap(showId), enabled: !!show && !show.cancelled_at && !begun && !holdId })
  const step = holdId ? 'checkout' : show?.queue_enabled && !turn ? 'queue' : 'seats'
  const reason =
    notice ||
    (step === 'queue' && turnOver && 'Đã hết 10 phút chọn ghế, nên bạn được xếp lại vào cuối hàng.')
  const steps = useLanding<HTMLElement>(show && me.data && step)

  if (event.error instanceof ApiError && [404, 422].includes(event.error.status)) return <NotFound />
  // Only while there is nothing to show: a lost connection must not cost anyone the seats they picked.
  if (!event.data || !me.data) {
    const error = event.error ?? me.error
    return error ? (
      <div className="page py-16">
        <Failure error={error} retry={() => Promise.all([event.refetch(), me.refetch()])} />
      </div>
    ) : (
      <Loading />
    )
  }
  if (!show) return <NotFound />

  return (
    <div className="page pt-8">
      {/* People wait for their turn in another tab. The waiting room has a title of its own. */}
      <title>{`${turn && !holdId ? 'Tới lượt bạn' : 'Mua vé'}: ${event.data.title} | EventHub`}</title>
      <Link to={`/events/${eventId}?show=${showId}`} className="link">
        ← Về trang sự kiện
      </Link>
      <h1 className="mt-4 text-2xl font-bold">{event.data.title}</h1>
      <p className="mt-1 text-muted">
        {dateTime(show.starts_at)}, {show.venue.name}
      </p>
      {reason && !show.cancelled_at && !begun && (
        <div className="mt-6">
          <Notice tone="warn">{reason}</Notice>
        </div>
      )}
      <section ref={steps} aria-label="Mua vé" className="mt-8">
        {show.cancelled_at ? (
          <Notice tone="bad">Suất diễn này đã bị huỷ.</Notice>
        ) : me.data.role !== 'customer' ? (
          <Notice tone="warn">
            Tài khoản ban tổ chức và quản trị không mua vé được. Hãy dùng một tài khoản khách.
          </Notice>
        ) : !me.data.email_verified ? (
          <Unverified email={me.data.email} recheck={me.refetch} />
        ) : holdId ? (
          <Checkout
            holdId={holdId}
            leave={openHold}
            onOrder={openOrder}
            recheck={event.refetch}
          />
        ) : begun ? (
          <Notice tone="warn">Suất diễn này đã bắt đầu, nên không bán vé nữa.</Notice>
        ) : step === 'queue' ? (
          <div aria-live="polite">
            <WaitingRoom
              title={event.data.title}
              show={show}
              onAdmitted={setAdmission}
              recheck={event.refetch}
            />
          </div>
        ) : show.sale_starts_at && !opened ? (
          <div className="card max-w-xl">
            <h2 className="text-xl font-bold">Chưa mở bán</h2>
            <p className="mt-3 leading-7">
              Mở bán lúc {dateTime(show.sale_starts_at)}. Đến giờ, trang này tự chuyển sang chọn ghế.
            </p>
            <p className="mt-5 text-4xl">
              <Countdown until={show.sale_starts_at} />
            </p>
          </div>
        ) : (
          <SeatPicker
            event={event.data}
            show={show}
            admission={turn}
            onHeld={openHold}
            onExpelled={(why) => {
              setNotice(why)
              setAdmission(null)
              event.refetch() // the waiting room may have been turned on during the sale
            }}
            recheck={event.refetch}
          />
        )}
      </section>
    </div>
  )
}

const Unverified = ({ email, recheck }: { email: string; recheck: () => void }) => (
  <div className="card max-w-xl">
    <h2 className="text-xl font-bold">Xác minh email trước đã</h2>
    <p className="mt-2 leading-7">
      Vé được gửi qua email, nên hãy mở link xác minh đã gửi tới <strong>{email}</strong>. Không thấy
      thư thì xem mục thư rác, hoặc bấm “Gửi lại email” ở đầu trang.
    </p>
    <button className="btn btn-primary mt-6" onClick={recheck}>
      Tôi đã xác minh
    </button>
  </div>
)
