// 1229 Wiki 引用跳到原帖里的那一段（作者：「点某个划线行，跳到指定段落，否则要对照干嘛」）：
//   点引用标题 = 跳到下面第一段摘录的出处；点摘录右边的编号 = 跳到那一段；选一句点「原文」= 跳到那一句；
//   正文 / 图片 / 楼中楼 / 评论图 / 附件第几页都认；对不上原话的不挂编号、点标题照样打开整篇，不乱跳
'use strict';
const assert = require('node:assert/strict');
const shell = require('../_obsidian_shell.cjs');
const { makePage, pluginInit } = require('../_wiki_rig.cjs');

const T = { body: '第一章讲的是怎样把一只纸船折得又稳又快，关键在压实底边。', img: '纸船下水以前先在盆里试一遍，看看重心是不是偏到了左边。', img3: '放得太久的纸会发脆，折的时候容易在角上裂开一条小口子。',
  reply: '我试过用蜡纸来折，浮得更久，就是边角不太好压平整。', shot: '截图里那只船在雨里漂了整整一个下午，最后停在台阶旁边。', pdf: '附录里列了三种纸的吸水速度，牛皮纸最慢，报纸几乎马上就软。' };
const agent = `# 折纸船\n\n## 概要\n- 折纸\n\n## 原文\n${T.body}\n\n## 图片 OCR\n原图在别处。\n\n### 第1张（图1 · image-001.webp）\n图上文字：\n封面\n\n### 第2张（图2 · image-002.webp）\n图上文字：\n纸船下水以前先在盆里试一遍，\n看看重心是不是偏到了左边。\n\n### 第3张（图3 · image-003.webp）\n${T.img3}\n\n## 评论\n\n- [c1] 甲：好看\n  - [c1.2] 乙（作者）：${T.reply}\n    - 评论图1 comment-ab-001.webp：截图里那只船在雨里漂了整整一个下午， / 最后停在台阶旁边。\n`;
const data = shell.makeCatalogData({ n: 3 });
Object.assign(data.items[0], { title: '折纸船', agent_md: '_archive/x/0/derived/agent.md', attachment_files: [{ name: '附录.pdf', downloaded: true, file: '/fake-vault/_attachments/x/附录.pdf', markdown: '/fake-vault/_attachments/x/全文/1.md' }] });
const files = {
  '_archive/x/0/derived/agent.md': agent, '_attachments/x/附录.pdf': 'pdf', '_attachments/x/全文/1.md': `# 附录.pdf\n\n### 第 1 页\n目录\n\n### 第 7 页\n${T.pdf}\n`,
  'PersonalWiki/对照.md': makePage('pw-j', '对照', { body: `【材料 1】[折纸船](lwa:synth-0000)\n\n自己起的小标题\n\n${T.img}==${T.img3}==\n\n${T.reply}\n\n${T.shot}\n\n${T.pdf}\n\n${T.body}\n\n————————————\n\n分隔线后面是自己的话：${T.body}\n\n「${T.reply}」出自[折纸船](lwa:synth-0000)，值得一试。\n\n- [折纸船](lwa:synth-0000) — 只是一句自己的评语，和原文没关系\n` }),
};
// 假右栏：和真的一样是复用的——换帖以后上一篇还要留 250ms 才被换掉；locateOnePassage 记下「找的时候右栏里是哪一篇」
const init = `(p, app, W) => { (${pluginInit})(p, app, W);
  const box = document.createElement('div'); box.style.cssText = 'position:fixed;right:0;bottom:0;width:40px;height:20px'; box.innerHTML = '<div class="lb-note" data-lb-item="上一篇">x</div>'; document.body.append(box);
  const reader = { view: { containerEl: box }, parent: null }; W.jumps = [];
  p.archiveLeaves = () => ({ reader, owner: null });
  p.openArchiveSource = async (...a) => { W.calls.push(['openArchiveSource', ...a]); reader.lbEvidenceRequest = {}; W.jumps.push(null); setTimeout(() => { box.innerHTML = '<div class="lb-note" data-lb-item="synth-0000">x</div>'; }, 250); };
  p.locateOnePassage = async (leaf, part, req) => { W.jumps[W.jumps.length - 1] = { on: box.querySelector('.lb-note').dataset.lbItem, part, req: req === reader.lbEvidenceRequest }; return true; }; }`;
(async () => {
  shell.requirePlaywright(); const browser = await shell.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 1000 } }); page.setDefaultTimeout(4000);
    const S = await shell.page(page, { host: 'page-reading', kind: 'wiki', theme: 'light', data, files, plugin: { settings: { features: { personalWiki: true } } }, pluginInit: init });
    await page.evaluate(() => { document.querySelectorAll('.lbw-tfold:not(.is-open) .lbw-tw').forEach(x => x.click()); const l = app.workspace.getLeaf.bind(app.workspace); app.workspace.getLeaf = (...a) => { const x = l(...a); x.openFile = async (f, o) => { window.opened.push(['att', f.path, o]); }; return x; }; });
    await S.settle(40); await page.click('.lbw-tpage[data-page="pw-j"]'); await S.settle(120);
    const blk = i => page.locator(`.lbw-doc .lbw-blk[data-i="${i}"]`);
    const last = async () => { await page.waitForTimeout(420); const j = await page.evaluate(() => { const j = window.jumps.at(-1); document.querySelector('.lb-note').dataset.lbItem = '上一篇'; return j; }); if (j) { assert.equal(j.on, 'synth-0000', '等这一篇画出来才找，不在上一篇里找'); assert.ok(j.req); } return j && j.part; };
    const brief = x => (x ? [x.field, (x.assets || x.comment_labels || [])[0] || ''] : []);

    assert.deepEqual(await page.evaluate(() => [...document.querySelectorAll('.lbw-doc .lbw-blk')].map(x => !!x.querySelector('.lbw-from'))), [false, false, true, true, true, true, true, false, false, false, false], '对得上原话的摘录才有编号；自己的话、分隔线后面的没有');
    await blk(0).locator('.lbw-cite').click(); assert.deepEqual(brief(await last()), ['ocr', 'image-002.webp'], '点标题：跳到第一段找得到的摘录');
    await blk(3).locator('.lbw-from').click(); assert.deepEqual(brief(await last()), ['comments', 'c1.2'], '楼中楼'); assert.equal(await page.locator('.lbw-ed').count(), 0, '点编号不进编辑');
    await blk(4).locator('.lbw-from').click(); assert.deepEqual(brief(await last()), ['comment_ocr', 'comment-ab-001.webp'], '评论图');
    await blk(6).locator('.lbw-from').click(); const b = await last(); assert.deepEqual(brief(b), ['body', '']); assert.equal(b.text, T.body, '正文带着原话，插件拿它找那一段');
    await blk(5).locator('.lbw-from').click(); assert.deepEqual(brief(await last()), []); assert.deepEqual((await page.evaluate(() => window.opened)).at(-1), ['att', '_attachments/x/附录.pdf', { active: false, eState: { subpath: '#page=7' } }], '附件翻到第 7 页');
    await blk(9).locator('.lbw-cite').click(); assert.deepEqual(brief(await last()), ['comments', 'c1.2'], '引用和原话写在同一段：拿这一段去找');
    await blk(10).locator('.lbw-cite').click(); assert.equal(await last(), null, '只是自己的评语：只打开整篇，不乱跳'); assert.equal((await S.calls()).filter(x => x[0] === 'openArchiveSource').length, 7);

    // 一段横跨两张图：选后半句 → 跳第 3 张；只选几个字也按那一句找
    const pick = async n => { const r = await page.evaluate(n => { const m = document.querySelector('.lbw-doc .lbw-blk[data-i="2"] mark').firstChild, r = document.createRange(); r.setStart(m, 0); r.setEnd(m, n); const b = r.getClientRects()[0]; return [b.left + 1, b.top + b.height / 2, b.right - 1]; }, n); await page.mouse.move(r[0], r[1]); await page.mouse.down(); await page.mouse.move(r[2], r[1], { steps: 5 }); await page.mouse.up(); await S.settle(50); await page.click('.lbw-selbar .lbw-tosrc'); };
    await pick(4); assert.deepEqual(brief(await last()), ['ocr', 'image-003.webp']); await page.keyboard.press('Escape'); await S.settle(60);
    const shot = await S.screenshot('wiki-cite-jump'); assert.deepEqual(await S.pageErrors(), []);
    console.log('PASS wiki_cite_jump_ui：标题 / 段旁编号 / 选句「原文」各跳各的 · 正文 / 图 / 楼 / 评论图 / 附件页 · 对不上不乱跳；截图 ' + shot);
  } finally { await browser.close(); }
})().catch(e => { console.error('FAIL wiki_cite_jump_ui', e && e.stack || e); process.exit(1); });
