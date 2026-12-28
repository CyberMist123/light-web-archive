'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs'), vm = require('node:vm');
const { makeDom, makeWorkspace } = require('./_fakedom.cjs');
const { makeObsidian } = require('./_fakeobsidian.cjs');
const dom = makeDom(), notices = [];
const context = { module: { exports: {} }, URL, process, console, setTimeout, clearTimeout,
  setInterval, clearInterval, document: dom.document,
  require: name => name === 'obsidian' ? makeObsidian(dom.document, { notices }) : name === 'child_process'
    ? { spawn() { throw new Error('No real processes in L4 tests'); } } : require(name) };
vm.runInNewContext(fs.readFileSync('obsidian-plugins/link-brain-actions/main.js', 'utf8'), context);
const Plugin = context.module.exports;
for (const [kind, value, expected] of JSON.parse(fs.readFileSync('tests/fixtures/endpoint_cases.json'))) {
  assert.equal(Plugin.normalizeEndpoint(kind, value), expected);
}
for (const item of JSON.parse(fs.readFileSync('tests/fixtures/with_model_cases.json'))) {
  const settings = { textAI: { mode: 'http', endpoint: 'https://api.deepseek.com/chat/completions',
    model: 'sample-text', keyFile: 'synthetic-secrets.json', keyField: 'ds' },
    models: [{ name: 'selected', ...item.entry }], activeModel: 'selected' };
  const before = JSON.stringify(settings), chosen = Plugin.mergeSettings(settings);
  const actual = chosen.models.find(m => m.id === chosen.modelRoutes.ask.order[0]);
  if (item.entry.mode === 'inherit') assert.equal(actual.model, 'sample-text');
  else assert.equal(actual.endpoint, item.entry.endpoint || settings.textAI.endpoint);
  if (item.entry.apiKey || (item.entry.endpoint && item.entry.endpoint !== settings.textAI.endpoint))
    assert.ok(!actual.keyFile, 'separate endpoint or credentials must not inherit secrets');
  assert.equal(chosen.activeModel, undefined);
  assert.equal(JSON.stringify(settings), before);
}
const plugin = new Plugin({ workspace: makeWorkspace() }, {});
plugin.taskStatusEl = dom.document.createElement('div');
plugin.settings = { ...(plugin.settings || {}), devSyncLog: true };   // 1101：状态栏进度只在开发者选项「同步记录和进度」打开时显示
plugin.running = '同步收藏'; plugin.runningProgress = '2/5 篇';
let called = 0; const off = plugin.onTask(() => called++);
plugin.taskChanged(); assert.equal(plugin.taskStatusEl.hidden, false);
assert.match(plugin.taskStatusEl.textContent, /2\/5/);
plugin.running = null; plugin.externalSync = { state: 'running', updated_at: new Date().toISOString(), done: 3, total: 7 };
plugin.runningProgress = ''; plugin.taskChanged(); assert.match(plugin.taskStatusEl.textContent, /夜跑同步.*3\/7/);
plugin.externalSync.updated_at = '2000-01-01'; plugin.taskChanged(); assert.equal(plugin.taskStatusEl.hidden, true);
off(); plugin.taskChanged(); assert.equal(called, 3);
const commands = plugin.commandTable();
const wikiCommands = commands.filter(c => c.id.includes('wiki'));
assert.equal(commands.length - wikiCommands.length, 6);
assert.equal(wikiCommands.length, 2);
for (const on of [false, true, false]) {
  plugin.settings.features = {personalWiki:on};
  for (const cmd of wikiCommands) assert.equal(cmd.checkCallback(true), on, cmd.id);
}
assert.ok(plugin.commandTable().some(c => c.id === 'open-bili-pending'));
assert.match(Plugin.resultMessage('同步', { code: 3 }).message, /只做了一部分/);
assert.equal(Plugin.resultMessage('同步', { code: 0, json: { message: '已保存' } }).message, '已保存');
console.log('PASS L4 shared model/endpoint contracts; state bar, subscription cleanup, commands and human messages');
