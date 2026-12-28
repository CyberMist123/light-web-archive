"""只用合成配置。命令行、HTTP 都不连接真实模型。"""
import json
import sys
import time

import pytest

from link_brain import ai_config, ai_routes, ask, budget, indexai, indextree, llm, providers, text_stream, usage

_summary_call = llm.call_model


@pytest.fixture
def chain(monkeypatch):
    primary = {"mode": "cli", "command": "opencode run --pure -m opencode/demo-free"}
    fallback = {"mode": "cli", "command": "agy --model demo"}
    settings = ai_config._deep_merge(ai_config.DEFAULTS, {
        "textAI": {**fallback, "model": "old-name"},
        "summaryAI": {**primary, "model": "old-summary", "fallback": fallback},
        "activeModel": "OC",
        "textModelOrder": ["OC", "AG", "DS"],
        "models": [{"name": "OC", **primary}, {"name": "AG", **fallback},
                   {"name": "DS", "mode": "http", "model": "deepseek-flash",
                    "apiKey": "synthetic", "endpoint": "https://api.deepseek.com/v1/chat/completions"}],
        "budget": {"dailyYuan": 1},
    })
    monkeypatch.setattr(ai_config, "load", lambda: settings)
    monkeypatch.setattr(text_stream, "_quota_until", {})
    monkeypatch.setattr(llm, "call_model", _summary_call)
    monkeypatch.setattr(budget, "spent_today", lambda **kw: 0)
    monkeypatch.setattr(text_stream, "http_call", lambda *a: pytest.fail("unexpected HTTP"))
    monkeypatch.setattr(text_stream, "cli_call", lambda *a: pytest.fail("unexpected CLI"))
    return settings


def test_dropdown_and_background(chain):
    assert ai_routes._chains(chain)["ask"][0]["command"].startswith("opencode ")
    assert [usage.model_name(c) for c in ai_routes._chains(chain)["ask"]] == [
        "opencode opencode/demo-free", "agy demo", "deepseek-flash"]
    chain["activeModel"] = "AG"
    assert indextree.text_ai()[0]["model"] == "agy demo"
    assert indexai.classifier_ai()[0]["model"] == "opencode opencode/demo-free"
    assert indexai.facet_ai()[0]["model"] == "opencode opencode/demo-free"
    assert not ai_config.text_backups(indextree.text_ai()[0])
    chain.pop("textModelOrder")
    assert indexai.classifier_ai()[0]["model"] == "agy demo"


def test_live_stderr_stops_quota_before_timeout(monkeypatch):
    monkeypatch.setattr(text_stream, "_prog", lambda x: "opencode")
    cmd = [sys.executable, "-c", "import sys,time; print('Free usage limit reached',file=sys.stderr,flush=True); time.sleep(12)", "run"]
    t = time.monotonic()
    res = text_stream.cli_call("a", "b", {"command": cmd, "timeoutSec": 9})
    assert res["code"] == "NEEDS_HUMAN.QUOTA_EXCEEDED"
    assert time.monotonic() - t < 8


def test_probe_never_claims_backup_as_primary(chain, monkeypatch):
    seen = []
    def invoke(i, t, cfg, delta):
        seen.append(usage.model_name(cfg))
        if seen[-1] == "agy demo":
            return providers.result("ok", "ok")
        return providers.result("failed", code="NEEDS_HUMAN.QUOTA_EXCEEDED", error="no quota")
    monkeypatch.setattr(text_stream, "cli_call", invoke)
    assert not ask.selftest("text")["ok"]
    assert len(seen) == 1
    assert ask.call_text("a", "b", ai_config.with_model(chain))["used_model"] == "agy demo"
    assert len(seen) == 2
    assert not ask.selftest("summary")["ok"]
    assert seen[-1].startswith("opencode")


@pytest.mark.parametrize("spent", [0, 1])
def test_paid_last_respects_daily_cap_even_in_chat(chain, monkeypatch, spent):
    seen = []
    def invoke(i, t, cfg, delta):
        seen.append(usage.model_name(cfg))
        if cfg["mode"] == "http":
            return providers.result("ok", "yes")
        return providers.result("failed", code="TRANSIENT.STEP_TIMEOUT")
    monkeypatch.setattr(text_stream, "cli_call", invoke)
    monkeypatch.setattr(text_stream, "http_call", invoke)
    monkeypatch.setattr(budget, "spent_today", lambda fresh: spent)
    res = ask.call_text("a", "b", ai_config.with_model(chain))
    assert seen == ["opencode opencode/demo-free", "agy demo"] + ([] if spent else ["deepseek-flash"])
    assert res["code"] == ("TRANSIENT.BUDGET" if spent else "")
    assert "synthetic" not in json.dumps(res)


def test_no_second_answer_after_output(chain, monkeypatch):
    seen = []
    def invoke(i,t,cfg,delta):
        delta("partial")
        return providers.result("failed", code="TRANSIENT.STEP_TIMEOUT")
    monkeypatch.setattr(text_stream, "cli_call", invoke)
    text_stream.call("a", "b", indexai.classifier_ai()[0], seen.append)
    assert seen == ["partial"]


def test_auth_error_stops_new_batches():
    meter = indexai.Meter("mock")
    def work(n):
        meter.add(providers.result("failed", code="NEEDS_HUMAN.AUTH_FAILED"))
    assert len(list(indexai._pool_map(work, [(i,) for i in range(12)], meter, workers=1))) == 1


def test_summary_order_and_attribution(chain, tmp_path, monkeypatch):
    from test_llm import setup_env, cli, _ids, GOOD_PAYLOAD
    setup_env(tmp_path, monkeypatch)
    cli.main(["ingest", "https://example.invalid/share"])
    _, source, key = _ids(tmp_path)
    monkeypatch.setattr(ai_config, "load", lambda: chain)
    called = []
    def invoke(i,t,cfg,delta):
        called.append(usage.model_name(cfg))
        if called[-1] == "agy demo":
            return providers.result("ok", json.dumps(GOOD_PAYLOAD))
        return providers.result("failed", code="NEEDS_HUMAN.QUOTA_EXCEEDED")
    monkeypatch.setattr(text_stream, "cli_call", invoke)
    result = llm.extract(source, key, force=True)
    assert result["model"] == "agy demo" and result["status"] == "ok"
    assert called == ["opencode opencode/demo-free", "agy demo"]
