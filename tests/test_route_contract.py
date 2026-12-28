"""Cross the actual plugin data.json boundary. Only the reader and model transports are fake."""
import json
from pathlib import Path
import subprocess
from unittest.mock import Mock

import pytest

from link_brain import (ai_config as config, ai_health, ai_routes, ask, budget, catalog,
                        indexai, indextree, keyprobe, mcp_tools, posttags, problems, providers,
                        rerank, retrieval, storage, text_stream, topics, usage)
from link_brain.setup import components, pipeline
from test_night_sync import _fav, _ids, _run, env  # noqa: F401

DS = "https://api.deepseek.com/v1/chat/completions"
QWEN = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
UI = r"""
const fs=require('fs'), vm=require('vm');
const {makeDom,makeWorkspace}=require('./tests/_fakedom.cjs');
const {makeObsidian}=require('./tests/_fakeobsidian.cjs');
const dom=makeDom(), OBS=makeObsidian(dom.document);
const context={module:{exports:{}},URL,process,crypto:require('node:crypto').webcrypto,
 console,setTimeout,clearTimeout,setInterval,clearInterval,document:dom.document,
 require:n=>n==='obsidian'?OBS:n==='child_process'?{spawn(){throw Error('no processes')}}:require(n)};
vm.runInNewContext(fs.readFileSync('obsidian-plugins/link-brain-actions/main.js','utf8'),context);
const Plugin=context.module.exports,p=new Plugin(),path=process.argv[1];
const task=JSON.parse(fs.readFileSync(0,'utf8'));
p.app={workspace:makeWorkspace()};
p.loadData=async()=>fs.existsSync(path)?JSON.parse(fs.readFileSync(path,'utf8')):null;
p.saveData=async obj=>fs.writeFileSync(path,JSON.stringify(obj));
p.notify=()=>{};p.confirm=async()=>true;
(async()=>{
 const raw=await p.loadData();p.settings=Plugin.mergeSettings(raw);p.snapDisk(raw);
 const v=p.settingsV6();
 if(task.paste){
   p.runPy=async args=>({json:args[2]==='keys'?task.detected:{ok:true,keys:task.keys}});
   if(!await v.pasteKey(task.paste))throw Error('paste failed');
 }
 if(task.key)await v.addKey(task.key,{detected:task.detected});
 if(task.bad)await v.replaceKey('deepseek',task.replacement,task.bad.caps,task.slots,[task.endpoint],task.bad.entry,task.bad.entry_ids);
 if(task.enable)p.settings.modelRoutes[task.enable].enabled=true;
 await p.saveMerged();
 const written=await p.loadData();
 if(JSON.stringify(Plugin.mergeSettings(written).modelRoutes)!==JSON.stringify(written.modelRoutes))throw Error('restart changed route order');
})().catch(e=>{console.error(e);process.exitCode=1});
"""


def plugin(**task):
    path = config.data_json_path()
    assert path.is_relative_to(storage.vault_root())
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["node", "-e", UI, str(path)], input=json.dumps(task), text=True, check=True)
    return storage.read_json(path)


def write(raw):
    storage.write_json(config.data_json_path(), raw)
    return config.load()


@pytest.fixture
def isolated(monkeypatch):
    for name in ("DASHSCOPE_API_KEY", "DEEPSEEK_API_KEY", "LWA_GEMINI_KEYS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(text_stream, "cli_call", Mock(side_effect=AssertionError("unexpected CLI")))
    monkeypatch.setattr(text_stream, "http_call", Mock(side_effect=AssertionError("unexpected API")))
    monkeypatch.setattr(providers, "pool_alive", lambda *_: [])
    return plugin()


def api(name, ident, key):
    return {"name": name, "id": ident, "mode": "http", "model": "deepseek-flash", "endpoint": DS, "apiKey": key}


def route(*ids, on=True):
    return {"enabled": on, "order": list(ids)}


def failed():
    return providers.result("failed", code="NEEDS_HUMAN.AUTH_FAILED", http_status=401, api_error=True)


@pytest.mark.parametrize("feature", ["ask", "classify", "tags"])
def test_cli_backup_auth_replace_and_retry(isolated, monkeypatch, feature):
    raw = isolated
    raw["models"] = [{"id":"c", "name":"CLI", "mode":"cli", "command":"demo"},
                     api("other", "keep", "untouched"), api("second", "target", "old")]
    fid = "ask" if feature == "ask" else "classify"
    raw["modelRoutes"][fid] = route("c", "target")
    raw["budget"] = {"allowPaid":True, "dailyYuan":1}
    raw["models"][1]["hidden"] = True
    s = write(raw)
    monkeypatch.setattr(text_stream, "cli_call", lambda *a: providers.result("failed",code="TRANSIENT.NETWORK", api_error=True))
    def http(_prompt, _text, cfg, _on_delta):
        if cfg["apiKey"] != "fixed":
            return failed()
        return providers.result("ok", '{"r":[{"i":1,"t":["旅行"]}]}')
    monkeypatch.setattr(text_stream, "http_call", http)
    def run():
        if feature == "ask":
            return ask.call_text("a", "b", config.with_model(config.load()))["status"] == "ok"
        cfg, _ = indexai.classifier_ai()
        if feature == "tags":
            return posttags.tag_batch([{"id":"demo","title":"旅行"}], [], cfg, indexai.Meter("demo")) is not None
        return indexai._call("a", "b", cfg, 50)["status"] == "ok"
    assert not run()
    assert usage.load()[-1]["entry"] == "target"
    bad = usage.key_status()["deepseek"]
    assert bad["entry_ids"] == ["target"]
    slots = keyprobe.slots_for("deepseek", s)
    assert {"models.target","models.keep"}.issubset(slots)
    raw["models"][2]["name"] = "renamed"
    write(raw)
    updated = plugin(bad=bad, replacement="fixed", slots=slots, endpoint=DS)
    assert [m.get("apiKey") for m in updated["models"]] == [None, "untouched", "fixed"]
    assert run()
    assert "deepseek" not in usage.key_status()
    row = next(f for f in ai_routes.routes()["features"] if f["id"] == fid)
    assert row["working_index"] == 1 and row["state"] == "backup" and row["switched_count"] == 1


@pytest.mark.parametrize("failures", [
    ("summaryAI", "visionAI"), ("visionAI",), ("embedAI",), ("summaryAI",), ("visionAI.refine",),
])
def test_shared_key_paste_targets_only_the_failing_account(isolated, failures):
    raw = isolated
    text = {"endpoint": QWEN, "mode": "http", "model": "qwen", "apiKey": "old"}
    raw["models"] = [{**text, "name": "First", "id": "t"},
                     {**text, "name": "Other", "id": "b", "apiKey": "separate"}]
    raw["modelRoutes"]["summary"] = route("t")
    raw["visionAI"] = {**text, "refine": {**text, "apiKey": "separate"}}
    raw["embedAI"] = {**text, "endpoint": QWEN.replace("chat/completions", "embeddings")}
    s = write(raw)
    configs = {"summaryAI": s["models"][0], "visionAI": s["visionAI"],
               "visionAI.refine": s["visionAI"]["refine"], "embedAI": s["embedAI"]}
    for cap in failures:
        ai_health.record(cap, failed(), cfg=configs[cap])
    keys = usage.key_status()
    assert keys["aliyun"].get("entry_ids", []) == (["t"] if "summaryAI" in failures else [])
    detected = {"ok": True, "provider": "aliyun", "name": "Qwen",
                "fills": keyprobe.fills_for("aliyun"), "slots": keyprobe.slots_for("aliyun", s)}
    new = plugin(paste="replacement", detected=detected, keys=keys)
    a, b = ("old", "replacement") if "visionAI.refine" in failures else ("replacement", "separate")
    assert new["models"][0]["apiKey"] == new["visionAI"]["apiKey"] == new["embedAI"]["apiKey"] == a
    assert new["models"][1]["apiKey"] == new["visionAI"]["refine"]["apiKey"] == b


def test_external_balance_and_qwen_binding(isolated, tmp_path, monkeypatch):
    raw = isolated
    f = tmp_path / "credentials.csv"
    f.write_text("ds,dummy-ds\nq,dummy-q\n", encoding="utf8")
    raw["models"] = [{"id":"c","name":"CLI","mode":"cli","command":"demo"},
                     {**api("D","d",""),"keyFile":str(f),"keyField":"ds"},
                     {"id":"q","name":"Q","mode":"http","endpoint":QWEN,"keyFile":str(f),"keyField":"q","model":"demo"}]
    raw["modelRoutes"].update(ask=route("c","d","q"), embed={"enabled":True})
    raw["visionAI"] = {**raw["models"][2], "apiKey": "", "apiKeyEnv":"UNUSED_ENV"}
    s=write(raw)
    assert usage._deepseek_key(s) == "dummy-ds"
    assert providers.resolve("embedAI",s)["apiKey"] == rerank._key(s) == "dummy-q"
    raw["visionAI"]["apiKey"] = "other-account"
    ambiguous = write(raw)
    assert not rerank._key(ambiguous) and not providers.resolve("embedAI", ambiguous)
    raw["visionAI"]["apiKey"] = ""
    raw["rerank"]={"endpoint":"https://else.invalid/other"}
    assert not rerank._key(write(raw))
    raw["embedAI"]={"mode":"off"}
    assert providers.resolve("embedAI",write(raw)) is None
    for url in ("https://proxy.invalid/deepseek", "https://www.api.deepseek.com"):
        raw["models"][1]["endpoint"] = url
        assert not usage._deepseek_key(write(raw))


def test_separate_endpoints_do_not_inherit_unrelated_credentials(isolated, monkeypatch):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "other-account")
    isolated["visionAI"] = {
        "mode": "http", "endpoint": QWEN, "apiKey": "vision-account",
        "refine": {"endpoint": DS, "model": "test", "apiKey": ""},
    }
    isolated["embedAI"] = {"mode": "http", "endpoint": "https://else.invalid/embeddings"}
    s = write(isolated)
    for cap in ("visionAI.refine", "embedAI"):
        assert not providers.resolve_key(providers.raw_config(cap, s))[0]


def test_manual_background_and_test_are_separate(isolated, monkeypatch):
    raw=isolated
    raw["models"]=[api("manual","d","test"),api("background","b","other")]
    raw["modelRoutes"].update(ask=route("d"),classify=route("b",on=False),summary=route("b"))
    raw["budget"]={"allowPaid":False,"dailyYuan":1}
    write(raw)
    http = Mock(return_value=providers.result("ok",'["公园","露营"]'))
    monkeypatch.setattr(text_stream,"http_call",http)
    assert indextree._text_ai_status()["ok"] and not indextree._text_ai_status()["classify_ok"]
    assert indexai.classifier_ai()[0] is None
    assert indexai.estimate()["ai_ok"] and not indexai.estimate(auto=True)["ai_ok"]
    assert topics.expand_keywords("旅行") == ["公园","露营"]
    assert http.call_args.args[2]["id"]=="d"
    raw["modelRoutes"]["ask"]["enabled"]=False
    write(raw)
    assert "概要" in components._ai("ai_text")["row"]["detail"]
    assert pipeline._ai_on(["core"],"summaryAI")
    assert ask.selftest("model","b")["ok"] and http.call_args.args[2]["id"]=="b"
    assert ask.selftest("classify")["ok"]
    assert not config.load()["modelRoutes"]["classify"]["enabled"]
    assert not ask.selftest("model","absent")["ok"]
    assert http.call_count == 3
    raw["modelRoutes"]["classify"]["enabled"]=True
    write(raw)
    cfg,_=indexai.classifier_ai()
    assert indexai._call("test","test",cfg,10)["code"]==budget.CODE
    assert http.call_count == 3


def test_recovery_is_not_backfill(isolated):
    c = {"name":"demo","id":"d","mode":"cli","command":"demo"}
    for sid in ("one","two","three"):
        storage.write_json(storage.object_dir("xiaohongshu",sid)/"meta.json",{"current_version":1})
        ai_health.record("summaryAI",failed(),item_id="xhs-"+sid,cfg=c)
    assert problems.is_open_step("ai.summary")
    ai_health.clear("summaryAI",item_id="xhs-two")
    assert not problems.is_open_step("ai.summary")
    assert set(ai_health.affected("summaryAI"))=={"xhs-one","xhs-three"}
    (storage.object_dir("xiaohongshu","one")/"meta.json").unlink()
    storage.write_json(storage.derived_dir("xiaohongshu","three")/"extracted.json",{"status":"ok","data":{"summary":"done"}})
    assert not ai_health.affected("summaryAI") and "summaryAI" not in ai_health.status()


def test_fresh_install_sync_search_answer_restart(env, capsys, monkeypatch, isolated):
    # The real pipeline calls the archived fixture adapters instead of a reader process.
    raw=isolated
    assert raw["models"]==[] and not any(v["enabled"] for v in raw["modelRoutes"].values())
    raw["setup"].update(selected=["core","reader"],aiSynced=True)
    write(raw)
    env.favs=[_fav(_ids(1)[0])]
    monkeypatch.setattr(components,"check",lambda ids:{"ok":True,"results":[{"item_id":i,"status":"ready"} for i in ids]})
    def child(args, **kwargs):
        if args[0]=="catalog":
            catalog.build()
        elif args[0]=="sync-favorites":
            rc,out=_run(capsys)
            assert rc==0 and len(out["fetched_new"])==1
        else:
            raise AssertionError(args)
        return pipeline.procs.ChildResult(code=0)
    out=pipeline.run(lambda _e:None,child=child,account_check=lambda:("",""),bili_check=lambda:False)
    assert out["ok"],out
    items=ask.load_items()
    assert len(items)==1
    item=items[0]
    assert (storage.vault_root()/item["note"]).is_file()
    assert retrieval.search(item["title"][:4])["results"][0]["item_id"]==item["id"]
    detected={"ok":True,"name":"DeepSeek","fills":{"textAI":{"endpoint":DS,"model":"deepseek-flash"}}}
    raw=plugin(key="fixture",detected=detected,enable="ask")
    assert raw["modelRoutes"]["ask"]["order"]==[raw["models"][0]["id"]]
    assert all(not raw["modelRoutes"][k]["enabled"] for k in ("summary","classify","embed"))
    http=Mock(return_value=providers.result("ok","见收藏原文。[来源1]"))
    monkeypatch.setattr(text_stream,"http_call",http)
    answer=ask.answer("这条笔记说了什么", source_ids=[item["id"]], mode="direct")
    assert answer["status"]=="ok" and answer["sources"][0]["note"]==item["note"],answer
    assert http.called
    reopened=plugin()
    assert reopened["modelRoutes"]==raw["modelRoutes"]
    assert not set(reopened).intersection({"activeModel","textModelOrder","textAI","summaryAI"})
    assert ask.load_items()[0]["id"]==item["id"]
    assert not {"wiki","pwiki"}.intersection(t["name"] for t in mcp_tools.listed_tools())

def test_new_key_does_not_revert_to_a_file_when_cleared(isolated):
    raw=isolated
    raw["models"]=[{**api("D","d",""),"keyFile":"ignored.csv","keyField":"old","apiKeyEnv":"OLD_KEY"}]
    raw["modelRoutes"]["ask"]=route("d")
    write(raw)
    new=plugin(bad={"caps":["textAI"],"entry_ids":["d"]},slots=["models.d"],endpoint=DS,replacement="updated")
    assert not set(new["models"][0]).intersection({"keyFile","keyField","keyPool","apiKeyEnv"})
    new["models"][0]["apiKey"]=""
    assert providers.resolve("textAI",write(new)) is None


def test_missing_cli_setup_matches_menu(isolated,monkeypatch):
    missing={"name":"absent","id":"fake","mode":"cli","command":"missing-synthetic-command"}
    isolated["models"]=[missing]
    isolated["modelRoutes"]["ask"]=route("fake")
    monkeypatch.setenv("PATH","")
    s=write(isolated)
    assert not config.ai_table(s)["readiness"]["fake"]["usable"]
    assert not components._ai("ai_text")["installed"]
    assert ai_routes.routes(s)["features"][0]["state"]=="down"


def test_hidden_wiki_not_injected_or_callable(isolated):
    from link_brain.remote.policy import Denied
    isolated["features"]={"personalWiki":False,"categoryWiki":True}
    s=write(isolated)
    assert not ask.personal_wiki_hits("test",s)
    assert not ({"wiki","pwiki"} & {t["name"] for t in mcp_tools.listed_tools()})
    for tool in ("wiki","pwiki"):
        with pytest.raises(Denied):
            mcp_tools.call(None,tool,{})


def test_manual_index_never_unblocks_automatic_paid_retry(isolated,monkeypatch):
    raw=isolated
    raw["models"]=[{"id":"c","name":"First","mode":"cli","command":"demo"},api("paid","d","fixture")]
    raw["modelRoutes"].update(ask=route("c","d"),classify=route("d",on=False))
    write(raw)
    monkeypatch.setattr(text_stream,"cli_call",lambda *a:providers.result("failed",code="TRANSIENT.NETWORK"))
    cfg,why=indextree.text_ai()
    assert cfg and not why
    assert indexai._call("a","b",cfg,30)["code"]==budget.CODE
    assert not text_stream.http_call.called
