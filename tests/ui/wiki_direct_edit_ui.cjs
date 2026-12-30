// 1229 Wiki 直接编辑 / 直接高亮（作者：「编辑起来很不舒服，希望可以直接编辑和高亮」）——真 Chromium，真鼠标 / 键盘 / 输入法拼字（CDP）
//   ① 点开一段，排版一像素不跳；高亮、引用编号照样显示，看不到 == 这类记号
//   ② 正在改一段时：按住久一点点别的段、在别的段里慢慢拖选，都不丢（以前 120ms 后重画，点击和选区一起没了）；点段边空白不退出
//   ③ 选中 → 浮条「高亮」→ 黄底，存盘是 ==…==；再按一次去掉；高亮后面接着写不会一路黄下去
//   ④ 跨段选区：一起高亮、一步撤销、退格删掉、直接打字 / 输入法拼字换掉；从正在改的段往外拖也行
//   ⑤ 输入法拼字、回车断段、撤销重做、粘贴多行
'use strict';
const assert = require('node:assert/strict');
const shell = require('../_obsidian_shell.cjs');
const { makePage, pluginInit } = require('../_wiki_rig.cjs');

const P = ['第一段是普通的文字，用来点开编辑，也用来拖着选字。这里再写长一点，让它折成两行，看看点开以后排版会不会跳动一下。',
  '第二段里有==一截高亮==和**加粗**，后面还有[示例收藏](lwa:synth-0001)的引用，接着写一点别的话。',
  '第三段也是普通文字，专门留给跨段选择用。', '## 小标题在这里', '- 列表第一条\n- 列表第二条有[官网](https://example.com/a_b?x=1)链接', '```\ncode == 1\n```', '最后一段，收个尾。'];
const files = { 'PersonalWiki/直接编辑.md': makePage('pw-e', '直接编辑', { body: P.join('\n\n') + '\n' }) };

(async () => {
  shell.requirePlaywright();
  const browser = await shell.launch();
  const failed = [];
  try {
    const open = async () => {
      const page = await browser.newPage({ viewport: { width: 1280, height: 900 } }); page.setDefaultTimeout(4000);
      const S = await shell.page(page, { host: 'page-reading', kind: 'wiki', theme: 'light', data: shell.makeCatalogData({ n: 4 }), files, plugin: { settings: { features: { personalWiki: true } } }, pluginInit });
      await page.evaluate(() => document.querySelector('.lbw-tpage[data-page="pw-e"]')?.click()); await S.settle(60);
      if (!await page.locator('.lbw-doc').count()) { await page.evaluate(() => { document.querySelectorAll('.lbw-tfold:not(.is-open) .lbw-tw').forEach(x => x.click()); }); await S.settle(40); await page.click('.lbw-tpage[data-page="pw-e"]'); await S.settle(60); }
      const T = {
        page, S,
        // 一段里从第 a 个看得见的字到第 b 个字的屏幕位置
        at: (i, a) => page.evaluate(([i, a]) => {
          const el = document.querySelector(`.lbw-doc .lbw-blk[data-i="${i}"]`) || document.querySelector('.is-editing .lbw-ed'); let k = a;
          const w = document.createTreeWalker(el, 4); for (let n; (n = w.nextNode());) {
            if (n.parentElement.closest('.lbw-mk,.lbw-ref,.lbw-ins,.lbw-hn,.lbw-edbar')) continue;
            if (k <= n.data.length) { const r = document.createRange(); r.setStart(n, Math.min(k, n.data.length - 1)); r.setEnd(n, Math.min(k, n.data.length - 1) + 1); const b = r.getBoundingClientRect(); return [k < n.data.length ? b.left + 1 : b.right - 1, b.top + b.height / 2]; }
            k -= n.data.length;
          } return null; }, [i, a]),
        async drag(p, q, { slow = 0 } = {}) { await page.mouse.move(...p); await page.mouse.down(); await page.mouse.move((p[0] + q[0]) / 2, (p[1] + q[1]) / 2, { steps: 4 }); if (slow) await page.waitForTimeout(slow); await page.mouse.move(...q, { steps: 4 }); await page.mouse.up(); await S.settle(40); },
        st: () => page.evaluate(() => { const ed = document.querySelector('.lbw-ed'); return { sel: getSelection().toString(), ed: ed ? ed.value : null, text: ed ? ed.innerText : null, bar: !!document.querySelector('.lbw-selbar:not([hidden])'), span: !!document.querySelector('.lbw-doc.is-span'), hl: [...document.querySelectorAll('.lbw-doc mark')].map(x => x.innerText) }; }),
        body: async () => { await S.settle(60); const c = (await S.calls()).filter(x => x[0] === 'wikiCall' && x[1] === 'save'); return c.length ? c.at(-1)[3].body : null; },
        saves: async () => (await S.calls()).filter(x => x[0] === 'wikiCall' && x[1] === 'save').length,
        esc: async () => { await page.keyboard.press('Escape'); await S.settle(40); },
        async ime(steps, commit) { const c = await page.context().newCDPSession(page); for (const t of steps) await c.send('Input.imeSetComposition', { text: t, selectionStart: t.length, selectionEnd: t.length }); await S.settle(10); if (commit) await c.send('Input.insertText', { text: commit }); else await c.send('Input.imeSetComposition', { text: '', selectionStart: 0, selectionEnd: 0 }); await S.settle(40); },
      };
      return T;
    };
    const run = async (name, fn) => { const T = await open(); try { await fn(T); assert.deepEqual(await T.S.pageErrors(), []); console.log('  ok   ' + name); } catch (e) { failed.push(name); console.log('  FAIL ' + name + '\n       ' + String(e && e.stack || e).split('\n').slice(0, 14).join('\n       ')); await T.S.screenshot('wiki-direct-fail-' + failed.length).catch(() => {}); } await T.page.close(); };
    const cases = [
      ['点开不跳：每段高度、下面各段位置不变；没有 == 记号露出来', async ({ page, S, at, st, esc }) => {
        const geo = () => page.evaluate(() => [...document.querySelectorAll('.lbw-doc .lbw-blk')].map(x => { const r = x.getBoundingClientRect(); return [Math.round(r.top), Math.round(r.height)]; }));
        const g0 = await geo();
        for (const i of [0, 1, 2, 3, 4, 5, 7]) {
          await page.mouse.click(...await at(i, 2)); await S.settle(40);
          const s = await st(); assert.notEqual(s.ed, null, `第 ${i} 块点开了`); assert.ok(!/==|\*\*|lwa:|\]\(/.test(s.text), '看不到记号：' + s.text);
          const g = await geo(); g.forEach((x, k) => { assert.ok(Math.abs(x[0] - g0[k][0]) <= 1 && Math.abs(x[1] - g0[k][1]) <= 1, `点开第 ${i} 块，第 ${k} 块从 ${g0[k]} 变成 ${x}`); });
          if (i === 1) await S.screenshot('wiki-direct-open');
          await esc();
        }
      }],
      ['改着一段时按久一点点别的段：照样打开，光标在点的地方', async ({ page, S, at, st }) => {
        for (const hold of [60, 220, 400]) {
          await page.mouse.click(...await at(0, 3)); await S.settle(40);
          await page.mouse.move(...await at(2, 5)); await page.mouse.down(); await page.waitForTimeout(hold); await page.mouse.up(); await S.settle(180);
          const s = await st(); assert.ok(s.ed && s.ed.startsWith('第三段'), `按住 ${hold}ms：${s.ed}`);
          assert.equal(await page.evaluate(() => document.querySelector('.lbw-ed').selectionStart), 5);
        }
      }],
      ['改着一段时去别的段慢慢拖选：选区还在，浮条出来，高亮生效', async ({ page, at, drag, st, S, esc, body }) => {
        await page.mouse.click(...await at(0, 3)); await S.settle(40);
        await drag(await at(2, 2), await at(2, 8), { slow: 260 });
        let s = await st(); assert.equal(s.sel, P[2].slice(2, 8)); assert.ok(s.bar && s.ed);
        await page.click('.lbw-selbar [data-fmt="hl"]'); await S.settle(30);
        s = await st(); assert.ok(s.hl.includes(P[2].slice(2, 8))); assert.equal(s.sel, '', '标完松开选区，黄底马上看得见'); assert.ok(!s.bar && !s.text.includes('=='));
        await page.keyboard.type('后'); await S.settle(20); assert.equal((await st()).hl.at(-1), P[2].slice(2, 8), '接着打字不带黄'); await page.keyboard.press('Backspace'); await S.settle(20);
        await S.screenshot('wiki-direct-highlight');
        await esc(); assert.ok((await body()).includes(`第三==${P[2].slice(2, 8)}==`), '存成 Obsidian 认的 ==高亮==');
      }],
      ['再选中一次按高亮 = 去掉；只选一部分 = 只去那一部分；Ctrl+Shift+H 一样', async ({ page, at, drag, st, S, esc, body }) => {
        await drag(await at(1, 7), await at(1, 9)); await page.keyboard.press('Control+Shift+H'); await S.settle(30);
        let s = await st(); assert.equal(s.hl.join('|'), '一截', '只去掉选中的那两个字');
        await page.keyboard.press('Control+z'); await S.settle(20); assert.deepEqual((await st()).hl, ['一截高亮']);
        await drag(await at(1, 5), await at(1, 9)); await page.click('.lbw-selbar [data-fmt="hl"]'); await S.settle(30);
        s = await st(); assert.deepEqual(s.hl, []); await esc();
        assert.ok((await body()).includes('第二段里有一截高亮和**加粗**，后面还有[示例收藏](lwa:synth-0001)的引用'), '别的记号一个没动');
      }],
      ['光标点进高亮里按一下「高亮」= 整截去掉；没选字按高亮 = 接着打的字是黄的，移开就不黄', async ({ page, at, st, S }) => {
        await page.mouse.click(...await at(1, 7)); await S.settle(30); await page.keyboard.press('Control+Shift+H'); await S.settle(20); assert.deepEqual((await st()).hl, []);
        await page.keyboard.press('End'); await page.keyboard.press('Control+Shift+H'); await page.keyboard.type('abc'); await S.settle(20);
        assert.deepEqual((await st()).hl, ['abc']);
        await page.keyboard.press('ArrowLeft'); await page.keyboard.press('ArrowRight'); await page.keyboard.type('d'); await S.settle(20);
        const s = await st(); assert.deepEqual(s.hl, ['abc'], '高亮后面接着写不带黄底'); assert.ok(s.ed.includes('==abc==d'), s.ed);
      }],
      ['点段边空白 / 段间空隙不退出，光标落到最近的字', async ({ page, S, st }) => {
        const b = await page.locator('.lbw-blk[data-i="0"]').boundingBox(); await page.mouse.click(b.x + 200, b.y + 15); await S.settle(30);
        for (const [x, y] of [[b.x + b.width - 3, b.y + 15], [b.x + 3, b.y + 15], [b.x + 200, b.y + 1]]) { await page.mouse.click(x, y); await S.settle(170); assert.ok((await st()).ed?.startsWith('第一段'), `点 ${x},${y} 还在编辑`); }
        await page.keyboard.press('Escape'); await S.settle(30); await page.mouse.click(b.x + 200, b.y + b.height + 5); await S.settle(40); assert.notEqual((await st()).ed, null, '段间空隙点一下也能编辑');
      }],
      ['输入法拼字：段中、高亮里、替换选区、拼一半取消', async ({ page, at, drag, ime, st, S, esc, body }) => {
        await page.mouse.click(...await at(2, 3)); await S.settle(30); await ime(['n', 'ni', 'nihao'], '你好');
        assert.ok((await st()).ed.startsWith('第三段你好也是')); await ime(['z', 'zai'], '在'); assert.ok((await st()).ed.startsWith('第三段你好在也是'), '连着拼');
        await ime(['q', 'qu'], ''); assert.ok((await st()).ed.startsWith('第三段你好在也是'), '取消不留字'); await esc();
        await page.mouse.click(...await at(1, 7)); await S.settle(30); await ime(['x', 'xin'], '新'); assert.deepEqual((await st()).hl, ['一截新高亮'], '高亮里打的字也是黄的'); await esc();
        await drag(await at(1, 5), await at(1, 12)); await ime(['h', 'huan'], '换'); const s = await st(); assert.ok(!/=/.test(s.text) && /里有(==)?换/.test(s.ed), s.ed); await esc();
        const b = await body(); assert.ok(b.includes('第三段你好在也是')); assert.ok((b.split('```')[0].match(/==/g) || []).length % 2 === 0, b);
      }],
      ['跨段选：浮条、一起高亮、一步撤销、AI 按钮在', async ({ page, at, drag, st, S, body, saves }) => {
        await drag(await at(0, 6), await at(2, 5)); let s = await st(); assert.ok(s.span && s.bar && !s.ed); assert.equal(await page.locator('.lbw-selbar .lbw-selai').count(), 1);
        const n = await saves(); await page.click('.lbw-selbar [data-fmt="hl"]'); await S.settle(60); s = await st();
        assert.equal(await saves(), n + 1, '只存一次'); assert.ok(!s.span && !s.bar && !s.sel, '标完松开'); assert.ok(s.hl.join('').includes('第三段也是')); assert.ok(!s.hl.join('').includes('普通文字，专门'));
        await S.screenshot('wiki-direct-span');
        const b = await body(); assert.ok(b.startsWith('第一段是普通==的文字，'), b.slice(0, 30)); assert.ok(b.includes('==第三段也是==普通文字')); assert.ok(b.includes('](lwa:synth-0001)') && b.includes('code == 1'));
        await page.keyboard.press('Control+z'); await S.settle(60); assert.equal((await body()).trim(), P.join('\n\n'), '一步撤回原样');
        await drag(await at(0, 6), await at(2, 5)); await page.click('.lbw-selbar [data-fmt="b"]'); await S.settle(60); s = await st(); assert.ok(s.span && s.bar, '加粗还选着，能接着按别的');
        await page.click('.lbw-selbar [data-fmt="b"]'); await S.settle(60); assert.ok(!(await body()).startsWith('第一段是普通**'), '再按一次去掉');
      }],
      ['跨段选：退格删掉、接着能打字；打字 / 拼字直接换掉', async ({ page, at, drag, st, S, ime, esc, body }) => {
        await drag(await at(0, 4), await at(2, 3)); await page.keyboard.press('Backspace'); await S.settle(60);
        let s = await st(); assert.ok(s.ed.startsWith('第一段是也是普通文字'), s.ed); await page.keyboard.type('X'); await S.settle(20); assert.ok((await st()).ed.startsWith('第一段是X也是'), '光标在接缝上'); await esc();
        assert.ok(!(await body()).includes('第二段'));
        await drag(await at(0, 4), await at(1, 3)); await ime(['n', 'na'], '那'); s = await st(); assert.ok(s.ed && s.ed.startsWith('第一段是那'), s.ed); await esc();
        const b = await body(); assert.ok(b.startsWith('第一段是那') && b.includes('列表第一条') && b.includes('code == 1'), b);
      }],
      ['从正在改的段往外拖，也能跨段选', async ({ page, at, drag, st, S }) => {
        await page.mouse.click(...await at(0, 8)); await S.settle(40); await page.keyboard.type('新字'); await S.settle(20);
        await drag(await at(-1, 4), await at(2, 6)); const s = await st(); assert.ok(s.span && s.bar, JSON.stringify(s)); assert.ok(s.sel.startsWith('普通') && s.sel.includes('新字') && s.sel.includes('第二段里有') && /第三段也是普$/.test(s.sel.trim()), s.sel);
      }],
      ['回车断在高亮中间：两边都还是高亮；粘贴多行分段；撤销重做', async ({ page, at, st, S, esc, body }) => {
        await page.mouse.click(...await at(1, 7)); await S.settle(30); await page.keyboard.press('Enter'); await S.settle(60);
        assert.ok((await st()).ed.startsWith('==高亮==和**加粗**')); await esc(); assert.ok((await body()).includes('第二段里有==一截==\n\n==高亮==和**加粗**'));
        await page.mouse.click(...await at(0, 3)); await S.settle(30); await page.keyboard.type('abc'); await page.keyboard.press('Backspace'); await page.keyboard.press('Control+z'); await S.settle(20); assert.ok((await st()).ed.startsWith('第一段abc是'));
        await page.keyboard.press('Control+z'); await S.settle(20); assert.equal((await st()).ed, P[0]); await page.keyboard.press('Control+Shift+z'); await S.settle(20); assert.ok((await st()).ed.startsWith('第一段abc是'));
        await page.evaluate(() => { const d = new DataTransfer(); d.setData('text/plain', '甲\n\n乙'); d.setData('text/html', '<b>甲</b>'); document.querySelector('.lbw-ed').dispatchEvent(new InputEvent('beforeinput', { inputType: 'insertFromPaste', dataTransfer: d, bubbles: true, cancelable: true })); }); await S.settle(20); await esc();
        assert.ok((await body()).startsWith('第一段abc甲\n\n乙是普通'), (await body()).slice(0, 40));
      }],
      ['手打 **字** 马上变粗；退格删进高亮不留空记号；@ 补全照旧', async ({ page, at, st, S }) => {
        await page.mouse.click(...await at(2, 3)); await S.settle(30); await page.keyboard.type('**ab**c'); await S.settle(20); let s = await st(); assert.ok(s.ed.startsWith('第三段**ab**c也是') && s.text.startsWith('第三段abc也是'), JSON.stringify(s));
        await page.keyboard.press('Escape'); await S.settle(30); await page.mouse.click(...await at(1, 9)); await S.settle(30); for (let k = 0; k < 4; k++) await page.keyboard.press('Backspace'); await S.settle(20); s = await st(); assert.ok(s.ed.startsWith('第二段里有和**加粗**'), s.ed);
        await page.keyboard.type(' @'); await S.settle(30); assert.equal(await page.locator('.lbw-pop.is-sug').count(), 1, (await st()).ed);
      }],
      ['点引用照样打开；光标用方向键进到链接字里才露出地址，能改', async ({ page, at, st, S, esc, body }) => {
        await page.mouse.click(...await at(5, 6)); await S.settle(30); for (let k = 0; k < 3; k++) await page.keyboard.press('ArrowRight'); await S.settle(30);
        let s = await st(); assert.ok(s.ed.includes('](https://example.com/a_b?x=1)'), s.ed); assert.ok(s.text.includes('https://example.com'), '进到字里露出地址：' + s.text); await esc();
        await page.mouse.click(...await at(1, 2)); await S.settle(30); await page.locator('.lbw-ed .lbw-cite').click(); await S.settle(40); assert.ok((await S.calls()).some(c => c[0] === 'openArchiveSource'), '改着的段里点引用也打开');
      }],
      ['没选中文字时一直没有工具条，选中才有；别处改了文件，正拖着的选区不被冲掉', async ({ page, at, S, st }) => {
        const bars = () => page.locator('.lbw-edbar').count();
        await page.mouse.click(...await at(0, 3)); await S.settle(30); assert.equal(await bars(), 0); await page.keyboard.type('z'); await page.mouse.move(300, 300); await S.settle(30); assert.equal(await bars(), 0);
        await page.keyboard.press('Shift+ArrowLeft'); await S.settle(30); assert.equal(await bars(), 1); await page.keyboard.press('ArrowRight'); await S.settle(30); assert.equal(await bars(), 0); await page.keyboard.press('Escape'); await S.settle(60);
        await page.mouse.move(...await at(0, 4)); await page.mouse.down(); await page.mouse.move(...await at(2, 4), { steps: 5 });
        await S.setFile('PersonalWiki/直接编辑.md', files['PersonalWiki/直接编辑.md'].replace('最后一段', '别处改过的一段')); await page.waitForTimeout(700); await page.mouse.up(); await S.settle(60);
        assert.ok((await st()).span, '选区还在'); await page.keyboard.press('Escape'); await page.waitForTimeout(700); assert.ok((await page.innerText('.lbw-doc')).includes('别处改过的一段'), '松开以后再读进来');
      }],
      ['改着正文去点标题：标题接住光标', async ({ page, at, S }) => {
        await page.mouse.click(...await at(0, 3)); await S.settle(30); await page.keyboard.type('z'); await page.click('.lbw-ptitle'); await S.settle(200); assert.equal(await page.evaluate(() => document.activeElement.className), 'lbw-ptitle');
      }],
      ['Ctrl+A 两下 = 整页；清除格式', async ({ page, at, st, S, body }) => {
        await page.mouse.click(...await at(0, 3)); await S.settle(30); await page.keyboard.press('Control+a'); await S.settle(20); assert.equal((await st()).sel, P[0]); await page.keyboard.press('Control+a'); await S.settle(40); assert.ok((await st()).span);
        await page.click('.lbw-selbar [data-fmt="clear"]'); await S.settle(60); const b = await body(); assert.ok(!/\*\*/.test(b) && b.includes('code == 1') && b.includes('[示例收藏](lwa:synth-0001)') && b.includes('## 小标题在这里') && b.includes('- 列表第一条'), b);
      }],
    ];
    const only = process.argv[2]; const list = cases.filter(c => !only || c[0].includes(only));
    for (let k = 0; k < list.length; k += 6) await Promise.all(list.slice(k, k + 6).map(c => run(c[0], c[1])));   // 每条各开一页，六条一起跑
  } finally { await browser.close(); }
  if (failed.length) { console.error('FAIL wiki_direct_edit_ui: ' + failed.join(' / ')); process.exit(1); }
  console.log('PASS wiki_direct_edit_ui：点开不跳 · 慢点 / 慢拖不丢 · 选中即高亮 · 跨段标 / 删 / 换 · 输入法 · 断段 / 撤销 / 粘贴');
})().catch(e => { console.error('FAIL wiki_direct_edit_ui', e && e.stack || e); process.exit(1); });
