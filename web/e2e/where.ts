/**
 * Where the tests find everything: the built site in front of `npm run backend`, or, with STACK=1,
 * the production stack that `e2e/stack.sh` starts. The ports are those of `e2e/compose.yml`.
 */
const stack = !!process.env.STACK
export const SITE = stack ? 'http://localhost:18080' : 'http://localhost:3000'
/** The host name for admins: the only one where the stack's nginx shows the admin API. */
export const ADMIN_SITE = SITE.replace('localhost', 'admin.localhost')
export const API = stack ? SITE : 'http://localhost:8010'
export const ADMIN_API = stack ? ADMIN_SITE : API
export const MAIL = stack ? 'http://localhost:28025' : 'http://localhost:8025'
