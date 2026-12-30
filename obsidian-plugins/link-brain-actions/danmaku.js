// danmaku.js — 1031 作者：B 站视频的弹幕。media-nav 给正文视频装工具行时调 attach()：
// 只认 B 站来源（item_id 是 bili-<BV>，或视频地址在 _archive/bilibili/<BV>/ 下），读 meta.json → 当前版本 manifest 里 role=danmaku 的 XML，
// 叠在画面上播：滚动 / 顶部 / 底部三种 + 高级弹幕（mode 7）按坐标静态停几秒，跟 video.currentTime 走（暂停就停、拖进度条按新时间重排、倍速跟着变），
// 全屏时照样在（层挂在 .lb-media 里）。
// 1031 作者（第二轮）：「弹幕直接复用批注」——用户自己的弹幕 = 这篇 notes.json 里带视频时间（video_t 秒）的批注，带细框飘；不带时间的不播。
// 1219：全屏底部感应浮栏内嵌「发弹幕…」输入框（单篇视频 + 连播视频通用），写入同一份 notes.json（带 .corrupt 保护与串行队列）并触发 link-brain:annotations。
// 以前那套 danmaku-mine.json 去掉了（一次性迁移：python -m link_brain.migrate_danmaku_mine，见 FORMAT.md）。
// 性能：弹幕按时间排好、只往前走一个指针；只给屏幕上的那几十条建节点（节点回收复用）；每帧只改这几条的 transform，宽度用 canvas 量字、不读布局。
// 设置记在插件设置 settings.media.danmaku（所有视频共用）：开关、透明度、字号、显示区域、滚动速度、屏蔽三种。焦点在视频上按 D 开关（全屏里也行）；
// 1104 作者（参考 B 站播放器）：工具行里两个电视形「弹」图标——开关（关着时右下角带 ⊘）、设置（带齿轮）；画面上不再浮一个圆「弹」（全屏时工具行也在）。
'use strict';

const archiveLayout = require('./archive-layout.js');
const DEFAULTS = Object.freeze({ on: true, opacity: 0.9, scale: 1, area: 0.5, speed: 1, block: Object.freeze({ scroll: false, top: false, bottom: false }) });
const AREAS = [[0.25, '1/4 屏'], [0.5, '半屏'], [1, '全屏']];
const SPEEDS = [[0.7, '慢'], [1, '标准'], [1.35, '快'], [1.7, '很快']];
// AI 弹幕样式：auto = 用 AI 发的时候自己选的（批注里的 dm_style，没选就蓝底）；选了别的就全部换成那一种，只改显示不改批注
const AI_STYLES = [['auto', '随 TA'], ['blue', '蓝底'], ['warm', '暖底'], ['rainbow', '彩虹'], ['neon', '霓虹'], ['bounce', '跳动']];
function aiStyle(v, d) { return AI_STYLES.some(([k]) => k === v) ? v : d; }
const BLOCKS = [['scroll', '滚动'], ['top', '顶部'], ['bottom', '底部']];
const SCROLL_SEC = 8;     // 标准速度：一条滚动弹幕从右边进、左边出要 8 秒（和 B 站网页端差不多）
const FIX_SEC = 4;        // 顶部 / 底部弹幕停 4 秒
const MAX_LIVE = 150;     // 同屏最多这么多条，再多就丢（B 站「防挡」也是丢）
const LATE_SEC = 1;       // 播放中晚到超过 1 秒的不补（卡了一下 / 切回来之后不一下子冒一堆）
const GAP = 12;           // 同一行前后两条至少隔开这么多像素
const POOL_MAX = 200;
const NOTES_FILE = 'notes.json';
const MINE_TEXT_MAX = 40;
const MINE_PARTS_MAX = 5;
const MINE_PART_STEP = 1.35;
const ADV_MAX = 15;        // 高级弹幕最多停 15 秒
const ADV_W = 672, ADV_H = 438;   // 高级弹幕的像素坐标按 B 站旧播放器舞台算（填小数 ≤1 的是比例）
const AWAKE_MS = 2000;     // （保留导出给旧用例）1104 起画面上不再浮「弹」字开关
const ANNOT_EVENT = 'link-brain:annotations';
const STYLE_ID = 'lb-danmaku-style';
const SID_RE = /^[A-Za-z0-9_-]{3,64}$/;

const live = new Set();          // 当前挂着的控制器（设置一变全都换；插件卸载全拆）
const xmlCache = new Map();      // 「文件路径 + sha256」→ 解析好的原弹幕（同一篇重画不重读重解析；最多 12 份）
const writeQueues = new Map();   // notesPath → Promise 串行写队列，防止连发弹幕并发写盘互相覆盖

function clamp(v, lo, hi) { v = Number(v); return Number.isFinite(v) ? Math.min(hi, Math.max(lo, v)) : lo; }
function nearest(v, list, d) {
  const n = Number(v);
  if (v === null || v === undefined || v === '' || !Number.isFinite(n)) return d;
  let best = list[0][0];
  for (const [x] of list) if (Math.abs(x - n) < Math.abs(best - n)) best = x;
  return best;
}
// 插件设置里的 media.danmaku → 一份完整、范围合法的设置（缺的补默认；不认识的值就近取档）
function normalizeSettings(raw) {
  const r = raw && typeof raw === 'object' ? raw : {};
  const b = r.block && typeof r.block === 'object' ? r.block : {};
  const num = (v, d, lo, hi) => (v === undefined || v === null || v === '' || !Number.isFinite(Number(v)) ? d : clamp(v, lo, hi));
  return {
    on: r.on === undefined ? DEFAULTS.on : !!r.on,
    opacity: num(r.opacity, DEFAULTS.opacity, 0.1, 1),
    scale: num(r.scale, DEFAULTS.scale, 0.5, 2),
    area: nearest(r.area, AREAS, DEFAULTS.area),
    speed: nearest(r.speed, SPEEDS, DEFAULTS.speed),
    ...(r.rules?.length ? { rules: r.rules } : {}),
    ...(r.cc === false ? { cc: false } : {}),
    aiStyle: aiStyle(r.aiStyle, 'auto'),
    block: { scroll: !!b.scroll, top: !!b.top, bottom: !!b.bottom },
  };
}
function settingsOf(plugin) { return normalizeSettings(plugin && plugin.settings && plugin.settings.media && plugin.settings.media.danmaku); }

// ── 解析 B 站弹幕 XML：<d p="出现秒数,模式,字号,十进制颜色,发送时间戳,...">文字</d> ──
const ENT = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'" };
function decodeEntities(s) {
  return String(s).replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (m, e) => {
    if (e[0] === '#') {
      const n = e[1] === 'x' || e[1] === 'X' ? parseInt(e.slice(2), 16) : parseInt(e.slice(1), 10);
      try { return Number.isFinite(n) && n > 0 ? String.fromCodePoint(n) : m; } catch { return m; }
    }
    const v = ENT[e.toLowerCase()];
    return v === undefined ? m : v;
  });
}
// B 站模式：1 / 2 / 3 滚动（2、3 是旧的变体）、6 逆向（当滚动画）、4 底部、5 顶部；7 高级（静态显示，见 parseAdv）；8 代码 / 9 BAS 不画
const MODE = { 1: 'scroll', 2: 'scroll', 3: 'scroll', 6: 'scroll', 4: 'bottom', 5: 'top', 7: 'adv' };
// 高级弹幕的正文是一个 JSON 数组：[x, y, "透明度起-止", 停留秒数, 文字, 旋转Z, 旋转Y, 终点x, 终点y, 移动毫秒, 延迟毫秒, 描边, 字体, 线性, 路径]。
// 1031 作者：「能简单支持就支持」——只取 位置 / 起始透明度 / 停留秒数 / 文字，在那个位置静态停几秒；旋转、移动、路径都不做。读不懂的丢掉。
function advPos(v, ref) {
  const s = String(v == null ? '' : v).trim(), n = Number(s);
  if (!s || !Number.isFinite(n)) return 0;
  return clamp(s.includes('.') && n <= 1 ? n : n / ref, 0, 0.98);
}
function parseAdv(raw) {
  let a;
  try { a = JSON.parse(raw); } catch { return null; }
  if (!Array.isArray(a) || a.length < 5) return null;
  const text = String(a[4] == null ? '' : a[4]).replace(/\/n/g, '\n').replace(/\r/g, '').split('\n').map(x => x.trimEnd()).join('\n').trim().slice(0, 2000);
  if (!text) return null;
  const alpha = parseFloat(String(a[2] == null ? '1' : a[2]).split('-')[0]);
  return { x: advPos(a[0], ADV_W), y: advPos(a[1], ADV_H), alpha: Number.isFinite(alpha) ? clamp(alpha, 0.05, 1) : 1, dur: clamp(Number(a[3]) || 4, 0.5, ADV_MAX), text };
}
function parseXml(text) {
  const out = [];
  const re = /<d\s[^>]*?\bp\s*=\s*"([^"]*)"[^>]*>([\s\S]*?)<\/d>/g;
  const src = String(text || '');
  let m;
  while ((m = re.exec(src))) {
    const p = m[1].split(',');
    const time = Number(p[0]), mode = MODE[Number(p[1])];
    if (!Number.isFinite(time) || time < 0 || !mode) continue;
    const color = Number(p[3]);
    const base = { time, mode, size: clamp(Number(p[2]) || 25, 12, mode === 'adv' ? 128 : 64), color: Number.isFinite(color) ? color & 0xffffff : 0xffffff, mine: false };
    if (mode === 'adv') {
      const adv = parseAdv(decodeEntities(m[2]));
      if (adv) out.push({ ...base, ...adv });
      continue;
    }
    const txt = decodeEntities(m[2]).replace(/\s*[\r\n]+\s*/g, ' ').trim();
    if (!txt) continue;
    out.push({ ...base, text: txt });
  }
  out.sort((a, b) => a.time - b.time);
  return out;
}
function colorCss(n) { return '#' + ((Number(n) || 0) & 0xffffff).toString(16).padStart(6, '0'); }
// 第一个 time >= t 的下标
function lowerBound(arr, t) { let lo = 0, hi = arr.length; while (lo < hi) { const mid = (lo + hi) >> 1; if (arr[mid].time < t) lo = mid + 1; else hi = mid; } return lo; }
// 第一个 time > t 的下标
function upperBound(arr, t) { let lo = 0, hi = arr.length; while (lo < hi) { const mid = (lo + hi) >> 1; if (arr[mid].time <= t) lo = mid + 1; else hi = mid; } return lo; }
// 量不了字（没有 canvas）时按字数估：中日韩 / 全角一个字宽 1em，其余 0.58em
function estimateWidth(text, px) {
  let n = 0;
  for (const ch of String(text)) n += ch.codePointAt(0) > 0x2e7f ? 1 : 0.58;
  return Math.ceil(n * px);
}

// 顶部 / 底部停 FIX_SEC 秒；高级弹幕停它自己写的秒数
function holdOf(d) { return d.mode === 'adv' ? (Number(d.dur) || FIX_SEC) : FIX_SEC; }

// ── 弹幕引擎：只管「在时间 t 时屏幕上该有哪些、在哪」，不碰 video；控制器每帧把时间喂进来 ──
class Engine {
  constructor(layer, { measure = null, kMin = 0.55 } = {}) {
    this.layer = layer; this.doc = layer.ownerDocument;
    this.items = []; this.next = 0; this.live = []; this.pool = [];
    this.W = 0; this.H = 0; this.t = 0;
    this.settings = normalizeSettings(null);
    this.measure = measure || estimateWidth;
    this.kMin = kMin;   // 1217：目录卡片预览（小画面）字号下限更小
    this.stats = { emitted: 0, created: 0, dropped: 0 };   // 测试和排查用
    this.layout();
  }
  setItems(items) { this.items = items.slice().sort((a, b) => a.time - b.time); this.reset(this.t); }
  setSettings(s) {
    const next = normalizeSettings(s), cur = this.settings;
    const changed = JSON.stringify(next.rules) !== JSON.stringify(cur.rules);
    if (changed) {
      this.filters = [];
      for (const {text, regex} of next.rules || []) {
        if (!regex) {
          this.filters.push(value => value.replace(/[\r\n]+/g, ' ').includes(text));
          continue;
        }
        try {
          const re = new RegExp(text, 'us');
          this.filters.push(value => re.test(value));
        } catch { /* A damaged saved rule can still be removed from the list. */ }
      }
    }
    const relayout = changed || next.scale !== cur.scale || next.area !== cur.area || next.speed !== cur.speed || JSON.stringify(next.block) !== JSON.stringify(cur.block);
    this.settings = next;
    if (relayout) { this.layout(); this.reset(this.t); }
  }
  resize(W, H) {
    W = Math.max(0, Math.round(W || 0)); H = Math.max(0, Math.round(H || 0));
    if (W === this.W && H === this.H) return false;
    this.W = W; this.H = H; this.layout(); this.reset(this.t);
    return true;
  }
  layout() {
    const s = this.settings;
    // 字号跟着画面大小走（小窗里 25 号字不至于占半屏，全屏也不至于太小），再乘用户调的倍数
    this.k = clamp(Math.sqrt(Math.max(1, this.W * this.H)) / 800, this.kMin, 1.25) * s.scale;
    this.laneH = Math.max(12, Math.ceil(25 * this.k * 1.3));
    this.nLanes = Math.max(1, Math.floor((this.H * s.area) / this.laneH));
    this.dur = SCROLL_SEC / s.speed;
    this.lanes = { scroll: new Array(this.nLanes).fill(null), top: new Array(this.nLanes).fill(null), bottom: new Array(this.nLanes).fill(null) };
  }
  fontPx(d) { return Math.max(10, Math.round(d.size * this.k)); }
  // 放一条：找一行不会撞车的；没有就丢（force = 用户刚发的那条，挤也要挤上去）。visibleNow = 一出来就整条在画面里（暂停时发也看得见）
  emit(d, start, { force = false, visibleNow = false } = {}) {
    const s = this.settings;
    if (!force && (s.block[d.mode] || (this.live.length >= MAX_LIVE && !d.mine))) return null;
    if (!d.mine && this.filters?.some(match => match(d.text))) return null;
    const px = this.fontPx(d);
    if (d.mode === 'adv') return this.emitAdv(d, start, px);
    const w = this.measure(d.text, px, this.doc) + (d.mine ? 10 : 0) + (d.ai ? 2 : 0);
    let lane = -1, v = 0;
    if (d.mode === 'scroll') {
      v = (this.W + w) / this.dur;
      if (visibleNow) start -= (w + GAP) / v;
      const L = this.lanes.scroll;
      let best = 0, bestRoom = -Infinity;
      for (let i = 0; i < L.length; i++) {
        const r = L[i];
        if (!r || r.dead) { lane = i; break; }
        const tail = this.W - (start - r.start) * r.v + r.w;   // 这一行上一条的尾巴，在新的这条出发那一刻在哪
        const room = this.W - tail;
        // 尾巴已经进了画面，而且新的这条（更长 = 更快）追上它之前它已经出去了
        if (room >= GAP && (v <= r.v || room / (v - r.v) >= tail / r.v)) { lane = i; break; }
        if (room > bestRoom) { bestRoom = room; best = i; }
      }
      if (lane < 0 && force) lane = best;
      // 用户和 AI 自己的弹幕不能被原弹幕挤没（长弹幕要几段都出来）：挑挡路最少的一行，撤下会撞上的原弹幕；每行都有自己的挡着才叠
      if (lane < 0 && d.mine) {
        const hits = L.map(() => []);
        for (const r of this.live) {
          if (r.dead || r.mode !== 'scroll') continue;
          const tail = this.W - (start - r.start) * r.v + r.w, room = this.W - tail;
          if (tail > 0 && !(room >= GAP && (v <= r.v || room / (v - r.v) >= tail / r.v))) hits[r.lane].push(r);
        }
        const rows = hits.map((h, i) => i).filter(i => !hits[i].some(r => r.d.mine)).sort((a, b) => hits[a].length - hits[b].length);
        lane = rows.length ? rows[0] : best;
        for (const r of hits[lane]) if (!r.d.mine) this.drop(r);
      }
    } else {
      const L = this.lanes[d.mode];
      for (let i = 0; i < L.length; i++) { const r = L[i]; if (!r || r.dead || start - r.start >= FIX_SEC) { lane = i; break; } }
      if (lane < 0 && force) lane = 0;
    }
    if (lane < 0) { this.stats.dropped++; return null; }
    let el = this.pool.pop();
    if (!el) { el = this.doc.createElement('div'); this.stats.created++; }
    el.className = 'lb-dm-item' + (d.mode === 'scroll' ? '' : ' is-fixed') + (d.mine ? ' is-mine' : '');
    el.classList.toggle('is-ai', !!d.ai);
    this.paintStyle(el, d);
    el.textContent = d.text;
    el.style.color = colorCss(d.color);
    el.style.fontSize = px + 'px';
    el.style.opacity = '';
    const y = d.mode === 'bottom' ? Math.max(0, this.H - (lane + 1) * this.laneH) : lane * this.laneH;
    const rec = { d, el, mode: d.mode, lane, start, w, v, y, dead: false };
    el.style.transform = d.mode === 'scroll' ? `translate3d(${this.W}px,${y}px,0)` : `translate3d(-50%,${y}px,0)`;
    this.lanes[d.mode][lane] = rec;
    this.live.push(rec);
    this.layer.appendChild(el);
    this.stats.emitted++;
    return rec;
  }
  paintStyle(el, d) {
    if (d.ai) el.setAttribute('data-style', this.settings.aiStyle === 'auto' ? d.style : this.settings.aiStyle);
    else el.removeAttribute('data-style');
  }
  // 高级弹幕：不占行，按 XML 里的位置（画面比例）放，起始透明度，停 d.dur 秒
  emitAdv(d, start, px) {
    let el = this.pool.pop();
    if (!el) { el = this.doc.createElement('div'); this.stats.created++; }
    el.className = 'lb-dm-item is-adv';
    el.textContent = d.text;
    el.style.color = colorCss(d.color);
    el.style.fontSize = px + 'px';
    el.style.opacity = String(d.alpha == null ? 1 : d.alpha);
    const x = Math.round(d.x * this.W), y = Math.round(d.y * this.H);
    el.style.transform = `translate3d(${x}px,${y}px,0)`;
    const rec = { d, el, mode: 'adv', lane: -1, start, w: 0, v: 0, y, dead: false };
    this.live.push(rec);
    this.layer.appendChild(el);
    this.stats.emitted++;
    return rec;
  }
  drop(r) {
    if (r.dead) return;
    r.dead = true;
    r.el.remove();
    if (this.pool.length < POOL_MAX) this.pool.push(r.el);
  }
  // 只改屏幕上这几条的 transform；出了画面 / 到点的收回池子
  place(t) {
    let j = 0;
    for (const r of this.live) {
      if (r.dead) continue;
      if (r.mode === 'scroll') {
        const x = this.W - (t - r.start) * r.v;
        if (x + r.w < 0) { this.drop(r); continue; }
        r.el.style.transform = `translate3d(${x.toFixed(1)}px,${r.y}px,0)`;
      } else if (t - r.start >= holdOf(r.d)) { this.drop(r); continue; }
      this.live[j++] = r;
    }
    this.live.length = j;
  }
  // 播放中的一帧：时间往回跳或一下跳太远（拖进度条、循环回到开头）就按新时间重排，否则只放到点的那几条
  frame(t) {
    if (!(t >= this.t - 0.25 && t <= this.t + 2)) { this.reset(t); return; }
    this.t = Math.max(this.t, t);
    const items = this.items;
    while (this.next < items.length && items[this.next].time <= this.t) {
      const d = items[this.next++];
      if (this.t - d.time <= LATE_SEC) this.emit(d, d.time);
    }
    this.place(this.t);
  }
  clear() {
    for (const r of this.live) this.drop(r);
    this.live = [];
    for (const k of Object.keys(this.lanes)) this.lanes[k].fill(null);
  }
  // 按时间 t 重排：清掉屏幕上的，把「此刻本该还在画面里」的按各自出发时间放回去（拖进度条后画面和从头播到这里一样）
  reset(t) {
    t = Math.max(0, Number(t) || 0);
    this.clear();
    this.t = t;
    const items = this.items;
    let i = lowerBound(items, t - Math.max(this.dur, FIX_SEC, ADV_MAX));
    for (; i < items.length && items[i].time <= t; i++) {
      const d = items[i], age = t - d.time;
      if (d.mode === 'scroll' ? age < this.dur : age < holdOf(d)) this.emit(d, d.time);
    }
    this.next = i;
    this.place(t);
  }
  // 用户刚发的一条：插进时间线（已经播过的位置，不会被指针再放一次），立刻挤上画面
  insertNow(d, t, visibleNow = true) {
    const idx = upperBound(this.items, d.time);
    this.items.splice(idx, 0, d);
    if (idx <= this.next) this.next++;
    const rec = this.emit(d, t, { force: true, visibleNow });
    this.place(this.t);
    return rec;
  }
  removeItem(d) {
    const idx = this.items.indexOf(d);
    if (idx >= 0) { this.items.splice(idx, 1); if (idx < this.next) this.next--; }
    for (const r of this.live) if (r.d === d) this.drop(r);
    this.live = this.live.filter(r => !r.dead);
  }
}

// ── 找到这条视频的归档：item_id bili-<BV>，没有 item_id 就看视频地址 ──
function decodeSafe(s) { try { return decodeURIComponent(String(s || '')); } catch { return String(s || ''); } }
function sourceIdOf(itemId, src) {
  const id = String(itemId || '');
  if (id) { const m = /^bili-(.+)$/.exec(id); return m && SID_RE.test(m[1]) ? m[1] : ''; }
  const info = archiveLayout.extractArchiveRel(src);
  if (!info || info.source !== 'bilibili') return '';
  return SID_RE.test(info.sourceId) ? info.sourceId : '';
}
async function readJson(adapter, p) { try { const v = JSON.parse(await adapter.read(p)); return v && typeof v === 'object' ? v : null; } catch { return null; } }
function splitAnnotation(text) {
  const raw = String(text ?? '').trim();
  const graphemes = typeof Intl.Segmenter === 'function'
    ? Array.from(new Intl.Segmenter(undefined, { granularity: 'grapheme' }).segment(raw), g => g.segment)
    : Array.from(raw);
  if (!graphemes.length) return [];
  const blocked = new Set();
  const offsets = [0];
  for (const g of graphemes) offsets.push(offsets[offsets.length - 1] + g.length);
  const atoms = raw.matchAll(/(?:https?:\/\/|www\.)[^\s，。！？；、]+|[A-Za-z0-9]+(?:[.,_'-][A-Za-z0-9]+)*/giu);
  for (const atom of atoms) {
    const body = atom[0].replace(/[,.!?;]+$/, '');
    const end = atom.index + body.length;
    for (let i = 1; i < offsets.length && offsets[i] < end; i++) if (offsets[i] > atom.index) blocked.add(i);
  }
  const normalize = part => part.join('').replace(/\s+/gu, ' ').trim();
  const parts = [];
  let start = 0;
  while (start < graphemes.length && parts.length < MINE_PARTS_MAX) {
    let end = Math.min(start + MINE_TEXT_MAX, graphemes.length);
    if (end === graphemes.length) { parts.push(normalize(graphemes.slice(start))); break; }
    const lastPart = parts.length === MINE_PARTS_MAX - 1;
    if (lastPart) end--;
    const following = MINE_PARTS_MAX - parts.length - 1;
    const first = lastPart ? start + 1 : Math.max(start + 18,
      graphemes.length - start <= MINE_TEXT_MAX * (following + 1) ? graphemes.length - following * MINE_TEXT_MAX : start);
    const boundaries = [];
    for (let n = end; n >= first; n--) {
      if (!blocked.has(n) && !/^[。！？；，、,.!?;]/u.test(graphemes[n] || '')) boundaries.push(n);
    }
    const enoughTail = boundaries.filter(n => graphemes.length - n >= 8);
    const cuts = enoughTail.length && !lastPart ? enoughTail : boundaries;
    const best = lastPart ? cuts[0] : cuts.find(n => /[。！？；!?;\n\r]/u.test(graphemes[n - 1])) ||
      cuts.find(n => /[，、,\s]/u.test(graphemes[n - 1])) || cuts[0];
    if (!best && blocked.has(end)) {
      // 超过一屏的单个网址或单词整块略去，全文仍在批注里。
      let after = end;
      while (blocked.has(after)) after++;
      let cut = end;
      while (cut > start && blocked.has(cut)) cut--;
      if (cut > start && after - cut <= MINE_TEXT_MAX && !lastPart) {
        parts.push(normalize(graphemes.slice(start, cut)));
        start = cut;
      } else {
        parts.push(normalize(graphemes.slice(start, cut)) + '…');
        start = after;
      }
      continue;
    }
    end = best || end;
    parts.push(normalize(graphemes.slice(start, end)) + (lastPart ? '…' : ''));
    start = end;
    while (/^\s+$/u.test(graphemes[start] || '')) start++;
  }
  return parts.filter(Boolean);
}
// 批注的 key：和 annotate-view.js 的 akey 同一认法（老批注没 id 按 时间 + 原文认），删除墓碑 deleted[] 按它算
function annotKey(a) { return a.id || ('ts:' + (a.ts || '') + '|' + (a.text || '')); }
// notes.json（或批注框发来的 {annotations, deleted}）→ 用户的弹幕：没删的、非空的、带视频时间 video_t（≥0 的数）的批注，按时间排好。
// 不带时间的不播；草稿不算。一律白色滚动、带细框（is-mine）。
function annotationItems(doc, duration) {
  if (!doc || typeof doc !== 'object' || !Array.isArray(doc.annotations)) return [];
  const tomb = new Set(Array.isArray(doc.deleted) ? doc.deleted : []);
  const out = [];
  for (const a of doc.annotations) {
    if (!a || typeof a !== 'object' || typeof a.video_t !== 'number' || !Number.isFinite(a.video_t) || a.video_t < 0) continue;
    const key = annotKey(a);
    if (tomb.has(key)) continue;
    const parts = splitAnnotation(a.text);
    const ai = /^ai(?::|$)/i.test(String(a.by || ''));
    const author = ai ? String(a.author || String(a.by).slice(3) || '') : '';
    const style = ai && a.dm_style !== 'auto' ? aiStyle(a.dm_style, 'blue') : 'blue';
    const tail = parts.length > 1 ? Math.min(2.4, duration / 3) : 0.15;
    const last = Number.isFinite(duration) ? Math.max(0, duration - tail) : Infinity;
    const step = parts.length > 1 ? Math.min(MINE_PART_STEP, last / (parts.length - 1)) : 0;
    const anchor = Math.max(0, Math.min(a.video_t, last - step * (parts.length - 1)));
    for (const [index, text] of parts.entries()) {
      out.push({ time: anchor + step * index, mode: 'scroll', size: 25, color: 0xffffff,
        text, mine: true, ai, author, style, annotId: key, segment: index, segments: parts.length, delay: step * index,
        id: parts.length === 1 ? key : JSON.stringify([key, index]) });
    }
  }
  out.sort((x, y) => x.time - y.time);
  return out;
}
// notes.json：文件不在 = 没有批注；读不懂就当没有（批注框那边会把坏文件另存 .corrupt 并暂停保存，这里只是不播）
async function readNotes(adapter, file) {
  try {
    if (typeof adapter.exists === 'function' && !(await adapter.exists(file))) return { items: [], broken: false };
    const doc = JSON.parse(String(await adapter.read(file)).replace(/^\uFEFF/, ''));
    return { doc, items: annotationItems(doc), broken: !doc || typeof doc !== 'object' || Array.isArray(doc) };
  } catch { return { items: [], broken: true }; }
}

const newAnnotId = () => 'a' + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
const waitMs = ms => new Promise(r => setTimeout(r, ms));

// 与 annotate-view.js 的 persist 共用 app.__lbNotesLocks（按归一化路径串行读改写，消除左栏批注与全屏发弹幕并发交错覆盖）
function withNotesLock(targetApp, file, fn) {
  const map = (targetApp && (targetApp.__lbNotesLocks || (targetApp.__lbNotesLocks = new Map()))) || writeQueues;
  const key = String(file || '').replace(/\\/g, '/').split('/').slice(-3).join('/');   // 来源/编号/notes.json：两种归档布局下都一样（和 annotate-view.js 的同一句要一致）
  const prev = map.get(key) || Promise.resolve();
  const next = prev.catch(() => {}).then(fn);
  const tracked = next.finally(() => { if (map.get(key) === tracked) map.delete(key); });
  map.set(key, tracked);
  return tracked;
}

async function withNotesDiskLock(adapter, file, fn) {
  const base = adapter?.getBasePath?.();
  if (!base) return fn();
  const fs = require('fs').promises;
  const path = require('path');
  const lock = path.join(base, path.dirname(file), '.notes-write.lock');
  const until = Date.now() + 10000;
  let fd;
  while (!fd) {
    try { fd = await fs.open(lock, 'wx'); }
    catch (e) {
      if (e.code !== 'EEXIST' || Date.now() >= until) throw e;
      const info = await fs.readFile(lock, 'utf8').then(raw => JSON.parse(raw)).catch(() => null);
      if (info?.pid && info.pid !== process.pid) {
        try { process.kill(info.pid, 0); }
        catch (err) { if (err.code === 'ESRCH') await fs.unlink(lock).catch(() => {}); }
      }
      await waitMs(50);
    }
  }
  try {
    await fd.writeFile(JSON.stringify({ pid: process.pid, owner: 'Obsidian', heartbeat_ts: Date.now() / 1000 }));
    await fd.close();
    fd = null;
    return await fn();
  } finally {
    if (fd) await fd.close();
    await fs.unlink(lock);
  }
}

// 收藏由后台整份读改写 notes.json：跑的时候把这几篇的锁都占住，别和发弹幕 / 写批注互相盖掉。几把锁在同一拍里排队，不会互等
async function withNotesLocks(targetApp, itemIds, fn) {
  const files = [...new Set((itemIds || []).map(id => { const m = /^([a-z]+)-(.+)$/.exec(String(id)); return m ? `${{ xhs: 'xiaohongshu', bili: 'bilibili' }[m[1]] || m[1]}/${m[2]}/notes.json` : ''; }).filter(Boolean))];
  let release; const hold = new Promise(r => { release = r; });
  const got = files.map(f => new Promise(r => { withNotesLock(targetApp, f, () => { r(); return hold; }); }));
  await Promise.all(got);
  try { return await fn(); } finally { release(); }
}

async function readNotesDisk(adapter, file) {
  let raw = null;
  try {
    if (typeof adapter.exists === 'function' && !(await adapter.exists(file))) return { ok: true, doc: {} };
    raw = await adapter.read(file);
  } catch (err) {
    if (err && (err.code === 'ENOENT' || /not exist|ENOENT/i.test(String(err.message || err)))) return { ok: true, doc: {} };
    return { ok: false, raw: null, err };
  }
  try {
    const doc = JSON.parse(String(raw == null ? '' : raw).replace(/^\uFEFF/, ''));
    if (!doc || typeof doc !== 'object' || Array.isArray(doc)) throw new Error('不是对象');
    if (doc.annotations !== undefined && !Array.isArray(doc.annotations)) throw new Error('annotations 不是数组');
    if (doc.deleted !== undefined && !Array.isArray(doc.deleted)) throw new Error('deleted 不是数组');
    return { ok: true, doc };
  } catch (err) {
    return { ok: false, raw, err };
  }
}

// 全屏发弹幕写入同一份 notes.json：跨模块共用锁 + 读坏重试与 .corrupt 保护，保留 starred / draft / highlights / deleted 等原字段
function appendNoteDanmaku({ adapter, plugin, app: explicitApp = null, notesPath, itemKey, text, videoT }) {
  const body = String(text == null ? '' : text).trim();
  if (!body) return Promise.resolve(null);
  if (!adapter || typeof adapter.write !== 'function' || typeof adapter.read !== 'function') {
    return Promise.reject(new Error('当前环境不支持写入批注文件'));
  }
  const targetApp = explicitApp || (plugin && plugin.app) || null;
  const write = async () => {
    let disk = await readNotesDisk(adapter, notesPath);
    if (!disk.ok) {
      await waitMs(400);
      disk = await readNotesDisk(adapter, notesPath);
    }
    if (!disk.ok) {
      let backedUp = false, bak = notesPath + '.corrupt';
      if (disk.raw != null) {
        try {
          if (typeof adapter.exists === 'function' && await adapter.exists(bak) && (await adapter.read(bak)) !== disk.raw) {
            bak = notesPath + '.corrupt-' + new Date().toISOString().replace(/[:.]/g, '-');
          }
          await adapter.write(bak, String(disk.raw));
          backedUp = true;
        } catch {}
      }
      const bakTip = backedUp ? '原文件已另存 notes.json.corrupt' : '原文件未改动（另存备份未成功）';
      throw new Error(`这篇的批注文件读不了：${bakTip}，修好后再发，免得盖掉原来的批注`);
    }
    const d = disk.doc;
    const mention = String(plugin?.settings?.annotateMention || '').trim();
    const to_fable = !!mention && body.toLowerCase().startsWith('@' + mention.toLowerCase());
    const nickname = String(plugin?.settings?.nickname || '');
    const vt = Math.round(Math.max(0, Number(videoT) || 0) * 1000) / 1000;
    const entry = {
      id: newAnnotId(),
      ts: new Date().toISOString(),
      text: body,
      to_fable,
      author: to_fable ? '' : nickname,
      video_t: vt,
    };
    const tomb = new Set(Array.isArray(d.deleted) ? d.deleted : []);
    const out = (Array.isArray(d.annotations) ? d.annotations.slice() : []).filter(a => a && !tomb.has(annotKey(a)));
    out.push(entry);
    out.sort((x, y) => String(x.ts || '').localeCompare(String(y.ts || '')));
    const doc = { ...d, starred: !!d.starred, annotations: out };
    if (tomb.size) doc.deleted = [...tomb].slice(-500);
    await adapter.write(notesPath, JSON.stringify(doc, null, 2) + '\n');
    try { plugin?.dataWatcher?.pollOnce?.()?.catch?.(() => {}); } catch {}
    return { entry, doc };
  };
  return withNotesLock(targetApp, notesPath, () => plugin?.withNotesDiskLock
    ? plugin.withNotesDiskLock(notesPath, write)
    : write());
}

function ensureStyle(doc) {
  if (!doc?.head) return;
  const existing = doc.getElementById?.(STYLE_ID) || doc.head.querySelector?.('#' + STYLE_ID);
  if (existing) {
    if (existing.textContent !== CSS) existing.textContent = CSS;
    return;
  }
  const st = doc.createElement('style');
  st.id = STYLE_ID;
  st.textContent = CSS;
  doc.head.appendChild(st);
}
// 颜色只用样式集变量；弹幕字本身照 XML 的颜色，黑描边（和 B 站一样）
function parseSrt(raw) {
  const seconds = stamp => {
    const [h, m, s] = stamp.replace(',', '.').split(':').map(Number);
    return h * 3600 + m * 60 + s;
  };
  return raw.trim().split(/\r?\n\s*\r?\n/).flatMap(block => {
    const m = block.match(/([\d:,.]+)\s*-->\s*([\d:,.]+)[^\n]*\n([\s\S]+)/);
    if (!m) return [];
    const time = seconds(m[1]), end = seconds(m[2]);
    return end > time ? [{ time, end, text: m[3].replace(/<[^>]*>/g, '').trim() }] : [];
  }).sort((a, b) => a.time - b.time);
}

const CSS = [
  '.lb-dm-layer:not(.lb-preview) .lb-dm-item:not(.is-mine){pointer-events:auto;cursor:pointer}',
  '.lb-cc{position:absolute;bottom:12%;left:5%;width:90%;text-align:center;white-space:pre-line;pointer-events:none;z-index:6;color:white;font:600 clamp(15px,2vw,34px)/1.4 system-ui;text-shadow:0 1px 3px black,0 0 4px black;-webkit-text-stroke:2px #0009;paint-order:stroke fill}',
  '.lb-cc-raised .lb-cc{bottom:min(32%,116px)}.lb-dm-flash.is-on{bottom:35%;z-index:15}',
  '.lb-dm-layer{position:absolute;inset:0;z-index:3;pointer-events:none;overflow:hidden;contain:strict;font-family:var(--lb-font-body);font-weight:700;line-height:1.25;}',
  '.lb-dm-layer[hidden]{display:none!important;}',
  '.lb-dm-item{position:absolute;left:0;top:0;white-space:pre;will-change:transform;user-select:none;text-shadow:1px 0 1px #000,-1px 0 1px #000,0 1px 1px #000,0 -1px 1px #000;}',
  '.lb-dm-item.is-fixed{left:50%;}',
  '.lb-dm-item.is-mine{box-shadow:0 0 0 1px rgb(255 255 255 / .9);border-radius:3px;padding:0 4px;z-index:1;}',
  '.lb-dm-item.is-ai{box-shadow:0 0 0 1px #a6ddff;background:#13263adb;border-radius:5px;padding:0 6px;}',
  '.lb-dm-item.is-ai[data-style=warm]{background:#ffe4bef0;box-shadow:none;color:#2e211a!important;text-shadow:none;}',
  // 彩虹：字是渐变色（行内 color 是白的，要盖掉），描边换成 drop-shadow，不然黑描边会糊住渐变
  '.lb-dm-item.is-ai[data-style=rainbow]{box-shadow:none;background:linear-gradient(90deg,#ff8fa3,#ffd166,#9bf6a5,#7cd8ff,#d3a4ff,#ff8fa3) 0 0/200% 100%;-webkit-background-clip:text;background-clip:text;color:transparent!important;text-shadow:none;filter:drop-shadow(0 0 1px #000) drop-shadow(0 1px 1px #000);animation:lb-dm-flow 4s linear infinite;}',
  '.lb-dm-item.is-ai[data-style=neon]{box-shadow:none;background:none;color:#d9f8ff!important;text-shadow:1px 0 1px #000,-1px 0 1px #000,0 1px 1px #000,0 -1px 1px #000,0 0 5px #0a84c9,0 0 9px #38d6ff,0 0 18px #b45cff;animation:lb-dm-glow 1.6s ease-in-out infinite alternate;}',
  '.lb-dm-item.is-ai[data-style=bounce]{animation:lb-dm-hop .7s ease-in-out infinite alternate;}',
  '@keyframes lb-dm-flow{to{background-position:-200% 0}}',
  '@keyframes lb-dm-glow{to{filter:brightness(1.35) saturate(1.3)}}',
  '@keyframes lb-dm-hop{to{translate:0 .22em}}',
  '@media (prefers-reduced-motion:reduce){.lb-dm-item.is-ai{animation:none!important}}',
  '.lb-dm-flash{position:absolute;left:12px;bottom:56px;z-index:5;pointer-events:none;padding:2px 10px;border-radius:var(--lb-radius-pill);background:rgb(0 0 0 / .6);color:#fff;font-family:var(--lb-font-body);font-size:var(--lb-fs-small);opacity:0;transition:opacity .2s;}',
  '.is-lb-fullscreen .lb-dm-flash{bottom:68px;left:16px;}',
  '.lb-dm-flash.is-on{opacity:1;}',
  '.lb-dm-panel {--dm-blue:#44c9f4;position:absolute;z-index:14;left:8px;width:min(344px,calc(100% - 16px));box-sizing:border-box;display:flex;flex-direction:column;gap:13px;padding:15px 18px 13px;border:1px solid #ffffff10;border-radius:9px;background:rgb(17 19 24 / .90);backdrop-filter:blur(14px);box-shadow:0 6px 22px #0003;color:#fafafa;font:500 13px/1.45 system-ui,"Microsoft YaHei",sans-serif;max-height:calc(100% - 54px);overflow:auto;overscroll-behavior:contain;scrollbar-width:thin;color-scheme:dark}',
  '.lb-dm-panel[hidden]{display:none!important}',
  '.lb-dm-panel>*{flex-shrink:0}',
  '.lb-dm-row,.lb-dm-heading,.lb-dm-rule,.lb-dm-rule-mode{display:flex;align-items:center;gap:9px}',
  '.lb-dm-heading,.lb-dm-rule-mode{justify-content:space-between}',
  '.lb-dm-heading{font-size:14px;font-weight:600}',
  '.lb-dm-label{flex:0 0 4.25em;white-space:nowrap}',
  '.lb-dm-panel .lb-dm-row input[type=range]{flex:1;min-width:50px;margin:0;height:4px;box-shadow:none;background:linear-gradient(to right,var(--dm-blue) var(--fill),#ffffff45 var(--fill));border:0;border-radius:4px;appearance:none;cursor:pointer}',
  '.lb-dm-panel .lb-dm-row input[type=range]::-webkit-slider-thumb{appearance:none;width:14px;height:14px;background:white;border:none;border-radius:50%}',
  '.lb-dm-val{min-width:3em;font-weight:400;color:#ddd;text-align:right;font-variant-numeric:tabular-nums}',
  '.lb-dm-seg{display:flex;gap:2px;flex:1;background:#ffffff14;border-radius:5px;padding:2px}',
  '.lb-dm-panel button:not(.lb-dm-x){height:25px;min-width:0;flex:1;box-shadow:none;border:0;padding:0 4px;border-radius:4px;font:inherit;color:#dedfe2;cursor:pointer;background:transparent}',
  '.lb-dm-seg.is-many{min-width:0;gap:0}.lb-dm-panel .lb-dm-seg.is-many button{padding:0;font-size:12px;white-space:nowrap}',
  '.lb-dm-panel button:hover{color:white;background:#ffffff1a}',
  '.lb-dm-panel button[aria-pressed=true]{background:#ffffff1c;color:var(--dm-blue)}',
  '.lb-dm-panel button.lb-dm-close{flex:none;font-size:21px;height:22px;line-height:1;color:#ddde}',
  '.lb-dm-panel .lb-dm-rule-mode{border-top:1px solid #ffffff26;padding-top:12px}',
  '.lb-dm-rule-mode .lb-dm-seg{flex:0 0 116px;font-size:12px}',
  '.lb-dm-panel .lb-dm-rule input{flex:1;width:0;min-width:0;background:#ffffff12;border:1px solid #ffffff29;color:white;box-shadow:none;border-radius:5px;font:inherit;height:31px;padding:0 9px}',
  '.lb-dm-panel .lb-dm-rule input::placeholder{color:#ffffff97}',
  '.lb-dm-panel .lb-dm-rule input:focus{border-color:var(--dm-blue)}',
  '.lb-dm-panel button.lb-dm-add{flex:0 0 54px;color:#091721;height:30px;background:var(--dm-blue);font-weight:600}',
  '.lb-dm-rules{display:flex;gap:7px;flex-wrap:wrap}',
  '.lb-dm-rules:empty{display:none}',
  '.lb-dm-chip{display:inline-flex;align-items:center;max-width:100%;gap:5px;padding:3px 5px 3px 9px;border-radius:4px;background:#ffffff1c;font-size:12px}',
  '.lb-dm-chip span{overflow-wrap:anywhere}',
  '.lb-dm-chip button.lb-dm-x{background:transparent;box-shadow:none;border:none;color:#fff9;padding:0;width:16px;height:17px;font-size:16px}',
  '.lb-dm-chip button.lb-dm-x:hover{color:white}',
  '.lb-dm-count{color:#ffffffac;font-size:12px;line-height:1.4;margin:0!important}',
  '.lb-dm-item.is-adv{line-height:1.15}',
  '.xhs-note .lb-media-tools button.lb-dm-icobtn,.lb-player-tools button.lb-dm-icobtn{display:inline-flex;align-items:center;justify-content:center;width:37px;min-width:0;padding:0 6px!important;color:white;line-height:1}',
  '.lb-dm-ico,.lb-dm-ico svg{display:block;width:24px;height:24px;flex:none}',
  '.lb-dm-icobtn .lb-dm-ico{color:#fff}',
  '.lb-dm-toggle[aria-pressed=true] .dm-minus,.lb-dm-toggle[aria-pressed=false] .dm-check{display:none}',
  '.lb-dm-other{border-top:1px solid #fff3;padding-top:10px}',
  '.lb-dm-other summary{display:flex;justify-content:space-between;align-items:center;cursor:pointer;list-style:none}',
  '.lb-dm-other summary::after{content:"";width:6px;height:6px;border:solid #ddd;border-width:0 1.5px 1.5px 0;transform:rotate(45deg);margin-right:5px}',
  '.lb-dm-other[open] summary::after{transform:rotate(225deg)}',
  '.lb-dm-panel button.lb-cc-toggle{display:flex;align-items:center;justify-content:space-between;width:100%;padding:0;margin-top:9px;color:white;background:none}',
  '.lb-dm-panel button.lb-cc-toggle::after{content:"";width:30px;height:17px;border-radius:10px;background:radial-gradient(circle at 8.5px center,#fff 6px,transparent 6.5px) #ffffff45}',
  '.lb-dm-panel button.lb-cc-toggle[aria-checked=true]::after{background:radial-gradient(circle at 21.5px center,#fff 6px,transparent 6.5px) var(--dm-blue)}',
  '.lb-player-stage .lb-dm-panel,.is-lb-fullscreen .lb-dm-panel{left:auto!important;right:16px!important;top:auto!important;bottom:84px!important;max-height:calc(100% - 96px)}',
  // 1219：全屏底部感应发弹幕框（非全屏隐藏，不与笔记左栏批注框重复；全屏下移或按 Enter 浮出）
  '.lb-dm-fsbox{display:none!important;}',
  '.is-lb-fullscreen .lb-dm-fsbox{display:inline-flex!important;align-items:center;flex:1 1 200px;min-width:130px;max-width:460px;height:32px;margin:0 4px 0 2px;padding:0 3px 0 12px;box-sizing:border-box;border-radius:var(--lb-radius-pill,999px);background:rgb(255 255 255 / .13);border:1px solid rgb(255 255 255 / .18);order:3;transition:background-color .15s,border-color .15s;}',
  '.is-lb-fullscreen .lb-dm-fsbox:focus-within{background:rgb(255 255 255 / .2);border-color:rgb(255 255 255 / .45);}',
  '.is-lb-fullscreen .lb-dm-fsfield{flex:1 1 auto;min-width:72px;height:28px;padding:0 6px 0 0;border:0!important;outline:none!important;box-shadow:none!important;background:transparent!important;color:#fff!important;font:var(--lb-fs-body,13px)/1.2 var(--lb-font-body,sans-serif);}',
  '.is-lb-fullscreen .lb-dm-fsfield::placeholder{color:rgb(255 255 255 / .62);}',
  '.is-lb-fullscreen .lb-dm-fsbtn{flex:0 0 auto;height:26px!important;padding:0 12px!important;border:0!important;border-radius:var(--lb-radius-pill,999px)!important;background:rgb(255 255 255 / .22)!important;color:#fff!important;font:600 var(--lb-fs-small,12px)/1 var(--lb-font-body,sans-serif)!important;cursor:pointer;transition:background-color .15s;}',
  '.is-lb-fullscreen .lb-dm-fsbtn:hover{background:rgb(255 255 255 / .34)!important;}',
  '.is-lb-fullscreen .lb-dm-fsbtn[hidden]{display:none!important;}',
  '.is-lb-fullscreen .lb-dm-fsretry{margin-right:4px;background:rgb(255 180 70 / .35)!important;}',
  '.is-lb-fullscreen .lb-dm-fsbtn:disabled{opacity:.5;cursor:default;}',
  '.is-lb-fullscreen .lb-dm-toggle{order:1;}',
  '.is-lb-fullscreen .lb-dm-menu{order:2;}',
  '@media (max-width: 720px){.is-lb-fullscreen .lb-dm-fsbox{flex:1 1 100%;max-width:none;order:-1;margin:0 0 4px 0;}}',
  '@media print{.lb-dm-layer,.lb-dm-panel,.lb-dm-flash,.lb-dm-fsbox{display:none!important;}}',
].join('\n');

// 用 canvas 量字宽（不碰布局）；量不了就按字数估
function makeMeasure(doc, layer) {
  let ctx = null, family = null;
  try { const c = doc.createElement('canvas'); ctx = c && typeof c.getContext === 'function' ? c.getContext('2d') : null; } catch { ctx = null; }
  if (!ctx || typeof ctx.measureText !== 'function') return estimateWidth;
  return (text, px) => {
    if (family === null) {
      family = 'sans-serif';
      try { const win = doc.defaultView; const f = win && typeof win.getComputedStyle === 'function' ? win.getComputedStyle(layer).fontFamily : ''; if (f) family = f; } catch {}
    }
    ctx.font = `700 ${px}px ${family}`;
    const w = ctx.measureText(String(text)).width;
    return Number.isFinite(w) && w > 0 ? Math.ceil(w) + 2 : estimateWidth(text, px);
  };
}

// 1104：B 站那样的图标按钮——画出来的是 .lb-dm-ico（CSS），字（「弹幕」「弹幕设置」）留给读屏，不显示
function icoBtn(doc, cls, label) {
  const b = doc.createElement('button');
  b.type = 'button'; b.className = cls + ' lb-dm-icobtn'; b.setAttribute('aria-label', label);
  const ico = doc.createElement('span'); ico.className = 'lb-dm-ico'; ico.setAttribute('aria-hidden', 'true'); b.appendChild(ico);
  // Both HUDs use the same 28 × 28 TV and status mark.
  const badge = cls === 'lb-dm-toggle'
    ? '<path class="dm-check" d="m16.6 21.6 2.9 2.8 6.2-6.2" stroke-width="2.2"/><g class="dm-minus"><circle cx="21" cy="21" r="4.9"/><path d="M18.6 21h4.8" stroke-width="1.8"/></g>'
    : '<path d="m21 16 4.2 2.5v5L21 26l-4.2-2.5v-5z"/><circle cx="21" cy="21" r="1.65"/>';
  ico.innerHTML = '<svg viewBox="0 0 28 28" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m8 2 2.2 3.2m7-3.2L15 5.2M13.3 22H7.5Q2 22 2 16.6v-6Q2 5.2 7.5 5.2h10.4q5.5 0 5.5 5.4v3.2"/><text x="12.6" y="17.5" text-anchor="middle" stroke="none" fill="currentColor" font-size="12" font-weight="700" font-family="Microsoft YaHei,sans-serif">弹</text>' + badge + '</svg>';
  const t = doc.createElement('span'); t.className = 'lb-visually-hidden'; t.textContent = label; b.appendChild(t);
  return b;
}
function btn(doc, cls, text) {
  const b = doc.createElement('button');
  b.type = 'button'; b.className = cls; b.textContent = text;
  return b;
}
function div(doc, cls, text) {
  const d = doc.createElement('div');
  if (cls) d.className = cls;
  if (text != null) d.textContent = text;
  return d;
}

// ── 挂到一条视频上。不是 B 站来源 / 找不到归档：返回 null，什么都不加 ──
// 1217 作者「预览时的弹幕现在是整屏，而且字体太大」：preview=true（目录卡片悬停预览）——固定半屏、不出底部弹幕（压时长），
// 字号按画面缩、下限 ≈11px、不乘用户的字号倍数；开关 / 透明度 / 速度 / 屏蔽滚动顶部照旧跟设置走
const PREVIEW_K_MIN = 0.46;
function previewSettings(s) { return { ...s, area: 0.5, scale: 1, block: { ...s.block, bottom: true } }; }
async function attach({ plugin, media, video, note = null, bar = null, itemId = '', notice = null, preview = false } = {}) {
  if (!plugin || !media || !video) return null;
  const srcOf = () => video.currentSrc || (typeof video.getAttribute === 'function' && video.getAttribute('src')) || video.src || '';
  const sid = sourceIdOf(itemId, srcOf());
  if (!sid) return null;
  const adapter = plugin.app && plugin.app.vault && plugin.app.vault.adapter;
  if (!adapter || typeof adapter.read !== 'function') return null;
  // 若已挂着同一条视频的弹幕控制器则直接复用；否则登记本次异步挂载令牌，防止快速切集时迟到的旧请求误接管/误拆新控制器
  if (media.__lbDanmaku && media.__lbDanmaku.sid === sid) return media.__lbDanmaku;
  const attachToken = Symbol('lb-dm-attach');
  media.__lbDanmakuPending = attachToken;
  const archivePath = sub => (typeof plugin.archivePath === 'function'
    ? plugin.archivePath(sub)
    : (typeof plugin.lbPath === 'function'
      ? plugin.lbPath(archiveLayout.archivePath(plugin.archiveDir, sub))
      : archiveLayout.archivePath(plugin.archiveDir, sub)));
  const base = archivePath(`bilibili/${sid}`);
  const meta = await readJson(adapter, base + '/meta.json');
  if (!meta || (meta.source && meta.source !== 'bilibili')) return null;
  const say = (msg, kind) => {
    try { if (typeof plugin.notify === 'function') { plugin.notify(msg, { kind }); return; } } catch {}
    try { if (typeof notice === 'function') notice(msg); } catch {}
  };

  // 原弹幕：当前版本 manifest 里 role=danmaku、download_status=ok 的那个文件
  let cues = [], ccError = '';
  let orig = [], origState = 'none', origError = '';
  const ver = Number(meta.current_version) || 0;
  if (ver > 0) {
    const vdir = `raw/v${String(ver).padStart(4, '0')}`;
    const manifest = await readJson(adapter, `${base}/${vdir}/manifest.json`);
    if (!preview) {
      const tracks = (manifest?.media || []).filter(m => m?.role === 'subtitle' && m.download_status === 'ok' && m.file && !m.file.includes('..'));
      const track = tracks.find(m => /^zh/i.test(m.lang)) || tracks[0];
      if (track) {
        try { cues = parseSrt(await adapter.read(base + '/' + track.file)); }
        catch (e) { ccError = '字幕读取失败：' + e.message; }
        if (!cues.length && !ccError) ccError = '字幕文件没有可播放的时间轴';
      }
    }
    const entry = manifest && Array.isArray(manifest.media) ? manifest.media.find(m => m && m.role === 'danmaku' && m.download_status === 'ok' && typeof m.file === 'string') : null;
    if (entry && !/(^|\/)\.\.(\/|$)/.test(entry.file)) {
      const file = `${base}/${entry.file}`, key = file + '#' + (entry.sha256 || entry.bytes || '');
      try {
        if (xmlCache.has(key)) { orig = xmlCache.get(key); xmlCache.delete(key); xmlCache.set(key, orig); }
        else {
          orig = parseXml(await adapter.read(file));
          xmlCache.set(key, orig);
          while (xmlCache.size > 12) xmlCache.delete(xmlCache.keys().next().value);
        }
        origState = 'ok';
      } catch (e) { origState = 'failed'; origError = (e && e.message) || String(e); console.error('[lb] 原弹幕没读出来', e); }
    }
  }
  // 用户的弹幕 = 这篇 notes.json 里带 video_t 的批注（批注框写；这里只读）
  const notesPath = `${base}/${NOTES_FILE}`;
  const itemKey = String(meta.item_id || ('bili-' + sid));
  const notesDoc = await readNotes(adapter, notesPath);
  if (notesDoc.broken) console.error('[lb] ' + notesPath + ' 读不懂，先不播批注弹幕');
  const mine = annotationItems(notesDoc.doc, video.duration);
  if (media.isConnected === false || video.isConnected === false) return null;   // 读的工夫里这篇被重画了
  if (media.__lbDanmakuPending !== attachToken) return null;                     // 读盘期间已切到下一集或被显式卸载：直接放弃，绝不碰当前控制器
  if (media.__lbDanmaku) return media.__lbDanmaku.sid === sid ? media.__lbDanmaku : null;

  const doc = media.ownerDocument;
  const win = (doc && doc.defaultView) || (typeof window !== 'undefined' ? window : null);
  const rafFn = win && typeof win.requestAnimationFrame === 'function' ? f => win.requestAnimationFrame(f) : f => setTimeout(() => f(Date.now()), 16);
  const cafFn = win && typeof win.cancelAnimationFrame === 'function' ? id => win.cancelAnimationFrame(id) : id => clearTimeout(id);
  const nowMs = () => (typeof performance !== 'undefined' && performance && typeof performance.now === 'function' ? performance.now() : Date.now());
  ensureStyle(doc);

  // 画面上的层：挂在视频那一格（.lb-slide）里，全屏的是整块 .lb-media，所以全屏照样在
  const slide = (typeof video.closest === 'function' && video.closest('.lb-slide')) || video.parentElement || media;
  const layer = div(doc, 'lb-dm-layer'); layer.setAttribute('aria-hidden', 'true');
  if (preview) layer.classList.add('lb-preview');
  slide.appendChild(layer);
  const flash = div(doc, 'lb-dm-flash'); slide.appendChild(flash);
  const engine = new Engine(layer, { measure: makeMeasure(doc, layer), kMin: preview ? PREVIEW_K_MIN : 0.55 });
  // 1217（GPT 全天审 #6）：预览只占上半屏——高级弹幕（mode 7）按自己的坐标放，会落到下半屏，预览里不放
  engine.setItems((preview ? orig.filter(d => d && d.mode !== 'adv') : orig).concat(mine));

  // 工具行：全屏发弹幕框（非全屏隐藏；插在前面，保持末尾两项仍是「弹幕」「弹幕设置」）+「弹幕」开关 +「弹幕设置」
  let fsBox = null, fsField = null, fsBtn = null, fsRetryBtn = null, fsVtStamp = null, fsComposing = false, fsInFlight = 0;
  const failedDrafts = []; // M7：发送失败时输入框若已在敲下一条，失败原文与原时间戳暂存在此，绝不静默丢失
  if (bar && !preview) {
    fsBox = div(doc, 'lb-dm-fsbox');
    fsField = doc.createElement('input');
    fsField.type = 'text';
    fsField.className = 'lb-dm-fsfield';
    fsField.placeholder = '发弹幕…';
    fsField.autocomplete = 'off';
    fsField.setAttribute('aria-label', '发弹幕');
    fsRetryBtn = btn(doc, 'lb-dm-fsbtn lb-dm-fsretry', '重发');
    fsRetryBtn.hidden = true;
    fsBtn = btn(doc, 'lb-dm-fsbtn', '发送');
    fsBox.appendChild(fsField);
    fsBox.appendChild(fsRetryBtn);
    fsBox.appendChild(fsBtn);
    bar.appendChild(fsBox);
  }
  const toggleBtn = icoBtn(doc, 'lb-dm-toggle', '弹幕');
  const menuBtn = icoBtn(doc, 'lb-dm-menu', '弹幕设置');


  let ccBtn, caption;
  const paintCC = () => {
    if (!caption) return;
    const t = video.currentTime, cue = cues[upperBound(cues, t) - 1];
    const line = !caption.hidden && cue && t < cue.end ? cue.text : '';
    if (caption.textContent !== line) caption.textContent = line;
  };
  if (bar && !preview && cues.length) {
    caption = div(doc, 'lb-cc');
    slide.appendChild(caption);
    video.addEventListener('timeupdate', paintCC);
    video.addEventListener('seeking', paintCC);
  }

  if (bar) { bar.appendChild(toggleBtn); bar.appendChild(menuBtn); }
  // 设置弹层（挂在 .lb-media 里：全屏里打开也看得见）
  const panel = div(doc, 'lb-dm-panel'); panel.hidden = true;
  panel.setAttribute('role', 'dialog'); panel.setAttribute('aria-label', '弹幕设置');
  const heading = div(doc, 'lb-dm-heading', '弹幕设置');
  const closeBtn = btn(doc, 'lb-dm-close', '×'); closeBtn.setAttribute('aria-label', '收起');
  heading.appendChild(closeBtn); panel.appendChild(heading);
  const row = (label) => { const r = div(doc, 'lb-dm-row'); r.appendChild(div(doc, 'lb-dm-label', label)); panel.appendChild(r); return r; };
  const range = (label, min, max, step, key, toVal, fromVal) => {
    const r = row(label);
    const input = doc.createElement('input'); input.type = 'range'; input.min = String(min); input.max = String(max); input.step = String(step);
    input.setAttribute('aria-label', label);
    const val = div(doc, 'lb-dm-val');
    r.appendChild(input); r.appendChild(val);
    input.addEventListener('input', () => { setSetting({ [key]: fromVal(input.value) }, false); });
    input.addEventListener('change', () => { setSetting({ [key]: fromVal(input.value) }, true); });
    return { sync: s => { input.value = String(toVal(s[key])); input.style?.setProperty?.('--fill', (Number(input.value)-min)/(max-min)*100 + '%'); val.textContent = Math.round(s[key] * 100) + '%'; }, input };
  };
  const seg = (label, list, key) => {
    const r = row(label), box = div(doc, 'lb-dm-seg' + (list.length > 4 ? ' is-many' : '')); r.appendChild(box);
    const bs = list.map(([v, text]) => { const b = btn(doc, 'lb-dm-opt', text); b.addEventListener('click', () => setSetting({ [key]: v }, true)); box.appendChild(b); return [v, b]; });
    return { sync: s => { for (const [v, b] of bs) b.setAttribute('aria-pressed', String(s[key] === v)); }, buttons: bs };
  };
  const blockRow = row('类型屏蔽'), blockBox = div(doc, 'lb-dm-seg'); blockRow.appendChild(blockBox);
  const blockBtns = BLOCKS.map(([k, text]) => {
    const b = btn(doc, 'lb-dm-opt', text);
    b.addEventListener('click', () => { const cur = settingsOf(plugin); setSetting({ block: { ...cur.block, [k]: !cur.block[k] } }, true); });
    blockBox.appendChild(b); return [k, b];
  });
  const ctlArea = seg('显示区域', AREAS, 'area');
  const ctlOpacity = range('不透明度', 10, 100, 5, 'opacity', v => Math.round(v * 100), x => Number(x) / 100);
  const ctlScale = range('弹幕字号', 50, 200, 10, 'scale', v => Math.round(v * 100), x => Number(x) / 100);
  const ctlSpeed = seg('弹幕速度', SPEEDS, 'speed');
  const ctlAi = seg('AI 弹幕', AI_STYLES, 'aiStyle');
  const editor = div(doc, 'lb-dm-rule');
  const modeRow = div(doc, 'lb-dm-rule-mode');
  modeRow.appendChild(div(doc, '', '全局屏蔽词'));
  panel.appendChild(modeRow);
  panel.appendChild(editor);
  const keyword = doc.createElement('input');
  keyword.placeholder = '输入屏蔽词';
  const regex = btn(doc, 'lb-dm-regex', '正则');
  const add = btn(doc, 'lb-dm-add', '添加');
  const plain = btn(doc, 'lb-dm-plain', '关键词');
  const types = div(doc, 'lb-dm-seg');
  types.appendChild(plain); types.appendChild(regex); modeRow.appendChild(types);
  editor.appendChild(keyword); editor.appendChild(add);
  const rulesBox = div(doc, 'lb-dm-rules');
  panel.appendChild(rulesBox);
  const setRegex = on => {
    regex.setAttribute('aria-pressed', String(on));
    plain.setAttribute('aria-pressed', String(!on));
    keyword.placeholder = on ? '输入正则表达式' : '输入关键词';
  };
  setRegex(false);
  plain.addEventListener('click', () => setRegex(false));
  regex.addEventListener('click', () => setRegex(true));
  const addRule = async () => {
    const text = keyword.value.trim(), pattern = regex.getAttribute('aria-pressed') === 'true';
    if (!text) return;
    if (pattern) {
      try { new RegExp(text, 'us'); }
      catch { say('正则表达式有误，请检查后再添加', 'warn'); return; }
    }
    const rules = settingsOf(plugin).rules || [];
    if (rules.some(r => r.text === text && r.regex === pattern)) return showFlash('已在屏蔽列表');
    if (await setSetting({ rules: [...rules, { text, regex: pattern }] }, true)) keyword.value = '';
  };
  add.addEventListener('click', addRule);
  keyword.addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); addRule(); }
  });
  if (!preview) layer.addEventListener('click', e => {
    const item = e.target.closest('.lb-dm-item:not(.is-mine)');
    if (!item) return;
    e.stopPropagation();
    openPanel();
    keyword.value = item.textContent.replace(/[\r\n]+/g, ' ');
    setRegex(false);
    keyword.scrollIntoView?.({block:'nearest'});
    keyword.focus();
    keyword.select();
  });
  let lastRules;
  function renderRules(rules = []) {
    const key = JSON.stringify(rules);
    if (lastRules === key) return;
    lastRules = key;
    rulesBox.textContent = '';
    for (const rule of rules) {
      const line = div(doc, 'lb-dm-chip'), label = doc.createElement('span');
      label.textContent = (rule.regex ? '正则 · ' : '') + rule.text;
      const remove = btn(doc, 'lb-dm-x', '×');
      remove.setAttribute('aria-label', '移除 ' + rule.text);
      remove.addEventListener('click', () => setSetting({ rules: rules.filter(r => r !== rule) }, true));
      line.appendChild(label); line.appendChild(remove); rulesBox.appendChild(line);
    }
  }
  const count = doc.createElement('p'); count.className = 'lb-dm-count'; panel.appendChild(count);
  if (caption || ccError) {
    const other = doc.createElement('details'); other.className = 'lb-dm-other';
    const summary = doc.createElement('summary'); summary.textContent = '其他设置';
    other.appendChild(summary);
    if (caption) {
      ccBtn = btn(doc, 'lb-cc-toggle', 'CC 字幕');
      ccBtn.setAttribute('role', 'switch');
      ccBtn.addEventListener('click', () => setSetting({ cc: caption.hidden }, true));
      other.appendChild(ccBtn);
    } else other.appendChild(div(doc,'lb-dm-count',ccError));
    panel.appendChild(other);
  }
  media.appendChild(panel);


  let raf = 0, lastVt = -1, baseVt = 0, baseNow = 0, flashTimer = null, destroyed = false, ro = null;
  const alive = () => !destroyed && media.isConnected !== false && video.isConnected !== false;
  const curTime = () => Math.max(0, Number(video.currentTime) || 0);
  const stopLoop = () => { if (raf) { cafFn(raf); raf = 0; } };
  const loop = (now) => {
    raf = 0;
    if (!alive()) { ctl.destroy(); return; }
    if (!settingsOf(plugin).on || video.paused || video.ended) return;
    now = typeof now === 'number' ? now : nowMs();
    const vt = curTime();
    // currentTime 不是每一帧都变：两次变化之间按倍速往前推（最多推 0.25 秒），画面走得匀
    if (vt !== lastVt) { lastVt = vt; baseVt = vt; baseNow = now; }
    let t = baseVt + Math.min(0.25, Math.max(0, now - baseNow) / 1000 * (Number(video.playbackRate) || 1));
    if (t < engine.t && t > engine.t - 0.2) t = engine.t;   // 别往回抖
    engine.frame(t);
    raf = rafFn(loop);
  };
  const startLoop = () => { if (!raf && alive() && settingsOf(plugin).on && !video.paused) { lastVt = -1; raf = rafFn(loop); } };
  const syncTo = () => { if (settingsOf(plugin).on) { engine.reset(curTime()); lastVt = -1; } };
  const measureLayer = () => {
    // 层是 inset:0 铺满视频那一格的，量那一格就是量层
    if (typeof slide.getBoundingClientRect !== 'function') return;
    const r = slide.getBoundingClientRect();
    if (r && r.width > 0 && r.height > 0) { engine.t = curTime(); engine.resize(r.width, r.height); }
  };

  const showFlash = (text) => {
    flash.textContent = text; flash.classList.add('is-on');
    clearTimeout(flashTimer); flashTimer = setTimeout(() => flash.classList.remove('is-on'), 1400);
  };
  const updateCount = () => {
    const nMine = new Set(engine.items.filter(d => d.mine && !d.ai).map(d => d.annotId || d.id)).size;
    const nAI = new Set(engine.items.filter(d => d.ai).map(d => d.annotId)).size;
    const head = origState === 'ok' ? `原弹幕 ${orig.length} 条` : origState === 'failed' ? `原弹幕没读出来（${origError}）` : '这条视频没存下原弹幕';
    count.textContent = `${head} · 我的 ${nMine} 条${nAI ? ` · AI ${nAI} 条` : ''}` + (notesDoc.broken ? `（${NOTES_FILE} 读不懂，先没播）` : '');
  };

  const placePanel = () => {
    if (!bar || typeof media.getBoundingClientRect !== 'function' || typeof bar.getBoundingClientRect !== 'function') return;
    const mr = media.getBoundingClientRect(), br = bar.getBoundingClientRect();
    if (!(mr.height > 0)) return;
    // 工具行在画面下面（平常）→ 弹层往上开；钉住时工具行浮在画面左上 → 往下开
    if (br.top - mr.top > mr.height / 2) { panel.style.top = ''; panel.style.bottom = Math.max(0, mr.bottom - br.top + 6) + 'px'; }
    else { panel.style.bottom = ''; panel.style.top = Math.max(0, br.bottom - mr.top + 6) + 'px'; }
  };
  const onDocDown = (e) => {
    const t = e && e.target;
    if (panel.hidden || !t || panel.contains(t) || menuBtn.contains(t) || e.composedPath?.()[0]?.closest?.('#btn-dm-cfg')) return;
    closePanel();
  };
  const openPanel = () => { applySettings(); placePanel(); panel.hidden = false; menuBtn.setAttribute('aria-expanded', 'true'); doc.addEventListener('pointerdown', onDocDown, true); };
  const closePanel = () => {
    if (panel.hidden) return;
    panel.hidden = true;
    menuBtn.setAttribute('aria-expanded', 'false');
    doc.removeEventListener('pointerdown', onDocDown, true);
    media.__lbFsScheduleHide?.(1500);
  };

  function applySettings() {
    if (!alive()) { ctl.destroy(); return; }
    const s = settingsOf(plugin);
    renderRules(s.rules);
    if (caption) {
      caption.hidden = s.cc === false;
      ccBtn.setAttribute('aria-checked', String(!caption.hidden));
      paintCC();
    }
    layer.style.opacity = String(s.opacity);
    layer.hidden = !s.on;
    media.classList.toggle('lb-dm-off', !s.on);
    toggleBtn.setAttribute('aria-pressed', String(s.on));
    toggleBtn.setAttribute('aria-label', s.on ? '弹幕：开（点一下关；也可按 D）' : '弹幕：关（点一下开；也可按 D）');   // 不用 title：LWA 界面不出气泡（no-tooltip.js）

    const wasOn = ctl.on;
    ctl.on = s.on;
    engine.setSettings(preview ? previewSettings(s) : s);
    if (s.on) { if (!wasOn) syncTo(); startLoop(); }
    else { stopLoop(); engine.clear(); }
    ctlOpacity.sync(s); ctlScale.sync(s); ctlArea.sync(s); ctlSpeed.sync(s); ctlAi.sync(s);
    for (const r of engine.live) if (r.d.ai) engine.paintStyle(r.el, r.d);   // 正飘着的也当场换
    for (const [k, b] of blockBtns) b.setAttribute('aria-pressed', String(s.block[k]));
    updateCount();
  }
  // 改设置：内存里先改、所有视频一起换；save=true 时存盘，没存上拨回原来的样子并说原因
  async function setSetting(patch, save) {
    const s = plugin.settings || (plugin.settings = {});
    const prev = settingsOf(plugin);
    const next = normalizeSettings({ ...prev, ...patch, block: { ...prev.block, ...(patch.block || {}) } });
    s.media = { ...(s.media || {}), danmaku: next };
    broadcast();
    if (!save) return true;
    try {
      if (typeof plugin.markSettingDirty === 'function') plugin.markSettingDirty('media');
      if (typeof plugin.saveSettings === 'function') await plugin.saveSettings();
      return true;
    } catch (e) {
      const cur = plugin.settings || s;
      cur.media = { ...(cur.media || {}), danmaku: prev };
      broadcast();
      say('没保存上，开关已拨回原来的位置：' + ((e && e.message) || e), 'error');
      return false;
    }
  }
  const toggle = async (fromKey) => {
    const on = !settingsOf(plugin).on;
    const p = setSetting({ on }, true);
    if (fromKey) showFlash(on ? '弹幕：开（再按 D 关）' : '弹幕：关（再按 D 开）');
    return p;
  };

  // 批注变了（批注框存完发 link-brain:annotations，或全屏发弹幕写完，或重开时重读）：按 key 对一遍——没变的不动，删掉 / 改过的撤下，
  // 新写的（这一端刚记的、时间就在眼前，或本端刚点发送的）立刻挤上画面，其余排进时间线等播到那里
  const justSentIds = new Set();
  function setMine(next) {
    const cur = new Map(engine.items.filter(d => d.mine).map(d => [d.id, d]));
    const now = curTime(), on = settingsOf(plugin).on;
    const fresh = [];
    const forcedIds = new Set(justSentIds);
    for (const d of next) {
      const forced = forcedIds.has(d.annotId || d.id);
      if (forced) justSentIds.delete(d.annotId || d.id);
      const old = cur.get(d.id);
      if (old && old.text === d.text && old.time === d.time && old.author === d.author && old.ai === d.ai && old.style === d.style) { cur.delete(d.id); continue; }
      if (old) { engine.removeItem(old); cur.delete(d.id); }
      else if (on && (forced || (d.segment ?? 0) === 0 && Math.abs(d.time - now) <= 3)) { fresh.push(d); continue; }
      const idx = upperBound(engine.items, d.time); engine.items.splice(idx, 0, d); if (idx <= engine.next) engine.next++;
      // 改了字的那条如果此刻本该在画面上：按原出发时间放回去
      if (on && old && d.time <= engine.t && engine.t - d.time < engine.dur) engine.emit(d, d.time);
    }
    for (const old of cur.values()) engine.removeItem(old);
    if (fresh.length && Math.abs(engine.t - now) > 0.25) engine.reset(now);
    for (const d of fresh) {
      if (d.delay > 0) {
        const remaining = Number.isFinite(video.duration) ? Math.max(0, video.duration - now - .05) : Infinity;
        engine.insertNow(d, now + Math.min(d.delay, remaining * d.segment / (d.segments - 1)), false);
      } else {
        engine.insertNow(d, now);
      }
    }
    if (on && video.paused) engine.place(engine.t);
    updateCount();
  }
  const ws = plugin.app && plugin.app.workspace;
  let wsRef = null;
  if (ws && typeof ws.on === 'function') {
    wsRef = ws.on(ANNOT_EVENT, (id, data) => {
      if (String(id || '') !== itemKey || !alive()) return;
      try { notesDoc.doc = data; setMine(annotationItems(data, video.duration)); } catch (e) { console.error('[lb] 批注弹幕没换上', e); }
    });
  }

  async function send(rawText, vtOverride = null) {
    const body = String(rawText == null ? '' : rawText).trim();
    if (!body) return null;
    const vt = vtOverride != null && Number.isFinite(Number(vtOverride)) ? Number(vtOverride) : curTime();
    const res = await appendNoteDanmaku({ adapter, plugin, notesPath, itemKey, text: body, videoT: vt });
    if (!res || !alive()) return res;
    notesDoc.broken = false;
    justSentIds.add(res.entry.id);
    const payload = { annotations: res.doc.annotations, deleted: Array.isArray(res.doc.deleted) ? res.doc.deleted : [] };
    if (ws && typeof ws.trigger === 'function') {
      try { ws.trigger(ANNOT_EVENT, itemKey, payload); } catch (e) { console.error('[lb] 弹幕事件广播出错', e); }
    }
    if (justSentIds.has(res.entry.id)) { notesDoc.doc = payload; setMine(annotationItems(payload, video.duration)); }
    showFlash(settingsOf(plugin).on ? '已发送弹幕' : '已发送弹幕（当前隐藏，按 D 显示）');
    return res.entry;
  }

  function syncRetryUi() {
    if (!fsRetryBtn) return;
    fsRetryBtn.hidden = failedDrafts.length === 0;
    if (failedDrafts.length > 0) fsRetryBtn.textContent = failedDrafts.length > 1 ? `重发(${failedDrafts.length})` : '重发';
  }

  function popFailedToField() {
    if (!fsField || !failedDrafts.length || String(fsField.value || '').trim()) return false;
    const item = failedDrafts.shift();
    syncRetryUi();
    fsField.value = item.raw;
    fsVtStamp = item.vt;
    return true;
  }

  async function retryFailed() {
    if (!failedDrafts.length) return null;
    if (!String(fsField?.value || '').trim()) {
      popFailedToField();
      return submitFs();
    }
    const batch = failedDrafts.splice(0, failedDrafts.length);
    syncRetryUi();
    fsInFlight++;
    if (fsRetryBtn) fsRetryBtn.disabled = true;
    try {
      for (let i = 0; i < batch.length; i++) {
        try {
          await send(batch[i].body, batch[i].vt);
        } catch (err) {
          failedDrafts.unshift(...batch.slice(i));
          syncRetryUi();
          say(`重发仍失败（暂存 ${failedDrafts.length} 条未丢，点「重发」可再试）：` + ((err && err.message) || err), 'error');
          return null;
        }
      }
      syncRetryUi();
      return true;
    } finally {
      fsInFlight = Math.max(0, fsInFlight - 1);
      if (fsRetryBtn) fsRetryBtn.disabled = false;
    }
  }

  async function submitFs() {
    if (!fsField) return null;
    const submittedRaw = String(fsField.value || '');
    const body = submittedRaw.trim();
    if (!body) {
      if (failedDrafts.length) return retryFailed();
      try { fsField.blur?.(); } catch {}
      media.__lbFsSleepDock?.();
      return null;
    }
    const vt = fsVtStamp != null ? fsVtStamp : curTime();
    // 立即腾空输入框，允许写盘期间接着输入下一条（M4 & M7：成功不冲新输入，失败不丢旧原文与时间戳）
    fsField.value = '';
    fsVtStamp = null;
    fsInFlight++;
    if (fsBtn) fsBtn.disabled = true;
    try {
      const entry = await send(body, vt);
      const hasNewInput = !!String(fsField.value || '').trim();
      if (!hasNewInput && !failedDrafts.length && fsInFlight <= 1) {
        try { fsField.blur?.(); } catch {}
        media.__lbFsScheduleHide?.(1200);
      } else if (!hasNewInput && failedDrafts.length && fsInFlight <= 1) {
        popFailedToField();
      }
      return entry;
    } catch (err) {
      const errMsg = (err && err.message) || err;
      if (!String(fsField.value || '').trim()) {
        fsField.value = submittedRaw;
        fsVtStamp = vt;
        say('弹幕没发出去，内容还在输入框里：' + errMsg, 'error');
      } else {
        failedDrafts.push({ raw: submittedRaw, body, vt });
        syncRetryUi();
        say(`上一条弹幕没发出去，已暂存（共 ${failedDrafts.length} 条，点「重发」或发完当前条后自动回填）：` + errMsg, 'error');
      }
      return null;
    } finally {
      fsInFlight = Math.max(0, fsInFlight - 1);
      if (fsBtn) fsBtn.disabled = fsInFlight > 0;
    }
  }

  if (fsField && fsBtn) {
    fsField.addEventListener('focus', () => { if (!String(fsField.value || '').trim() || fsVtStamp == null) fsVtStamp = curTime(); });
    fsField.addEventListener('input', () => {
      if (!String(fsField.value || '').trim()) fsVtStamp = null;
      else if (fsVtStamp == null) fsVtStamp = curTime();
    });
    fsField.addEventListener('compositionstart', () => { fsComposing = true; });
    fsField.addEventListener('compositionend', () => { fsComposing = false; });
    fsField.addEventListener('keydown', e => {
      if (!e) return;
      if (e.isComposing || fsComposing || e.keyCode === 229) { e.stopPropagation?.(); return; }
      if (e.key === 'Enter') { e.preventDefault?.(); e.stopPropagation?.(); submitFs(); return; }
      if (e.key === 'Escape' || e.key === 'Esc') {
        e.preventDefault?.(); e.stopPropagation?.();
        try { fsField.blur?.(); } catch {}
        media.__lbFsSleepDock?.();
        return;
      }
      e.stopPropagation?.();
    });
    fsBtn.addEventListener('pointerdown', e => { e?.preventDefault?.(); });
    fsBtn.addEventListener('click', e => { e?.preventDefault?.(); e?.stopPropagation?.(); submitFs(); });
    if (fsRetryBtn) {
      fsRetryBtn.addEventListener('pointerdown', e => { e?.preventDefault?.(); });
      fsRetryBtn.addEventListener('click', e => { e?.preventDefault?.(); e?.stopPropagation?.(); retryFailed(); });
    }
  }

  // 键盘：焦点在这条视频（或它的工具行）上按 D；全屏时焦点在哪都算；全屏下按 Enter 唤出底部发弹幕框
  const onKey = (e) => {
    if (!alive()) { ctl.destroy(); return; }
    if (!e || e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
    const t = e.target;
    const fs = (doc && doc.fullscreenElement === media) || media.classList.contains('is-lb-fullscreen');
    if ((e.key === 'Escape' || e.key === 'Esc') && !panel.hidden) {
      if (fs || (t && (panel.contains(t) || media.contains(t)))) {
        e.preventDefault(); e.stopPropagation?.(); closePanel();
        if (!fs) menuBtn.focus?.();
        return;
      }
    }
    const inEditable = !!(t && typeof t.closest === 'function' && t.closest('input, textarea, select, [contenteditable="true"], .cm-editor'));
    if (inEditable) return;
    if (fs && e.key === 'Enter' && fsField && !(t && typeof t.closest === 'function' && t.closest('button, a, summary'))) {
      e.preventDefault();
      e.stopPropagation?.();
      if (typeof media.__lbFsWakeDock === 'function') media.__lbFsWakeDock({ focusInput: true });
      else { media.classList.add('lb-fs-dock-on'); try { fsField.focus?.(); } catch {} }
      return;
    }
    if (e.key !== 'd' && e.key !== 'D') return;
    const inMedia = !!(t && typeof media.contains === 'function' && media.contains(t));
    if (!inMedia && !fs) return;
    e.preventDefault();
    toggle(true);
  };
  doc.addEventListener('keydown', onKey);
  // 只接管当前视频。焦点可能在全屏的 shadow DOM 里。
  const markActive = e => { doc.__lbActiveMedia = e.target === video ? media : e.target?.closest?.('.lb-media,.lb-player-stage'); };
  const playbackKey = e => {
    if (e.defaultPrevented || e.isComposing || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || !alive()) return;
    const target = e.composedPath?.()[0] || e.target;
    if (target?.isContentEditable || target?.closest?.('input,textarea,select,.cm-editor,[contenteditable=true]')) return;
    const full = media.classList.contains('is-lb-fullscreen');
    const inView = media.contains(e.target) || (media.classList.contains('lb-player-stage') && e.target === media.parentElement?.parentElement);
    if (!full && (doc.fullscreenElement || (!inView && !(doc.__lbActiveMedia === media && e.target === doc.body)))) return;
    const key = e.key;
    if (!['ArrowUp','ArrowDown','ArrowLeft','ArrowRight',' '].includes(key)) return;
    if (key === ' ' && target?.closest?.('button,a,summary') && !target.closest('.hud-btn')) return;
    e.preventDefault();
    e.stopPropagation();
    if (key === ' ') {
      if (!e.repeat) video.paused ? video.play() : video.pause();
    } else if (key === 'ArrowUp' || key === 'ArrowDown') {
      const value = video.muted ? 0 : Math.round(video.volume * 100);
      video.volume = clamp(value + (key === 'ArrowUp' ? 5 : -5), 0, 100) / 100;
      video.muted = false;
      showFlash('音量 ' + Math.round(video.volume * 100) + '%');
    } else if (Number.isFinite(video.duration)) {
      const t = clamp(video.currentTime + (key === 'ArrowRight' ? 5 : -5), 0, video.duration);
      video.currentTime = t;
      showFlash((key === 'ArrowRight' ? '快进  ' : '快退  ') + Math.floor(t / 60) + ':' + String(Math.floor(t % 60)).padStart(2, '0'));
    }
  };
  if (!preview) {
    doc.addEventListener('pointerdown', markActive, true);
    video.addEventListener('play', markActive);
    doc.addEventListener('keydown', playbackKey, true);
  }

  const blurAfterMouse = (b, e) => { if (e && e.detail && typeof b.blur === 'function') b.blur(); };
  toggleBtn.addEventListener('click', e => { blurAfterMouse(toggleBtn, e); toggle(false); });
  menuBtn.addEventListener('click', e => { blurAfterMouse(menuBtn, e); if (panel.hidden) openPanel(); else closePanel(); });
  closeBtn.addEventListener('click', () => closePanel());

  const onPlay = () => { lastVt = -1; startLoop(); };
  const onPause = () => { stopLoop(); if (settingsOf(plugin).on) engine.place(engine.t); };
  const onSeeked = () => { syncTo(); if (!video.paused) startLoop(); };
  const onDuration = () => { setMine(annotationItems(notesDoc.doc, video.duration)); syncTo(); };
  const onReset = () => { engine.t = 0; syncTo(); };
  video.addEventListener('play', onPlay);
  video.addEventListener('playing', onPlay);
  video.addEventListener('pause', onPause);
  const onEnded = () => { stopLoop(); engine.clear(); };
  video.addEventListener('ended', onEnded);
  video.addEventListener('seeked', onSeeked);
  video.addEventListener('emptied', onReset);
  video.addEventListener('durationchange', onDuration);
  const RO = win && win.ResizeObserver;
  if (typeof RO === 'function') { try { ro = new RO(() => measureLayer()); ro.observe(slide); } catch { ro = null; } }

  const ctl = {
    sid, itemId: itemKey, media, video, layer, panel, fsBox, fsField, fsBtn, fsRetryBtn, failedDrafts, toggleBtn, menuBtn, engine, on: false,
    applySettings, setSetting, toggle, setMine, send, retryFailed, openPanel, closePanel,
    get origState() { return origState; },
    // 测试用：不等 rAF，按给定时间画一帧
    tick(t) { engine.frame(t); },
    destroy() {
      if (destroyed) return;
      destroyed = true;
      cinema?.();
      video.removeEventListener('timeupdate', paintCC);
      video.removeEventListener('seeking', paintCC);
      caption?.remove();
      stopLoop(); clearTimeout(flashTimer);
      try { if (ro) ro.disconnect(); } catch {}
      try { if (wsRef && ws && typeof ws.offref === 'function') ws.offref(wsRef); } catch {}
      doc.removeEventListener('keydown', onKey);
      doc.removeEventListener('keydown', playbackKey, true);
      doc.removeEventListener('pointerdown', markActive, true);
      video.removeEventListener('play', markActive);
      if (doc.__lbActiveMedia === media) doc.__lbActiveMedia = null;
      doc.removeEventListener('pointerdown', onDocDown, true);
      for (const [t, fn] of [['play', onPlay], ['playing', onPlay], ['pause', onPause], ['ended', onEnded], ['seeked', onSeeked], ['emptied', onReset], ['durationchange', onDuration]]) video.removeEventListener(t, fn);
      engine.clear();
      for (const el of [layer, flash, panel, fsBox, toggleBtn, menuBtn]) { try { if (el) el.remove(); } catch {} }
      media.classList.remove('lb-dm-off');
      if (media.__lbDanmaku === ctl) media.__lbDanmaku = null;
      if (media.__lbDanmakuPending === attachToken) media.__lbDanmakuPending = null;
      live.delete(ctl);
    },
  };
  media.__lbDanmaku = ctl;
  const cinema = fsBox && doc.defaultView?.MutationObserver && require('./bili-hud.js')({
    media, video, bar, ctl, plugin, meta, panel, say, readStar: async () => !!(await readNotesDisk(adapter, notesPath)).doc?.starred
  });
  live.add(ctl);
  measureLayer();
  applySettings();
  return ctl;
}

// 设置变了：所有挂着的视频一起换；已经不在文档里的顺手拆掉
function broadcast() {
  for (const c of [...live]) {
    if (c.media.isConnected === false) { c.destroy(); continue; }
    try { c.applySettings(); } catch (e) { console.error('[lb] 弹幕设置没换上', e); }
  }
}
function destroyAll() { for (const c of [...live]) c.destroy(); xmlCache.clear(); }

module.exports = {
  withNotesLocks, withNotesDiskLock,
  attach, appendNoteDanmaku, previewSettings, PREVIEW_K_MIN, destroyAll, broadcast, normalizeSettings, parseXml, parseAdv, sourceIdOf, annotationItems, readNotes, Engine,
  controllers: live, DEFAULTS, AREAS, SPEEDS, AI_STYLES, NOTES_FILE, ANNOT_EVENT, ADV_MAX, AWAKE_MS, SCROLL_SEC, FIX_SEC, MAX_LIVE, estimateWidth, lowerBound, upperBound,
};
