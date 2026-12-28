'use strict';
// Exercise the installed plugin, with a fake backend transport and no network or child processes.
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const vm = require('node:vm');
const {makeDom, makeWorkspace} = require('./_fakedom.cjs');
const {makeObsidian} = require('./_fakeobsidian.cjs');
const base = path.join(__dirname, '../obsidian-plugins/link-brain-actions');
const B = require(path.join(base,'backend-install.js'));
const dom = makeDom(), obsidian = makeObsidian(dom.document);
const ctx = {module:{exports:{}}, process, URL, console, setTimeout, clearTimeout, setInterval, clearInterval,
  document:dom.document, require:n=>n==='obsidian'?obsidian:n==='child_process'?{spawn(){throw Error('unexpected spawn')}}:require(n)};
vm.runInNewContext(fs.readFileSync(path.join(base,'main.js'),'utf8'),ctx);
const Plugin = ctx.module.exports;
const home = path.resolve('synthetic-home');
const backend = {mode:'managed', dir:path.join(home,'py'), exe:'fake'};
async function needs(b, version) {
  const runImpl = async (exe,args) => {
    assert.equal(exe,'fake');
    assert.deepEqual(args,['version']);
    return {code:0,out:JSON.stringify({version})};
  };
  return B.needsManagedUpgrade(b,{home,runImpl,release:{version:'0.2.8'}});
}
(async()=>{
  for (const v of ['0.2.6','0.2.7','0.1.11']) assert.equal(await needs(backend,v),true);
  for (const v of ['0.2.8','0.2.10','1.0.0']) assert.equal(await needs(backend,v),false);
  for (const mode of ['command','repo','missing']) assert.equal(await needs({...backend,mode},'0.2.6'),false);
  assert.equal(await needs({...backend,dir:path.resolve('user-python')},'0.2.6'),false);
  const p = new Plugin();
  const original = {textAI:{mode:'http',endpoint:'https://example.invalid/v1',model:'demo',keyFile:'keep.csv'},
    features:{personalWiki:true},setup:{selected:['core','ai_text']}};
  let disk=structuredClone(original), scheduled, retry, attempts=0;
  p.app={vault:{adapter:{getBasePath:()=>'/vault'}},workspace:{...makeWorkspace(),onLayoutReady:fn=>{scheduled=fn}}};
  p.addStatusBarItem=()=>dom.document.createElement('div');
  p.loadData=async()=>structuredClone(disk);
  p.saveData=async value=>{disk=structuredClone(value)};
  p.locateCollection=async()=>{p.backend=backend};
  p.backendInstall=()=>({
    needsManagedUpgrade:async()=>true,
    ensureBackend:async (plugin,opts)=>{
      assert.equal(opts.upgrade,true);
      assert.deepEqual(disk,original);
      return ++attempts===1?{ok:false,message:'offline'}:{ok:true};
    },
  });
  p.notify=(_msg,opts)=>{if(opts.actions)retry=opts.actions[0].run};
  p.finishDesktopLoad=async()=>p.saveMerged();
  await p.onload();
  assert.deepEqual(disk,original);
  scheduled(); await p._readyPromise;
  assert.deepEqual(disk,original);
  await retry();
  assert.equal(attempts,2);
  assert.equal(disk.routeVersion,2);
  assert.equal(disk.features.personalWiki,true);
  assert.equal(disk.models.find(m=>m.id===disk.modelRoutes.ask.order[0]).keyFile,'keep.csv');
  assert.equal(disk.textAI,undefined);
  console.log('PASS managed upgrade before migration; offline retry and preserved settings');
})().catch(e=>{console.error(e);process.exitCode=1});
