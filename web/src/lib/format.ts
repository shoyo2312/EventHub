const TZ = 'Asia/Ho_Chi_Minh' // the shows', wherever the customer is

const vnd = new Intl.NumberFormat('vi-VN', { style: 'currency', currency: 'VND' })
const day = new Intl.DateTimeFormat('vi-VN', {
  weekday: 'long',
  day: '2-digit',
  month: '2-digit',
  year: 'numeric',
  timeZone: TZ,
})
const time = new Intl.DateTimeFormat('vi-VN', { hour: '2-digit', minute: '2-digit', timeZone: TZ })
const timeSeconds = new Intl.DateTimeFormat('vi-VN', { timeStyle: 'medium', timeZone: TZ })
const isoDay = new Intl.DateTimeFormat('en-CA', { timeZone: TZ }) // yyyy-mm-dd

export const money = (amount: number) => vnd.format(amount)
export const date = (iso: string) => {
  const text = day.format(new Date(iso)).replace(' ', '\u00a0') // no line ends within "Thứ Sáu"
  return text.charAt(0).toUpperCase() + text.slice(1)
}
export const clock = (iso: string) => time.format(new Date(iso))
export const clockSeconds = (iso: string) => timeSeconds.format(new Date(iso))
export const dateTime = (iso: string) => `${clock(iso)}, ${date(iso)}`
/** For <input type="datetime-local">, in Vietnam's time wherever the browser is. */
export const toInput = (iso: string) => {
  const parts = isoDay.format(new Date(iso))
  return `${parts}T${clock(iso)}`
}
/** Vietnam has no daylight saving time, so its offset is always the same. */
export const fromInput = (value: string) => `${value}:00+07:00`
export const today = () => isoDay.format(new Date())

export function duration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  const pad = (n: number) => String(n).padStart(2, '0')
  const [h, m] = [Math.floor(s / 3600), Math.floor((s % 3600) / 60)]
  return h ? `${h}:${pad(m)}:${pad(s % 60)}` : `${pad(m)}:${pad(s % 60)}`
}

export const seatName = (s: { section: string; row_label: string; number: number }) =>
  `Khu ${s.section}, hàng ${s.row_label}, ghế ${s.number}`

export const GENRES = {
  MUSIC: 'Nhạc sống',
  FAN_MEETING: 'Fan meeting',
  THEATER: 'Sân khấu & Nghệ thuật',
  SPORTS: 'Thể thao',
  COMMUNITY: 'Hội thảo & Cộng đồng',
  OTHER: 'Khác',
} as const
export type Genre = keyof typeof GENRES
export const isGenre = (value: string | null): value is Genre => !!value && value in GENRES
