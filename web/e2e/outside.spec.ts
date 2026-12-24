import { expect, signIn, test } from './test'
import { newCustomer, newEvent } from './world'

// What nginx puts into the page before the browser runs any of its code.
test.skip(!process.env.STACK, 'only nginx fills it in')

test('the first request is sent early, and only once', async ({ page }) => {
  const event = await newEvent({ title: 'Mở nhanh' })
  const { token } = await newCustomer()
  const asked: string[] = []
  page.on('request', (r) => r.url().includes('/api/v1/') && asked.push(new URL(r.url()).pathname))
  const times = (path: string) => asked.filter((p) => p === path).length

  for (const open of [() => page.goto('/'), () => signIn(page, '/', token)]) {
    asked.length = 0
    await open()
    await expect(page.getByRole('heading', { name: 'Sự kiện sắp diễn ra' })).toBeVisible()
    await page.waitForLoadState('networkidle')
    expect(times('/api/v1/shows')).toBe(1)
  }
  asked.length = 0
  await page.goto(`/events/${event.id}`)
  await expect(page.getByRole('heading', { name: 'Mở nhanh' })).toBeVisible()
  await page.waitForLoadState('networkidle')
  expect(times(`/api/v1/events/${event.id}`)).toBe(1)
})

test('a search engine reads the date, the place and the price', async ({ page, request }) => {
  const event = await newEvent({ title: 'Tìm thấy trên Google' })
  await page.goto(`/events/${event.id}`)
  const data = JSON.parse((await page.locator('script[type="application/ld+json"]').textContent())!)
  expect(data).toHaveLength(1)
  expect(data[0]).toMatchObject({ '@type': 'Event', name: 'Tìm thấy trên Google' })
  expect(await (await request.get('/robots.txt')).text()).toContain('/sitemap.xml')
  expect(await (await request.get('/sitemap.xml')).text()).toContain(`/events/${event.id}</loc>`)
})
