// Optional local acceptance against the same real-image stack as the CI check.
const {chromium} = require(process.env.CADDY_GATE_BROWSER_MODULE);
const assert = require('node:assert/strict');

(async () => {
  const [port, cookie] = process.argv.slice(2);
  const browser = await chromium.launch({headless: true, args: [
    '--no-sandbox', '--no-proxy-server',
    '--host-resolver-rules=MAP *.kojigenba-srv.com 127.0.0.1',
  ]});
  try {
    const context = await browser.newContext({ignoreHTTPSErrors: true});
    const [name, ...value] = cookie.split('=');
    await context.addCookies([{name, value: value.join('='),
      domain: '.kojigenba-srv.com', path: '/', secure: true, httpOnly: true}]);
    const failed = [], errors = [], requests = new Set();
    await context.route('**/*', async route => {
      const url = new URL(route.request().url());
      assert(url.hostname.endsWith('.kojigenba-srv.com'), url.toString());
      url.port = port;
      await route.continue({url: url.toString()});
    });
    const page = await context.newPage();
    page.on('pageerror', error => errors.push(String(error)));
    page.on('response', response => {
      const url = new URL(response.url());
      if (url.pathname.startsWith('/api/')) {
        requests.add(`${response.request().method()} ${url.pathname}`);
        if (response.status() === 401 || response.status() === 403)
          failed.push(`${response.status()} ${url.pathname}`);
      }
    });
    const origin = `https://hf-downloader.kojigenba-srv.com:${port}`;
    for (const path of ['/', '/dags', '/dags/hf-download', '/queues', '/dag-runs']) {
      await page.goto(origin + path, {waitUntil: 'domcontentloaded'});
      await page.waitForTimeout(800);
      assert(!/\/(login|setup)/.test(page.url()), page.url());
      assert(!/Sign In/.test(await page.locator('body').innerText()));
    }
    // SPA navigation preserves the SSE connection and updates subscriptions.
    await page.locator('a[href="/dags"]').first().click();
    await page.waitForTimeout(1000);
    await page.locator('a[href="/queues"]').first().click();
    await page.waitForTimeout(1000);
    assert.deepEqual(failed, []);
    assert.deepEqual(errors, []);
    assert.equal(await page.evaluate(() => localStorage.getItem('dagu_auth_token')), null);
    console.log('Real Dagu none UI, empty localStorage, API inventory:', [...requests].sort());
    assert(requests.has('POST /api/v1/events/stream/topics'), 'SSE subscription API not exercised');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
