// 唯一出口：把内容脚本的请求转给本机入口（Native Messaging，com.lwa.xhs_collector）。不发任何网络请求。
'use strict';
const HOST = 'com.lwa.xhs_collector';
const ACTIONS = new Set(['check', 'enqueue', 'ping']);

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (msg?.type === 'lwa-bili' && sender.id === chrome.runtime.id) {
    const port = chrome.runtime.connectNative(HOST);
    let answered = false;
    port.onDisconnect.addListener(() => {
      const error = chrome.runtime.lastError?.message;
      if (!answered) reply({ok:false, error:error || '本机入口已断开'});
    });
    port.onMessage.addListener(result => {
      answered = true;
      reply(result);
      port.disconnect();
    });
    port.postMessage({action:'bili', bvid:msg.bvid, page:msg.page});
    return true;
  }
  if (!msg || msg.type !== 'lwa-native' || !msg.payload || !ACTIONS.has(msg.payload.action)) return false;
  if (!sender || sender.id !== chrome.runtime.id) return false;
  chrome.runtime.sendNativeMessage(HOST, msg.payload, resp => {
    const err = chrome.runtime.lastError;
    reply(err ? { ok: false, error: err.message || '本机入口没连上' } : (resp || { ok: false, error: '本机入口没回话' }));
  });
  return true;   // 异步回话
});
