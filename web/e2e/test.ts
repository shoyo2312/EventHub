import { expect, test as base, type Page } from '@playwright/test'

/**
 * Every test also fails when a page does what the content policy forbids, leaves an error uncaught,
 * or tells the server that it broke. `breaks` is for the test in which it should.
 */
export const test = base.extend<{ breaks: boolean; clean: void }>({
  breaks: [false, { option: true }],
  clean: [
    async ({ context, breaks }, use) => {
      const problems: string[] = []
      context.on('request', (r) => {
        if (!breaks && r.url().endsWith('/page-errors')) problems.push(r.postData()!)
      })
      context.on('weberror', (e) => problems.push(String(e.error())))
      context.on('console', (m) => {
        if (/Content Security Policy|Permissions policy/i.test(m.text())) problems.push(m.text())
      })
      await use()
      expect(problems).toEqual([])
    },
    { auto: true },
  ],
})
export { chromium, expect, type Page } from '@playwright/test'

export const signIn = async (page: Page, path: string, token: string) => {
  await page.addInitScript((t) => localStorage.setItem('eventhub.token', t), token)
  await page.goto(path)
}
export const seat = (page: Page, name: string) => {
  const [section, row, number] = name.split('-')
  return page.getByRole('button', { name: `Khu ${section}, hàng ${row}, ghế ${number}`, exact: true })
}
export const openSection = (page: Page, name: string) =>
  page.getByRole('button', { name: new RegExp(`^Khu ${name} `) }).click()
/** An admin's list of stray payments, down to this one: oldest first, and other tests leave some. */
export async function findPayment(page: Page, note: string) {
  const line = page.getByRole('listitem').filter({ hasText: note })
  await expect(page.getByText('Nội dung:').first()).toBeVisible()
  await expect(async () => {
    if (!(await line.count()))
      await page.getByRole('button', { name: 'Xem thêm' }).click({ timeout: 1000 })
    await expect(line).toBeVisible({ timeout: 1000 })
  }).toPass({ timeout: 20_000 })
  return line
}
/** Coming back to a page after a while makes it ask the server again, a few times if it must.
 * Needs `page.clock.install()`. */
export async function comeBackLater(page: Page) {
  await page.clock.runFor(11_000)
  await page.evaluate(() => window.dispatchEvent(new Event('visibilitychange')))
  for (let i = 0; i < 10; i++) {
    await page.clock.runFor(5000)
    await page.waitForTimeout(100)
  }
}
