import { QRCodeSVG } from 'qrcode.react'
import { useState } from 'react'
import type { Schemas } from '../api/client'
import { clock, date, seatName } from '../lib/format'
import { Badge, Dialog } from './ui'

/** The code opens the gate for whoever shows it first, so it is drawn only when asked for. */
export function TicketCard({ ticket, cancelled }: { ticket: Schemas['TicketOut']; cancelled: boolean }) {
  const [open, setOpen] = useState(false)
  const used = ticket.checked_in_at
  return (
    <div className="rounded-2xl border border-line p-4">
      <p className="font-semibold">{seatName(ticket.seat)}</p>
      <p className="text-sm text-muted">{ticket.category}</p>
      <div className="mt-3">
        {cancelled ? (
          <Badge tone="bad">Suất diễn đã huỷ</Badge>
        ) : used ? (
          <Badge>
            Đã vào cổng {clock(used)}, {date(used)}
          </Badge>
        ) : (
          <button
            type="button"
            className="btn btn-primary min-h-11"
            aria-label={`Hiện mã QR, ${seatName(ticket.seat)}`}
            onClick={() => setOpen(true)}
          >
            Hiện mã QR
          </button>
        )}
      </div>
      {open && (
        <Dialog small title={seatName(ticket.seat)} onClose={() => setOpen(false)}>
          <QRCodeSVG
            value={ticket.code}
            size={320}
            marginSize={4}
            className="mx-auto h-auto max-w-full"
            role="img"
            aria-label="Mã QR để vào cổng"
          />
          <p className="mt-4 text-center text-muted">
            Đưa mã này cho nhân viên soát vé. Mỗi mã chỉ quét được một lần.
          </p>
        </Dialog>
      )}
    </div>
  )
}
