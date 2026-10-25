import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import path from 'node:path'

export default defineConfig({
  plugins: [react()],
  cacheDir: process.env.SUBERGAR_FRONTEND_CACHE_DIR ?? path.resolve('.cache/vite'),
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: {
      '^/backend/health$': {
        target: 'http://127.0.0.1:8765',
        rewrite: () => '/health',
      },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./tests/setup.ts'],
    include: ['tests/**/*.test.{ts,tsx}'],
    maxWorkers: 1,
  },
})
