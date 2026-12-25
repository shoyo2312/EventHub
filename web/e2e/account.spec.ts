import { expect, test } from './test'
import { call, mailedLink, newCustomer, newEmail, newEvent, order, PASSWORD } from './world'

test('a forgotten password is reset from the emailed link', async ({ page }) => {
  const { email } = await newCustomer()
  await page.goto('/forgot-password')
  await page.getByLabel('Email').fill(email)
  await page.getByRole('button', { name: 'Gửi link' }).click()
  await expect(page.getByText('link đặt lại mật khẩu đang được gửi')).toBeVisible()

  // As the backend will write it: after #, where no server or log sees it.
  const link = (await mailedLink(email, '/reset-password')).replace('?token=', '#token=')
  await page.goto(link)
  await page.getByLabel('Mật khẩu mới').fill('mot mat khau khac han')
  expect(page.url()).toMatch(/\/reset-password$/)
  await page.getByRole('button', { name: 'Đổi mật khẩu' }).click()
  await expect(page.getByText('Đã đổi mật khẩu')).toBeVisible()

  await page.getByRole('main').getByRole('link', { name: 'Đăng nhập' }).click()
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Mật khẩu').fill(PASSWORD)
  await page.getByRole('button', { name: 'Đăng nhập' }).click()
  await expect(page.getByText('Email hoặc mật khẩu không đúng')).toBeVisible()
  await page.getByLabel('Mật khẩu').fill('mot mat khau khac han')
  await page.getByRole('button', { name: 'Đăng nhập' }).click()
  await expect(page.getByText('Nguyễn Thị Lan')).toBeVisible()
})

test('changing the email, the password, and signing out everywhere', async ({ page }) => {
  const { token } = await newCustomer()
  const fresh = newEmail('moi')
  await page.goto('/')
  await page.evaluate((t) => localStorage.setItem('eventhub.token', t), token)
  await page.goto('/account')
  const section = (title: string) =>
    page.locator('section').filter({ has: page.getByRole('heading', { name: title, exact: true }) })

  const email = section('Email')
  await email.getByLabel('Email mới').fill(fresh)
  await email.getByLabel('Mật khẩu hiện tại').fill('sai mat khau roi')
  await email.getByRole('button').click()
  await expect(email.getByText('Mật khẩu hiện tại không đúng')).toBeVisible()
  await email.getByLabel('Mật khẩu hiện tại').fill(PASSWORD)
  await email.getByRole('button').click()
  await expect(email.getByText(`Đã gửi link tới ${fresh}`)).toBeVisible()
  await page.goto(await mailedLink(fresh, '/change-email'))
  await page.getByRole('button', { name: 'Xác nhận đổi email' }).click()
  await expect(page.getByText('Đã đổi email')).toBeVisible()

  await page.goto('/account')
  await expect(page.getByText(fresh)).toBeVisible()
  const password = section('Mật khẩu')
  await password.getByLabel('Mật khẩu hiện tại').fill(PASSWORD)
  await password.getByLabel('Mật khẩu mới').fill('mot mat khau khac han')
  await password.getByRole('button').click()
  await expect(password.getByText('Đã đổi mật khẩu')).toBeVisible()
  await expect(call('GET', '/me', { token })).rejects.toThrow('401')

  await page.getByRole('button', { name: 'Đăng xuất mọi thiết bị' }).click()
  await expect(page).toHaveURL(/\/login\?next=%2Faccount/)
})

test('an expired session goes to the login page and comes back', async ({ page }) => {
  const { email } = await newCustomer()
  await page.goto('/')
  await page.evaluate(() => localStorage.setItem('eventhub.token', 'not.a.token'))
  await page.goto('/orders')
  await expect(page).toHaveURL(/\/login\?next=%2Forders/)
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Mật khẩu').fill(PASSWORD)
  await page.getByRole('button', { name: 'Đăng nhập' }).click()
  await expect(page).toHaveURL(/\/orders$/)
  await expect(page.getByText('Bạn chưa có đơn hàng nào')).toBeVisible()
})

test('the bot check runs under the content policy, and the form waits for it', async ({ page }) => {
  // Cloudflare's own key for tests, which always passes. This backend does not check the answer.
  await page.route('**/api/v1/config', (r) =>
    r.fulfill({ json: { terms_version: 'dev', turnstile_site_key: '1x00000000000000000000AA' } }),
  )
  const submit = page.getByRole('button', { name: 'Tạo tài khoản' })
  let release = () => {}
  const held = new Promise<void>((r) => (release = r))
  await page.route('https://challenges.cloudflare.com/turnstile/v0/api.js*', async (r) => {
    await held
    await r.continue()
  })
  await page.goto('/register')
  await expect(submit).toBeDisabled()
  release()
  await expect(submit).toBeEnabled({ timeout: 20_000 })
})

test('every page says where to write to', async ({ page }) => {
  await page.route('**/api/v1/config', (r) =>
    r.fulfill({
      json: { terms_version: 'dev', turnstile_site_key: null, support_email: 'hotro@example.com' },
    }),
  )
  await page.goto('/login')
  await expect(page.getByRole('link', { name: 'Hỗ trợ: hotro@example.com' })).toHaveAttribute(
    'href',
    'mailto:hotro@example.com',
  )
})

test('nothing of an account is left for the next one, also when another tab signed out', async ({
  page,
  context,
}) => {
  const event = await newEvent({ title: 'Đơn của người trước' })
  const { token, order: first } = await order(event.showId, ['A-1-1'])
  const next = await newCustomer()
  await page.goto('/')
  await page.evaluate((t) => localStorage.setItem('eventhub.token', t), token)
  await page.goto(`/orders/${first.id}`)
  await expect(page.getByRole('heading', { name: event.title })).toBeVisible()

  const other = await context.newPage()
  await other.goto('/')
  await other.getByText('Nguyễn Thị Lan').click()
  await other.getByRole('button', { name: 'Đăng xuất' }).click()

  await page.route('**/api/v1/orders/*', () => {}) // no answer: whatever shows now was kept
  await page.getByLabel('Email').fill(next.email)
  await page.getByLabel('Mật khẩu').fill(PASSWORD)
  await page.getByRole('button', { name: 'Đăng nhập' }).click()
  await expect(page).toHaveURL(new RegExp(`/orders/${first.id}$`))
  await expect(page.getByText('Đang tải…')).toBeVisible()
  await expect(page.getByText(event.title)).toBeHidden()
})
