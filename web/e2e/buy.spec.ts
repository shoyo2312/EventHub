import type { Route } from '@playwright/test'
import { expect, openSection, seat, signIn, test } from './test'
import { admin, call, holdAsSomeoneElse, mailedLink, newCustomer, newEmail, newEvent, PASSWORD, transfer } from './world'

test('a new customer registers, verifies, picks seats, pays and gets tickets', async ({ page }) => {
  const event = await newEvent({ title: `Đêm nhạc ${newEmail('x').slice(2, 10)}` })
  const email = newEmail()

  await page.goto('/')
  await page.getByLabel('Tìm sự kiện').fill(event.title)
  await page.getByLabel('Tìm sự kiện').press('Enter')
  await page.getByRole('main').getByRole('link', { name: event.title }).click()
  await page.getByRole('link', { name: 'Mua vé ngay' }).filter({ visible: true }).first().click()

  // Buying needs an account, and comes back here afterwards.
  await page.getByRole('link', { name: 'Tạo tài khoản' }).click()
  await page.getByLabel('Họ và tên').fill('Trần Văn Bình')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Mật khẩu').fill(PASSWORD)
  const consent = page.getByRole('checkbox')
  await expect(consent).not.toBeChecked()
  await consent.check()
  await page.getByRole('button', { name: 'Tạo tài khoản' }).click()

  await expect(page.getByRole('heading', { name: 'Xác minh email trước đã' })).toBeVisible()
  const buying = page.url()
  await page.goto(await mailedLink(email, '/verify-email'))
  await expect(page.getByText('Email đã được xác minh')).toBeVisible()
  expect(page.url()).not.toContain('token')

  await page.goto(buying)
  await openSection(page, 'A')
  await seat(page, 'A-1-3').click()
  await seat(page, 'A-1-4').click()
  await expect(page.getByText('5.000.000')).toBeVisible()
  await page.getByRole('button', { name: 'Giữ ghế' }).click()

  await expect(page.getByRole('heading', { name: 'Ghế đang giữ cho bạn' })).toBeVisible()
  await page.reload() // the hold is still there
  await page.getByRole('button', { name: 'Thanh toán' }).click()

  await expect(page.getByRole('img', { name: 'Mã VietQR' })).toBeVisible()
  const content = (await page.getByText(/^EVH/).textContent())!
  await transfer(2_000_000, content)
  await expect(page.getByText('Hãy chuyển nốt 3.000.000')).toBeVisible()
  await transfer(3_000_000, content)

  await expect(page.getByText('Đã thanh toán')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Hiện mã QR' })).toHaveCount(2)
  await page.goto('/tickets')
  await page.getByRole('button', { name: 'Hiện mã QR' }).first().click()
  await expect(page.getByRole('dialog').getByRole('img', { name: 'Mã QR để vào cổng' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toHaveCount(0)
})

test('a seat someone else takes is dropped, and the other seats stay picked', async ({ page }) => {
  const event = await newEvent({ title: 'Tranh ghế' })
  const { token } = await newCustomer()
  await signIn(page, `/events/${event.id}/buy/${event.showId}`, token)
  await openSection(page, 'B')
  await seat(page, 'B-1-1').click()
  await seat(page, 'B-1-2').click()
  await holdAsSomeoneElse(event.showId, ['B-1-1'])
  await expect(page.getByText('1 ghế bạn chọn vừa có người khác giữ')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Khu B, hàng 1, ghế 1, không còn' })).toBeDisabled()
  await expect(seat(page, 'B-1-2')).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('button', { name: 'Giữ ghế' }).click()
  await expect(page.getByText('Khu B, hàng 1, ghế 2')).toBeVisible()
})

test('on a small phone the seats are in sight once their section is open', async ({ page }) => {
  const event = await newEvent({ title: 'Màn hình nhỏ' })
  await page.setViewportSize({ width: 375, height: 553 }) // an iPhone SE, less what Safari takes
  await signIn(page, `/events/${event.id}/buy/${event.showId}`, (await newCustomer()).token)
  await openSection(page, 'B')
  const bar = page.getByRole('button', { name: 'Giữ ghế' })
  await expect
    .poll(async () => (await bar.boundingBox())!.y - (await seat(page, 'B-3-1').boundingBox())!.y)
    .toBeGreaterThan(52) // a seat is 36 pixels high, and the bar begins 16 above its button
})

test('at most 8 seats, a second tab finds the hold, and releasing it frees the seats', async ({
  page,
  context,
}) => {
  const event = await newEvent({ title: 'Tối đa 8 ghế' })
  const { token } = await newCustomer()
  const path = `/events/${event.id}/buy/${event.showId}`
  await signIn(page, path, token)
  await openSection(page, 'A')
  for (let i = 1; i <= 8; i++) await seat(page, `A-1-${i}`).click()
  await expect(seat(page, 'A-1-9')).toBeDisabled()

  const other = await context.newPage()
  await signIn(other, path, token)
  await openSection(other, 'B')
  await seat(other, 'B-2-5').click()

  await page.getByRole('button', { name: 'Giữ ghế' }).click()
  await expect(page.getByRole('heading', { name: 'Ghế đang giữ cho bạn' })).toBeVisible()
  await other.getByRole('button', { name: 'Giữ ghế' }).click()
  await expect(other.getByText('Bạn đang giữ sẵn các ghế này')).toBeVisible()
  await expect(other.getByText('Khu A, hàng 1, ghế 8')).toBeVisible()

  await page.goto('/')
  await page.goto(path) // left and came back
  await page.getByRole('button', { name: 'Bỏ giữ và chọn ghế khác' }).click()
  await openSection(page, 'A')
  await expect(seat(page, 'A-1-1')).toBeEnabled()
})

test('a sold out show says so before anyone signs in, and shows a seat that comes back', async ({
  page,
}) => {
  const event = await newEvent({
    title: 'Hết vé rồi',
    sections: [{ section: 'A', rows: [{ row_label: '1', seats: 2 }] }],
    categories: [{ name: 'VIP', price: 500_000, sections: ['A'] }],
  })
  const kept = await holdAsSomeoneElse(event.showId, ['A-1-1', 'A-1-2'])
  await expect(async () => {
    await page.goto(`/events/${event.id}`) // its number of free seats is some seconds old
    await expect(page.getByText('Hết vé', { exact: true })).toBeVisible({ timeout: 1000 })
  }).toPass({ timeout: 15_000 })
  const { token } = await newCustomer()
  await page.evaluate((t) => localStorage.setItem('eventhub.token', t), token)
  await page.reload()
  await page.getByRole('link', { name: 'Xem ghế được trả lại' }).filter({ visible: true }).first().click()
  await expect(page.getByText('Hiện không còn ghế trống')).toBeVisible()

  await call('DELETE', `/holds/${kept.id}`, { token: kept.token })
  await openSection(page, 'A')
  await expect(seat(page, 'A-1-1')).toBeEnabled()
})

test('the waiting room is turned on, then off, in the middle of the sale', async ({ page }) => {
  const event = await newEvent({ title: 'Đông bất ngờ' })
  const turn = async (queue_enabled: boolean) => {
    const json = { queue_enabled }
    await call('PATCH', `/shows/${event.showId}`, { token: event.organizer, json })
    await page.waitForTimeout(2500) // the public copy of the event is up to 2 seconds old
  }
  const { token } = await newCustomer()
  await signIn(page, `/events/${event.id}/buy/${event.showId}?section=A`, token)
  await seat(page, 'A-2-1').click()
  await turn(true)
  await page.getByRole('button', { name: 'Giữ ghế' }).click()
  // Refused, and a turn comes at once, because nobody else is waiting.
  await expect(page.getByText('Thời gian chọn ghế còn')).toBeVisible()

  const turnedOff = async (r: Route) => {
    await turn(false)
    await r.continue()
  }
  await page.route('**/queue', turnedOff, { times: 1 }) // just as the page joins again
  await page.reload()
  await page.getByRole('button', { name: 'Thử lại' }).click()
  await seat(page, 'A-2-1').click()
  await page.getByRole('button', { name: 'Giữ ghế' }).click()
  await expect(page.getByRole('heading', { name: 'Ghế đang giữ cho bạn' })).toBeVisible()
})

test('a show is cancelled while people look at it, pick seats and pay', async ({ page, browser }) => {
  const event = await newEvent({ title: 'Ca sĩ ốm' })
  const buying = `/events/${event.id}/buy/${event.showId}?section=A`
  await signIn(page, buying, (await newCustomer()).token)
  await seat(page, 'A-1-1').click()
  await page.getByRole('button', { name: 'Giữ ghế' }).click()
  await expect(page.getByRole('heading', { name: 'Ghế đang giữ cho bạn' })).toBeVisible()
  const picking = await (await browser.newContext()).newPage()
  await signIn(picking, buying, (await newCustomer()).token)
  await seat(picking, 'A-2-1').click()
  const looking = await (await browser.newContext()).newPage()
  await looking.clock.install()
  await looking.goto(`/events/${event.id}`)
  await expect(looking.getByText('Đang mở bán')).toBeVisible()

  const json = { reason: 'Ca sĩ ốm' }
  await call('POST', `/admin/shows/${event.showId}/cancel`, { token: await admin(), json })
  await page.waitForTimeout(2500) // the public copy of the event is up to 2 seconds old
  for (const [at, button] of [[page, 'Thanh toán'], [picking, 'Giữ ghế']] as const) {
    await at.getByRole('button', { name: button }).click()
    await expect(at.getByRole('button', { name: button })).toBeHidden()
    await expect(at.getByText('Suất diễn này đã bị huỷ.')).toBeVisible()
  }
  await looking.clock.fastForward(61_000)
  await expect(looking.getByText('Đã huỷ').first()).toBeVisible()
})

test('the waiting room opens on time and lets the customer in', async ({ page }) => {
  const saleStartsAt = new Date(Date.now() + 12_000).toISOString()
  const event = await newEvent({ title: 'Có phòng chờ', queue: true, saleStartsAt })
  const { token } = await newCustomer()
  const map = page.waitForResponse(`**/shows/${event.showId}/seats`)
  await signIn(page, `/events/${event.id}/buy/${event.showId}`, token)
  await expect(page.getByRole('heading', { name: 'Bạn đang ở phòng chờ' })).toBeVisible()
  await map // comes while there is time: for a stadium it takes seconds on a slow phone
  await expect(page.getByText('bốc thăm ngẫu nhiên')).toBeVisible()
  await expect(page.getByText('Thời gian chọn ghế còn')).toBeVisible({ timeout: 25_000 })
  await openSection(page, 'A')
  await seat(page, 'A-2-1').click()
  await page.getByRole('button', { name: 'Giữ ghế' }).click()
  await expect(page.getByRole('heading', { name: 'Ghế đang giữ cho bạn' })).toBeVisible()
})

test('an unpaid order can be cancelled, and a stranger cannot open it', async ({ page, browser }) => {
  const event = await newEvent({ title: 'Huỷ đơn' })
  const [{ token }, stranger] = await Promise.all([newCustomer(), newCustomer()])
  await signIn(page, `/events/${event.id}/buy/${event.showId}`, token)
  await openSection(page, 'A')
  await seat(page, 'A-1-1').click()
  await page.getByRole('button', { name: 'Giữ ghế' }).click()
  await page.getByRole('button', { name: 'Thanh toán' }).click()
  await expect(page.getByRole('heading', { name: 'Chuyển khoản để nhận vé' })).toBeVisible()

  const elsewhere = await browser.newPage()
  await signIn(elsewhere, page.url(), stranger.token)
  await expect(elsewhere.getByRole('heading', { name: 'Không tìm thấy trang này' })).toBeVisible()

  await page.getByRole('button', { name: 'Huỷ đơn và chọn ghế khác' }).click()
  await page.getByRole('button', { name: 'Huỷ đơn', exact: true }).click()
  await expect(page.getByText('Đã hết hạn')).toBeVisible()
})
