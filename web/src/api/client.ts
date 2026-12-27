import createClient, { type Middleware } from 'openapi-fetch'
import { learnTime } from '../lib/clock'
import { getToken, setToken } from '../lib/session'
import type { components, paths } from './schema'

export type Schemas = components['schemas']

type Details = {
  fields?: { loc: (string | number)[]; message: string }[]
  seat_ids?: string[]
  hold_id?: string
  order_id?: string
  remaining?: number
}

export class ApiError extends Error {
  constructor(
    readonly status: number, // 0: no answer at all
    readonly code: string,
    message: string,
    readonly details: Details = {},
    readonly retryAfter: number | null = null,
    readonly requestId: string | null = null,
  ) {
    super(message)
  }

  /** Worth sending again as it is: the request may never have been handled. */
  get temporary() {
    return this.status === 0 || this.status === 429 || this.status >= 500
  }
}

const auth: Middleware = {
  onRequest({ request }) {
    const token = getToken()
    if (token) request.headers.set('Authorization', `Bearer ${token}`)
  },
  async onResponse({ request, response }) {
    learnTime(response.headers)
    if (response.ok) return
    // Cloudflare or a proxy may answer with a page of its own instead of the API's JSON.
    const { error } = await response.json().catch(() => ({ error: null }))
    const code: string = error?.code ?? `HTTP_${response.status}`
    // Signed out elsewhere, or the token expired. Not when another tab has signed in since.
    if (code === 'UNAUTHENTICATED' && request.headers.get('Authorization') === `Bearer ${getToken()}`)
      setToken(null)
    throw new ApiError(
      response.status,
      code,
      error?.message ?? response.statusText,
      error?.details ?? {},
      Number(response.headers.get('Retry-After')) || null,
      response.headers.get('X-Request-ID'),
    )
  },
  onError({ error }) {
    return error instanceof ApiError ? error : new ApiError(0, 'NETWORK', String(error))
  },
}

/** A phone that changes networks may otherwise wait minutes for an answer that never comes. */
function impatient(request: Request) {
  if (request.headers.get('Content-Type')?.startsWith('multipart/')) return fetch(request) // pictures
  const safeTwice = request.method === 'GET' || request.headers.has('Idempotency-Key')
  const limit = new AbortController()
  const timer = setTimeout(() => limit.abort(), safeTwice ? 15_000 : 40_000)
  request.signal.addEventListener('abort', () => limit.abort())
  return fetch(request, { signal: limit.signal }).finally(() => clearTimeout(timer))
}

const sending = new Map<string, Promise<Response>>()

/** A button pressed twice before the page could disable it sends one request, not two. */
async function once(request: Request) {
  if (request.method === 'GET' || request.headers.get('Content-Type')?.startsWith('multipart/'))
    return impatient(request)
  const what = `${request.method} ${request.url} ${await request.clone().text()}`
  let answer = sending.get(what)
  if (!answer) {
    answer = impatient(request).finally(() => sending.delete(what))
    sending.set(what, answer)
  }
  return (await answer).clone()
}

/**
 * Whether to send a request again by itself: one that only reads, or has a key by which the server
 * knows it. Not without a network: the page says so, and asks again when it is back.
 */
export const retry = (count: number, error: Error) =>
  error instanceof ApiError &&
  error.temporary &&
  count < 3 &&
  navigator.onLine &&
  (error.retryAfter ?? 0) <= 15

export const retryDelay = (count: number, error: Error) =>
  error instanceof ApiError && error.retryAfter
    ? error.retryAfter * 1000
    : 1000 * 2 ** count * (0.5 + Math.random()) // spread out: everyone failed at once

// No address: the API is at the website's own. That works on every host name the website has, and
// where Cloudflare Access guards one, the requests carry its cookie.
export const api = createClient<paths>({ fetch: once })
api.use(auth)

/** The body of an answer. Errors were thrown by the middleware above. */
export async function body<T>(answer: Promise<{ data?: T }>): Promise<T> {
  return (await answer).data as T
}

const MESSAGES: Record<string, string> = {
  NETWORK: 'Không kết nối được máy chủ. Kiểm tra mạng rồi thử lại.',
  UNAUTHENTICATED: 'Phiên đăng nhập đã hết. Vui lòng đăng nhập lại.',
  INVALID_CREDENTIALS: 'Email hoặc mật khẩu không đúng.',
  FORBIDDEN: 'Tài khoản này không được phép làm việc đó.',
  CAPTCHA_FAILED: 'Chưa xác nhận được bạn là người thật. Vui lòng làm lại bước xác nhận.',
  CAPTCHA_UNAVAILABLE: 'Hệ thống xác nhận người thật đang lỗi. Vui lòng thử lại sau ít phút.',
  EMAIL_NOT_VERIFIED: 'Hãy xác minh email trước khi mua vé.',
  NOT_ADMITTED: 'Lượt vào mua vé đã hết. Vui lòng xếp hàng lại.',
  QUEUE_DISABLED: 'Phòng chờ vừa được tắt. Bấm “Thử lại” để chọn ghế.',
  NOT_FOUND: 'Không tìm thấy nội dung này.',
  EMAIL_TAKEN: 'Email này đã có tài khoản.',
  SEAT_UNAVAILABLE: 'Ghế bạn chọn vừa có người khác giữ. Vui lòng chọn ghế khác.',
  ACTIVE_HOLD_EXISTS: 'Bạn đang giữ ghế cho suất diễn này rồi.',
  HOLD_NOT_ACTIVE: 'Lượt giữ ghế này không còn hiệu lực.',
  HOLD_EXPIRED: 'Đã hết thời gian giữ ghế. Vui lòng chọn lại.',
  ORDER_ALREADY_EXISTS: 'Lượt giữ ghế này đã có đơn hàng.',
  SHOW_EXISTS: 'Sự kiện đã có suất diễn này: cùng địa điểm, cùng giờ.',
  SHOW_HAS_SALES: 'Suất diễn này đã có người mua hoặc khách mời, nên không xoá được.',
  SEAT_NOT_BLOCKED: 'Ghế này chưa được khoá, hoặc đã có khách mời.',
  FILE_TOO_LARGE: 'Ảnh phải nhỏ hơn 5 MB.',
  UNSUPPORTED_FILE: 'Ảnh phải là JPEG, PNG hoặc WebP.',
  SHOW_CANCELLED: 'Suất diễn này đã bị huỷ.',
  INVALID_STATE: 'Thao tác này không còn thực hiện được. Hãy tải lại trang để xem trạng thái mới.',
  INVALID_RESET_TOKEN: 'Link đặt lại mật khẩu không đúng, đã hết hạn hoặc đã dùng.',
  INVALID_VERIFICATION_TOKEN: 'Link này không đúng hoặc đã hết hạn.',
  WRONG_PASSWORD: 'Mật khẩu hiện tại không đúng.',
  VALIDATION_ERROR: 'Thông tin chưa hợp lệ. Vui lòng kiểm tra lại.',
  SERVICE_UNAVAILABLE: 'Hệ thống đang bận. Vui lòng thử lại sau giây lát.',
}

/** What to tell the customer. The server's own messages are in English, for developers. */
export function explain(error: unknown): string {
  if (!(error instanceof ApiError)) return 'Có lỗi xảy ra. Vui lòng thử lại.'
  if (error.code === 'RATE_LIMITED') {
    const wait = error.retryAfter
    if (!wait) return 'Bạn thao tác quá nhanh. Vui lòng đợi một lát rồi thử lại.'
    return `Bạn thao tác quá nhanh. Vui lòng thử lại sau ${wait < 90 ? `${wait} giây` : `${Math.ceil(wait / 60)} phút`}.`
  }
  if (error.code === 'PURCHASE_LIMIT_EXCEEDED') {
    const left = error.details.remaining ?? 0
    return left
      ? `Mỗi người mua tối đa 8 vé cho một suất diễn. Bạn còn mua được ${left} vé.`
      : 'Bạn đã mua đủ 8 vé cho suất diễn này.'
  }
  if (error.code === 'NETWORK' && /^admin[.-]/.test(globalThis.location?.hostname))
    // Cloudflare Access has sent the request to its sign-in page, which a script may not follow.
    return 'Không kết nối được máy chủ. Nếu mở trang này đã lâu, hãy tải lại trang để đăng nhập lại.'
  const known = MESSAGES[error.code]
  if (known) return known
  return `Có lỗi xảy ra. Vui lòng thử lại.${error.requestId ? ` Mã hỗ trợ: ${error.requestId}` : ''}`
}

const FIELDS: Record<string, string> = {
  email: 'Email không hợp lệ.',
  password: 'Mật khẩu cần ít nhất 10 ký tự và không quá dễ đoán.',
  new_password: 'Mật khẩu cần ít nhất 10 ký tự và không quá dễ đoán.',
  full_name: 'Họ tên không được để trống, chứa link hay xuống dòng.',
  starts_at: 'Giờ diễn phải ở tương lai, trong vòng 5 năm tới.',
  sale_starts_at: 'Giờ mở bán phải trước giờ diễn.',
  terms_version: 'Điều khoản vừa thay đổi. Hãy tải lại trang rồi đồng ý lại.',
}

/** The problem with one field of the form that was sent, if the server named it. */
export function fieldError(error: unknown, field: string): string | undefined {
  if (!(error instanceof ApiError)) return
  const named = error.details.fields?.some((f) => f.loc.at(-1) === field)
  return named ? (FIELDS[field] ?? 'Giá trị không hợp lệ.') : undefined
}
