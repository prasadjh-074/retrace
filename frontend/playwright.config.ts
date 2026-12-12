import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './e2e',
  timeout: 120_000,
  fullyParallel: false,
  workers: 1,
  reporter: 'line',
  use: {
    baseURL: process.env.RETRACE_E2E_URL ?? 'http://127.0.0.1:5173',
    channel: process.env.RETRACE_E2E_CHANNEL || undefined,
    trace: 'retain-on-failure',
  },
})
