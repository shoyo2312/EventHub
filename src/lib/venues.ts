/** Rows of a section that are alike: "A, rows 1 to 10, 20 seats each". */
export type RowGroup = { section: string; from: string; to: string; seats: string }

/** Row names from..to: numbers, or single letters. Empty `to`: that one row, whatever its name. */
function rowNames(from: string, to: string): string[] | null {
  if (!to || to === from) return from ? [from] : null
  const letters = /^[A-Z]$/.test(from) && /^[A-Z]$/.test(to)
  if (!letters && !(/^\d{1,4}$/.test(from) && /^\d{1,4}$/.test(to))) return null
  const [a, b] = letters ? [from.charCodeAt(0), to.charCodeAt(0)] : [Number(from), Number(to)]
  if (a > b) return null
  return Array.from({ length: b - a + 1 }, (_, i) =>
    letters ? String.fromCharCode(a + i) : String(a + i),
  )
}

/** What the server wants: each section once, with every row by name. Order is kept. */
export function venueSections(groups: RowGroup[]) {
  const sections = new Map<string, { row_label: string; seats: number }[]>()
  let total = 0
  let problem: string | null = null
  for (const g of groups) {
    const section = g.section.trim()
    const names = rowNames(g.from.trim().toUpperCase(), g.to.trim().toUpperCase())
    const seats = Number(g.seats)
    if (!section || !names || !(seats >= 1)) {
      problem ??= `Nhóm ${groups.indexOf(g) + 1}: điền tên khu, số ghế, và hàng bằng số (1 đến 10) hoặc chữ (A đến F).`
      continue
    }
    const rows = sections.get(section) ?? []
    const twice = names.find((n) => rows.some((r) => r.row_label === n))
    if (twice) problem ??= `Khu ${section} có hai hàng ${twice}.`
    rows.push(...names.map((row_label) => ({ row_label, seats })))
    if (rows.length > 200) problem ??= `Khu ${section} có quá 200 hàng.`
    sections.set(section, rows)
    total += names.length * seats
  }
  if (total > 100_000) problem ??= 'Một địa điểm có tối đa 100.000 ghế.'
  return { sections: [...sections].map(([section, rows]) => ({ section, rows })), total, problem }
}
