import { expect, test, type Page } from '@playwright/test'

const password = process.env.RETRACE_E2E_PASSWORD || ''
const photo = process.env.RETRACE_E2E_PHOTO || ''
const staff = process.env.RETRACE_E2E_OPERATOR || ''
const admin = process.env.RETRACE_E2E_ADMIN || ''
const screenshotDir = process.env.RETRACE_E2E_SCREENSHOTS

async function signIn(page: Page, email: string) {
  await page.goto('/')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(password)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
}

test('text-only report, later inventory match, private claim, verified physical handover', async ({ browser }) => {
  test.skip(!password || !photo || !staff, 'Requires disposable test accounts and an actual photo.')
  const passenger = await browser.newPage({ viewport: { width: 1280, height: 880 } })
  const operator = await browser.newPage()
  try {
    await passenger.goto('/')
    await passenger.getByRole('button', { name: 'Create a passenger account', exact: true }).click()
    await passenger.getByLabel('Full name').fill('Browser Test Passenger')
    await passenger.getByLabel('Email').fill(`browser-${Date.now()}@example.test`)
    await passenger.getByLabel('Password').fill(password)
    await passenger.getByRole('button', { name: 'Create account', exact: true }).click()
    await expect(passenger.getByRole('heading', { name: 'Report a lost item' })).toBeVisible()
    await passenger.getByLabel('Item description').fill('An orange-red miniature toy sports car with yellow stripes and black windows')
    await passenger.getByRole('button', { name: 'Submit and search' }).click()
    await expect(passenger.getByRole('heading', { name: 'Search and compare' })).toBeVisible()
    await expect(passenger.getByText('No reliable match is currently available.')).toBeVisible({ timeout: 35_000 })

    await signIn(operator, staff)
    await expect(operator.getByRole('heading', { name: 'Station inventory' })).toBeVisible()
    await operator.getByRole('link', { name: 'Register found item' }).click()
    const counter = `Browser verification ${crypto.randomUUID().replace(/[^a-z]/g, "").slice(0, 10)}`
    await operator.getByLabel('Collection counter').fill(counter)
    await operator.getByLabel('Found time (IST)').fill(new Date(Date.now() + (5.5 * 60 - 60) * 60000).toISOString().slice(0, 16))
    await operator.getByLabel('Item photos').setInputFiles(photo)
    await operator.getByLabel(/reviewed every photo/).check()
    await operator.getByRole('button', { name: 'Register item', exact: true }).click()
    await expect(operator.getByRole('heading', { name: 'Station inventory' })).toBeVisible()
    const item = operator.getByRole('row').filter({ hasText: counter })
    await expect(item).toContainText('Available', { timeout: 85_000 })

    await expect(passenger.getByRole('button', { name: 'Start claim' }).first()).toBeVisible({ timeout: 45_000 })
    await passenger.getByRole('button', { name: 'Compare', exact: true }).first().click()
    await expect(passenger.getByRole('heading', { name: 'Compare selected candidates' })).toBeVisible()
    if (screenshotDir) await passenger.screenshot({ path: `${screenshotDir}/passenger-search.png`, fullPage: true })
    await passenger.getByRole('button', { name: 'Start claim' }).first().click()
    const evidence = 'A small handwritten 76 inside the body shell.'
    await passenger.getByLabel('Details only you would know').fill(evidence)
    await passenger.getByRole('button', { name: 'Submit claim', exact: true }).click()
    await expect(passenger.getByText('Claim submitted. Track the station’s review in Claims.')).toBeVisible()

    await operator.getByRole('link', { name: 'Claims verification' }).click()
    await operator.getByRole('button', { name: 'Review claim' }).first().click()
    await expect(operator.getByText(evidence)).toBeVisible()
    await operator.getByLabel('Decision').selectOption('approved')
    await operator.getByLabel('Verification note').fill('Verified the provided private mark with the claimant.')
    await operator.getByLabel(/verified the ownership evidence/).check()
    await operator.getByRole('button', { name: 'Save decision' }).click()
    await expect(operator.getByText('Claim approved.', { exact: true })).toBeVisible()
    await operator.getByRole('button', { name: 'Open handover' }).first().click()
    await operator.getByLabel('Verification note').fill('Recipient verified at the collection counter.')
    await operator.getByLabel(/verified the recipient/).check()
    await operator.getByRole('button', { name: 'Record handover' }).click()
    await expect(operator.getByText('Claim released.', { exact: true })).toBeVisible()
    await passenger.getByRole('link', { name: 'Claims', exact: true }).click()
    await expect(passenger.getByRole('row').filter({ hasText: 'Released' })).toHaveCount(1)
  } finally {
    await passenger.close()
    await operator.close()
  }
})

test('admin live data, benchmark charts, and small-screen layout', async ({ page }) => {
  test.skip(!password || !admin, 'Requires a disposable administrator account.')
  await page.setViewportSize({ width: 1440, height: 960 })
  await signIn(page, admin)
  await expect(page.getByRole('heading', { name: 'Operations overview' })).toBeVisible()
  await expect(page.getByText('Postgres', { exact: true })).toBeVisible()
  await expect(page.getByRole('img', { name: /schematic purple and green/i })).toBeVisible()
  if (screenshotDir) await page.screenshot({ path: `${screenshotDir}/admin-desktop.png`, fullPage: true })
  await page.getByRole('link', { name: 'Benchmarks', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'FAISS index comparison' })).toBeVisible()
  await expect(page.getByRole('cell', { name: 'HNSW', exact: true })).toBeVisible()
  await page.setViewportSize({ width: 375, height: 812 })
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375)
  if (screenshotDir) await page.screenshot({ path: `${screenshotDir}/admin-mobile.png`, fullPage: true })
  await page.setViewportSize({ width: 812, height: 375 })
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(812)
})
