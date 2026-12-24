export type Category = { name: string; price: string }

/** What the server wants: every section of the venue in exactly one category, none empty. */
export function pricedSections(
  categories: Category[],
  sections: string[],
  chosen: Record<string, number>,
) {
  const out = categories.map((c, i) => ({
    name: c.name.trim(),
    price: Number(c.price),
    sections: sections.filter((s) => (chosen[s] ?? 0) === i),
  }))
  const names = out.map((c) => c.name)
  const twice = names.find((n, i) => n && names.indexOf(n) !== i)
  const empty = out.findIndex((c) => !c.sections.length)
  const problem = twice
    ? `Có hai hạng vé cùng tên “${twice}”.`
    : empty >= 0
      ? `Hạng ${names[empty] || empty + 1} chưa có khu nào.`
      : null
  return { categories: out, problem }
}
