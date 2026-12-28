const { chromium } = require('playwright-core');
const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const page = await (await browser.newContext({ viewport: { width: 1680, height: 980 } })).newPage();
  await page.goto('http://localhost:8001/', { waitUntil: 'domcontentloaded' });
  await page.getByText('Kestrel E88', { exact: true }).first().waitFor({ timeout: 20000 });
  await page.waitForTimeout(1000);
  const info = await page.evaluate(() => {
    const img = document.querySelector('img[src="/mjpeg"]');
    const chain = [];
    let el = img;
    while (el && chain.length < 8) {
      const s = getComputedStyle(el);
      chain.push({
        tag: el.tagName,
        cls: el.className && el.className.toString().slice(0, 160),
        display: s.display,
        width: Math.round(el.getBoundingClientRect().width),
        height: Math.round(el.getBoundingClientRect().height),
        overflow: s.overflow,
        flex: s.flex,
      });
      el = el.parentElement;
    }
    return {
      chain,
      links: Array.from(document.querySelectorAll('link[rel=stylesheet]')).map((l) => l.href),
      scripts: Array.from(document.querySelectorAll('script[src]')).map((s) => s.src).slice(0, 10),
    };
  });
  console.log(JSON.stringify(info, null, 2));
  await browser.close();
})();
