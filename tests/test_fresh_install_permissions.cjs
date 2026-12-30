// 1230：新装的插件，接上的 AI 只能「查资料」；老用户升级不动他原来的权限。
'use strict';
const assert = require('node:assert/strict');
const fs = require('fs'), path = require('path');
const { LOOKUP, TOGETHER, MCP_KEYS } = require('../obsidian-plugins/link-brain-actions/mcp-modes.js');
// 和 test_plugin_foundation.cjs 用同一套假 Obsidian，只取它搭台子的那一段
const rig = fs.readFileSync(path.join(__dirname, 'test_plugin_foundation.cjs'), 'utf8').split('(async () => {')[0];
const makePlugin = new Function('require', '__dirname', rig + '\nreturn makePlugin;')(require, __dirname);

async function start(disk) {
  const { p } = makePlugin(), saved = [];
  p.loadData = async () => (saved.length ? JSON.parse(JSON.stringify(saved.at(-1))) : disk);
  p.saveData = async d => { saved.push(JSON.parse(JSON.stringify(d))); };
  await p.onload();
  for (let i = 0; i < 40 && !(disk === null && saved.some(d => d.mcpFeatures)); i++) await new Promise(r => setTimeout(r, 5));
  return { p, saved };
}

(async () => {
  assert.ok(!['pwiki', 'files', 'history', 'annotations', 'ask', 'topics_edit'].some(k => LOOKUP.includes(k)));
  assert.ok(!['pwiki', 'files', 'history', 'ask', 'cowatch', 'topics_edit'].some(k => TOGETHER.includes(k)));
  const fresh = await start(null);
  const on = MCP_KEYS.filter(k => fresh.p.settings.mcpFeatures[k]);
  assert.deepEqual([...on].sort(), [...LOOKUP].sort(), '新装 = 查资料');
  assert.ok(fresh.saved.some(d => d.mcpFeatures && d.mcpFeatures.pwiki === false), '写进磁盘，后端读得到');
  for (const disk of [{ catalogColumns: 3 }, { mcpFeatures: { pwiki: true, comment: true } }]) {
    const old = await start(JSON.parse(JSON.stringify(disk)));
    assert.equal(JSON.stringify(old.p.settings.mcpFeatures), JSON.stringify(disk.mcpFeatures), '老用户的权限不动');
  }
  console.log('PASS fresh install = 查资料；升级不改权限');
  process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
