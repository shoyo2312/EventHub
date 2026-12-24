import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api, body, fieldError, type Schemas } from '../../api/client'
import { ConfirmButton, Failure, Field, More, Notice, Submit } from '../../components/ui'
import { clock, date, seatName } from '../../lib/format'
import { usePages } from '../../lib/hooks'

type Event = Schemas['EventDetail']
type Show = Schemas['ShowOut']

export function Guests(props: {
  event: Event
  show: Show
  seat: { id: string; name: string } | null
  onInvited: (seatId: string) => void
  onWithdrawn: (seatId: string) => void
}) {
  const { event, show, seat, onInvited, onWithdrawn } = props
  const client = useQueryClient()
  const path = { show_id: show.id }
  const { query, items } = usePages<Schemas['InvitationOut']>(['guests', show.id], (cursor) =>
    body(
      api.GET('/api/v1/shows/{show_id}/invitations', {
        params: { path, query: { limit: 50, cursor } },
      }),
    ),
  )
  const refresh = () => client.invalidateQueries({ queryKey: ['guests', show.id] })
  const invite = useMutation({
    mutationFn: (f: FormData) =>
      body(
        api.POST('/api/v1/shows/{show_id}/invitations', {
          params: { path },
          body: {
            seat_id: seat!.id,
            email: String(f.get('email')).trim(),
            full_name: String(f.get('full_name')).trim(),
          },
        }),
      ),
    onSuccess: (guest) => {
      onInvited(guest.seat_id)
      refresh()
    },
  })
  const resend = useMutation({
    mutationFn: (invitation_id: string) =>
      api.POST('/api/v1/shows/{show_id}/invitations/{invitation_id}/resend', {
        params: { path: { ...path, invitation_id } },
      }),
  })
  const withdraw = useMutation({
    mutationFn: (guest: Schemas['InvitationOut']) =>
      api.DELETE('/api/v1/shows/{show_id}/invitations/{invitation_id}', {
        params: { path: { ...path, invitation_id: guest.id } },
      }),
    onSuccess: (_, guest) => {
      onWithdrawn(guest.seat_id)
      refresh()
    },
  })
  const closed =
    event.status !== 'PUBLISHED'
      ? 'Mời khách được sau khi sự kiện được duyệt, vì email mời không lấy lại được.'
      : show.cancelled_at
        ? 'Suất diễn đã huỷ nên không mời thêm khách được.'
        : null
  return (
    <section>
      <h2 className="text-xl font-bold">Khách mời</h2>
      {closed ? (
        <p className="mt-2 text-muted">{closed}</p>
      ) : seat ? (
        <form
          key={seat.id}
          className="card mt-4 space-y-4"
          onSubmit={(e) => {
            e.preventDefault()
            invite.mutate(new FormData(e.currentTarget))
          }}
        >
          <p className="font-semibold">Mời khách vào {seat.name}</p>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field
              label="Họ và tên khách"
              name="full_name"
              maxLength={200}
              required
              problem={fieldError(invite.error, 'full_name')}
            />
            <Field
              label="Email khách"
              name="email"
              type="email"
              required
              hint="Vé kèm mã QR được gửi ngay tới địa chỉ này."
              problem={fieldError(invite.error, 'email')}
            />
          </div>
          <Failure error={invite.error} />
          <Submit busy={invite.isPending}>Gửi vé mời</Submit>
        </form>
      ) : (
        <p className="mt-2 text-muted">Chọn đúng một ghế đã khoá ở trên để mời khách vào ghế đó.</p>
      )}
      <div className="mt-4 space-y-3 empty:hidden">
        {invite.isSuccess && !seat && (
          <Notice tone="good">Đã gửi vé mời tới {invite.data.guest_email}.</Notice>
        )}
        <Failure error={query.error ?? resend.error ?? withdraw.error} />
      </div>
      <ul className="mt-4 divide-y divide-line">
        {items.map((g) => (
          <li key={g.id} className="flex flex-wrap items-center justify-between gap-3 py-4">
            <div>
              <p className="font-medium">{g.guest_name}</p>
              <p className="text-sm break-all text-muted">{g.guest_email}</p>
              <p className="text-sm">
                {seatName(g.seat)}, {g.category}
              </p>
            </div>
            {g.checked_in_at ? (
              <span className="text-sm text-good">
                Đã vào cổng {clock(g.checked_in_at)}, {date(g.checked_in_at)}
              </span>
            ) : (
              !show.cancelled_at && (
                <div className="flex flex-wrap items-center gap-5">
                  <button
                    type="button"
                    className="link"
                    disabled={resend.isPending}
                    onClick={() => resend.mutate(g.id)}
                  >
                    {resend.isSuccess && resend.variables === g.id ? 'Đã gửi lại' : 'Gửi lại vé'}
                  </button>
                  <ConfirmButton
                    label="Thu hồi"
                    question="Khách được báo qua email và vé hết dùng được."
                    busy={withdraw.isPending}
                    onConfirm={() => withdraw.mutate(g)}
                  />
                </div>
              )
            )}
          </li>
        ))}
      </ul>
      <More query={query} />
    </section>
  )
}
