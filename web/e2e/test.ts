import { expect, test as base } from '@playwright/test'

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
