import { expect, test as base, type Page } from '@playwright/test'

/** Every test also fails when a page does what the content policy forbids, or leaves an error uncaught. */
export const test = base.extend<{ clean: void }>({
  clean: [
    async ({ context }, use) => {
      const problems: string[] = []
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
