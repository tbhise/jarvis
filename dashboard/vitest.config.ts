import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    // The full suite runs multiple jsdom environments in parallel; a single
    // slow test (e.g. rendering the whole animated shell) can occasionally
    // need more than the 5s default under that contention.
    testTimeout: 10000,
  },
})
