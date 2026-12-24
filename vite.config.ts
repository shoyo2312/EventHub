import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // Found only when a gate opens its camera, which would reload every open page the first time.
  optimizeDeps: { include: ['jsqr'] },
  // The backend's FRONTEND_URL defaults to this port: links in its emails come here.
  server: { port: 3000, strictPort: true },
  preview: { port: 3000, strictPort: true },
  test: { include: ['src/**/*.test.ts'] },
})
