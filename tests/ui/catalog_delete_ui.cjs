// 点击到下一次绘制的实测，后端结果由测试控制。两条中一条失败，只恢复那张卡。
const shell = require('../_obsidian_shell.cjs');
const assert = require('node:assert/strict');

(async () => {
  const browser = await shell.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 1300, height: 900 } });
    const data = shell.makeCatalogData({ n: 3297 });
    const S = await shell.page(page, { host: 'page-reading', kind: 'catalog', data, pluginInit: (p, app, W) => {
      p.deleteItems = ids => new Promise(resolve => {
        W.finishDeletion = () => resolve({ results: ids.map((item_id, i) =>
          ({ item_id, status: i ? 'failed' : 'deleted', error: i ? 'busy' : '' })) });
      });
    } });
    await S.settle(450);
    const r = await page.evaluate(async () => {
      const cards = [...document.querySelectorAll('.lbc-card')].slice(0, 2);
      for (const c of cards) c.querySelector('.lbc-check').click();
      const start = performance.now();
      document.querySelector('.lbc-delsel').click();
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      const hidden = cards.map(c => getComputedStyle(c).display);
      const ms = Math.round(performance.now() - start);
      finishDeletion();
      await new Promise(resolve => setTimeout(resolve, 500));
      return { hidden, ms, gone: !cards[0].isConnected, back: cards[1].isConnected && cards[1].getBoundingClientRect().height > 0 };
    });
    console.log('delete 2 / 3297 cards', r);
    assert.deepEqual(await S.pageErrors(), []);
    assert.ok(r.gone && r.back);
    assert.deepEqual(r.hidden, ['none', 'none']);
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
