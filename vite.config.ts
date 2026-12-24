import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // Found only when a gate opens its camera, which would reload every open page the first time.
  optimizeDeps: { include: ['jsqr'] },
  // The backend's FRONTEND_URL defaults to this port: links in its emails come here.
  // http://admin.localhost:3000 is the admin host: pages and API under one name, as nginx does it.
  server: { port: 3000, strictPort: true, proxy: { '/api': 'http://localhost:8010' } },
  preview: { port: 3000, strictPort: true },
  test: { include: ['src/**/*.test.ts'] },
})
