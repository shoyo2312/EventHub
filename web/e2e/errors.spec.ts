import { expect, signIn, test, type Page } from './test'
import { newEvent, newOrganizer } from './world'

const PART = '**/assets/Events-*.js' // of the site, that only organizers load
const link = (page: Page) => page.getByRole('link', { name: 'Ban tổ chức' })
const openPart = async (page: Page) => {
  await page.locator('summary').first().click()
  await link(page).click()
}
const opened = (page: Page) => page.getByRole('heading', { name: 'Sự kiện của tôi' })
const home = (page: Page) => page.getByRole('link', { name: 'EventHub' }).first()

test('during a deploy a missing part of the site is asked for a few times', async ({ page }) => {
  const { token } = await newOrganizer()
  await signIn(page, '/', token)
  // The copies of the site are replaced one after the other: a reload may still get the old one.
  await page.route(PART, (r) => r.fulfill({ status: 404 }), { times: 3 })
  await openPart(page)
  await expect(opened(page)).toBeVisible({ timeout: 25_000 })
  await expect(page).toHaveURL(/\/organizer$/)
})

test('a part that stays missing does not reload for ever, and the way out is there', async ({
  page,
}) => {
  const { token } = await newOrganizer()
  let loads = 0
  page.on('load', () => loads++)
  await signIn(page, '/', token)
  await page.route(PART, (r) => r.fulfill({ status: 404 }))
  await openPart(page)
  await expect(page.getByRole('heading', { name: 'Trang gặp lỗi' })).toBeVisible({
    timeout: 25_000,
  })
  expect(loads).toBe(4)
  await home(page).click()
  await expect(page.getByRole('heading', { name: 'Trang gặp lỗi' })).toHaveCount(0)
  await expect(page.getByLabel('Đến ngày')).toBeVisible()
})

test('without a network a page not loaded yet says so, and opens when it is back', async ({
  page,
  context,
}) => {
  const { token } = await newOrganizer()
  await signIn(page, '/', token)
  await page.locator('summary').first().click()
  await expect(link(page)).toBeVisible()
  await context.setOffline(true)
  await link(page).click()
  await expect(page.getByRole('heading', { name: 'Chưa tải được trang này' })).toBeVisible()
  await expect(home(page)).toBeVisible() // not the browser's own error page
  await context.setOffline(false)
  await expect(opened(page)).toBeVisible()
})

test.describe('a page that breaks', () => {
  test.use({ breaks: true })

  test('leaves the rest of the site around it, and tells the server once', async ({ page }) => {
    const event = await newEvent({ title: 'Hỏng trang' })
    const told: unknown[] = []
    const answers: number[] = []
    page.on('response', (r) => {
      if (!r.url().endsWith('/page-errors')) return
      told.push(r.request().postDataJSON())
      answers.push(r.status())
    })
    await page.route(`**/api/v1/events/${event.id}`, (r) => r.fulfill({ json: { shows: null } }))
    await page.goto(`/events/${event.id}?show=secret#secret`)
    const broken = page.getByRole('heading', { name: 'Trang gặp lỗi' })
    await expect(broken).toBeVisible()
    await expect(page.getByRole('button', { name: 'Tải lại trang' })).toBeVisible()
    await home(page).click()
    await expect(page.getByLabel('Đến ngày')).toBeVisible()
    await page.goBack() // breaks again in the same way
    await expect(broken).toBeVisible()
    expect([204, 429]).toContain(answers[0]) // each address may tell ten an hour
    expect(told).toEqual([
      {
        message: expect.stringContaining('null'),
        page: `/events/${event.id}`,
        where: expect.stringMatching(/^at .*\/assets\/index-[\w-]+\.js:\d+:\d+\)?$/),
      },
    ])
  })
})
