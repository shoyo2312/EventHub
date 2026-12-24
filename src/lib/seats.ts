import type { Schemas } from '../api/client'

export type SeatMap = Schemas['SeatMapOut']
export const MAX_SEATS = 8

export type PickedSeat = {
  seat_id: string
  section: string
  row_label: string
  number: number
  price: number
  category: string
}

/** The first letter of each status, in the order of /seats: what /seats/status sends. */
export function letters(map: SeatMap): string {
  return map.sections
    .flatMap((s) => s.rows.flatMap((r) => r.seats.map((seat) => seat.status[0])))
    .join('')
}

/** The map with the statuses of /seats/status, which are newer. */
export function withStatus(map: SeatMap, status: string): SeatMap {
  let i = 0
  return {
    ...map,
    sections: map.sections.map((s) => ({
      ...s,
      rows: s.rows.map((r) => ({ ...r, seats: r.seats.map((x) => ({ ...x, status: status[i++]! })) })),
    })),
  }
}

/** Each section with where its seats start in the status string, its price and seats left. */
export function sections(map: SeatMap, status: string) {
  const categories = new Map(map.categories.map((c, i) => [c.id, { ...c, index: i }]))
  let offset = 0
  return map.sections.map((s) => {
    const start = offset
    const rows = s.rows.map((r) => {
      const row = { ...r, start: offset }
      offset += r.seats.length
      return row
    })
    // A section belongs to one category: that is how organizers price a show.
    const category = categories.get(s.rows[0]?.seats[0]?.category_id ?? '')
    const free = [...status.slice(start, offset)].filter((l) => l === 'A').length
    return { name: s.section, rows, category, free, total: offset - start }
  })
}

/** Which of the picked seats someone else took meanwhile. */
export function lost(map: SeatMap, status: string, picked: Iterable<string>): Set<string> {
  const wanted = new Set(picked)
  const gone = new Set<string>()
  if (!wanted.size) return gone
  let i = 0
  for (const s of map.sections)
    for (const r of s.rows)
      for (const seat of r.seats) {
        if (status[i] !== 'A' && wanted.has(seat.seat_id)) gone.add(seat.seat_id)
        i++
      }
  return gone
}
