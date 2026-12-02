// Screenshots of the style guide and the dashboard in every palette candidate.
import { chromium } from 'playwright'

const [out = 'screenshots'] = process.argv.slice(2)
const BASE = process.env.WEB_URL ?? 'http://localhost:5173'
const browser = await chromium.launch()
const ctx = await browser.newContext({ viewport: { width: 1360, height: 860 } })
const page = await ctx.newPage()
page.on('pageerror', (e) => console.log('PAGE ERROR', e.message))
await page.goto(`${BASE}/login`)
await page.fill('#email', 'demo@caseloop.dev')
await page.fill('#password', 'caseloop-demo-2026')
await page.click('button[type=submit]')
await page.waitForURL('**/cases')
for (const p of ['indigo', 'teal', 'navy', 'violet']) {
  await page.goto(`${BASE}/styleguide`)
  await page.click(`[data-testid=palette-${p}]`)
  await page.waitForTimeout(300)
  await page.screenshot({ path: `${out}/${p}-styleguide.png`, fullPage: true })
  await page.click('nav[aria-label=Main] >> text=Cases')
  await page.waitForSelector('tbody tr')
  await page.waitForTimeout(300)
  await page.screenshot({ path: `${out}/${p}-dashboard.png` })
  console.log('saved', p)
}
await browser.close()
