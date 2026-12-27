/** Buying a ticket when something goes wrong: the network, the clock, the browser. */
import { comeBackLater, expect, openSection, seat, signIn, test, type Page } from './test'
import { newCustomer, newEvent, order, transfer } from './world'

const buyPath = (e: { id: string; showId: string }) => `/events/${e.id}/buy/${e.showId}`
const picked = (page: Page, name: string) => page.getByRole('button', { name: `Bỏ ${name}` })
const LOST = 'Không kết nối được máy chủ'

for (const minutes of [20, -20])
  test(`a phone whose clock is ${minutes} minutes off can buy`, async ({ page }) => {
    const [event, { token }] = await Promise.all([
      newEvent({ title: 'Đồng hồ sai', queue: true }),
      newCustomer(),
    ])
    await page.clock.install({ time: Date.now() + minutes * 60_000 })
    let joined = 0
    page.on('request', (r) => {
      if (r.method() === 'POST' && r.url().endsWith('/queue')) joined++
    })
    await signIn(page, buyPath(event), token)
    await openSection(page, 'A')
    await seat(page, 'A-1-1').click()
    await expect(page.getByText(/Thời gian chọn ghế còn 0?9:\d\d/)).toBeVisible()
    await page.getByRole('button', { name: 'Giữ ghế' }).click()
    await expect(page.getByText(/Còn 0?9:\d\d/)).toBeVisible()
    await page.getByRole('button', { name: 'Thanh toán' }).click()
    await expect(page.getByRole('img', { name: 'Mã VietQR' })).toBeVisible()
    await expect(page.getByText(/Còn 0?4:\d\d/)).toBeVisible()
    expect(joined).toBe(1)
  })

test('losing the network for a while keeps the seats that were picked', async ({ page }) => {
  const [event, { token }] = await Promise.all([newEvent({ title: 'Rớt mạng' }), newCustomer()])
  await page.clock.install()
  await signIn(page, buyPath(event), token)
  await openSection(page, 'A')
  await seat(page, 'A-1-1').click()
  await page.route('**/api/v1/**', (r) => r.abort())
  await comeBackLater(page)
  await expect(picked(page, 'Khu A, hàng 1, ghế 1')).toBeVisible()
  await page.unroute('**/api/v1/**')
  await page.clock.runFor(5000)
  await page.getByRole('button', { name: 'Giữ ghế' }).click()
  await expect(page.getByRole('heading', { name: 'Ghế đang giữ cho bạn' })).toBeVisible()
})

test('a hold whose answer was lost is asked for again, and is never called taken', async ({ page }) => {
  const [event, { token }] = await Promise.all([newEvent({ title: 'Mất câu trả lời' }), newCustomer()])
  const keys: (string | undefined)[] = []
  await page.route('**/api/v1/holds', async (r) => {
    keys.push(r.request().headers()['idempotency-key'])
    if (keys.length > 1) return r.continue()
    await r.fetch() // the server holds the seats
    await page.waitForTimeout(5000) // and by now the page has seen them held
    await expect(page.getByText('vừa có người khác giữ')).toHaveCount(0)
    await r.abort()
  })
  await signIn(page, buyPath(event), token)
  await openSection(page, 'A')
  await seat(page, 'A-1-1').click()
  await page.getByRole('button', { name: 'Giữ ghế' }).click()
  await expect(page.getByRole('heading', { name: 'Ghế đang giữ cho bạn' })).toBeVisible({ timeout: 20_000 })
  expect(new Set(keys).size).toBe(1)
})

for (const [what, answer, heading] of [
  ['the turn ran out meanwhile', { json: { status: 'EXPIRED' } }, 'Lượt vào của bạn đã hết'],
  [
    'the server lost the queue',
    { status: 404, json: { error: { code: 'NOT_FOUND', message: '' } } },
    'Mất chỗ trong hàng chờ',
  ],
] as const)
  test(`queueing again works when ${what}`, async ({ page }) => {
    const [event, { token }] = await Promise.all([
      newEvent({ title: 'Xếp hàng lại', queue: true }),
      newCustomer(),
    ])
    await page.route('**/api/v1/queue/*', (r) => r.fulfill(answer), { times: 1 })
    await signIn(page, buyPath(event), token)
    await expect(page.getByRole('heading', { name: heading })).toBeVisible()
    await page.getByRole('button', { name: 'Xếp hàng lại' }).click()
    await expect(page.getByText('Thời gian chọn ghế còn')).toBeVisible()
  })

test('whoever waits hears that only held seats are left, then that the show is sold out', async ({ page }) => {
  const [event, { token }] = await Promise.all([
    newEvent({ title: 'Hết vé khi đang chờ', queue: true }),
    newCustomer(),
  ])
  let polls = 0
  await page.route('**/api/v1/queue/*', (r) => {
    polls++
    const waiting = { status: 'WAITING', position: 9, only_held_left: true, poll_after_ms: 1000 }
    return r.fulfill({ json: polls < 3 ? waiting : { status: 'SOLD_OUT' } })
  })
  await signIn(page, buyPath(event), token)
  await expect(page.getByText('đều đang có người giữ')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Suất diễn này đã hết vé' })).toBeVisible()
  await expect(page).toHaveTitle(/^Đã hết vé: /)
  await page.waitForTimeout(2500)
  expect(polls).toBe(3) // nothing to wait for, so the page stops asking
  await page.unroute('**/api/v1/queue/*')
  await page.getByRole('button', { name: 'Kiểm tra lại' }).click()
  await expect(page.getByText('Thời gian chọn ghế còn')).toBeVisible()
})

for (const [what, held, why] of [
  ['ran out', { status: 'EXPIRED' }, 'Đã hết thời gian giữ ghế. Vui lòng chọn lại.'],
  [
    'was given back',
    { expires_at: new Date(Date.now() + 36e5).toISOString() },
    'Đã hết 10 phút chọn ghế, nên bạn được xếp lại vào cuối hàng.',
  ],
] as const)
  test(`a hold that ${what} after the turn did leads to the waiting room`, async ({ page }) => {
    const [event, { token }] = await Promise.all([
      newEvent({ title: 'Hết lượt trong lúc giữ ghế', queue: true }),
      newCustomer(),
    ])
    await page.clock.install()
    let late = false
    await page.route('**/api/v1/holds/*', async (r) => {
      if (r.request().method() !== 'GET') return r.continue()
      const json = await (await r.fetch()).json()
      await r.fulfill({ json: { ...json, ...(late && held) } })
    })
    await signIn(page, buyPath(event), token)
    await openSection(page, 'A')
    await seat(page, 'A-1-1').click()
    await page.getByRole('button', { name: 'Giữ ghế' }).click()
    await expect(page.getByRole('heading', { name: 'Ghế đang giữ cho bạn' })).toBeVisible()
    late = true
    await page.route('**/api/v1/queue/*', (r) =>
      r.fulfill({ json: { status: 'WAITING', position: 500, poll_after_ms: 60_000 } }),
    )
    await page.clock.fastForward('11:00')
    if (what === 'was given back')
      await page.getByRole('button', { name: 'Bỏ giữ và chọn ghế khác' }).click()
    await expect(page.getByText('Số người trước bạn')).toBeVisible()
    await expect(page.getByText(why)).toBeVisible()
  })

test('unlocking the phone in the waiting room asks at once whose turn it is', async ({ page }) => {
  const [event, { token }] = await Promise.all([
    newEvent({ title: 'Khoá máy', queue: true }),
    newCustomer(),
  ])
  await page.clock.install()
  await page.route(
    '**/api/v1/queue/*',
    (r) => r.fulfill({ json: { status: 'WAITING', position: 500, poll_after_ms: 60_000 } }),
    { times: 1 },
  )
  await signIn(page, buyPath(event), token)
  await expect(page.getByText('Số người trước bạn')).toBeVisible()
  await page.clock.setSystemTime(Date.now() + 90_000) // locked: time passes, no timer runs
  await page.evaluate(() => window.dispatchEvent(new Event('visibilitychange')))
  await expect(page.getByText('Thời gian chọn ghế còn')).toBeVisible()
})

test('"back" goes from the seats to the sections, and keeps the seats picked', async ({ page }) => {
  const [event, { token }] = await Promise.all([newEvent({ title: 'Bấm quay lại' }), newCustomer()])
  await signIn(page, `/events/${event.id}`, token)
  await page.getByRole('link', { name: 'Mua vé ngay' }).filter({ visible: true }).first().click()
  await openSection(page, 'A')
  await seat(page, 'A-1-1').click()
  await page.goBack()
  await expect(page.getByRole('heading', { name: 'Chọn khu' })).toBeVisible()
  await expect(picked(page, 'Khu A, hàng 1, ghế 1')).toBeVisible()
  await page.goBack()
  await expect(page).toHaveURL(new RegExp(`/events/${event.id}$`))
})

test('pressing twice holds once and orders once', async ({ page }) => {
  const [event, { token }] = await Promise.all([newEvent({ title: 'Bấm hai lần' }), newCustomer()])
  const sent: string[] = []
  page.on('request', (r) => r.method() === 'POST' && sent.push(new URL(r.url()).pathname))
  for (const path of ['holds', 'orders'])
    await page.route(`**/api/v1/${path}`, async (r) => {
      await new Promise((f) => setTimeout(f, 500))
      await r.continue()
    })
  await signIn(page, buyPath(event), token)
  await openSection(page, 'A')
  await seat(page, 'A-1-1').click()
  await page.getByRole('button', { name: 'Giữ ghế' }).dblclick()
  await page.getByRole('button', { name: 'Thanh toán' }).dblclick()
  await expect(page.getByRole('img', { name: 'Mã VietQR' })).toBeVisible()
  expect(sent).toEqual(['/api/v1/holds', '/api/v1/orders'])
})

test('the QR to pay with is saved as a picture, on an iPhone among its photos', async ({ page }) => {
  const event = await newEvent({ title: 'Lưu mã QR' })
  const { token, order: placed, reference } = await order(event.showId, ['A-1-1'])
  await signIn(page, `/orders/${placed.id}`, token)
  const save = page.getByRole('button', { name: 'Lưu ảnh QR' })
  const [file] = await Promise.all([page.waitForEvent('download'), save.click()])
  expect(file.suggestedFilename()).toBe(`eventhub-${reference}.png`)

  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'userAgent', { value: 'Mozilla/5.0 (iPhone; CPU iPhone OS 19_0)' })
    navigator.canShare = () => true
    navigator.share = async (data) => {
      const [shared] = data!.files!
      document.documentElement.dataset.shared = `${shared!.name} ${shared!.type} ${shared!.size > 1000}`
    }
  })
  await page.reload()
  await save.click()
  await expect(page.locator('html')).toHaveAttribute('data-shared', `eventhub-${reference}.png image/png true`)
})

test('the page waits for the sale to open, and closes when the show has begun', async ({ page }) => {
  const saleStartsAt = new Date(Date.now() + 12_000).toISOString()
  const [event, { token }] = await Promise.all([
    newEvent({ title: 'Chưa mở bán', saleStartsAt }),
    newCustomer(),
  ])
  await signIn(page, buyPath(event), token)
  await expect(page.getByRole('heading', { name: 'Chưa mở bán' }).last()).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Chọn khu' })).toBeVisible({ timeout: 20_000 })

  await page.route(`**/api/v1/events/${event.id}`, async (r) => {
    const json = await (await r.fetch()).json()
    json.shows[0].starts_at = new Date(Date.now() - 60_000).toISOString()
    await r.fulfill({ json })
  })
  await page.reload()
  await expect(page.getByText('Suất diễn này đã bắt đầu')).toBeVisible()
})

test('a transfer that arrives after the order closed shows up by itself', async ({ page }) => {
  const event = await newEvent({ title: 'Chuyển muộn' })
  const { token, order: placed, reference } = await order(event.showId, ['A-1-1'])
  await signIn(page, `/orders/${placed.id}`, token)
  await page.getByRole('button', { name: 'Huỷ đơn và chọn ghế khác' }).click()
  await page.getByRole('button', { name: 'Huỷ đơn', exact: true }).click()
  await expect(page.getByText('Đã hết hạn')).toBeVisible()
  await expect(page.getByRole('link', { name: 'Chọn ghế khác' })).toHaveAttribute('href', buyPath(event))
  await transfer(placed.total, reference)
  await expect(page.getByText('Đã thanh toán')).toBeVisible({ timeout: 25_000 })
})

test('without a network a page says so at once, and fills in when it is back', async ({ page, context }) => {
  const { token } = await newCustomer()
  const part = page.waitForResponse('**/assets/customer-*.js') // comes a moment after the first page
  await signIn(page, '/', token)
  await page.locator('summary').click()
  await part
  await context.setOffline(true)
  await page.getByRole('link', { name: 'Đơn hàng' }).click()
  await expect(page.getByText(LOST)).toBeVisible({ timeout: 3000 })
  await context.setOffline(false)
  await expect(page.getByText('Bạn chưa có đơn hàng nào')).toBeVisible()
})

test('a request nobody answers is given up and sent again', async ({ page }) => {
  const { token } = await newCustomer()
  await page.clock.install()
  await page.route('**/api/v1/me/orders*', () => {}, { times: 1 })
  await signIn(page, '/orders', token)
  await expect(page.getByText('Đang tải…')).toBeVisible()
  await page.clock.runFor(20_000)
  await expect(page.getByText('Bạn chưa có đơn hàng nào')).toBeVisible()
})

test('trying again says so, and cannot be pressed twice', async ({ page }) => {
  const { token } = await newCustomer()
  await page.clock.install()
  await signIn(page, '/orders', token)
  await expect(page.getByText('Bạn chưa có đơn hàng nào')).toBeVisible()
  await page.route('**/api/v1/me/orders*', (r) => r.abort())
  await comeBackLater(page)
  await expect(page.getByText(LOST)).toBeVisible()
  await page.getByRole('button', { name: 'Thử lại' }).click()
  await expect(page.getByRole('button', { name: 'Đang thử lại' })).toBeDisabled()
})

test('copying works in a browser that refuses the clipboard, as inside Zalo or Facebook', async ({ page }) => {
  const event = await newEvent({ title: 'Trong ứng dụng khác' })
  const { token, order: placed, reference } = await order(event.showId, ['A-1-1'])
  await page.addInitScript(() => {
    Object.defineProperty(Navigator.prototype, 'clipboard', { value: undefined })
    document.addEventListener('copy', () => {
      const area = document.activeElement as HTMLTextAreaElement
      document.documentElement.dataset.copied = area.value.slice(area.selectionStart, area.selectionEnd)
    })
  })
  await signIn(page, `/orders/${placed.id}`, token)
  await page.getByRole('button', { name: 'Sao chép nội dung' }).click()
  await expect(page.getByText('Đã chép')).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('data-copied', reference)
  await expect(page.getByRole('button', { name: 'Sao chép nội dung' })).toBeFocused()
})

test('a customer who kept seats too often without paying is told so', async ({ page }) => {
  const [event, { token }] = await Promise.all([newEvent({ title: 'Giữ quá nhiều' }), newCustomer()])
  await page.route('**/api/v1/holds', (r) =>
    r.fulfill({
      status: 429,
      headers: { 'Retry-After': '840' },
      json: { error: { code: 'RATE_LIMITED', message: '' } },
    }),
  )
  await signIn(page, buyPath(event), token)
  await openSection(page, 'A')
  await seat(page, 'A-1-1').click()
  await page.getByRole('button', { name: 'Giữ ghế' }).click()
  await expect(page.getByText('đã giữ ghế nhiều lần mà chưa thanh toán')).toBeVisible()
  await expect(page.getByText('sau 14 phút')).toBeVisible()
})

test('a browser that forbids storage can still sign in', async ({ page }) => {
  const { email } = await newCustomer()
  await page.addInitScript(() => {
    for (const name of ['localStorage', 'sessionStorage'])
      Object.defineProperty(window, name, {
        get() {
          throw new DOMException('Access is denied', 'SecurityError')
        },
      })
  })
  await page.goto('/login')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Mật khẩu').fill('mat khau dai de thu')
  await page.getByRole('button', { name: 'Đăng nhập' }).click()
  await expect(page.getByText('Nguyễn Thị Lan')).toBeVisible()
})

test('typing a year does not empty the list', async ({ page }) => {
  await newEvent({ title: 'Lọc theo ngày' })
  await page.goto('/')
  await expect(page.getByRole('article').first()).toBeVisible()
  const asked = page.waitForRequest((r) => r.url().includes('to='), { timeout: 3000 }).catch(() => null)
  await page.getByLabel('Đến ngày').fill('0002-12-31') // what "2" of 2026 gives
  expect(await asked).toBeNull()
  await expect(page.getByRole('article').first()).toBeVisible()
})
