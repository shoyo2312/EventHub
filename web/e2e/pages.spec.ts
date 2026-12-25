import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { expect, findPayment, openSection, seat, signIn, test, type Page } from './test'
import { ADMIN_SITE } from './where'
import { admin, buy, call, newEvent, newOrganizer, transfer } from './world'

const axe = readFileSync(createRequire(import.meta.url).resolve('axe-core/axe.min.js'), 'utf8')

/**
 * Every page has a title that says which page it is, one main heading, nothing wider than the
 * screen, an end that no bar covers, and no mistake that axe can find: names for screen readers,
 * contrast, order of headings, targets large enough to press. And no field that Safari on an iPhone,
 * which these tests do not open, would draw 25 pixels high and wider than its box, or zoom the page
 * in for.
 */
async function look(page: Page, title: string | RegExp) {
  await expect.soft(page).toHaveTitle(title)
  await expect.soft(page.locator('h1'), `headings of ${title}`).toHaveCount(1)
  await page.evaluate(axe)
  const wrong = await page.evaluate(async () => {
    const runOnly = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa', 'best-practice']
    const { violations } = await (window as any).axe.run(document, { runOnly })
    // Not innerWidth: a phone zooms out until all of a page that is too wide fits.
    const wide = document.documentElement.scrollWidth - document.documentElement.clientWidth
    const odd = [...document.querySelectorAll('select, textarea, input')].filter((field) => {
      const { appearance, fontSize } = getComputedStyle(field)
      if (field.matches('[type=checkbox], [type=radio], [type=file]')) return false
      return (
        parseFloat(fontSize) < 16 ||
        (field.matches('select, [type^=date]') && appearance !== 'none')
      )
    })
    const last = document.querySelector('footer a:last-child')!
    const from = scrollY
    scrollTo({ top: document.body.scrollHeight, behavior: 'instant' })
    const { x, y, width, height } = last.getBoundingClientRect()
    const covers = document.elementFromPoint(x + width / 2, y + height / 2)
    scrollTo({ top: from, behavior: 'instant' })
    return [
      ...(covers === last || document.querySelector('dialog[open]')
        ? []
        : ['the end of the page is covered']),
      ...violations.flatMap((v: any) =>
        v.nodes.map((n: any) => `${v.id}: ${n.html.slice(0, 200)}`),
      ),
      ...(wide > 0 ? [`${wide} pixels wider than the screen`] : []),
      ...odd.map((field) => `not for an iPhone: ${field.outerHTML.slice(0, 200)}`),
    ]
  })
  expect.soft(wrong, `${title} at ${page.url()}`).toEqual([])
}

test('what everyone sees', async ({ page }) => {
  const event = await newEvent({ title: 'Đêm nhạc để xem' })
  const open = async (path: string, title: string | RegExp) => {
    await page.goto(path)
    await look(page, title)
  }
  await page.goto('/')
  await expect(page.getByRole('article').first()).toBeVisible()
  await look(page, 'EventHub | Mua vé concert và sự kiện')
  await page.goto('/?q=khong-co-gi-nhu-vay')
  await expect(page.getByText('Không có suất diễn nào khớp')).toBeVisible()
  await look(page, 'Kết quả cho “khong-co-gi-nhu-vay” | EventHub')
  await open(`/events/${event.id}`, 'Đêm nhạc để xem | EventHub')
  await open('/events/khong-co', 'Không tìm thấy trang | EventHub')
  await open('/nowhere', 'Không tìm thấy trang | EventHub')
  await open('/login', 'Đăng nhập | EventHub')
  await open('/register', 'Tạo tài khoản | EventHub')
  await open('/forgot-password', 'Quên mật khẩu | EventHub')
  await open('/verify-email', 'Xác minh email | EventHub')
  await open('/reset-password#token=x', 'Đặt lại mật khẩu | EventHub')
  await open('/change-email#token=x', 'Đổi email | EventHub')
  await open('/terms', 'Điều khoản sử dụng | EventHub')
  await open('/privacy', 'Chính sách dữ liệu | EventHub')
})

const MORE = Array.from({ length: 10 }, (_, i) => `Khán đài Tây Nam ${i + 1}`)

test('what a customer sees', async ({ page }) => {
  const [event, queued] = await Promise.all([
    newEvent({
      title: 'Mua thử',
      // Whatever organizers write, no page gets wider than a phone.
      description: 'W'.repeat(120),
      venue: 'Trung tâm Hội nghị và Triển lãm Quốc tế Sài Gòn, sảnh A1 và A2',
      city: 'Thành phố Hồ Chí Minh',
      days: [200, 201],
      sections: ['A', 'B', ...MORE].map((section) => ({
        section,
        rows: [{ row_label: '1', seats: 10 }],
      })),
      categories: [
        {
          name: 'VIP, gặp gỡ và chụp ảnh cùng nghệ sĩ sau chương trình',
          price: 125_000_000,
          sections: ['A'],
        },
        { name: 'Thường', price: 800_000, sections: ['B'] },
        ...MORE.map((name) => ({ name, price: 500_000, sections: [name] })),
      ],
    }),
    newEvent({
      title: 'Xếp hàng',
      queue: true,
      saleStartsAt: new Date(Date.now() + 6e5).toISOString(),
    }),
  ])
  const { token } = await buy(event.showId, ['A-1-1', 'A-1-2'])

  await signIn(page, '/tickets', token)
  await expect(page.getByRole('button', { name: /^Hiện mã QR/ }).first()).toBeVisible()
  await look(page, 'Vé của tôi | EventHub')
  await page
    .getByRole('button', { name: /^Hiện mã QR/ })
    .first()
    .click()
  await look(page, 'Vé của tôi | EventHub')
  await page.goto('/orders')
  await page.getByRole('link', { name: 'Mua thử' }).waitFor()
  await look(page, 'Đơn hàng | EventHub')
  await page.getByRole('link', { name: 'Mua thử' }).click()
  await look(page, 'Đã thanh toán: Mua thử | EventHub')
  await page.goto('/account')
  await look(page, 'Tài khoản | EventHub')

  await page.goto(`/events/${event.id}`)
  await page.getByText('WWW').waitFor()
  const buyNow = page.getByRole('link', { name: 'Mua vé ngay' }).filter({ visible: true })
  await expect.soft(buyNow, 'on the first screen, however many prices there are').toBeInViewport()
  await look(page, 'Mua thử | EventHub')
  const buying = 'Mua vé: Mua thử | EventHub'
  await page.goto(`/events/${event.id}/buy/${event.showId}`)
  await page.getByRole('button', { name: /^Khu A / }).waitFor()
  await look(page, buying)
  await openSection(page, 'A')
  await seat(page, 'A-1-5').click()
  await look(page, buying)
  await page.getByRole('button', { name: 'Giữ ghế' }).click()
  await page.getByRole('button', { name: 'Thanh toán' }).waitFor()
  await look(page, buying)
  await page.getByRole('button', { name: 'Thanh toán' }).click()
  await page.getByRole('button', { name: 'Huỷ đơn và chọn ghế khác' }).click()
  await look(page, 'Chờ thanh toán: Mua thử | EventHub')

  // Everything an account can be asked to do, in the bars above every page.
  await page.route('**/api/v1/me', async (r) => {
    const me = await (await r.fetch()).json()
    await r.fulfill({ json: { ...me, email_undeliverable: true, terms_outdated: true } })
  })
  await page.goto(`/events/${queued.id}/buy/${queued.showId}`)
  await page.getByText('bốc thăm ngẫu nhiên').waitFor()
  await look(page, 'Phòng chờ: Xếp hàng | EventHub')
  await page.route('**/api/v1/queue/*', (r) =>
    r.fulfill({ json: { status: 'WAITING', position: 1234, poll_after_ms: 20_000 } }),
  )
  await page.reload()
  await page.getByText('Số người trước bạn').waitFor()
  await look(page, 'Còn 1.234 người trước bạn: Xếp hàng | EventHub')
})

test('what organizers and gate staff see', async ({ page }) => {
  const event = await newEvent({ title: 'Tối nay xem', days: [0.1] })
  const { codes } = await buy(event.showId, ['A-1-1'])
  const { id } = await call('POST', '/events', {
    token: event.organizer,
    json: { title: 'Bản nháp để xem', genre: 'MUSIC', description: '' },
  })

  await signIn(page, '/organizer', event.organizer)
  await page.getByRole('link', { name: 'Bản nháp để xem' }).first().waitFor()
  await look(page, 'Ban tổ chức | EventHub')
  await page.goto(`/organizer/events/${id}`)
  await page.getByLabel('Mô tả').waitFor()
  await look(page, 'Bản nháp để xem | Ban tổ chức')
  await page.goto(`/organizer/events/${id}/shows/new`)
  await page.getByLabel('Địa điểm').selectOption({ index: 1 })
  await page.getByRole('button', { name: 'Thêm hạng vé' }).click()
  await look(page, 'Thêm suất diễn | Ban tổ chức')

  const show = `/organizer/events/${event.id}/shows/${event.showId}`
  const title = /^Tối nay xem, \d\d:\d\d, .+ \| Ban tổ chức$/
  await page.goto(show)
  await page.getByRole('heading', { name: 'Doanh thu' }).waitFor()
  await look(page, title)
  await page.goto(`${show}?tab=seats`)
  await openSection(page, 'A,')
  await page.getByRole('button', { name: 'Chọn cả hàng 2' }).click()
  await page.getByRole('button', { name: 'Khoá ghế' }).click()
  await page.getByRole('button', { name: 'Khu A, hàng 2, ghế 4, Đã khoá' }).click()
  await page.getByLabel('Họ và tên khách').waitFor()
  await look(page, title)
  await page.goto(`${show}?tab=settings`)
  await page.getByLabel('Giờ diễn').waitFor()
  await look(page, title)

  await page.goto('/gate')
  await page.getByRole('link', { name: 'Tối nay xem' }).first().waitFor()
  await look(page, 'Soát vé | EventHub')
  await page.goto(`/gate/${event.showId}`)
  await page.getByLabel('Nhập mã').fill(codes[0]!)
  await page.keyboard.press('Enter')
  await page.getByText('Mời vào').waitFor()
  await look(page, 'Soát vé: Tối nay xem | EventHub')
  await page.getByLabel('Nhập mã').fill(codes[0]!)
  await page.keyboard.press('Enter')
  await page.getByText('Vé đã dùng').waitFor()
  await page.getByRole('button', { name: 'Hoàn tác lượt quét' }).click()
  await look(page, 'Soát vé: Tối nay xem | EventHub')
})

test('what admins see', async ({ page }) => {
  const [event, pending] = await Promise.all([
    newEvent({ title: 'Đã duyệt để xem' }),
    newEvent({ title: 'Chờ duyệt để xem', pending: true }),
    newOrganizer(),
  ])
  const { reference } = await buy(event.showId, ['A-1-1'])
  const note = `ghi sai ${reference.slice(3)}`
  await transfer(123_000, note)

  await signIn(page, `${ADMIN_SITE}/admin/events`, await admin())
  await page.getByRole('listitem').first().waitFor()
  await look(page, 'Sự kiện | Quản trị')
  const open = (path: string) => page.goto(`${ADMIN_SITE}/admin/${path}`)
  await open(`events/${pending.id}`)
  await page.getByRole('button', { name: 'Duyệt sự kiện' }).click()
  await page.getByRole('button', { name: 'Trả lại để sửa' }).click()
  await page.getByText('Ban tổ chức: ').waitFor()
  await look(page, 'Chờ duyệt để xem | Quản trị')
  await open(`events/${event.id}/shows/${event.showId}`)
  await page.getByRole('button', { name: 'Huỷ suất diễn' }).click()
  await page.getByRole('heading', { name: 'Doanh thu' }).waitFor()
  await look(page, /^Đã duyệt để xem, \d\d:\d\d, .+ \| Quản trị$/)
  await open(`orders?q=${reference}`)
  await page.getByRole('link', { name: reference }).waitFor()
  await look(page, 'Đơn hàng | Quản trị')
  // That search is not one for events, and admins buy nothing.
  await expect.soft(page.getByRole('searchbox', { name: 'Tìm sự kiện' })).toHaveValue('')
  await expect.soft(page.getByText('để mua được vé')).toHaveCount(0)
  await page.getByRole('link', { name: reference }).click()
  await page.getByRole('button', { name: 'Huỷ đơn' }).click()
  await page.getByText('Duyệt sự kiện').or(page.getByText('Chưa quản trị nào')).first().waitFor()
  await look(page, `${reference} | Quản trị`)
  await open('payments')
  const line = await findPayment(page, note)
  await line.getByLabel('Của đơn nào?').fill(reference)
  await line.getByRole('button', { name: 'Tìm đơn' }).click()
  await line.getByRole('button', { name: 'Gắn vào đơn này' }).click()
  await look(page, 'Khoản chuyển lạc | Quản trị')
  await open('venues')
  await page.getByRole('button', { name: 'Thêm địa điểm' }).click()
  await look(page, 'Địa điểm | Quản trị')
  await open('users?email=btc-')
  await page
    .getByLabel(/^Quyền của btc-/)
    .first()
    .selectOption('admin')
  await look(page, 'Người dùng | Quản trị')
  await open('outbox')
  await page.getByRole('heading', { name: 'Email lỗi' }).waitFor()
  await look(page, 'Email lỗi | Quản trị')
})
