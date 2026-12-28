"""End-to-end route and budget regressions. No network or real account files."""
import json
import subprocess
from unittest.mock import Mock

import pytest

from link_brain import (ai_config, ai_health, ai_routes, ask, budget, indexai, llm, providers,
                        semantic, storage, text_stream, usage, vision, visual, asr)


@pytest.fixture
def saved(tmp_path, monkeypatch):
    path = tmp_path / "data.json"
    monkeypatch.setattr(ai_config, "data_json_path", lambda: path)
    monkeypatch.setattr(usage, "_dir", lambda: tmp_path / "usage")
    monkeypatch.setattr(ai_health, "_path", lambda: tmp_path / "health.json")
    monkeypatch.setattr(text_stream, "_quota_until", {})
    monkeypatch.setattr(text_stream, "http_call", Mock(side_effect=AssertionError("unexpected API")))
    monkeypatch.setattr(text_stream, "cli_call", Mock(side_effect=AssertionError("unexpected CLI")))
    monkeypatch.setattr(providers, "pool_alive", lambda name: [])
    raw = {
        "models": [{"name": "OC", "mode": "cli", "preset": "opencode"},
                   {"name": "AG", "mode": "cli", "command": "agy --model demo"},
                   {"name": "API", "mode": "http", "model": "deepseek-flash",
                    "endpoint": "https://example.invalid/v1", "apiKey": "fixture"}],
        "activeModel": "OC", "textModelOrder": ["OC", "AG", "API"],
        "setup": {"selected": ["core", "ai_text"], "aiSynced": True},
        "textAI": {"mode": "cli", "preset": "opencode", "timeoutSec": 99, "maxTokens": 810},
        "summaryAI": {"mode": "inherit"}, "budget": {"dailyYuan": 1},
    }
    js = "const m=require('./obsidian-plugins/link-brain-actions/model-routes.js');" \
         "let s=m.migrate(JSON.parse(process.argv[1])); console.log(JSON.stringify(m.migrate(s)))"
    path.write_bytes(subprocess.check_output(["node", "-e", js, json.dumps(raw)]))
    return path


def test_order_and_once(saved):
    s = ai_config.load()
    assert s['textOptions']['ask']=={'maxTokens':810,'timeoutSec':99}
    assert 'textAI' not in s and 'summaryAI' not in s
    assert [c['name'] for c in ai_routes._chains(s)['ask']] == ['OC','AG','API']
    assert [c['name'] for c in ai_routes._chains(s)['summary']] == ['OC','AG','API']
    assert ai_config.with_model(s, "AG")['textAI']['_next'] == []
    raw = json.loads(saved.read_bytes())
    raw['models'][1]['name'] = 'Renamed'
    raw['modelRoutes']['ask']['enabled'] = False
    raw['modelRoutes']['classify']['order'].reverse()
    saved.write_text(json.dumps(raw))
    s = ai_config.load()
    assert providers.resolve('textAI', s) is None
    assert indexai.classifier_ai()[0]['name'] == indexai.facet_ai()[0]['name'] == 'API'
    assert [c['name'] for c in ai_routes._chains(s)['summary']] == ['OC','Renamed','API']
    assert ask.expand_model() == ('', None)


def test_auto_paid_third_and_ledger(saved, monkeypatch):
    monkeypatch.setattr(text_stream,'cli_call',lambda *a:providers.result('failed',code='TRANSIENT.SERVICE_BUSY'))
    api = Mock(return_value=providers.result('ok','fixture'))
    monkeypatch.setattr(text_stream,'http_call',api)
    def call():
        return ask.call_text('x','y',ai_config.load())
    assert call()['code'] == budget.CODE
    assert not api.called
    raw = json.loads(saved.read_bytes())
    raw['budget']['allowPaid'] = True
    saved.write_text(json.dumps(raw))
    assert call()['used_id'] == raw['models'][2]['id']
    assert api.call_count == 1
    monkeypatch.setattr(storage,'read_jsonl',Mock(side_effect=PermissionError('test')))
    assert call()['code'] == budget.CODE
    assert api.call_count == 1
    assert not budget.blocked({'mode':'cli'},feature='summary')


def test_disabled_refine_and_direct_key(saved,monkeypatch):
    monkeypatch.setattr(providers,'pool_alive',lambda *a:['old'])
    cfg = {'mode':'http','endpoint':'https://example.invalid','apiKey':'fixture','keyPool':'gemini','model':'x'}
    assert providers.call_with_pool(cfg,lambda c:c)['apiKey']=='fixture'
    assert not vision.RefineRouter(vision.strong_config()).keys


def test_cooldown_survives_process_memory(saved,monkeypatch):
    monkeypatch.setattr(storage,'archive_root',lambda: saved.parent)
    cli = Mock(return_value=providers.result('failed',code='NEEDS_HUMAN.QUOTA_EXCEEDED',api_error=True))
    monkeypatch.setattr(text_stream,'cli_call',cli)
    cfg=ai_config.with_model(ai_config.load(),'OC')['textAI']
    for _ in range(2):
        text_stream.call('a','b',cfg)
        text_stream._quota_until.clear()
    assert cli.call_count==1
    assert len(usage.load())==1


def test_pending_kept_on_code_change(saved):
    c={'mode':'cli','command':'demo'}
    for item,code,swap in [('a','TRANSIENT.NETWORK','other'),('b','TRANSIENT.NETWORK',''),('c','TRANSIENT.HTTP_429','')]:
        ai_health.record('summaryAI',{'code':code},cfg=c,item_id=item,switched_to=swap)
        if item=='b':
            assert ai_routes._state(ai_health.status(),'summaryAI',True,False,[1])[0]=='waiting'
    ai_health.clear('summaryAI',item_id='c')
    assert ai_health.affected('summaryAI')==['b']


def test_background_embed_asr(saved,monkeypatch):
    cfg={'apiKey':'fixture','endpoint':'https://example.invalid','model':'deepseek-flash','mode':'http'}
    monkeypatch.setattr(providers,'resolve',lambda *a:cfg)
    with pytest.raises(semantic.EmbedBudget):
        semantic._embed_with_pool(['a'],cfg,1,wait=True)
    assert asr._http(b'xx',[(0,1)],cfg,[])['code']==budget.CODE


def test_budget_skip_keeps_free_fallback(saved, monkeypatch):
    raw = json.loads(saved.read_bytes())
    raw["modelRoutes"]["classify"]["order"].reverse()
    raw["modelRoutes"]["ask"]["enabled"] = False
    saved.write_text(json.dumps(raw))
    cfg, _ = indexai.classifier_ai()
    assert cfg["timeoutSec"] == 99
    cli = Mock(return_value=providers.result("ok", "ok"))
    monkeypatch.setattr(text_stream, "cli_call", cli)
    result = text_stream.call("x", "y", cfg, feature="classify")
    assert result["used_id"] == raw["models"][1]["id"] and cli.call_count == 1
    assert not text_stream.http_call.called
    assert budget.status()["over"] is False


def test_switch_off_and_credential_migration():
    script = """const m=require('./obsidian-plugins/link-brain-actions/model-routes.js');
    const s=m.migrate({textAI:{mode:'off',endpoint:'https://example.invalid',keyFile:'demo',model:'test'},
      models:[{mode:'http',name:'A'}],activeModel:'A',summaryAI:{mode:'inherit',fallback:{mode:'off',endpoint:'fake'}}});
    const own=s.models[0]; own.free=true;
    if(own.keyFile!=='demo'||!own.endpoint) throw new Error('missing reference');
    m.changeCredential(own,'endpoint','https://other.invalid');
    if(own.keyFile||own.free) throw new Error('wrong account');
    console.log(JSON.stringify(s.modelRoutes));"""
    routes=json.loads(subprocess.check_output(["node","-e",script]))
    assert not any(r["enabled"] for r in routes.values())
    assert len(routes["summary"]["order"]) == 1

def test_old_or_different_account_failure_is_not_current(saved, monkeypatch):
    monkeypatch.setattr(providers, "cli_installed", lambda cfg: True)
    s = ai_config.load()
    old = {"f": "ask", "p": "deepseek", "m": "deepseek-flash", "ok": False, "ts": "old"}
    rows = [old]
    monkeypatch.setattr(usage, "load", lambda *args, **kwargs: rows)
    monkeypatch.setattr(budget, "status", lambda *args: {"over": False})
    def ask_route():
        return ai_routes.routes(s)["features"][0]
    assert ask_route()["state"] == "unverified"
    rows.append({**old, "entry": "another-account"})
    assert ask_route()["state"] == "unverified"
    rows.append({**old, "entry": s["modelRoutes"]["ask"]["order"][2]})
    assert "API" in ask_route()["state_text"] and "失败" in ask_route()["state_text"]
    rows.append({**rows[-1], "ok": True})
    assert ask_route()["working_index"] == 2
