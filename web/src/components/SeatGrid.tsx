import { useEffect, useRef, type KeyboardEvent, type ReactNode } from 'react'

const seatsOf = (row: Element) => [...row.querySelectorAll<HTMLElement>('button:enabled')]

function move(e: KeyboardEvent<HTMLElement>) {
  const step = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[e.key]
  const seat = e.target as HTMLElement
  const row = seat.closest('[role=group]')
  if (!step || !row || e.altKey || e.ctrlKey || e.metaKey) return
  e.preventDefault() // or the page scrolls
  if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
    const seats = seatsOf(row)
    return seats[seats.indexOf(seat) + step]?.focus()
  }
  const { left } = seat.getBoundingClientRect()
  const away = (other: Element) => Math.abs(other.getBoundingClientRect().left - left)
  const rows = [...e.currentTarget.querySelectorAll('[role=group]')]
  for (let at = rows.indexOf(row) + step; rows[at]; at += step) {
    const nearest = seatsOf(rows[at]!).sort((a, b) => away(a) - away(b))[0]
    if (nearest) return nearest.focus()
  }
}

/**
 * The frame around rows of seats, which are buttons with `tabIndex={-1}`. Arrow keys go from seat to
 * seat and Tab leaves: a section has up to 1,000 seats, and whatever comes after them would be as
 * many presses away.
 */
export function SeatGrid(props: {
  rows: { row_label: string }[]
  children: ReactNode
  color?: string
}) {
  const { rows, children, color } = props
  // Seats stand under each other, so one long name makes room beside every row.
  const label = rows.some((r) => r.row_label.length > 4) ? '[--label:5rem]' : ''
  const grid = useRef<HTMLDivElement>(null)
  /** The one seat Tab stops at. React writes `tabIndex` once and then leaves it alone. */
  const stopAt = (seat: Element | null) => {
    grid.current!.querySelector('[tabindex="0"]')?.setAttribute('tabindex', '-1')
    seat?.setAttribute('tabindex', '0')
  }
  useEffect(() => {
    // At first, and when someone else has taken that seat.
    if (!grid.current!.querySelector('button:enabled[tabindex="0"]'))
      stopAt(grid.current!.querySelector('button:enabled'))
  })
  return (
    <div
      ref={grid}
      className={`group mt-5 overflow-x-auto rounded-3xl border border-line p-4 scroll-pl-[calc(var(--label,3rem)+1rem)] [&_button:focus-visible]:outline-3 [&_button:focus-visible]:outline-ink ${label}`}
      style={{ color }}
      onKeyDown={move}
      onFocus={(e) => e.target !== e.currentTarget && stopAt(e.target)}
    >
      <p className="sr-only text-sm text-muted group-has-focus-visible:not-sr-only group-has-focus-visible:pb-3">
        Phím mũi tên để đi giữa các ghế, phím cách để chọn.
      </p>
      <div className="mx-auto w-max space-y-1.5">{children}</div>
    </div>
  )
}
