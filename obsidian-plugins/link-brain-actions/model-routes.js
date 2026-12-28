'use strict';

const textFeatures = { ask: '问收藏', summary: '概要与标签', classify: '自动归类' };
const newId = () => 'model-' + crypto.randomUUID();
const auth = ['apiKey', 'keyPool', 'keyFile', 'keyField', 'apiKeyEnv'];

function sameCredential(a, b) {
  if (a.apiKey || b.apiKey) return !!a.apiKey && a.apiKey === b.apiKey;
  if (a.keyPool || b.keyPool) return false;
  if (a.keyFile || b.keyFile) return !!a.keyFile && a.keyFile === b.keyFile && (a.keyField || 'apiKey') === (b.keyField || 'apiKey');
  return !!a.apiKeyEnv && a.apiKeyEnv === b.apiKeyEnv;
}

function changeCredential(m, key, value) {
  if (key === 'endpoint' && value !== m.endpoint && m.endpoint) {
    for (const name of auth) delete m[name];
    delete m.free;
  }
  if (key === 'apiKey' && value) {
    for (const k of auth) delete m[k];
    delete m.free;
  }
  m[key] = value;
}

// Only the first save converts older slots. IDs must match across concurrent reads.
// Older builds inserted these two commands before the user connected any model.
// Keep the saved commands available in management, but require an explicit choice.
function hideUnusedPresets(s) {
  const used = new Set(Object.values(s.modelRoutes).flatMap(r => r.order || []));
  for (const m of s.models) {
    if (m.mode !== 'cli' || m.hidden != null || used.has(m.id)) continue;
    const stock = m.id?.startsWith('saved-') && (
      (m.name === 'Sonnet' && (m.preset === 'claude' || /^(?:claude)\b.*--model\s+sonnet$/.test(m.command))) ||
      (m.name === 'Codex' && (m.preset === 'codex' || /^codex\b.*model_reasoning_effort=low -$/.test(m.command))));
    if (stock) m.hidden = true;
  }
  return s;
}
function migrate(s) {
  if (s.routeVersion === 2) return s;
  const limits = cfg => Object.fromEntries(['maxTokens','timeoutSec'].filter(k => k in cfg).map(k => [k,cfg[k]]));
  s.textOptions = {ask:{maxTokens:1200, ...limits(s.textAI || {})}, summary:limits(s.summaryAI || {})};
  if (!s.modelRoutes) migrateSlots(s);
  hideUnusedPresets(s);
  if (s.visionAI) s.visionAI.freePoolFirst ??= s.visionAI.keyPool === 'gemini';
  s.budget = {allowPaid:false, ...s.budget};
  if (Array.isArray(s.setup?.selected)) s.setup.selected = s.setup.selected.filter(k => k !== 'ai_text');
  for (const key of ['textAI','summaryAI','activeModel','textModelOrder']) delete s[key];
  s.routeVersion = 2;
  return s;
}

function selected(s, feature, name) {
  const id = s.modelRoutes?.[feature]?.order?.[0];
  return (s.models || []).find(m => name ? m.name === name : id && m.id === id);
}

function modelReady(m) {
  if (!m) return false;
  if (m.mode === 'cli') return !!(m.command || m.preset);
  return !!(m.endpoint && m.model && (m.apiKey || m.keyPool || m.keyFile || m.apiKeyEnv));
}

function textConfigured(s) {
  return Object.keys(textFeatures).some(id => s.modelRoutes?.[id]?.enabled && modelReady(selected(s,id)));
}

function migrateSlots(s) {
  const base = s.textAI || {}, summary = s.summaryAI || {};
  const models = [];
  const lookup = new Map();
  function add(raw, label, explicit = false) {
    if (!raw) return;
    const m = {...raw};
    if (!explicit) { delete m.maxTokens; delete m.timeoutSec; }
    delete m.fallback;
    delete m.prevOwn;
    if (m.mode === 'off') m.mode = m.prevMode || (m.command || m.preset ? 'cli' : 'http');
    if (!m.mode) m.mode = 'http';
    if (m.mode === 'http' && explicit) {
      m.endpoint ||= base.endpoint;
      if (m.endpoint === base.endpoint) m.model ||= base.model;
    }
    if (m.mode === 'cli') {
      if (m.keyFile && m.endpoint && m.model && !models.some(x => x.endpoint === m.endpoint && x.keyFile === m.keyFile && x.keyField === m.keyField)) {
        add({...m, mode:'http', id:undefined, hidden:true}, m.model);
      }
      if (!explicit && !m.command && !m.preset) return;
      for (const k of [...auth, 'model', 'endpoint']) delete m[k];
    } else {
      if (!explicit && !m.endpoint && !m.model && m.mode !== 'media') return;
      delete m.command;
      delete m.preset;
      if (m.endpoint && m.endpoint === base.endpoint && !auth.some(k => k !== 'keyField' && m[k]))
        for (const k of auth) if (base[k]) m[k] = base[k];
    }
    const keys = m.mode === 'cli' ? ['mode', 'command', 'preset'] : ['mode','endpoint','model',...auth];
    const found = !explicit && models.find(x => keys.every(k => (x[k] || '') === (m[k] || '')));
    if (found) return found.id;
    m.name = label || m.model || '自定义模型';
    while (models.some(x => x.name === m.name)) m.name += ' 2';
    m.id ||= 'saved-' + (models.length + 1);
    models.push(m);
    return m.id;
  }
  for (const m of s.models || []) {
    if (m.mode !== 'inherit') lookup.set(m.name, add(m, m.name, true));
  }
  const baseId = add(base, base.mode === 'cli' ? '自定义 CLI' : base.model);
  for (const m of s.models || []) if (m.mode === 'inherit') lookup.set(m.name, baseId);
  const askId = lookup.get(s.activeModel) || baseId;
  const old = [];
  for (const name of s.textModelOrder || []) {
    const id = lookup.get(name);
    if (!id || models.find(m => m.id === id)?.hidden) break;
    old.push(id);
  }
  const same = !summary.mode || summary.mode === 'inherit';
  const separate = same && summary.endpoint && summary.endpoint !== base.endpoint;
  const summaryId = separate ? add({...summary, mode: 'http'}, summary.model)
    : same && summary.model && base.mode === 'http' ? add({...base,model:summary.model}, summary.model)
    : same ? askId : add(summary, summary.mode === 'cli' ? '概要 CLI' : summary.model);
  const fallbackId = add(summary.fallback, '概要备用');
  const fallback = summary.fallback?.mode === 'off' ? undefined : fallbackId;
  const selected = s.setup?.selected;
  const on = !Array.isArray(selected) || selected.includes('ai_text');
  function route(id, enable, extra) {
    const ids = id && id === old[0] ? old : [id, extra];
    return {enabled: !!(enable && id), order: [...new Set(ids.filter(Boolean))]};
  }
  s.models = models;
  s.modelRoutes = {
    ask: route(askId, on && base.mode !== 'off'),
    summary: route(summaryId, on && (!same || base.mode !== 'off' || separate) && summary.mode !== 'off', fallback),
    classify: route(old[0] || askId, on && base.mode !== 'off'),
    embed: {enabled: !!(on && s.embedAI && s.embedAI.mode !== 'off')},
  };
}

module.exports = {migrate, selected, textConfigured, textFeatures, newId, changeCredential, sameCredential};
