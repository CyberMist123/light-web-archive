'use strict';
// 0.2.8 → 0.2.9：配置格式没变也要更新后端；更新完把 AI 连接换过去；更新不了照常打开，但如实说权限不算数。
// 目录是临时的，不联网、不起进程。
const assert = require('node:assert/strict');
const path = require('node:path'), fs = require('node:fs'), os = require('node:os'), vm = require('node:vm');
const { makeDom, makeWorkspace } = require('./_fakedom.cjs');
const { makeObsidian } = require('./_fakeobsidian.cjs');
const base = path.join(__dirname, '../obsidian-plugins/link-brain-actions');
const B = require(path.join(base, 'backend-install.js'));
const home = fs.mkdtempSync(path.join(os.tmpdir(), 'lwa 更新-'));
const want = B.BACKEND_RELEASE.version;
const site = d => process.platform === 'win32' ? path.join(home, d, 'Lib', 'site-packages') : path.join(home, d, 'lib', 'python3.12', 'site-packages');
const install = (d, v) => { fs.mkdirSync(path.join(site(d), `link_brain-${v}.dist-info`), { recursive: true }); return path.join(home, d); };
const older = '0.1.9';

async function open({ ok = true, refresh = async () => ({ json: { ok: true, message: 'Codex 已换到新后端' } }) } = {}) {
  const dom = makeDom(), obsidian = makeObsidian(dom.document);
  const ctx = { module: { exports: {} }, process: { ...process, env: { ...process.env, LINK_BRAIN_HOME: home } }, URL, console, setTimeout, clearTimeout, setInterval, clearInterval,
    document: dom.document, require: n => n === 'obsidian' ? obsidian : n === 'child_process' ? { spawn() { throw Error('unexpected spawn'); } } : require(n) };
  vm.runInNewContext(fs.readFileSync(path.join(base, 'main.js'), 'utf8'), ctx);
  const p = new ctx.module.exports(), log = [];
  let ready;
  const settings = { nickname: '老用户' };
  p.app = { vault: { adapter: { getBasePath: () => '/vault' } }, workspace: { ...makeWorkspace(), onLayoutReady: fn => { ready = fn; } } };
  p.addStatusBarItem = () => dom.document.createElement('div');
  p.saveData = async () => {};
  const M = await (async () => { p.loadData = async () => ({}); p.locateCollection = async () => {}; p.finishDesktopLoad = async () => {}; await p.onload(); return p.settings.routeVersion; })();
  p.loadData = async () => ({ ...settings, routeVersion: M });
  p.locateCollection = async () => { p.backend = { mode: 'managed', dir: B.managedDir(home), exe: 'fake' }; };
  p.finishDesktopLoad = async () => log.push('界面');
  const real = p.backendInstall();
  p.backendInstall = () => ({ ...real, refsStale: () => real.refsStale(home), markRefs: () => real.markRefs(home),
    ensureBackend: async (_p, opts) => {
      log.push('更新'); assert.equal(opts.upgrade, true);
      if (!ok) return { ok: false, message: '没网' };
      real.writeConfig(home, { backend_dir: install('py-' + want, want), backend_prev_dir: path.join(home, 'py') });
      await p.locateCollection();
      return { ok: true };
    } });
  p.runPy = async args => { assert.equal(args.join(' '), '-m link_brain connect refresh'); log.push('换连接'); return refresh(); };
  p.notify = (msg, o = {}) => { log.push((o.kind || '') + '|' + msg); p.retry = o.actions?.[0].run || p.retry; return { hide() {} }; };
  ready = null;
  await p.onload();
  assert.deepEqual(log, ['界面'], '配置格式没变：界面先打开，不等更新');
  await ready();
  for (let i = 0; i < 20; i++) await new Promise(r => setImmediate(r));
  return { p, log, setOk: v => { ok = v; } };
}

(async () => {
  try {
    install('py', older);
    assert.equal(B.installedVersion(path.join(home, 'py')), older);
    assert.equal(B.installedVersion(path.join(home, '没有')), '');
    assert.equal(B.olderThan('', want), true);

    // 没网：照常打开，说清楚权限不算数；重试成功后才换连接
    const a = await open({ ok: false });
    assert.equal(a.p.backendOld(), older);
    assert.ok(a.log.some(x => x.startsWith('error|') && x.includes('不算数') && x.includes('没网')));
    assert.ok(!a.log.includes('换连接'));
    a.setOk(true);
    await a.p.retry();
    assert.equal(a.p.backendOld(), '');
    assert.equal(a.log.filter(x => x === '换连接').length, 1);
    assert.ok(a.log.some(x => x.startsWith('ok|') && x.includes('Codex') && x.includes('重新复制')));

    // 已经更新、也换过连接：下次启动什么都不做
    assert.deepEqual((await open()).log, ['界面']);

    // 以前更新过但没换连接（0.2.6 → 0.2.8 的老用户）：补换一次；命令起不来也如实说
    B.writeConfig(home, { backend_refs: '' });
    const c = await open({ refresh: async () => { throw new Error('起不来'); } });
    assert.ok(!c.log.includes('更新') && c.log.some(x => x.startsWith('error|') && x.includes('起不来') && x.includes('管不到')));
    assert.equal(c.p.connectionsStale(), true, '没换成就记着');
    // 换了一半也不算完：下次启动接着换，换全了才停
    const d = await open({ refresh: async () => ({ json: { ok: false, message: '没换好：Codex' } }) });
    assert.ok(d.log.includes('换连接') && d.p.connectionsStale());
    assert.ok((await open()).log.includes('换连接'));
    assert.deepEqual((await open()).log, ['界面']);
    console.log('PASS 0.2.9 backend update: same config format still updates, connections follow, offline is honest');
  } finally { fs.rmSync(home, { recursive: true, force: true }); }
})().catch(e => { console.error(e); process.exitCode = 1; });
