import { expect, signIn, test } from './test'
import { approve, buy, call, newCustomer, newEmail, newEvent, newOrganizer, newVenue } from './world'

const inDays = (d: number, time: string) =>
  new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Ho_Chi_Minh' }).format(Date.now() + d * 864e5) +
  `T${time}`

test('an organizer makes an event, sends it for review, and it goes on sale', async ({ page }) => {
  const { token } = await newOrganizer()
  const venue = await newVenue({ venue: `Nhà hát ${newEmail('v').slice(2, 10)}` })
  await signIn(page, '/', token)
  await page.getByText('Ban tổ chức', { exact: true }).first().click()
  await page.getByRole('link', { name: 'Ban tổ chức' }).click()

  const title = `Liveshow ${newEmail('x').slice(2, 10)}`
  await page.getByLabel('Tên sự kiện mới').fill(title)
  await page.getByLabel('Thể loại').selectOption('THEATER')
  await page.getByRole('button', { name: 'Tạo sự kiện' }).click()
  await expect(page.getByRole('heading', { name: title })).toBeVisible()
  await expect(page.getByText('Còn thiếu: suất diễn, poster, mô tả')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Gửi duyệt' })).toBeDisabled()

  await page.getByLabel('Mô tả').fill('Dòng một\nDòng hai')
  await page.getByRole('button', { name: 'Lưu nội dung' }).click()
  await expect(page.getByText('Đã lưu.')).toBeVisible()

  const file = { name: 'p.png', mimeType: 'image/png', buffer: await page.screenshot() }
  await page.getByLabel('Chọn ảnh poster').setInputFiles(file)
  await expect(page.getByRole('img', { name: 'Poster hiện tại' })).toBeVisible()
  await page
    .getByLabel('Chọn ảnh sơ đồ')
    .setInputFiles({ ...file, buffer: Buffer.from('not a picture') })
  await expect(page.getByText('Ảnh phải là JPEG, PNG hoặc WebP')).toBeVisible()
  await page.getByLabel('Chọn ảnh sơ đồ').setInputFiles(file)
  await expect(page.getByRole('img', { name: 'Sơ đồ chỗ ngồi hiện tại' })).toBeVisible()

  await page.getByRole('link', { name: 'Thêm suất diễn' }).click()
  await page.getByLabel('Địa điểm').selectOption(venue.id)
  await page.getByLabel('Giờ diễn').fill(inDays(200, '20:00'))
  await page.getByLabel('Giờ mở bán').fill(inDays(201, '20:00'))
  await page.getByLabel('Tên hạng 1').fill('VIP')
  await page.getByLabel('Giá hạng 1').fill('2500000')
  await expect(page.getByText('2.500.000')).toBeVisible()
  await page.getByRole('button', { name: 'Thêm hạng vé' }).click()
  await page.getByLabel('Tên hạng 2').fill('Thường')
  await page.getByLabel('Giá hạng 2').fill('800000')
  await expect(page.getByText('Hạng Thường chưa có khu nào')).toBeVisible()
  await page.getByLabel('Khu B').selectOption('Thường')
  const add = page.getByRole('button', { name: 'Thêm suất diễn' })
  await add.click()
  await expect(page.getByText('Giờ mở bán phải trước giờ diễn')).toBeVisible()
  await page.getByLabel('Giờ mở bán').fill('')
  await add.click()

  await expect(page.getByText('VIP 2.500.000')).toBeVisible()
  await expect(page.getByText(/^20:00, /)).toBeVisible()
  await page.getByRole('button', { name: 'Gửi duyệt' }).click()
  await expect(page.getByText('Quản trị đang xem sự kiện này')).toBeVisible()
  await approve(page.url().split('/').at(-1)!)
  await page.reload()
  await page.getByRole('link', { name: 'Xem trang bán vé' }).click()
  await expect(page.getByText('Đang mở bán')).toBeVisible()
  await expect(page.getByText('Dòng một')).toBeVisible()
})

test('what was typed and not saved is still there after leaving the page', async ({ page }) => {
  const { token } = await newOrganizer()
  await signIn(page, '/organizer', token)
  await page.getByLabel('Tên sự kiện mới').fill('Viết dở')
  await page.getByRole('button', { name: 'Tạo sự kiện' }).click()
  const text = page.getByLabel('Mô tả')
  await text.fill('Viết nửa chừng')
  await page.getByRole('link', { name: '← Sự kiện của tôi' }).click()
  await page.getByRole('link', { name: 'Viết dở' }).click() // made just now, and in the list
  await expect(text).toHaveValue('Viết nửa chừng')
  await expect(page.getByText('chưa lưu')).toBeVisible()
  await page.getByRole('button', { name: 'Lưu nội dung' }).click()
  await expect(page.getByText('Đã lưu.')).toBeVisible()
  await expect(page.getByText('chưa lưu')).toHaveCount(0)
  await text.fill('Viết thêm')
  await expect(page.getByText('Đã lưu.')).toHaveCount(0)

  await page.reload()
  await expect(text).toHaveValue('Viết thêm')
  await page.getByRole('button', { name: 'Dùng bản đã lưu' }).click()
  await expect(text).toHaveValue('Viết nửa chừng')
  await page.reload()
  await expect(text).toHaveValue('Viết nửa chừng')
})

test('a photo straight from a camera is made small before it is sent', async ({ page }) => {
  const event = await newEvent({ title: 'Ảnh lớn', rejected: 'Thiếu ảnh' })
  await signIn(page, `/organizer/events/${event.id}`, event.organizer)
  // 4,000 pixels wide, grainy: more than the 5 MB the server takes.
  const photo = await page.evaluate(async () => {
    const canvas = document.createElement('canvas')
    ;[canvas.width, canvas.height] = [4000, 2250]
    const draw = canvas.getContext('2d')!
    const grain = draw.createImageData(4000, 2250)
    for (let i = 0; i < grain.data.length; i++) grain.data[i] = i % 4 === 3 ? 255 : Math.random() * 90 + (i % 97)
    draw.putImageData(grain, 0, 0)
    return canvas.toDataURL('image/jpeg', 0.95).split(',')[1]!
  })
  const buffer = Buffer.from(photo, 'base64')
  expect(buffer.length).toBeGreaterThan(5 * 1024 * 1024)
  const [sent] = await Promise.all([
    page.waitForRequest('**/poster'),
    page.getByLabel('Chọn ảnh poster').setInputFiles({ name: 'p.jpg', mimeType: 'image/jpeg', buffer }),
  ])
  const poster = page.getByRole('img', { name: 'Poster hiện tại' })
  await expect(poster).toBeVisible()
  await expect.poll(() => poster.evaluate((i: HTMLImageElement) => i.naturalWidth)).toBe(1600)
  expect((await sent.sizes()).requestBodySize).toBeLessThan(2 * 1024 * 1024)
})

test('a rejected event says why, is corrected, and goes back for review', async ({ page }) => {
  const reason = 'Mô tả còn sơ sài'
  const event = await newEvent({ title: 'Bị trả lại', rejected: reason })
  await signIn(page, `/organizer/events/${event.id}`, event.organizer)
  await expect(page.getByText(`Lý do cần sửa lại: ${reason}`)).toBeVisible()

  // Both the price and the show itself can still change.
  await page.goto(`/organizer/events/${event.id}/shows/${event.showId}?tab=settings`)
  await page.getByLabel('Giá (đồng)').first().fill('3000000')
  await page.getByRole('button', { name: 'Lưu', exact: true }).first().click()
  await expect(page.getByRole('button', { name: 'Đã lưu' })).toBeVisible()
  await page.getByRole('link', { name: `← ${event.title}` }).click()
  await expect(page.getByText('VIP 3.000.000')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Gửi duyệt' })).toBeEnabled() // that was a correction

  await page.getByLabel('Mô tả').fill('Một đêm diễn dài hai giờ, có khách mời.')
  await page.getByRole('button', { name: 'Lưu nội dung' }).click()
  await expect(page.getByText('Đã lưu.')).toBeVisible()
  await page
    .getByLabel('Chọn ảnh poster')
    .setInputFiles({ name: 'p.png', mimeType: 'image/png', buffer: await page.screenshot() })
  await expect(page.getByRole('img', { name: 'Poster hiện tại' })).toBeVisible()
  await page.getByRole('button', { name: 'Gửi duyệt' }).click()
  await expect(page.getByText('Quản trị đang xem sự kiện này')).toBeVisible()
  await expect(page.getByLabel('Mô tả')).toHaveCount(0) // shown as text until there is an answer
})

test('a show is deleted only after a second click', async ({ page, context }) => {
  const event = await newEvent({ title: 'Xoá suất', days: [150, 151], rejected: 'Thừa suất' })
  await signIn(page, `/organizer/events/${event.id}/shows/${event.showId}?tab=settings`, event.organizer)
  const shows = async () =>
    (await call('GET', `/events/${event.id}`, { token: event.organizer })).shows.length
  await page.getByRole('button', { name: 'Xoá suất diễn' }).click()
  await expect(page.getByText('Xoá rồi không lấy lại được.')).toBeVisible()
  expect(await shows()).toBe(2)
  await page.evaluate(() =>
    new MutationObserver(() => {
      if (document.body.innerText.includes('Không tìm thấy')) document.body.dataset.lost = ''
    }).observe(document.body, { childList: true, subtree: true }),
  )
  const cdp = await context.newCDPSession(page)
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: 8 }) // a slow phone
  await page.getByRole('button', { name: 'Xoá suất diễn' }).click()
  await expect(page).toHaveURL(new RegExp(`/organizer/events/${event.id}$`))
  await expect(page.getByRole('link', { name: 'Quản lý' })).toHaveCount(1)
  expect(await shows()).toBe(1)
  await expect(page.locator('[data-lost]')).toHaveCount(0) // not even for a moment
  await expect(page.getByRole('button', { name: 'Gửi duyệt' })).toBeEnabled()
})

test('a show whose answer was lost is not added twice', async ({ page }) => {
  const event = await newEvent({ title: 'Thêm suất, mất mạng', rejected: 'Thiếu suất' })
  const venue = await newVenue()
  await page.route(
    '**/api/v1/events/*/shows',
    async (r) => {
      await r.fetch() // the server adds it
      await r.abort()
    },
    { times: 1 },
  )
  await signIn(page, `/organizer/events/${event.id}/shows/new`, event.organizer)
  await page.getByLabel('Địa điểm').selectOption(venue.id)
  await page.getByLabel('Giờ diễn').fill(inDays(210, '20:00'))
  await page.getByLabel('Tên hạng 1').fill('Thường')
  await page.getByLabel('Giá hạng 1').fill('100000')
  await page.getByRole('button', { name: 'Thêm suất diễn' }).click()
  await expect(page.getByText('Không kết nối được máy chủ')).toBeVisible()
  await page.getByRole('button', { name: 'Thêm suất diễn' }).click()
  await expect(page.getByText('Sự kiện đã có suất diễn này')).toBeVisible()
  await page.getByRole('link', { name: '← Về sự kiện' }).click()
  await expect(page.getByRole('link', { name: 'Quản lý' })).toHaveCount(2)
})

test('seats are blocked, a guest is invited and withdrawn, and sales are counted', async ({ page }) => {
  const event = await newEvent({ title: 'Quản lý ghế' })
  const guest = newEmail('moi')
  await signIn(page, `/organizer/events/${event.id}/shows/${event.showId}?tab=seats`, event.organizer)
  await page.getByRole('button', { name: /^Khu A, VIP/ }).click()
  const seat = (n: number, state: string) =>
    page.getByRole('button', { name: `Khu A, hàng 2, ghế ${n}, ${state}`, exact: true })

  await buy(event.showId, ['A-2-1'])
  await page.getByRole('button', { name: 'Chọn cả hàng 2' }).click()
  await expect(page.getByText('Đã chọn 10 ghế')).toBeVisible()
  await page.getByRole('button', { name: 'Khoá ghế' }).click()
  // One was sold since the map was read: nothing changes until the organizer has seen that.
  await expect(page.getByText('1 ghế vừa đổi trạng thái')).toBeVisible()
  await expect(seat(1, 'Đã bán')).toBeDisabled()
  await page.getByRole('button', { name: 'Khoá ghế' }).click()
  await expect(seat(2, 'Đã khoá')).toBeVisible()

  await seat(5, 'Đã khoá').click()
  await page.getByLabel('Họ và tên khách').fill('Lê Thị Mời')
  await page.getByLabel('Email khách').fill(guest)
  await page.getByRole('button', { name: 'Gửi vé mời' }).click()
  await expect(page.getByText(`Đã gửi vé mời tới ${guest}`)).toBeVisible()
  await expect(seat(5, 'Khách mời')).toBeDisabled()
  await page.getByRole('button', { name: 'Gửi lại vé' }).click()
  await expect(page.getByText('Đã gửi lại')).toBeVisible()

  await page.getByRole('button', { name: 'Bán vé', exact: true }).click()
  await expect(page.getByRole('row', { name: /^VIP 2.500.000 ₫ 1 1 0$/ })).toBeVisible()
  await expect(page.getByRole('row', { name: /^Đơn đã trả tiền 100% đơn hàng 1/ })).toBeVisible()

  await page.getByRole('button', { name: 'Ghế và khách mời' }).click()
  await page.getByRole('button', { name: 'Thu hồi' }).click()
  await page.getByRole('button', { name: 'Thu hồi' }).click()
  await expect(page.getByText('Lê Thị Mời')).toHaveCount(0)
  await page.getByRole('button', { name: /^Khu A, VIP/ }).click()
  await seat(5, 'Đã khoá').click()
  await page.getByRole('button', { name: 'Mở khoá ghế' }).click()
  await expect(seat(5, 'Đang bán')).toBeEnabled()
})

test('settings: times, names, and what is closed once on sale', async ({ page }) => {
  const event = await newEvent({
    title: 'Cài đặt',
    saleStartsAt: new Date(Date.now() + 5 * 864e5).toISOString(),
  })
  const path = `/organizer/events/${event.id}/shows/${event.showId}?tab=settings`
  await signIn(page, path, event.organizer)
  await page.getByLabel('Giờ diễn').fill(inDays(150, '19:30'))
  await page.getByLabel('Giờ mở bán').fill('')
  await page.getByRole('button', { name: 'Lưu thời gian' }).click()
  await expect(page.getByText('Đã lưu.')).toBeVisible()
  await expect(page.getByRole('heading', { name: /^19:30/ })).toBeVisible()
  await expect(page.getByLabel('Giờ mở bán')).toBeDisabled()
  await page.waitForTimeout(2500) // the server's own copy lasts 2 seconds, the browser's 30
  await page.reload()
  await expect(page.getByRole('heading', { name: /^19:30/ })).toBeVisible()
  await expect(page.getByLabel('Giá (đồng)').first()).toBeDisabled()
  await page.getByLabel('Tên', { exact: true }).first().fill('Thường')
  await page.getByRole('button', { name: 'Lưu', exact: true }).first().click()
  await expect(page.getByText('đã có hạng vé cùng tên')).toBeVisible()
})

test('another organizer sees none of it, and a customer is told why', async ({ page, browser }) => {
  const [event, other, customer] = await Promise.all([
    newEvent({ title: 'Của người khác' }),
    newOrganizer(),
    newCustomer(),
  ])
  await signIn(page, `/organizer/events/${event.id}/shows/${event.showId}`, other.token)
  await expect(page.getByRole('alert')).toBeVisible()
  await expect(page.getByText('Doanh thu')).toHaveCount(0)
  const elsewhere = await browser.newPage()
  await signIn(elsewhere, '/organizer', customer.token)
  await expect(elsewhere.getByText('chưa được mở quyền ban tổ chức')).toBeVisible()
})

test('gate staff are added by email and removed', async ({ page }) => {
  const [event, staff] = await Promise.all([
    newEvent({ title: 'Nhân viên', days: [0.1] }),
    newCustomer(newEmail('soatve')),
  ])
  await signIn(page, `/organizer/events/${event.id}`, event.organizer)
  await page.getByLabel('Email nhân viên').fill(newEmail('khongco'))
  await page.getByRole('button', { name: 'Thêm', exact: true }).click()
  await expect(page.getByText('Chưa có tài khoản nào đã xác minh email này')).toBeVisible()
  await page.getByLabel('Email nhân viên').fill(staff.email)
  await page.getByRole('button', { name: 'Thêm', exact: true }).click()
  await expect(page.getByText(staff.email)).toBeVisible()
  expect(await call('GET', '/me/gate-shows', { token: staff.token })).toHaveLength(1)
  await page.getByRole('button', { name: 'Bỏ quyền' }).click()
  await page.getByRole('button', { name: 'Bỏ quyền' }).click()
  await expect(page.getByText(staff.email)).toHaveCount(0)
  expect(await call('GET', '/me/gate-shows', { token: staff.token })).toHaveLength(0)
})
