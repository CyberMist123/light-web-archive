// Wiki 页面真浏览器测试共用：合成一页 + 浏览器里可读写 PersonalWiki/*.md 的假 wikiCall（wiki_smoke_ui / wiki_direct_edit_ui）
'use strict';
function makePage(id, title, { role = 'page', tags = [], order = null, index_tag = '', created = '2026-11-01T10:00:00+11:00', body = '' } = {}) {
  return [
    '---',
    `id: ${id}`,
    `title: ${title}`,
    `role: ${role}`,
    index_tag ? `index_tag: ${index_tag}` : null,
    order && order.length ? `order: ${JSON.stringify(order)}` : null,
    `tags: ${JSON.stringify(tags)}`,
    `created: ${created}`,
    'updated: 2026-11-13T20:00:00+11:00',
    '---',
    '',
    body,
  ].filter(x => x != null).join('\n');
}

// 在浏览器侧挂真实可读写 PersonalWiki/*.md 的假 wikiCall（含 SHA-1 前 16 位 hash）
const pluginInit = p => {
  let seq = 0;
  const sha16 = async text => {
    const bytes = new TextEncoder().encode(String(text ?? '').replace(/\r\n?/g, '\n'));
    if (typeof crypto !== 'undefined' && crypto.subtle && typeof crypto.subtle.digest === 'function') {
      const dig = await crypto.subtle.digest('SHA-1', bytes);
      return [...new Uint8Array(dig)].map(b => b.toString(16).padStart(2, '0')).join('').slice(0, 16);
    }
    const ml = bytes.length, len = ((ml + 9 + 63) >> 6) << 6;
    const buf = new Uint8Array(len); buf.set(bytes); buf[ml] = 0x80;
    const view = new DataView(buf.buffer);
    view.setUint32(len - 4, (ml * 8) >>> 0); view.setUint32(len - 8, Math.floor(ml * 8 / 4294967296));
    let h0 = 0x67452301, h1 = 0xEFCDAB89, h2 = 0x98BADCFE, h3 = 0x10325476, h4 = 0xC3D2E1F0;
    const w = new Uint32Array(80);
    for (let o = 0; o < len; o += 64) {
      for (let i = 0; i < 16; i++) w[i] = view.getUint32(o + i * 4);
      for (let i = 16; i < 80; i++) { const x = w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16]; w[i] = (x << 1) | (x >>> 31); }
      let a = h0, b = h1, c = h2, d = h3, e = h4;
      for (let i = 0; i < 80; i++) {
        const f = i < 20 ? (b & c) | (~b & d) : i < 40 ? b ^ c ^ d : i < 60 ? (b & c) | (b & d) | (c & d) : b ^ c ^ d;
        const k = i < 20 ? 0x5A827999 : i < 40 ? 0x6ED9EBA1 : i < 60 ? 0x8F1BBCDC : 0xCA62C1D6;
        const t = (((a << 5) | (a >>> 27)) + f + e + k + w[i]) >>> 0;
        e = d; d = c; c = ((b << 30) | (b >>> 2)) >>> 0; b = a; a = t;
      }
      h0 = (h0 + a) >>> 0; h1 = (h1 + b) >>> 0; h2 = (h2 + c) >>> 0; h3 = (h3 + d) >>> 0; h4 = (h4 + e) >>> 0;
    }
    return [h0, h1, h2, h3, h4].map(x => x.toString(16).padStart(8, '0')).join('').slice(0, 16);
  };
  const parseFm = text => {
    const t = String(text).replace(/\r\n?/g, '\n');
    const m = /^---\n([\s\S]*?)\n---\n?/.exec(t);
    const meta = {};
    if (m) for (const line of m[1].split('\n')) {
      const mm = /^([\w-]+):\s*(.*)$/.exec(line);
      if (mm && mm[2].trim()) {
        const v = mm[2].trim();
        try { meta[mm[1]] = /^["[]/.test(v) ? JSON.parse(v) : v; } catch { meta[mm[1]] = v; }
      }
    }
    return { meta, body: m ? t.slice(m[0].length).replace(/^\n+/, '') : t };
  };
  const buildMd = pg => [
    '---', `id: ${pg.id}`, `title: ${pg.title}`, `role: ${pg.role || 'page'}`,
    pg.index_tag ? `index_tag: ${pg.index_tag}` : null,
    pg.order && pg.order.length ? `order: ${JSON.stringify(pg.order)}` : null,
    `tags: ${JSON.stringify(pg.tags || [])}`,
    `created: ${pg.created || '2026-11-14T00:00:00+11:00'}`,
    `updated: 2026-11-14T00:10:00+11:00`, '---', '', pg.body || '',
  ].filter(x => x != null).join('\n');
  const findPath = async id => {
    const list = await window.app.vault.adapter.list('PersonalWiki');
    for (const f of list.files) {
      if (!f.endsWith('.md')) continue;
      const raw = await window.app.vault.adapter.read(f);
      if (parseFm(raw).meta.id === id) return { path: f, raw };
    }
    return null;
  };
  p.wikiCall = async (op, { args = [], input = null } = {}) => {
    window.calls.push(['wikiCall', op, args, input]);
    if (op === 'create') {
      const topic = args.includes('--topic');
      const fi = args.indexOf('--folder');
      const title = args[0];
      const pg = {
        id: 'pw-new-' + (++seq), title, role: topic ? 'topic' : 'page',
        index_tag: topic ? title : '', order: [],
        tags: topic ? [title] : (fi >= 0 ? [args[fi + 1]] : []),
        created: `2026-11-14T00:00:0${seq}+11:00`, body: '',
      };
      const md = buildMd(pg);
      const rel = `PersonalWiki/${title}.md`;
      await window.app.vault.adapter.write(rel, md);
      return { ok: true, message: `已新建《${title}》`, page: { ...pg, file: `${title}.md`, hash: await sha16(md) } };
    }
    if (op === 'save') {
      const hit = await findPath(input.id);
      if (!hit) throw new Error('NOT_FOUND ' + input.id);
      const { meta, body } = parseFm(hit.raw);
      const pg = {
        id: input.id, title: input.title ?? meta.title, role: meta.role || 'page',
        index_tag: meta.index_tag || '', order: input.order ?? meta.order ?? [],
        tags: input.tags ?? meta.tags ?? [], created: meta.created, body: input.body ?? body,
      };
      const md = buildMd(pg);
      const nextPath = `PersonalWiki/${pg.title}.md`;
      if (hit.path !== nextPath) await window.app.vault.adapter.remove(hit.path);
      await window.app.vault.adapter.write(nextPath, md);
      return { ok: true, message: '已保存', changed: true, page: { ...pg, file: `${pg.title}.md`, hash: await sha16(md) } };
    }
    return { ok: true };
  };
};

module.exports = { makePage, pluginInit };
