import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

/**
 * What the pages may load, for the server that hosts them (`img-src`: MEDIA_BASE_URL there).
 * The browser tests run under it. Styles set by React's `style` are not inline styles to it.
 */
const CSP = [
  "default-src 'none'",
  "script-src 'self' https://challenges.cloudflare.com", // Turnstile
  'frame-src https://challenges.cloudflare.com',
  "style-src 'self'",
  "font-src 'self'",
  "img-src 'self' http://localhost:9000",
  "connect-src 'self'",
  "base-uri 'none'",
  "form-action 'none'", // scripts send every form
  "frame-ancestors 'none'",
].join('; ')

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // Found only when a gate opens its camera, which would reload every open page the first time.
  optimizeDeps: { include: ['jsqr'] },
  // The backend's FRONTEND_URL defaults to this port: links in its emails come here.
  // Pages and API under one name, as nginx does it.
  server: { port: 3000, strictPort: true, proxy: { '/api': 'http://localhost:8010' } },
  preview: { port: 3000, strictPort: true, headers: { 'Content-Security-Policy': CSP } },
  build: { assetsInlineLimit: 0 }, // a font or picture inside the CSS would need `data:` in the policy
  test: { include: ['src/**/*.test.ts'] },
})
