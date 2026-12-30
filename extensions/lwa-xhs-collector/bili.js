(() => {
  const states = new Map();
  const style = document.createElement('style');
  style.textContent = `
    .lwa-bv { position:absolute; z-index:50; top:8px; right:44px; width:28px; height:28px;
      display:grid; place-items:center; padding:0; border:0; border-radius:6px; color:white;
      background:rgba(33,33,33,.8); cursor:pointer; font:18px/1 sans-serif; opacity:0; transition:opacity .12s }
    .bpx-player-top-issue:has(> .lwa-bv) > .bpx-player-top-issue-icon { visibility:hidden }
    .bpx-player-top-issue > .lwa-bv { inset:0; width:100%; height:100%; background:transparent }
    .bpx-player-top-issue > .lwa-bv svg { width:22px; height:22px; margin-bottom:2px }
    *:hover > .lwa-bv, .lwa-bv:focus-visible, :not(.bpx-player-top-issue) > .lwa-bv[data-phase] { opacity:1 }
    .lwa-bv[data-phase=error] { color:#ff9393 }
    .lwa-bv[data-phase=busy] svg { animation:lwa-spin 1s linear infinite }
    @keyframes lwa-spin { to { transform:rotate(360deg) } }
  `;
  document.head.append(style);
  const icon = path => '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="'+path+'"/></svg>';
  const icons = {idle:icon('M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4'), busy:icon('M21 12a9 9 0 1 1-9-9'), done:icon('m4 12 5 5L20 6'), error:'!'};
  function paint(btn) {
    const [phase, label] = states.get(btn.dataset.key) || ['idle','下载到 LWA'];
    if (phase === 'idle') delete btn.dataset.phase;
    else btn.dataset.phase = phase;
    btn.title = label;
    btn.setAttribute('aria-label', label);
    btn.innerHTML = icons[phase];
  }
  async function download(event) {
    event.preventDefault();
    event.stopPropagation();
    const key = event.currentTarget.dataset.key;
    if (['busy','done'].includes(states.get(key)?.[0])) return;
    const [bvid,p] = key.split(':');
    function update(phase,label) {
      states.set(key,[phase,label]);
      document.querySelectorAll('.lwa-bv[data-key="'+key+'"]').forEach(paint);
    }
    update('busy','正在下载到 LWA');
    try {
      const r = await chrome.runtime.sendMessage({type:'lwa-bili',bvid,page:Number(p)});
      if (!r.ok) throw new Error(r.error);
      update('done',r.warning || (r.hit ? '已在 LWA' : '已保存到 LWA'));
    } catch (e) {
      update('error',e.message+'，点击重试');
    }
  }
  function attach(box, url) {
    if (!box) return;
    const bv = url.pathname.match(/^\/(?:zh-Hans\/|zh-Hant\/)?video\/(BV[\da-zA-Z]{10})(?:\/|$)/)?.[1];
    let btn = box.querySelector(':scope > .lwa-bv');
    if (!bv) return btn?.remove();
    const key = bv+':'+(Number(new URLSearchParams(url.search).get('p')) || 1);
    if (btn?.dataset.key === key) return;
    if (!btn) {
      // 保留站点的槽位和图标占位，去掉原反馈点击及悬停提示。
      if (box.matches('.bpx-player-top-issue')) {
        const slot = box.cloneNode(true);
        box.replaceWith(slot);
        box = slot;
      }
      if (getComputedStyle(box).position === 'static') box.style.position='relative';
      btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'lwa-bv';
      btn.onclick = download;
      btn.ondblclick = e => e.stopPropagation();
      box.append(btn);
    }
    btn.dataset.key = key;
    paint(btn);
  }
  function scan() {
    attach(document.querySelector('#bilibili-player .bpx-player-top-issue'), location);
    for (const a of document.querySelectorAll('a[href*="/video/BV"]')) {
      const box = a.querySelector('.bili-video-card__image,.bili-cover-card,.cover,.b-img, picture') || a.closest('.bili-video-card__image,.bili-cover-card,.cover,.pic');
      if (box) attach(box.tagName === 'PICTURE' ? box.parentElement : box, a);
    }
  }
  scan();
  let pending = false;
  new MutationObserver(() => {
    if (!pending) {
      pending = true;
      setTimeout(() => { pending=false; scan(); },180);
    }
  }).observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['href']});
  window.addEventListener('popstate',scan);
})();
