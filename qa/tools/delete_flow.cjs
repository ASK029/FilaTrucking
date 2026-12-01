// QA-055: a Delete option in every module (fake data, throw-away SQLite server; nothing real is touched).
// Usage: BASE=http://127.0.0.1:18086 NODE_PATH=qa/tools/node_modules SHOTS_DIR=qa/screenshots_after OUT_JSON=qa/evidence/delete_flow.json node qa/tools/delete_flow.cjs
// Expects the seed of the QA-055 run: customers/drivers/vehicles 1 (has history) and 2 (free), shipments 1 (invoiced) and 2 (free), ...
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');
const BASE = process.env.BASE || 'http://127.0.0.1:18086';
const SHOTS = path.resolve(process.env.SHOTS_DIR || 'qa/screenshots_after');
const OUT = path.resolve(process.env.OUT_JSON || 'qa/evidence/delete_flow.json');
fs.mkdirSync(SHOTS, { recursive: true });
fs.mkdirSync(path.dirname(OUT), { recursive: true });
const R = { steps: [], failures: [] };
const rec = (s, v) => { R.steps.push({ step: s, ...v }); console.log(s, '=>', JSON.stringify(v)); };
const check = (name, ok, extra = {}) => { rec(name, { ok, ...extra }); if (!ok) R.failures.push(name); };

async function login(page) {
  await page.goto(BASE + '/auth/login/');
  await page.fill('input[name=username]', 'qa_admin');
  await page.fill('input[name=password]', 'qa-pass-123');
  await Promise.all([page.waitForNavigation(), page.click('button[type=submit], input[type=submit]')]);
}
const flash = (page) => page.locator('#flash-messages').innerText().catch(() => '');

// Delete through the shared confirm page: link on the page -> confirm page -> Cancel (kept) -> link -> Confirm (gone)
async function viaConfirmPage(page, label, pageUrl, href, countSelector) {
  await page.goto(BASE + pageUrl, { waitUntil: 'networkidle' });
  const link = page.locator(`a[href="${href}"]`).first();
  check(`${label}: Delete link on ${pageUrl}`, (await link.count()) === 1);
  await link.click();
  await page.waitForLoadState('networkidle');
  const title = await page.locator('h2').first().innerText();
  check(`${label}: confirm page`, /Delete/.test(title) && (await page.locator('text=Confirm Delete').count()) === 1, { title });
  await page.getByRole('link', { name: 'Cancel' }).click();
  await page.waitForLoadState('networkidle');
  await page.goto(BASE + pageUrl, { waitUntil: 'networkidle' });
  check(`${label}: Cancel keeps it`, (await page.locator(`a[href="${href}"]`).count()) >= 1);
  await page.locator(`a[href="${href}"]`).first().click();
  await page.waitForLoadState('networkidle');
  await Promise.all([page.waitForNavigation(), page.click('text=Confirm Delete')]);
  await page.waitForLoadState('networkidle');
  const msg = await flash(page);
  check(`${label}: deleted + message`, /deleted/i.test(msg), { message: msg.trim().slice(0, 120) });
  return msg;
}

(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e).slice(0, 200)));
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text().slice(0, 200)); });
  const dialogs = [];
  page.on('dialog', (d) => { dialogs.push(d.message()); d.accept(); });
  await login(page);

  // pages with the red card, before anything is deleted
  await page.goto(BASE + '/customers/2/delete/', { waitUntil: 'networkidle' });
  await page.screenshot({ path: path.join(SHOTS, 'qa055_confirm_dark_1440.png'), fullPage: true });

  // history is protected: blocked with an explanation, record stays
  for (const [label, url, back, words] of [
    ['customer with history', '/customers/1/delete/', '/customers/1/', /shipments|invoices/],
    ['driver with history', '/drivers/1/delete/', '/drivers/1/', /Inactive/],
    ['vehicle with history', '/vehicles/1/delete/', '/vehicles/1/', /Retired/],
    ['invoiced shipment', '/shipments/1/delete/', '/shipments/1/', /invoice #\d+/],
  ]) {
    await page.goto(BASE + url, { waitUntil: 'networkidle' });
    await Promise.all([page.waitForNavigation(), page.click('text=Confirm Delete')]);
    await page.waitForLoadState('networkidle');
    const msg = await flash(page);
    check(`${label}: refused`, page.url().endsWith(back) && words.test(msg), { url: page.url().replace(BASE, ''), message: msg.trim().slice(0, 160) });
    if (label === 'customer with history') await page.screenshot({ path: path.join(SHOTS, 'qa055_refused_1440.png'), fullPage: true });
  }

  await viaConfirmPage(page, 'customer', '/customers/', '/customers/2/delete/');
  await viaConfirmPage(page, 'driver document', '/drivers/2/', '/drivers/documents/1/delete/');
  await viaConfirmPage(page, 'driver', '/drivers/', '/drivers/2/delete/');
  await viaConfirmPage(page, 'vehicle document', '/vehicles/2/', '/vehicles/documents/1/delete/');
  await viaConfirmPage(page, 'vehicle', '/vehicles/', '/vehicles/2/delete/');
  await viaConfirmPage(page, 'shipment', '/shipments/', '/shipments/2/delete/');
  await viaConfirmPage(page, 'expense', '/expenses/', '/expenses/1/delete/');
  await viaConfirmPage(page, 'maintenance', '/vehicles/maintenance/', '/vehicles/maintenance/1/delete/');
  await viaConfirmPage(page, 'IFTA entry', '/vehicles/ifta/logs/', '/vehicles/ifta/logs/1/delete/');

  // the detail pages carry a Delete button as well
  for (const url of ['/customers/1/', '/shipments/1/', '/drivers/1/', '/vehicles/1/']) {
    await page.goto(BASE + url, { waitUntil: 'networkidle' });
    check(`detail ${url} has Delete`, (await page.locator('a', { hasText: /^Delete$/ }).count()) >= 1);
  }

  // invoice (draft): JS confirm, shipment goes back to confirmed
  await page.goto(BASE + '/invoices/', { waitUntil: 'networkidle' });
  await Promise.all([page.waitForNavigation(), page.locator('form[action$="/delete/"] button').first().click()]);
  check('invoice: deleted', /deleted/i.test(await flash(page)), { dialog: dialogs.at(-1) });

  // saved statement
  await page.goto(BASE + '/reports/financial/saved/', { waitUntil: 'networkidle' });
  await page.screenshot({ path: path.join(SHOTS, 'qa055_saved_statements_1440.png'), fullPage: true });
  await Promise.all([page.waitForNavigation(), page.locator('form[action*="/saved/"] button').first().click()]);
  check('saved statement: deleted', /deleted/i.test(await flash(page)), { dialog: dialogs.at(-1) });
  check('saved statement: list empty', (await page.locator('text=No saved statements yet').count()) === 1);

  // WhatsApp page: clear the log, delete the messages
  await page.goto(BASE + '/shipments/settings/whatsapp/', { waitUntil: 'networkidle' });
  check('whatsapp: log row shown', (await page.locator('text=fake log row').count()) === 1);
  await page.screenshot({ path: path.join(SHOTS, 'qa055_whatsapp_1440.png'), fullPage: true });
  await Promise.all([page.waitForNavigation(), page.locator('[data-purge=logs]').click()]);
  await page.waitForLoadState('networkidle');
  check('whatsapp: log cleared', (await page.locator('text=fake log row').count()) === 0 && (await page.locator('text=Activity log cleared').count()) >= 1, { dialog: dialogs.at(-1) });
  await Promise.all([page.waitForNavigation(), page.locator('[data-purge=messages]').click()]);
  await page.waitForLoadState('networkidle');
  check('whatsapp: messages delete asked first', /Shipments created from them are kept/.test(dialogs.at(-1) || ''));
  check('whatsapp: messages note logged', (await page.locator('text=Stored messages deleted').count()) >= 1);

  // phone width, both themes: no overflow, no console errors
  const phone = await (await browser.newContext({ viewport: { width: 375, height: 800 } })).newPage();
  phone.on('pageerror', (e) => errors.push(String(e).slice(0, 200)));
  phone.on('console', (m) => { if (m.type() === 'error') errors.push(m.text().slice(0, 200)); });
  await login(phone);
  const ov = {};
  const pages = ['/customers/', '/customers/1/', '/shipments/', '/shipments/1/', '/drivers/', '/drivers/1/', '/vehicles/', '/vehicles/1/',
    '/vehicles/ifta/logs/', '/reports/financial/saved/', '/shipments/settings/whatsapp/', '/customers/1/delete/'];
  for (const theme of ['dark', 'light']) {
    await phone.evaluate((t) => { try { localStorage.setItem('fila-theme', t); } catch (e) {} }, theme);
    for (const p of pages) {
      await phone.goto(BASE + p, { waitUntil: 'networkidle' });
      ov[`${theme} ${p}`] = await phone.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    }
    await phone.goto(BASE + '/customers/1/delete/', { waitUntil: 'networkidle' });
    await phone.screenshot({ path: path.join(SHOTS, `qa055_confirm_${theme}_375.png`), fullPage: true });
    await phone.goto(BASE + '/customers/1/', { waitUntil: 'networkidle' });
    await phone.screenshot({ path: path.join(SHOTS, `qa055_customer_detail_${theme}_375.png`), fullPage: true });
  }
  const overflowing = Object.entries(ov).filter(([, v]) => v).map(([k]) => k);
  check('phone 375: no horizontal overflow', overflowing.length === 0, { overflowing });
  R.consoleErrors = errors;
  check('no console errors', errors.length === 0, { errors });
  fs.writeFileSync(OUT, JSON.stringify(R, null, 2));
  await browser.close();
  console.log(R.failures.length ? 'FAILURES: ' + R.failures.join('; ') : 'ALL OK');
  process.exit(R.failures.length ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
