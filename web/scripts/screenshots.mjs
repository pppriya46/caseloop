// Takes screenshots of every screen (light, dark, narrow) with a headless browser.
// Needs: the API on :8000, `npx vite` on :5173, and a reviewer account.
//   node scripts/screenshots.mjs <out-dir> [email] [password]
import { chromium } from 'playwright'

const [out = 'screenshots', email = 'demo@caseloop.dev', password = 'caseloop-demo-2026'] = process.argv.slice(2)
const BASE = process.env.WEB_URL ?? 'http://localhost:5173'

const browser = await chromium.launch()
const shot = async (page, name) => {
  await page.waitForTimeout(400)
  await page.screenshot({ path: `${out}/${name}.png`, fullPage: true })
  console.log('saved', name)
}

for (const [label, viewport, dark] of [
  ['desktop', { width: 1440, height: 900 }, false],
  ['desktop-dark', { width: 1440, height: 900 }, true],
  ['tablet', { width: 820, height: 1100 }, false],
]) {
  const ctx = await browser.newContext({ viewport, deviceScaleFactor: 1, colorScheme: dark ? 'dark' : 'light' })
  const page = await ctx.newPage()
  page.on('pageerror', (e) => console.log('PAGE ERROR', label, e.message))
  page.on('console', (m) => m.type() === 'error' && console.log('CONSOLE', label, m.text()))
  await page.goto(`${BASE}/login`)
  await shot(page, `${label}-1-login`)
  await page.fill('#email', email)
  await page.fill('#password', 'wrong-password')
  await page.click('button[type=submit]')
  await page.waitForSelector('[role=alert]')
  await shot(page, `${label}-2-login-error`)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL('**/cases')
  await page.waitForSelector('tbody tr')
  await shot(page, `${label}-3-dashboard`)
  await ctx.close()
}
await browser.close()
