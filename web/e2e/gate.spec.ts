import { chromium, expect, signIn, test, type Page } from './test'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { buy, call, newCustomer, newEvent } from './world'

/** An event tonight, two sold tickets, and someone at its gate. */
async function tonight() {
  const event = await newEvent({ title: 'Tối nay', days: [0.1] })
  const [bought, staff] = await Promise.all([buy(event.showId, ['A-1-1', 'A-1-2']), newCustomer()])
  await call('POST', `/events/${event.id}/staff`, { token: event.organizer, json: { email: staff.email } })
  return { ...event, ...bought, staff: staff.token, buyer: bought.token }
}
const type = async (page: Page, code: string) => {
  await page.getByLabel('Nhập mã').fill(code)
  await page.getByLabel('Nhập mã').press('Enter')
}

test('a ticket opens the gate once, and only the organizer can undo that', async ({ page, browser }) => {
  const { showId, codes, staff, organizer } = await tonight()
  await signIn(page, '/gate', staff)
  await page.getByRole('link', { name: 'Tối nay' }).click()
  await expect(page.getByText('Đã vào 0/2')).toBeVisible()
  await type(page, codes[0]!)
  await expect(page.getByText('Mời vào')).toBeVisible()
  await expect(page.getByText('Đã vào 1/2')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Hoàn tác' })).toHaveCount(0)
  await type(page, codes[0]!)
  await expect(page.getByText('Vé đã dùng')).toBeVisible()
  await expect(page.getByText(/^Đã vào lúc \d\d:\d\d:\d\d/)).toBeVisible()
  await type(page, 'https://example.com/quang-cao')
  await expect(page.getByText('Không có vé này')).toBeVisible()

  const boss = await browser.newPage()
  await signIn(boss, `/gate/${showId}`, organizer)
  await type(boss, codes[0]!)
  await boss.getByRole('button', { name: 'Hoàn tác lượt quét' }).click()
  await boss.getByRole('button', { name: 'Hoàn tác lượt quét' }).click()
  await expect(boss.getByText('Đã vào 0/2')).toBeVisible()
  await type(boss, codes[0]!)
  await expect(boss.getByText('Mời vào')).toBeVisible()
})

test('the wrong show, a stranger at the gate, and a lost network', async ({ page, browser, context }) => {
  const [a, b] = await Promise.all([tonight(), tonight()])
  await signIn(page, `/gate/${a.showId}`, a.organizer)
  await type(page, b.codes[0]!) // same organizer, another event
  await expect(page.getByText('Sai suất diễn')).toBeVisible()
  await page.getByRole('button', { name: 'Quét vé tiếp' }).click()

  await context.setOffline(true)
  await type(page, a.codes[0]!)
  await expect(page.getByText('Chưa kiểm tra được')).toBeVisible()
  await context.setOffline(false)
  // The first request did reach the server this time, only its answer was lost.
  await call('POST', '/check-ins', { token: a.staff, json: { code: a.codes[0], show_id: a.showId } })
  await page.getByRole('button', { name: 'Kiểm tra lại' }).click()
  await expect(page.getByText('có thể chính là lần đó')).toBeVisible()

  const stranger = await browser.newPage()
  await signIn(stranger, `/gate/${a.showId}`, a.buyer)
  await expect(stranger.getByText('không soát vé cho suất diễn này')).toBeVisible()
})

test('a scanner in the hand: too fast, and after a refusal', async ({ page }) => {
  const { showId, codes, staff } = await tonight()
  await page.route('**/api/v1/check-ins', async (r) => {
    await new Promise((f) => setTimeout(f, 1000))
    await r.continue()
  })
  await signIn(page, `/gate/${showId}`, staff)
  await type(page, codes[0]!)
  await type(page, codes[1]!) // the next guest, while the first answer is on its way
  await expect(page.getByText('Mời vào')).toBeVisible()
  const skipped = page.getByText('Vé quét sau chưa được kiểm tra')
  await expect(page.getByText('Vé trước:')).toBeVisible()
  await expect(skipped).toBeVisible() // for as long as it takes
  await type(page, codes[1]!)
  await expect(page.getByText('Đã vào 2/2')).toBeVisible()
  await expect(skipped).toHaveCount(0)

  // The scanner types where the cursor is, so it must be back in the field.
  await type(page, 'khong-phai-ve')
  await page.getByRole('button', { name: 'Quét vé tiếp' }).click()
  await expect(page.getByLabel('Nhập mã')).toBeFocused()
})

test('a welcome does not stay for the next guest', async ({ page }) => {
  const { showId, codes, organizer } = await tonight()
  await signIn(page, `/gate/${showId}`, organizer)
  await type(page, codes[0]!)
  await expect(page.getByText('Mời vào')).toBeVisible()
  await expect(page.getByText('Mời vào')).toHaveCount(0)
  await expect(page.getByText('Vé trước: Khu A, hàng 1, ghế')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Hoàn tác lượt quét' })).toBeVisible()
})

/** What a camera sees: ticket 1, nothing, ticket 2, nothing, and again from the start. */
async function film(page: Page, buyer: string, file: string) {
  await signIn(page, '/tickets', buyer)
  const [W, H] = [480, 480]
  const frame = (luma: Buffer) =>
    Buffer.concat([Buffer.from('FRAME\n'), luma, Buffer.alloc((W * H) / 2, 128)])
  const nothing = frame(Buffer.alloc(W * H, 90))
  const frames: Buffer[] = []
  const lab = await page.context().newPage() // blank: the site's policy allows no `data:` picture
  for (const i of [0, 1]) {
    await page.getByRole('button', { name: 'Hiện mã QR' }).nth(i).click()
    const qr = await page.getByRole('dialog').getByRole('img').evaluate((svg) => {
      const copy = svg.cloneNode(true) as SVGElement
      copy.setAttribute('xmlns', 'http://www.w3.org/2000/svg')
      return copy.outerHTML
    })
    const pixels = await lab.evaluate(
      async ([svg, w, h]) => {
        const image = new Image()
        image.src = `data:image/svg+xml,${encodeURIComponent(svg)}`
        await image.decode()
        const canvas = new OffscreenCanvas(w, h)
        const context = canvas.getContext('2d')!
        context.fillStyle = '#777'
        context.fillRect(0, 0, w, h)
        context.drawImage(image, 80, 80, 320, 320)
        const { data } = context.getImageData(0, 0, w, h)
        return Array.from({ length: w * h }, (_, p) => data[p * 4]!)
      },
      [qr, W, H] as const,
    )
    await page.keyboard.press('Escape')
    frames.push(...Array(20).fill(frame(Buffer.from(pixels))), ...Array(40).fill(nothing))
  }
  writeFileSync(file, Buffer.concat([Buffer.from(`YUV4MPEG2 W${W} H${H} F10:1 Ip A1:1 C420jpeg\n`), ...frames]))
}

for (const reader of ['of the phone', 'in JavaScript'])
  test(`the camera reads tickets with the reader ${reader}`, async ({ page, baseURL }) => {
    const { showId, staff, buyer } = await tonight()
    const folder = mkdtempSync(join(tmpdir(), 'gate-'))
    const file = join(folder, 'camera.y4m')
    await film(page, buyer, file)
    const browser = await chromium.launch({
      channel: 'chrome',
      args: [
        '--use-fake-ui-for-media-stream',
        '--use-fake-device-for-media-stream',
        `--use-file-for-fake-video-capture=${file}`,
      ],
    })
    try {
      const gate = await browser.newPage({ baseURL })
      if (reader === 'in JavaScript')
        await gate.addInitScript(() => Reflect.deleteProperty(window, 'BarcodeDetector'))
      await signIn(gate, `/gate/${showId}`, staff)
      const native = await gate.evaluate(async () => {
        const B = window.BarcodeDetector
        return !!B && (await B.getSupportedFormats()).includes('qr_code')
      })
      test.skip(reader === 'of the phone' && !native, 'this computer has no reader of its own')
      await gate.getByRole('button', { name: 'Bật camera' }).click()
      await expect(gate.getByText('Mời vào')).toBeVisible()
      await expect(gate.getByText('Đã vào 1/2')).toBeVisible()
      if (reader === 'in JavaScript') // iPhones take the camera away: a call, a locked phone
        await gate.evaluate(() => {
          const [track] = (document.querySelector('video')!.srcObject as MediaStream).getTracks()
          track!.stop()
          track!.dispatchEvent(new Event('ended'))
        })
      // The first ticket was in view for two seconds without being called used.
      await expect(gate.getByText('Đã vào 2/2')).toBeVisible()
      await expect(gate.getByText('Mời vào')).toBeVisible()
      // Shown again later, it is.
      await expect(gate.getByText('Vé đã dùng')).toBeVisible({ timeout: 15_000 })
    } finally {
      await browser.close()
      rmSync(folder, { recursive: true })
    }
  })
