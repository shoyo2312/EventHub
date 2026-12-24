/** `npm run seed`: events to look at while working on the website. Pictures are drawn here. */
import { test } from '@playwright/test'
import { newEvent, type NewEvent } from './world'

const EVENTS: (NewEvent & { colors: string })[] = [
  {
    title: 'Đêm nhạc Mùa Đông Hà Nội',
    genre: 'MUSIC',
    city: 'Hà Nội',
    venue: 'Nhà hát Hồ Gươm',
    days: [9, 10],
    queue: true,
    colors: '#14213d, #d63a12',
    description:
      'Hai đêm nhạc với dàn nhạc 24 người.\n\nCửa mở trước giờ diễn 60 phút. Khán giả đến muộn chờ hết bài đầu mới vào.',
    sections: ['A', 'B', 'C', 'D', 'E', 'F'].map((section, i) => ({
      section,
      rows: Array.from({ length: 8 + i }, (_, r) => ({ row_label: `${r + 1}`, seats: 14 + i * 2 })),
    })),
    categories: [
      { name: 'VIP', price: 3_000_000, sections: ['A', 'B'] },
      { name: 'Hạng 1', price: 1_800_000, sections: ['C', 'D'] },
      { name: 'Hạng 2', price: 900_000, sections: ['E', 'F'] },
    ],
  },
  { title: 'Kịch nói: Chuyến tàu cuối', genre: 'THEATER', city: 'TP. Hồ Chí Minh', venue: 'Sân khấu 5B', days: [14], colors: '#3d1f47, #c9762b' },
  { title: 'Chung kết bóng rổ sinh viên', genre: 'SPORTS', city: 'Đà Nẵng', venue: 'Cung thể thao Tiên Sơn', days: [20], colors: '#0b3d2e, #e0a100' },
  { title: 'Fan meeting: Gặp gỡ đầu năm', genre: 'FAN_MEETING', city: 'TP. Hồ Chí Minh', venue: 'Nhà hát Hòa Bình', days: [25], queue: true, saleStartsAt: new Date(Date.now() + 3 * 86_400_000).toISOString(), colors: '#5b1a3a, #f08a5d' },
  { title: 'Hội thảo Thiết kế và Con người', genre: 'COMMUNITY', city: 'Hà Nội', venue: 'Trung tâm Hội nghị', days: [32], colors: '#1b3a4b, #4d9078' },
]

for (const { colors, ...event } of EVENTS)
  test(event.title, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 720 })
    await page.setContent(
      `<body style="margin:0;height:100vh;display:grid;align-content:end;padding:64px;box-sizing:border-box;
        background:linear-gradient(135deg,${colors});color:#fff;font:700 76px/1.1 sans-serif">
        <p style="font-size:28px;margin:0 0 20px;opacity:.8">${event.venue}</p>${event.title}</body>`,
    )
    const poster = await page.screenshot({ type: 'jpeg' })
    const block = (name: string) =>
      `<div style="background:#ffffff22;border-radius:12px;padding:44px;text-align:center">Khu ${name}</div>`
    await page.setContent(
      `<body style="margin:0;height:100vh;padding:48px;box-sizing:border-box;background:#14131a;color:#fff;font:600 28px sans-serif">
        <div style="background:#d63a12;border-radius:12px;padding:24px;text-align:center;margin-bottom:40px">SÂN KHẤU</div>
        <div style="display:grid;grid-template-columns:repeat(2,1fr);gap:20px">
        ${(event.sections ?? [{ section: 'A' }, { section: 'B' }]).map((s) => block(s.section)).join('')}</div></body>`,
    )
    await newEvent({ ...event, poster, seatMap: await page.screenshot({ type: 'jpeg' }) })
  })
