// 让 Obsidian 的页尾代码块先执行、再接入阅读视图，复现长评论下批注整行落到页尾。
const shell = require('../_obsidian_shell.cjs');
const assert = require('node:assert/strict');

(async () => {
  const browser = await shell.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 1030, height: 850 } });
    const mdHtml = '<div class="lb-note lb-media-free" data-lb-item="xhs-demo">' +
      '<div class="lb-side"><div class="lb-media" style="height:340px;background:#eef">图片</div></div>' +
      '<div class="lb-main"><div class="lb-scroll"><p>测试正文</p>' +
      '<div class="lb-comment" style="height:110px">这条是拉下来的评论</div>'.repeat(40) + '</div></div></div>';
    const prefix = 'const block=dv.container.closest(".el-pre"), sizer=block.parentNode; block.remove(); window.attachSection=()=>sizer.append(block);\n';
    const notePath = '_archive/xiaohongshu/demo/notes.json';
    const S = await shell.note(page, {
      mdHtml, sidebar: false, code: prefix + shell.pageAssets('annotate'),
      params: { itemId: 'xhs-demo', notePath },
      files: { [notePath]: JSON.stringify({ annotations: [{ id: 'own', text: '个人批注' }] }) },
    });
    await page.evaluate(() => window.attachSection());
    await S.settle(100);
    const bounds = await page.evaluate(() => {
      const box = document.querySelector('.lba-annot'), media = document.querySelector('.lb-media');
      return { parent: box?.parentElement.className, y: box?.getBoundingClientRect().top,
        bottom: media.getBoundingClientRect().bottom, count: document.querySelectorAll('.lba-annot').length,
        present: !!box?.querySelector('.lba-star') && !!box.querySelector('textarea') && box.textContent.includes('个人批注') };
    });
    console.log(bounds);
    assert.deepEqual(await S.pageErrors(), []);
    assert.equal(bounds.parent, 'lb-side');
    assert.equal(bounds.count, 1);
    assert.ok(bounds.present && bounds.y >= bounds.bottom && bounds.y < bounds.bottom + 60);
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
