import { expect, seat, signIn, test, type Page } from './test'
import { newCustomer, newEvent, transfer } from './world'

/** Presses Tab until this is what has the focus. Not more often than a person would. */
async function tabTo(page: Page, name: string | RegExp, most = 15) {
  const wanted = page.getByRole('button', { name }).or(page.getByRole('link', { name })).first()
  for (let i = 0; i < most; i++) {
    await page.keyboard.press('Tab')
    if (await wanted.evaluate((el) => el === document.activeElement).catch(() => false)) return wanted
  }
  throw new Error(`${name} is more than ${most} presses away`)
}

test('a ticket is bought with the keyboard alone', async ({ page }) => {
  const event = await newEvent({ title: 'Bằng bàn phím', description: 'Không cần chuột.' })
  const { token } = await newCustomer()
  await signIn(page, `/events/${event.id}`, token)
  await expect(page.getByRole('heading', { name: 'Bằng bàn phím' })).toBeVisible()
  await tabTo(page, 'Mua vé ngay')
  await page.keyboard.press('Enter')

  await page.getByRole('button', { name: /^Khu A / }).waitFor()
  await tabTo(page, /^Khu B /, 5) // from the page's content on, not from the top again
  await page.keyboard.press('Enter')
  const section = page.getByRole('heading', { name: 'Khu B' })
  await expect(section).toBeFocused()
  await expect(section).toHaveCSS('outline-style', 'none') // Safari would draw it after every tap

  // Among the seats the arrows, and Tab to get past them.
  await tabTo(page, 'Khu B, hàng 1, ghế 1', 3)
  for (const key of ['ArrowRight', 'ArrowRight', 'ArrowDown', 'ArrowDown', 'ArrowLeft'])
    await page.keyboard.press(key)
  await expect(seat(page, 'B-3-2')).toBeFocused()
  await page.keyboard.press('Space')
  await expect(seat(page, 'B-3-2')).toHaveAttribute('aria-pressed', 'true')
  await tabTo(page, 'Giữ ghế', 2)
  await page.keyboard.press('Enter')

  await expect(page.getByRole('heading', { name: 'Ghế đang giữ cho bạn' })).toBeVisible()
  await tabTo(page, 'Thanh toán', 2)
  await page.keyboard.press('Enter')

  await expect(page.getByRole('heading', { name: 'Chuyển khoản để nhận vé' })).toBeVisible()
  const cancel = await tabTo(page, 'Huỷ đơn và chọn ghế khác', 6)
  await page.keyboard.press('Enter')
  await expect(page.getByRole('button', { name: 'Giữ đơn' })).toBeFocused() // the harmless answer
  await page.keyboard.press('Enter')
  await expect(cancel).toBeFocused()

  await transfer(800_000, (await page.getByText(/^EVH/).textContent())!)
  const show = page.getByRole('button', { name: /^Hiện mã QR/ })
  await expect(show).toBeVisible({ timeout: 25_000 })
  await show.focus()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('img', { name: 'Mã QR để vào cổng' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(show).toBeFocused()
})

test('the menu and a question leave the keyboard where it was', async ({ page }) => {
  const event = await newEvent({ title: 'Câu hỏi', rejected: 'Thiếu ảnh' })
  await signIn(page, `/organizer/events/${event.id}/shows/${event.showId}?tab=settings`, event.organizer)
  const remove = page.getByRole('button', { name: 'Xoá suất diễn' })
  await remove.focus()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('button', { name: 'Thôi' })).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(remove).toBeFocused()

  const menu = page.locator('summary')
  await menu.focus()
  await page.keyboard.press('Enter')
  await tabTo(page, 'Vé của tôi', 1)
  await page.keyboard.press('Escape')
  await expect(page.getByRole('link', { name: 'Vé của tôi' })).toBeHidden()
  await expect(menu).toBeFocused()
  await page.keyboard.press('Enter')
  await tabTo(page, 'Vé của tôi', 1)
  await page.keyboard.press('Enter')
  await expect(page.getByRole('heading', { name: 'Vé của tôi' })).toBeFocused()

  await menu.click()
  await expect(page.getByRole('link', { name: 'Vé của tôi' })).toBeVisible()
  await page.getByRole('heading', { name: 'Vé của tôi' }).click()
  await expect(page.getByRole('link', { name: 'Vé của tôi' })).toBeHidden()
})
