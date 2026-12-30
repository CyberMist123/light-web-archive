// 1229 Wiki 直接编辑的底子：源码 ↔ 带格式的字。规矩：扫一遍拼回去一字不差；加 / 去格式、删字、插字只动该动的，绝不丢字、不留半截记号
'use strict';
const assert = require('node:assert/strict');
const { asset } = require('./_fakedom.cjs');
const src = asset('wiki-view.js').replace(/\r\n/g, '\n');
const part = (a, b) => { const i = src.indexOf(a), j = src.indexOf(b, i); assert.ok(i >= 0 && j > i, a); return src.slice(i, j); };
const M = new Function(`const imgSrc = () => 'x', ATT_DIR = '附件', pageByTitle = t => t === '有这页', ghLabel = u => u.replace(/^https?:\\/\\/github\\.com\\//, '');
${part('const GH_RE = ', '\n')}\n${part('const INLINE = [', 'let CITE_NO')}\n${part('function nextInline(', 'function inl(')}\n${part('const FMT = {', '\n')}\n${part('const FMT_BIT = ', '// 编辑框本体')}
return { scanField, fieldUnits, buildField, paintUnits, cutUnits, putUnits, allHave, sameUnits, formatUnits };`)();
const units = (v, k = 'p') => M.fieldUnits(k, v), seen = us => us.map(u => u.t).join('');
const fmt = (v, a, b, kind, on = true) => M.buildField('p', M.paintUnits(units(v), a, b, kind, on));

// 一字不差
const SAMPLES = ['普通', '**粗**和*斜*和~~删~~', '==高亮==里**粗==混==**', '***粗斜***', '**粗里*斜*粗**', '*斜里**粗**斜*', '==a=b==', '[题](lwa:xhs-1) — 看', '[[有这页]] [[没这页|别名]] ![[图.png|300]] ![[表.xlsx]]',
  '![图|右|200](附件/a.png)字', '`code == 1`后', 'https://a.b/c?x=1。后面', 'https://github.com/o/r 好', '#标签 #12 x', '<span style="color:#e03131">红**粗**</span><u>线</u>', '半截 **没关 和 == 也没关', '第一行==亮==\n第二行**粗**', '👩‍👩‍👧 emoji ==👍🏽== 好', ''];
for (const v of SAMPLES) { assert.equal(M.scanField('p', v).map(t => t.s).join(''), v); assert.equal(M.scanField('li', v + '\n  - 子项==亮==').map(t => t.s).join(''), v + '\n  - 子项==亮=='); }
assert.equal(units('👩‍👩‍👧x').length, 2, '一个表情是一个字');

// 加格式
assert.equal(fmt('一二三四', 1, 3, 'hl'), '一==二三==四');
assert.equal(fmt('一==二三==四', 2, 3, 'hl', false), '一==二==三四', '只去选中的那部分');
assert.equal(fmt('一==二三==四', 2, 4, 'hl'), '一==二三四==', '接着往后标 = 一整截');
assert.equal(fmt('看[标题](lwa:x-1)吧', 1, 2, 'hl'), '看==[标题](lwa:x-1)==吧', '碰到链接一点就整个标，不拆地址');
assert.equal(fmt('ab  cd', 1, 4, 'hl'), 'a==b==  cd', '两头的空白不标（Obsidian 不认）');
assert.equal(fmt('一行\n二行', 0, 5, 'hl'), '==一行==\n==二行==', '记号不跨行');
assert.equal(fmt('**粗体**', 0, 1, 'i'), '***粗*体**');
assert.equal(fmt('***粗斜***', 0, 2, 'b', false), '*粗斜*');

// 旧编辑器留下的空 ====：标到它就清掉；自己成行的 ==== 不碰
assert.deepEqual(M.formatUnits('p', units('前文。====后文'), 0, 9, 'hl', true), { v: '==前文。后文==', a: 0, b: 5 });
assert.equal(M.formatUnits('p', units('====标题===='), 0, 10, 'hl', true), null); assert.equal(fmt('前文。====后文', 0, 2, 'hl'), '==前文==。====后文', '没标到就不动它');

// 插字 / 删字
const put = (v, n, t, look) => M.putUnits('p', v, units(v), n, t, look).v, cut = (v, a, b) => M.cutUnits('p', v, units(v), a, b).v;
assert.equal(put('一==二三==', 2, '新'), '一==二新三=='); assert.equal(put('一==二三==', 3, '新'), '一==二三==新', '高亮后面接着写不带黄'); assert.equal(put('一==二三==', 1, '新'), '一新==二三==');
assert.equal(put('一==二三==', 3, '新', { f: 16, c: '' }), '一==二三新=='); assert.equal(put('一**二*', 4, '*'), '一**二**', '手打记号照样成');
assert.equal(put('[题](lwa:x-1)', 1, '好'), '[题](lwa:x-1)好', '引用后面接着写，不写进标题里');
assert.equal(cut('一==二三==四', 1, 3), '一四', '删光了不留空记号'); assert.equal(cut('一==二三==四**五六**', 0, 2), '==三==四**五六**'); assert.equal(cut('[标题](lwa:x-1)后', 0, 1), '[题](lwa:x-1)后');

// 随机：拿真写法拼出来的一段，反复标 / 删 / 插，字永远对得上，改两次能回来
let seed = 1229; const rnd = n => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed % n; };
const bits = ['字', '好 ', 'ab', '，', '**粗**', '==亮的==', '*斜*', '<u>线</u>', '~~删~~', '[题目](lwa:x-1)', '[站](https://a.b/c_d)', '`x=1`', '\n', '　', '<span style="color:#2f9e44">绿</span>', '**粗==叠==**'];
let stuck = 0, done = 0;
for (let r = 0; r < 1500; r++) {
  let v = Array.from({ length: 1 + rnd(9) }, () => bits[rnd(bits.length)]).join('');
  for (let s = 0; s < 4; s++) {
    const us = units(v), a = rnd(us.length + 1), b = Math.min(us.length, a + 1 + rnd(6)), kind = ['hl', 'b', 'i', 'u', 'clear'][rnd(5)], op = rnd(3);
    if (op === 0 && a < b) {
      const want = M.paintUnits(us, a, b, kind, !M.allHave(us.slice(a, b), kind)), nv = M.buildField('p', want); done++;
      if (nv == null) { stuck++; continue; }
      assert.equal(seen(units(nv)), seen(us), `标格式不丢字：${v} → ${nv}`); assert.ok(M.sameUnits(want, units(nv))); v = nv;
    } else if (op === 1 && a < b) { const nv = cut(v, a, b); assert.equal(seen(units(nv)), seen([...us.slice(0, a), ...us.slice(b)]), `删：${JSON.stringify(v)} ${a}-${b} → ${JSON.stringify(nv)}`); v = nv; }
    else if (op === 2) { const nv = put(v, a, '新'); assert.equal(seen(units(nv)), seen(us.slice(0, a)) + '新' + seen(us.slice(a)), `插：${JSON.stringify(v)} @${a} → ${JSON.stringify(nv)}`); v = nv; }
  }
}
assert.ok(stuck / done < 0.08, `存不下来的叠法只该是少数：${stuck}/${done}`);
console.log(`PASS wiki inline 1229：扫描无损 · 标 / 去 / 删 / 插不丢字 · 1500 组随机（${stuck}/${done} 组叠法存不下、原文不动）`);
