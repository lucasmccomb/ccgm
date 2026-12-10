// Browser half of test-app-improve-e2e.sh: headless Chromium only, no window,
// no focus. Drives the widget on the vite-app fixture in dev-tree mode.
//
//   node app_improve_e2e.mjs URL OLD_TEXT NEW_TEXT REQUEST_TEXT
//
// Prints one JSON line on success; exits 1 with the reason otherwise.
// Playwright comes from NODE_PATH (orrery's pinned toolchain), so it is
// loaded with createRequire rather than a bare import.

import { createRequire } from 'node:module';
import path from 'node:path';

const [url, oldText, newText, requestText] = process.argv.slice(2);
if (!requestText) {
  console.error('usage: node app_improve_e2e.mjs URL OLD_TEXT NEW_TEXT REQUEST_TEXT');
  process.exit(2);
}

const require = createRequire(path.join(process.env.NODE_PATH || process.cwd(), 'noop.js'));
const { chromium } = require('playwright');

const EXPECTED = ['queued', 'setup', 'running', 'checking', 'landing', 'landed'];
const JOB_TIMEOUT_MS = 180_000;

function fail(msg) {
  throw new Error(msg);
}

const browser = await chromium.launch({ headless: true });
let page;
try {
  page = await browser.newPage();
  const pageErrors = [];
  page.on('pageerror', (err) => pageErrors.push(String(err)));

  await page.goto(url, { waitUntil: 'load' });
  const message = page.locator('#message');
  await message.filter({ hasText: oldText }).waitFor({ timeout: 15_000 });

  // A marker that only survives if the page is never reloaded.
  await page.evaluate(() => {
    window.__e2eMarker = 'no-reload';
  });

  // The widget mounts itself; open it with the platform's hotkey.
  await page.locator('app-improve').waitFor({ state: 'attached', timeout: 15_000 });
  const platform = await page.evaluate(() => navigator.platform);
  const hotkey = /mac/i.test(platform) ? 'Meta+Shift+KeyI' : 'Control+Alt+KeyI';
  await page.keyboard.press(hotkey);
  const panel = page.locator('app-improve .panel');
  await panel.waitFor({ state: 'visible', timeout: 5_000 });

  // Record every status text the widget renders, in order.
  await page.evaluate(() => {
    const status = document.querySelector('app-improve').shadowRoot.querySelector('.status');
    window.__statuses = [];
    new MutationObserver((records) => {
      for (const r of records) {
        for (const n of r.addedNodes) window.__statuses.push(n.textContent);
      }
    }).observe(status, { childList: true });
  });

  await page.locator('app-improve textarea').fill(requestText);
  await page.locator('app-improve button.submit').click();

  const statusLabels = async () =>
    page.evaluate(() => window.__statuses.map((s) => s.split(':')[0].trim()));
  await page.waitForFunction(
    () => window.__statuses.some((s) => /^(landed|failed|interrupted)\b/.test(s)),
    null,
    { timeout: JOB_TIMEOUT_MS, polling: 100 },
  );
  const statuses = await page.evaluate(() => window.__statuses.slice());
  const labels = (await statusLabels()).filter((s, i, all) => i === 0 || s !== all[i - 1]);
  if (JSON.stringify(labels) !== JSON.stringify(EXPECTED)) {
    fail(`status sequence ${JSON.stringify(labels)} != ${JSON.stringify(EXPECTED)}; raw ${JSON.stringify(statuses)}`);
  }

  // The fast-forward of the dev checkout reaches the page through HMR.
  await message.filter({ hasText: newText }).waitFor({ timeout: 30_000 });
  if ((await page.evaluate(() => window.__e2eMarker)) !== 'no-reload') fail('the page reloaded on land');

  const link = page.locator('app-improve a.link');
  const prUrl = await link.getAttribute('href');
  if (!/^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/pull\/\d+$/.test(prUrl || '')) fail(`PR link is ${prUrl}`);
  if (await link.isHidden()) fail('PR link is hidden after land');

  // Undo reverts the land; the text comes back, again without a reload.
  const undo = page.locator('app-improve button.undo');
  await undo.waitFor({ state: 'visible', timeout: 5_000 });
  await undo.click();
  await message.filter({ hasText: oldText }).waitFor({ timeout: 60_000 });
  await page.waitForFunction(
    () => window.__statuses.some((s) => /^undo (done|failed)\b/.test(s)),
    null,
    { timeout: 60_000, polling: 100 },
  );
  const undoStatus = await page.evaluate(() => window.__statuses.find((s) => /^undo (done|failed)\b/.test(s)));
  if (!undoStatus.startsWith('undo done')) fail(`undo status: ${undoStatus}`);
  if ((await page.evaluate(() => window.__e2eMarker)) !== 'no-reload') fail('the page reloaded on undo');
  if (pageErrors.length) fail(`page errors: ${pageErrors.join(' | ')}`);

  console.log(JSON.stringify({ statuses: labels, prUrl, undoStatus }));
} catch (err) {
  console.error(`FAIL: ${err.message}`);
  const seen = page ? await page.evaluate(() => window.__statuses).catch(() => null) : null;
  if (seen) console.error(`widget statuses: ${JSON.stringify(seen)}`);
  process.exitCode = 1;
} finally {
  await browser.close();
}
