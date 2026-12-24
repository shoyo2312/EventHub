import { comeBackLater, expect, test, type Page } from './test'
import { ADMIN_SITE, API, SITE } from './where'
import {
  admin,
  buy,
  call,
  newCustomer,
  newEmail,
  newEvent,
  order,
  PASSWORD,
  transfer,
} from './world'

test.use({ baseURL: ADMIN_SITE })

const signIn = async (page: Page, path: string, token?: string) => {
  const t = token ?? (await admin())
  await page.addInitScript((x) => localStorage.setItem('eventhub.token', x), t)
  await page.goto(path)
}
const title = (what: string) => `${what} ${newEmail('x').slice(2, 10)}`
const write = async (page: Page, label: string, note: string) => page.getByLabel(label).fill(note)

test('an event is sent back with a reason, then another is approved', async ({ page }) => {
  const [bad, good] = await Promise.all([
    newEvent({ title: title('Sơ sài'), pending: true }),
    newEvent({ title: title('Đầy đủ'), pending: true }),
  ])
  await signIn(page, `/admin/events/${bad.id}`)
  await expect(page.getByText(/Ban tổ chức: .+ \(btc-.+@example\.com\)/)).toBeVisible()
  await expect(page.getByText('Chưa có poster, sơ đồ chỗ ngồi.')).toBeVisible()
  await page.getByRole('button', { name: 'Trả lại để sửa' }).click()
  await write(page, 'Cần sửa gì', 'Thiếu tên nghệ sĩ')
  await page.getByRole('button', { name: 'Trả lại để sửa' }).click()
  await expect(page.getByText('Lý do đã trả lại: Thiếu tên nghệ sĩ')).toBeVisible()
  await expect(page.getByText('Trả lại sự kiện')).toBeVisible() // the log

  await page.goto(`/admin/events/${good.id}`)
  await page.getByRole('button', { name: 'Duyệt sự kiện' }).click()
  expect((await fetch(`${API}/api/v1/events/${good.id}`)).status).toBe(404)
  await page.getByRole('button', { name: 'Duyệt sự kiện' }).click()
  await expect(page.getByRole('link', { name: 'Xem trang bán vé' })).toBeVisible()
  await page.getByRole('button', { name: 'Sửa nội dung' }).click()
  await write(page, 'Mô tả', 'Quản trị đã sửa lỗi chính tả.')
  await page.getByRole('button', { name: 'Lưu nội dung' }).click()
  await page.getByRole('button', { name: 'Xong' }).click()
  await expect(page.getByText('Mô tả trước: Một đêm diễn để thử.')).toBeVisible() // the log
  await expect(page.getByText('Mô tả sau: Quản trị đã sửa lỗi chính tả.')).toBeVisible()
})

test('losing the network for a while keeps the note being written', async ({ page }) => {
  const event = await newEvent({ title: title('Rớt mạng'), pending: true })
  await page.clock.install()
  await signIn(page, `/admin/events/${event.id}`)
  await page.getByRole('button', { name: 'Trả lại để sửa' }).click()
  await write(page, 'Cần sửa gì', 'Đang viết')
  await page.route('**/api/v1/**', (r) => r.abort())
  await comeBackLater(page)
  await expect(page.getByLabel('Cần sửa gì')).toHaveValue('Đang viết')
})

test('a show is repriced, moved, then cancelled, and its money goes back', async ({ page }) => {
  const event = await newEvent({ title: title('Dời rồi huỷ') })
  const sold = await buy(event.showId, ['A-1-1', 'A-1-2'])
  await signIn(page, `/admin/events/${event.id}/shows/${event.showId}`)
  await expect(page.getByRole('row', { name: /^VIP 5.000.000 ₫ 2 0$/ })).toBeVisible()

  await page.getByLabel('Giá (đồng)').first().fill('3000000')
  await page.getByRole('button', { name: 'Lưu', exact: true }).first().click()
  await expect(page.getByRole('button', { name: 'Đã lưu' })).toBeVisible()

  await page.getByLabel('Giờ diễn mới').fill('2027-11-20T19:30')
  await page.getByRole('button', { name: 'Dời suất diễn' }).click()
  await expect(page.getByText('Dời sang 19:30, Thứ Bảy, 20/11/2027')).toBeVisible()
  await page.getByRole('button', { name: 'Dời suất diễn' }).click()
  await expect(page.getByText('Đã dời.')).toBeVisible()
  await expect(page.getByRole('heading', { name: /^19:30/ })).toBeVisible()
  await expect(page.getByText('Giá sau: 3.000.000 ₫')).toBeVisible()
  await expect(page.getByText('Giờ diễn sau: 19:30, Thứ Bảy, 20/11/2027')).toBeVisible()

  await page.getByRole('button', { name: 'Huỷ suất diễn' }).click()
  await write(page, 'Lý do huỷ', 'Ca sĩ ốm')
  await page.getByRole('button', { name: 'Huỷ suất diễn' }).click()
  await expect(page.getByText('Suất diễn này đã bị huỷ.')).toBeHidden() // the box is not ticked
  await page.getByLabel('Tôi hiểu suất diễn đã huỷ').check()
  await page.getByRole('button', { name: 'Huỷ suất diễn' }).click()
  await expect(page.getByText('Suất diễn này đã bị huỷ.')).toBeVisible()

  await page.goto(`/admin/orders?q=${sold.reference.toLowerCase()}`)
  await page.getByRole('link', { name: sold.reference }).click()
  await expect(page.getByText('Chờ hoàn tiền').first()).toBeVisible()
  await page.getByRole('button', { name: 'Đánh dấu đã hoàn tiền' }).click()
  await expect(page.getByText('Hãy chuyển trả 5.000.000 ₫')).toBeVisible()
  await write(page, 'Mã giao dịch hoàn tiền', 'FT26358000001')
  await page.getByLabel('Tôi đã chuyển trả').check()
  await page.getByRole('button', { name: 'Đánh dấu đã hoàn tiền' }).click()
  await expect(page.getByText('Đã hoàn tiền', { exact: true })).toBeVisible()
  await expect(page.getByText('Ghi chú: FT26358000001')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Đánh dấu đã hoàn tiền' })).toHaveCount(0)
})

test('one order is found by email, its tickets sent again, and cancelled', async ({ page }) => {
  const event = await newEvent({ title: title('Mua nhầm') })
  const sold = await buy(event.showId, ['B-1-1'])
  await signIn(page, '/admin/orders')
  await page.getByLabel('Mã chuyển khoản, hoặc email của khách').fill(sold.email)
  await page.getByRole('button', { name: 'Tìm', exact: true }).click()
  await page.getByRole('link', { name: sold.reference }).click()
  await expect(page.getByText('Khu B, hàng 1, ghế 1')).toBeVisible()
  await expect(page.getByText('Có vé, chưa dùng')).toBeVisible()
  await page.getByRole('button', { name: 'Gửi lại vé' }).click()
  await expect(page.getByText(`Vé sẽ được gửi lại tới ${sold.email}`)).toBeVisible()
  await page.getByRole('button', { name: 'Huỷ đơn' }).click()
  await write(page, 'Lý do huỷ', 'Mua nhầm ngày')
  await page.getByLabel('Tôi hiểu vé đã huỷ').check()
  await page.getByRole('button', { name: 'Huỷ đơn' }).click()
  await expect(page.getByText('Chờ hoàn tiền').first()).toBeVisible()
  await expect(page.getByText('Không có vé')).toBeVisible()
  await expect(page.getByText('Huỷ đơn', { exact: true })).toBeVisible() // the log
})

test('an order a little short is accepted', async ({ page }) => {
  const event = await newEvent({ title: title('Thiếu phí') })
  const bought = await order(event.showId, ['B-2-1'])
  await transfer(790_000, bought.reference)
  // The customer gives up: with money in it, an admin decides.
  await call('POST', `/orders/${bought.order.id}/cancel`, { token: bought.token })
  await signIn(page, `/admin/orders/${bought.order.id}`)
  await page.getByRole('button', { name: 'Chấp nhận đơn' }).click()
  await expect(page.getByText('Khách chuyển thiếu 10.000 ₫')).toBeVisible()
  await write(page, 'Vì sao chấp nhận', 'Ngân hàng trừ phí')
  await page.getByRole('button', { name: 'Chấp nhận đơn' }).click()
  await expect(page.getByText('Đã thanh toán')).toBeVisible()
  await expect(page.getByText('Còn thiếu: 10.000 ₫')).toBeVisible()
})

test('a transfer with a mistyped reference is given to its order', async ({ page }) => {
  const event = await newEvent({ title: title('Ghi sai mã') })
  const bought = await order(event.showId, ['B-3-1'])
  const typo = `${bought.reference.slice(0, -1)}0 chuyen tien`
  await transfer(801_000, typo)
  await signIn(page, '/admin/payments')
  const line = page.getByRole('listitem').filter({ hasText: typo })
  // Oldest first, and other tests leave some too.
  const more = page.getByRole('button', { name: 'Xem thêm' })
  await expect(page.getByText('Nội dung:').first()).toBeVisible()
  while (!(await line.count())) await more.click({ timeout: 5000 })
  await expect(line.getByText('Chưa biết của đơn nào')).toBeVisible()
  await line.getByLabel('Của đơn nào?').fill(bought.email)
  await line.getByRole('button', { name: 'Tìm đơn' }).click()
  await expect(line.getByText('khác với số còn thiếu của đơn này')).toBeVisible()
  await line.getByRole('button', { name: 'Gắn vào đơn này' }).click()
  await line.getByLabel('Vì sao là đơn này').fill('Sai chữ cuối')
  await line.getByRole('button', { name: 'Gắn vào đơn này' }).click()

  // Paid, and 1,000 too much: the surplus still waits for someone to send it back.
  await expect(line.getByText('Chuyển thừa')).toBeVisible()
  await line.getByRole('button', { name: 'Đánh dấu đã xử lý' }).click()
  await expect(line.getByText('hãy chuyển 1.000 ₫')).toBeVisible()
  await line.getByLabel('Đã xử lý thế nào').fill('Đã trả lại 1.000')
  await line.getByRole('button', { name: 'Đánh dấu đã xử lý' }).click()
  await expect(line).toHaveCount(0)
  const now = await call('GET', `/orders/${bought.order.id}`, { token: bought.token })
  expect(now.status).toBe('PAID')
})

test('a venue is made from groups of rows, and deleted while no show uses it', async ({ page }) => {
  const [free, used] = [title('Nhà hát'), title('Đang dùng')]
  await newEvent({ title: title('Ở đây'), venue: used })
  await signIn(page, '/admin/venues')
  await page.getByRole('button', { name: 'Thêm địa điểm' }).click()
  await page.getByLabel('Tên', { exact: true }).fill(free)
  await page.getByLabel('Địa chỉ').fill('1 Tràng Tiền')
  await page.getByLabel('Thành phố').fill('Hà Nội')
  await page.getByRole('button', { name: 'Thêm nhóm hàng' }).click()
  await expect(page.getByText('Nhóm 2: điền tên khu')).toBeVisible()
  const second = page.getByRole('group', { name: 'Nhóm hàng 2' })
  await second.getByLabel('Khu').fill('B')
  await second.getByLabel('Từ hàng').fill('A')
  await second.getByLabel('Đến hàng').fill('C')
  await second.getByLabel('Ghế mỗi hàng').fill('5')
  await expect(page.getByText('2 khu, 215 ghế.')).toBeVisible()
  await page.getByRole('button', { name: 'Tạo địa điểm' }).click()

  const line = page.getByRole('listitem').filter({ hasText: free })
  await expect(line.getByText('215 ghế: khu A 200, khu B 15')).toBeVisible()
  await line.getByRole('button', { name: 'Xoá' }).click()
  await line.getByRole('button', { name: 'Xoá' }).click()
  await expect(line).toHaveCount(0)
  const busy = page.getByRole('listitem').filter({ hasText: used })
  await busy.getByRole('button', { name: 'Xoá' }).click()
  await busy.getByRole('button', { name: 'Xoá' }).click()
  await expect(busy.getByText('đang có suất diễn')).toBeVisible()
})

test('roles are given only to verified accounts', async ({ page }) => {
  const [person, stranger] = [await newCustomer(newEmail('nhansu')), newEmail('chuaxacminh')]
  await call('POST', '/auth/register', {
    headers: { 'X-Forwarded-For': `10.9.${Date.now() % 250}.${Math.floor(Math.random() * 250)}` },
    json: { email: stranger, password: PASSWORD, full_name: 'Người lạ', terms_version: 'dev' },
  })
  await signIn(page, '/admin/users')
  await page.getByLabel('Email, hoặc phần đầu').fill(person.email.slice(0, -5))
  await page.getByRole('button', { name: 'Tìm', exact: true }).click()
  await page.getByLabel(`Quyền của ${person.email}`).selectOption('organizer')
  await page.getByRole('button', { name: 'Đổi thành Ban tổ chức' }).click()
  await page.getByRole('button', { name: 'Đổi thành Ban tổ chức' }).click()
  await expect(page.getByText('Đã đổi quyền.')).toBeVisible()
  expect((await call('GET', '/me', { token: person.token })).role).toBe('organizer')

  await page.goto(`/admin/users?email=${stranger}`)
  await page.getByLabel(`Quyền của ${stranger}`).selectOption('admin')
  await page.getByRole('button', { name: 'Đổi thành Quản trị' }).click()
  await page.getByRole('button', { name: 'Đổi thành Quản trị' }).click()
  await expect(page.getByText('phải xác minh email trước')).toBeVisible()

  await page.goto('/admin/users?email=web-admin@example.com')
  await expect(page.getByLabel('Quyền của web-admin@example.com')).toBeDisabled()
})

test('only admins get in, and only at the address for admins', async ({ page, browser }) => {
  const { token } = await newCustomer()
  await signIn(page, '/admin', token)
  await expect(page.getByText('chỉ dành cho quản trị')).toBeVisible()

  // The customers' host name, where nginx hides the admin API.
  const elsewhere = await browser.newPage({ baseURL: SITE })
  await elsewhere.route('**/api/v1/admin/**', (r) => r.fulfill({ status: 404, body: '' }))
  await signIn(elsewhere, '/admin')
  await expect(elsewhere.getByText('chỉ mở được ở địa chỉ riêng')).toBeVisible()
})

test('at the address for admins, pages and API share one host name', async ({ page }) => {
  const hosts = new Set<string>()
  page.on('request', (r) => r.url().includes('/api/') && hosts.add(new URL(r.url()).host))
  await page.goto('/admin')
  await page.getByLabel('Email').fill('web-admin@example.com')
  await page.getByLabel('Mật khẩu').fill('local admin for tests')
  await page.getByRole('button', { name: 'Đăng nhập' }).click()
  await expect(page.getByRole('heading', { name: 'Sự kiện' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Khoản chuyển lạc' })).toBeVisible()
  expect([...hosts]).toEqual([new URL(ADMIN_SITE).host])
})

test('an email the worker gave up on is tried again', async ({ page }) => {
  // The worker gives up after 15 tries over a day: too long to wait for, so the list is made up.
  const job = {
    id: 'b0a7c0de-0000-4000-8000-000000000001',
    event_type: 'TicketsIssued',
    aggregate_id: 'b0a7c0de-0000-4000-8000-000000000002',
    attempts: 15,
    last_error: 'SMTPConnectError: 421',
    created_at: '2026-12-23T08:00:00+07:00',
    processed_at: null,
    failed_at: '2026-12-24T08:00:00+07:00',
  }
  let retried = ''
  await page.route('**/api/v1/admin/outbox**', (r) => {
    if (r.request().method() === 'POST') retried = r.request().url()
    return r.fulfill({
      json:
        r.request().method() === 'POST' ? job : { items: retried ? [] : [job], next_cursor: null },
      headers: { 'Access-Control-Allow-Origin': '*' },
    })
  })
  await signIn(page, '/admin/outbox')
  await expect(page.getByText('Email gửi vé')).toBeVisible()
  await expect(page.getByText('Đã bỏ cuộc sau 15 lần')).toBeVisible()
  await expect(page.getByRole('link', { name: 'Xem đơn hàng' })).toHaveAttribute(
    'href',
    `/admin/orders/${job.aggregate_id}`,
  )
  await page.getByRole('button', { name: 'Chạy lại' }).click()
  await expect(page.getByText('Không có gì bị lỗi.')).toBeVisible()
  expect(retried).toContain(`/outbox/${job.id}/retry`)
})
