import { Link, useParams, useSearchParams } from 'react-router'
import { ApiError } from '../../api/client'
import { NotFound } from '../../components/Layout'
import { Failure, Loading, Notice, Tabs } from '../../components/ui'
import { dateTime } from '../../lib/format'
import { useEvent } from '../../lib/hooks'
import { Sales } from './Sales'
import { Seats } from './Seats'
import { Settings } from './Settings'

const TABS = { sales: 'Bán vé', seats: 'Ghế và khách mời', settings: 'Cài đặt' }

export function ManageShow() {
  const { eventId = '', showId = '' } = useParams()
  const [params, setParams] = useSearchParams()
  const event = useEvent(eventId, 'no-store')
  if (event.error instanceof ApiError && [404, 422].includes(event.error.status)) return <NotFound />
  if (!event.data)
    return event.error ? (
      <div className="page py-16">
        <Failure error={event.error} retry={event.refetch} />
      </div>
    ) : (
      <Loading />
    )
  const show = event.data.shows.find((s) => s.id === showId)
  if (!show) return <NotFound />
  const wanted = params.get('tab') ?? ''
  const tab = wanted in TABS ? (wanted as keyof typeof TABS) : 'sales'
  return (
    <div className="page max-w-5xl pt-8">
      <title>{`${event.data.title}, ${dateTime(show.starts_at)} | Ban tổ chức`}</title>
      <Link to={`/organizer/events/${eventId}`} className="link">
        ← {event.data.title}
      </Link>
      <h1 className="mt-4 text-2xl font-bold">{dateTime(show.starts_at)}</h1>
      <p className="mt-1 text-muted">
        {show.venue.name}, {show.venue.city}
      </p>
      {show.cancelled_at && (
        <div className="mt-4">
          <Notice tone="bad">Suất diễn này đã bị huỷ.</Notice>
        </div>
      )}
      <div className="mt-6">
        <Tabs
          label="Mục"
          tabs={TABS}
          value={tab}
          onChange={(id) => setParams({ tab: id }, { replace: true, preventScrollReset: true })}
        />
      </div>
      <div className="mt-8">
        {tab === 'seats' ? (
          <Seats event={event.data} show={show} />
        ) : tab === 'settings' ? (
          <Settings event={event.data} show={show} />
        ) : (
          <Sales show={show} />
        )}
      </div>
    </div>
  )
}
