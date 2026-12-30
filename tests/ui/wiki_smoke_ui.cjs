// 1114 个人 Wiki 真浏览器冒烟（Obsidian 外壳 · 真 Chromium · 阅读视图 & 暗色）：
//   ① 左栏「日记」一键新建 / 打开今日「日记 MM-DD」（落在未归类顶层、不套子子弹页、光标落正文编辑框）
//   ② 数字连字符字体（LB Digits Inline 覆盖 U+0030-0039, U+002D）真加载上，2026-11-14 连字符不退回系统粗黑横杠
//   ③ 收起右栏大纲后，段落编辑工具条 .lbw-edbar 完全在视口内（right ≤ innerWidth，0 横向溢出）
//   ④ 目录树真指针拖拽：拖到行中腰（28%–72%）变成子页面（sub/<id>）、拖到上沿调整顺序、拖进自己的后代被拦下
//   ⑥ 1229 目录收起 + 右栏打开、右上角多一个外部入口时，「AI 整理本页」给那排按钮让位、不叠字（作者截图）
//   ⑤ 右环绕图片（![图|右|180](...)）的像素中心 elementFromPoint 命中图片本身（不被相邻段落遮挡）
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const shell = require('../_obsidian_shell.cjs');
const { makePage, pluginInit } = require('../_wiki_rig.cjs');

(async () => {
  shell.requirePlaywright();
  const browser = await shell.launch();
  const font = f => 'data:font/woff2;base64,' + fs.readFileSync(path.join(shell.ROOT, 'link_brain/assets/fonts', f)).toString('base64');
  const svgImg = 'data:image/svg+xml;utf8,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="240" height="180"><rect width="240" height="180" fill="#89a894"/><circle cx="120" cy="90" r="48" fill="#fff"/></svg>');
  const resources = {
    '_archive/fonts/Cinzel-latin-variable.woff2': font('Cinzel-latin-variable.woff2'),
    '_archive/fonts/CormorantGaramond-Italic-latin-variable.woff2': font('CormorantGaramond-Italic-latin-variable.woff2'),
    'PersonalWiki/附件/demo.svg': svgImg,
  };
  const files = {
    'PersonalWiki/工程.md': makePage('pw-eng', '工程', { role: 'topic', index_tag: 'eng', tags: ['eng'], order: ['pw-a', 'pw-b'], body: '工程笔记总览。\n' }),
    'PersonalWiki/架构思考.md': makePage('pw-a', '架构思考', {
      tags: ['eng'],
      body: '![示意图|右|180](附件/demo.svg)\n\n第一段文字环绕在右浮图片左侧，验证段落盒不会盖住右侧环绕图片的点击区域。\n\n## 细节记录\n\n第二段正文，用来打开行内编辑工具条。\n',
    }),
    'PersonalWiki/检索实验.md': makePage('pw-b', '检索实验', { tags: ['eng'], created: '2026-11-02T10:00:00+11:00', body: '向量与关键词混合检索。\n' }),
    'PersonalWiki/2026-11-12.md': makePage('pw-num', '2026-11-12', { created: '2026-11-12T09:00:00+11:00', body: '数字标题测试页。\n' }),
  };
  const data = shell.makeCatalogData({ n: 8 });

  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const S = await shell.page(page, { host: 'page-reading', kind: 'wiki', theme: 'light', data, files, resources, plugin: { settings: {features:{personalWiki:true}} }, pluginInit });
    await page.evaluate(() => document.fonts.ready);
    await S.settle(120);

    // ② LB Digits Inline 字体真加载且包含连字符 U+002D
    const fontInfo = await page.evaluate(() => {
      const faces = [...document.fonts].filter(f => f.family.replace(/"/g, '') === 'LB Digits Inline');
      return { loaded: faces.some(f => f.status === 'loaded'), ranges: faces.map(f => f.unicodeRange) };
    });
    assert.ok(fontInfo.loaded, `LB Digits Inline 真加载上了 ${JSON.stringify(fontInfo)}`);
    assert.ok(fontInfo.ranges.some(r => /2D/i.test(r)), `unicode-range 含连字符 U+002D ${JSON.stringify(fontInfo)}`);

    // ⑤ 打开「架构思考」：验证右环绕图片可被鼠标直接点中（不被后续段落盖住），再测收起右栏后 .lbw-edbar 不出视口
    await page.evaluate(() => {
      const folder = document.querySelector('.lbw-tfold[data-page="pw-eng"]');
      if (folder && !folder.classList.contains('is-open')) folder.querySelector('.lbw-tw')?.click();
    });
    await S.settle(60);
    await page.click('.lbw-tpage[data-page="pw-a"]');
    await S.settle(100);
    const floatHit = await page.evaluate(() => {
      const w = document.querySelector('.lbw-img.is-right');
      if (!w) return null;
      const r = w.getBoundingClientRect();
      const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return { cls: w.className, w: Math.round(r.width), inside: !!(hit && w.contains(hit)), hitTag: hit && hit.tagName };
    });
    assert.ok(floatHit && floatHit.inside, `右环绕图片中心点直接命中图片而非段落 ${JSON.stringify(floatHit)}`);

    // ③ 收起右栏大纲 → 打开段落编辑 → .lbw-edbar 完全在视口内、无横向溢出
    await page.click('.lbw-rfold');
    await S.settle(60);
    assert.equal(await page.isVisible('[data-railbtn="1"]'), true, '收起右栏后顶部露出「展开大纲」');
    await page.locator('.lbw-doc .lbw-blk').last().click();
    await S.settle(80);
    assert.equal(await page.locator('.lbw-edbar').count(), 0, '没选中文字不出工具条');
    await page.keyboard.press('Home'); await page.keyboard.press('Shift+End');
    await S.settle(80);
    const barGeo = await page.evaluate(() => {
      const bar = document.querySelector('.lbw-edbar');
      const sc = document.querySelector('.workspace-leaf.mod-active .markdown-preview-view');
      if (!bar) return null;
      const r = bar.getBoundingClientRect();
      return { left: Math.round(r.left), right: Math.round(r.right), vw: innerWidth, hOverflow: sc.scrollWidth - sc.clientWidth };
    });
    assert.ok(barGeo && barGeo.left >= 0 && barGeo.right <= barGeo.vw && barGeo.hOverflow <= 1, `右栏收起后 .lbw-edbar 不越界 ${JSON.stringify(barGeo)}`);
    await page.keyboard.press('Escape');
    await S.settle(60);

    // ④ 目录树拖拽：把「检索实验」(pw-b) 拖到「架构思考」(pw-a) 中腰 → 变成 pw-a 的子页（tags 含 sub/pw-a）；再验证父页拖向子页不会成环
    const rowA = page.locator('.lbw-tpage[data-page="pw-a"]');
    const rowB = page.locator('.lbw-tpage[data-page="pw-b"]');
    await rowB.dragTo(rowA, { targetPosition: { x: 60, y: 14 } });
    await S.settle(150);
    const saveCalls1 = await page.evaluate(() => window.calls.filter(c => c[0] === 'wikiCall' && c[1] === 'save').map(c => c[3]));
    assert.ok(saveCalls1.some(inp => inp.id === 'pw-b' && Array.isArray(inp.tags) && inp.tags.includes('上级/pw-a')), `拖到中腰 = 变成子页面 ${JSON.stringify(saveCalls1)}`);
    const nSavesBeforeCycle = saveCalls1.length;
    await rowA.dragTo(page.locator('.lbw-tpage[data-page="pw-b"]'), { targetPosition: { x: 60, y: 14 } });
    await S.settle(100);
    const saveCalls2 = await page.evaluate(() => window.calls.filter(c => c[0] === 'wikiCall' && c[1] === 'save').map(c => c[3]));
    assert.equal(saveCalls2.length, nSavesBeforeCycle, `父页拖向自己的子页被防环拦下 ${JSON.stringify(saveCalls2)}`);

    // ① 左栏「日记」一键新建并落焦点到正文编辑框，且再次点击直达同一篇、不产生嵌套子页
    await page.click('.lbw-ldiary');
    await S.settle(150);
    const diaryState = await page.evaluate(() => {
      const title = document.querySelector('.lbw-ptitle')?.value || '';
      const active = document.activeElement;
      const diaryRows = [...document.querySelectorAll('.lbw-tpage')].filter(r => /日记\s*\d{2}-\d{2}/.test(r.textContent));
      return {
        title,
        edFocused: !!(active && active.classList.contains('lbw-ed')),
        count: diaryRows.length,
        parAttr: diaryRows[0]?.dataset?.par || '',
        fidAttr: diaryRows[0]?.dataset?.fid || '',
      };
    });
    assert.match(diaryState.title, /^日记 \d{2}-\d{2}$/, `新建今日「日记 MM-DD」 ${JSON.stringify(diaryState)}`);
    assert.equal(diaryState.edFocused, true, '建好后光标直接落在正文编辑框');
    assert.equal(diaryState.count, 1, '只建一篇今日日记');
    assert.equal(diaryState.parAttr, '', '顶层放未归类，不套子页');
    assert.equal(diaryState.fidAttr, '', '不在其它文件夹里');

    await page.keyboard.press('Escape');
    await S.settle(60);
    await page.click('.lbw-tpage[data-page="pw-num"]');
    await S.settle(60);
    await page.click('.lbw-ldiary');
    await S.settle(100);
    const creates = await page.evaluate(() => window.calls.filter(c => c[0] === 'wikiCall' && c[1] === 'create').length);
    assert.equal(creates, 1, '再次点「日记」直接跳回今天这篇，不重复新建');

    // ⑥ 页头按钮不叠：另开一页，带外部入口，目录收起、右栏开着，从窄到宽量一遍
    const p2 = await browser.newPage({ viewport: { width: 1280, height: 800 } });
    const S2 = await shell.page(p2, { host: 'page-reading', kind: 'wiki', theme: 'light', data, files, resources, plugin: { settings: { features: { personalWiki: true }, portalUrl: 'https://example.com', portalLabel: '外部小站' } }, pluginInit });
    await p2.evaluate(() => document.querySelectorAll('.lbw-tfold:not(.is-open) .lbw-tw').forEach(x => x.click())); await S2.settle(40); await p2.click('.lbw-tpage[data-page="pw-a"]'); await S2.settle(60); await p2.click('.lbw-lfold'); await S2.settle(60);
    for (const w of [840, 1000, 1160, 1280, 1480]) {
      await p2.setViewportSize({ width: w, height: 800 }); await S2.settle(40);
      const g = await p2.evaluate(() => { const a = document.querySelector('.lbw-hbtn.is-ai').getBoundingClientRect(), c = document.querySelector('.lbw-corner').getBoundingClientRect(); return { rail: document.querySelector('.lbw').className.includes('has-rail'), ai: [Math.round(a.left), Math.round(a.right)], corner: Math.round(c.left), sameRow: c.top < a.bottom && c.bottom > a.top }; });
      assert.ok(g.rail && (!g.sameRow || g.ai[1] <= g.corner), `宽 ${w}：「AI 整理本页」不和右上角按钮叠 ${JSON.stringify(g)}`);
    }
    await p2.close();

    const shot = await S.screenshot('wiki-smoke-1114');
    assert.deepEqual(await S.pageErrors(), []);
    console.log('PASS wiki_smoke_ui：左栏一键日记 · LB Digits Inline 连字符加载 · 收起右栏 .lbw-edbar 不越界 · 子页拖拽与防环 · 右环绕图点击命中；截图 ' + shot);
  } finally {
    await browser.close();
  }
})().catch(e => { console.error('FAIL wiki_smoke_ui', e && e.stack || e); process.exit(1); });
