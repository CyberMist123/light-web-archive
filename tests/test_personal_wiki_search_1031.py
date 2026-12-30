"""10-31 个人 Wiki 进检索：personal_wiki_search（search / get）、MCP pwiki、问收藏把 Wiki 命中放进提示词。
全部合成数据、隔离 vault；模型一律 mock，不联网。"""
from __future__ import annotations

from pathlib import Path

import pytest

from link_brain import ask, personal_wiki as pw, personal_wiki_search as pws, storage
from link_brain import mcp_tools as mt
from link_brain.remote.policy import Denied, Policy

from test_ask_ui2_1004 import _setup


PAGES = [
    ("pw-aaaaaaaaaaaa01", "住宿偏好", ["travel"], "住酒店优先选离地铁近的，安静比便宜重要。\n\n不住青旅。"),
    ("pw-aaaaaaaaaaaa02", "辣椒酱清单", ["food"], "## 我的结论\n\n超市里那款蒜蓉辣椒酱最好吃，配面条。\n\n- [ ] 试一下老干妈新款"),
    ("pw-aaaaaaaaaaaa03", "机场交通", ["travel"], "到市区我习惯坐机场快线，比打车稳。参考 [交通攻略 0](lwa:t0)。"),
]


def write_pages(vault: Path, pages=PAGES) -> Path:
    root = vault / pw.DIR_NAME
    root.mkdir(parents=True, exist_ok=True)
    for pid, title, tags, body in pages:
        text = pw.render_page({"id": pid, "title": title, "role": "page", "tags": tags, "created": "2026-10-30T10:00:00+08:00",
                               "updated": "2026-10-30T10:00:00+08:00", "body": body, "extra": []})
        (root / pw.file_name_for(title, pid)).write_text(text, encoding="utf-8")
    return root


@pytest.fixture
def vault(tmp_path, monkeypatch):
    v = tmp_path / "vault"
    (v / "_archive").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv(storage.ENV_VAULT, str(v))
    return v


# ---------------------------------------------------------------- search / get

def test_search_hits_title_tag_and_body_with_snippet(vault):
    write_pages(vault)
    rows = pws.search("住宿", storage.vault_root())
    assert rows and rows[0]["title"] == "住宿偏好" and rows[0]["file"].endswith(".md")
    assert set(rows[0]) >= {"id", "title", "tags", "snippet", "score", "file"}
    # 正文命中：摘要在命中附近
    rows = pws.search("蒜蓉辣椒酱", storage.vault_root())
    assert rows[0]["id"] == "pw-aaaaaaaaaaaa02" and "蒜蓉辣椒酱" in rows[0]["snippet"] and len(rows[0]["snippet"]) <= pws.SNIPPET_CHARS + 2
    # 长问句（中文不分词）：靠 2 字片段 + 最长连续片段，过问收藏的门槛
    rows = pws.search("澳洲有什么好吃的超市辣椒酱推荐", storage.vault_root(), min_score=pws.ASK_MIN_SCORE)
    assert [r["title"] for r in rows][:1] == ["辣椒酱清单"]
    # 标签原样出现在问句里
    assert pws.search("travel 有哪些", storage.vault_root())[0]["tags"] == ["travel"]


def test_search_misses_and_noise_words_do_not_match(vault):
    write_pages(vault)
    assert pws.search("量子计算", storage.vault_root()) == []
    assert pws.search("", storage.vault_root()) == [] and pws.search("   ", storage.vault_root()) == []
    assert pws.search("什么怎么", storage.vault_root()) == []        # 全是虚词片段
    # 问收藏门槛：只沾到一两个字的不要
    assert pws.search("周末去哪里爬山", storage.vault_root(), min_score=pws.ASK_MIN_SCORE) == []


def test_search_works_without_index_and_without_wiki_dir(vault):
    assert pws.search("住宿", storage.vault_root()) == [] and pws.list_pages(storage.vault_root()) == [] and pws.get("住宿偏好", storage.vault_root()) is None
    write_pages(vault)
    assert not pw.index_path(vault).exists()      # 索引缺了：现扫目录
    assert pws.search("住宿", storage.vault_root())[0]["title"] == "住宿偏好"
    # Obsidian 里新建、没有文件头的页也认
    (vault / pw.DIR_NAME / "露营装备.md").write_text("帐篷要买双层的。\n", encoding="utf-8")
    hit = pws.search("帐篷", storage.vault_root())[0]
    assert hit["title"] == "露营装备" and hit["id"].startswith("pf-")


def test_get_by_id_or_title(vault):
    write_pages(vault)
    page = pws.get("pw-aaaaaaaaaaaa03", storage.vault_root())
    assert page["title"] == "机场交通" and "机场快线" in page["body"] and page["tags"] == ["travel"]
    assert pws.get("辣椒酱清单", storage.vault_root())["id"] == "pw-aaaaaaaaaaaa02"
    assert pws.get("不存在的页", storage.vault_root()) is None and pws.get("", storage.vault_root()) is None


# ---------------------------------------------------------------- MCP pwiki

def ctx(vault, folders=("@xhs",), local=False):
    return mt.Ctx(policy=Policy.build(vault, list(folders)), local=local, who="测试", allow_model=True)


def test_mcp_pwiki_registered_and_described():
    assert "pwiki" in mt.NAMES and "pwiki" in mt.HANDLERS
    tool = next(t for t in mt.TOOLS if t["name"] == "pwiki")
    assert "优先于收藏原文" in tool["description"] and tool["annotations"]["readOnlyHint"] is True
    assert tool["inputSchema"]["additionalProperties"] is False


@pytest.fixture
def wiki_enabled(monkeypatch):
    monkeypatch.setattr(ask.ai_config, "features", lambda raw=None: {"personalWiki": True})


def test_mcp_pwiki_list_search_and_read(vault, wiki_enabled):
    write_pages(vault)
    c = ctx(vault, folders=("PersonalWiki",))
    listed = mt.call(c, "pwiki", {})
    assert listed["count"] == 3 and {p["title"] for p in listed["pages"]} == {"住宿偏好", "辣椒酱清单", "机场交通"}
    assert set(listed["pages"][0]) == {"id", "title", "role", "tags", "lead", "updated"}
    found = mt.call(c, "pwiki", {"query": "辣椒酱"})
    assert found["found"] >= 1 and found["results"][0]["title"] == "辣椒酱清单"
    assert found["results"][0]["file"].startswith("PersonalWiki/")   # 远程：不露本机路径
    page = mt.call(c, "pwiki", {"id": "pw-aaaaaaaaaaaa01"})
    assert page["title"] == "住宿偏好" and "安静比便宜重要" in page["text"] and page["next_offset"] is None
    part = mt.call(c, "pwiki", {"id": "住宿偏好", "max_chars": 5})
    assert len(part["text"]) == 5 and part["next_offset"] == 5
    local = mt.call(ctx(vault, local=True), "pwiki", {"id": "住宿偏好"})
    assert Path(local["file"]).is_absolute()
    with pytest.raises(Denied) as e:
        mt.call(c, "pwiki", {"id": "没有这页"})
    assert e.value.code == "NOT_FOUND"


def test_mcp_pwiki_needs_open_library(vault, wiki_enabled):
    write_pages(vault)
    with pytest.raises(Denied) as e:
        mt.call(ctx(vault, folders=()), "pwiki", {})
    assert e.value.code == "NOT_OPEN"
    assert mt.call(ctx(vault, folders=("PersonalWiki",)), "pwiki", {})["count"] == 3
    with pytest.raises(Denied):
        mt.call(ctx(vault), "pwiki", {})
    assert mt.call(ctx(vault, local=True), "pwiki", {"query": "量子计算"})["found"] == 0


# ---------------------------------------------------------------- 问收藏注入

def test_ask_returns_numbered_wiki_evidence(monkeypatch, tmp_path, wiki_enabled):
    seen = _setup(monkeypatch, tmp_path)
    write_pages(tmp_path)
    r = ask.answer("机场到市区怎么走")
    _prompt, material = seen[-1]
    assert "机场快线" in material
    assert r["status"] == "ok" and r["wiki"] == [{"id": "pw-aaaaaaaaaaaa03", "title": "机场交通"}]
    src = next(s for s in r["sources"] if s.get("source_kind") == "wiki")
    assert src["note"].startswith("PersonalWiki/") and src["note"].endswith(".md")
    assert f"[来源{src['citation']}] 机场交通" in material
    assert src["id"] in r["source_ids"]


def test_ask_without_wiki_hit_or_switched_off_is_unchanged(monkeypatch, tmp_path):
    seen = _setup(monkeypatch, tmp_path)
    r = ask.answer("机场到市区怎么走")          # 没有 PersonalWiki 目录
    assert "【用户的 Wiki" not in seen[-1][1] and "wiki" not in r
    write_pages(tmp_path)
    monkeypatch.setattr(ask.ai_config, "load",
                        lambda: ask.ai_config._deep_merge(ask.ai_config.DEFAULTS, {"retrieval": {"personalWiki": False}}))
    r = ask.answer("机场到市区怎么走")
    assert "【用户的 Wiki" not in seen[-1][1] and "wiki" not in r and r["status"] == "ok"


def test_ask_wiki_error_does_not_break_answer(monkeypatch, tmp_path, wiki_enabled):
    seen = _setup(monkeypatch, tmp_path)
    write_pages(tmp_path)

    def boom(*a, **k):
        raise RuntimeError("Wiki 读坏了")
    monkeypatch.setattr(pws, "search", boom)
    r = ask.answer("机场到市区怎么走")
    assert r["status"] == "ok" and "wiki" not in r and "【用户的 Wiki" not in seen[-1][1] and "【证据】" in seen[-1][1]


def test_only_wiki_hit_and_explicit_scope(monkeypatch, tmp_path, wiki_enabled):
    seen = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(ask, "load_items", lambda: [])
    write_pages(tmp_path)
    reply = ask.answer("机场到市区怎么走")
    assert reply["source_ids"] == ["pw-aaaaaaaaaaaa03"] and "机场快线" in seen[-1][1]
    assert ask.answer("它怎么走", source_ids=reply["source_ids"])["source_ids"] == reply["source_ids"]
    for kwargs in ({"source_ids":[]}, {"exclude_ids":reply["source_ids"]}, {"allow_wiki":False}):
        assert not ask.answer("机场到市区怎么走", **kwargs)["sources"]


def test_wiki_toggle_and_remote_grants(tmp_path, monkeypatch):
    from link_brain import ai_config, retrieval
    seen = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(ask, "load_items", lambda: [])
    write_pages(tmp_path)
    config = tmp_path / "plugin-settings.json"
    monkeypatch.setattr(ai_config, "data_json_path", lambda: config)
    shared = ctx(tmp_path, folders=("@xhs", "PersonalWiki"))
    public = ctx(tmp_path)
    local = ctx(tmp_path, local=True)
    for enabled in (False, True, False):
        storage.write_json(config, {"features":{"personalWiki":enabled}})
        assert bool(retrieval.search("机场交通")["results"]) == enabled
        assert ("pwiki" in [t["name"] for t in mt.remote_tools("read", shared.policy)]) == enabled
        assert "pwiki" not in [t["name"] for t in mt.remote_tools("read", public.policy)]
        assert bool(mt.call(local, "search", {"query":"机场交通"})["results"]) == enabled
        assert bool(mt.call(shared, "ask", {"question":"机场到市区怎么走"})["sources"]) == enabled
        assert not mt.call(public, "ask", {"question":"机场到市区怎么走"})["sources"]
        assert not mt.call(public, "lb_search", {"query":"机场交通"})["results"]
        if enabled:
            page = mt.call(shared, "pwiki", {"id":"机场交通"})
            assert "机场快线" in page["text"]
            assert shared.policy.allowed_file(page["file"])
            assert not public.policy.allowed_file(page["file"])
        else:
            assert "PersonalWiki" not in shared.policy.roots()
            assert not mt.call(shared, "search", {"query":"机场交通"})["results"]
            with pytest.raises(Denied):
                mt.call(shared, "pwiki", {})
            with pytest.raises(Denied):
                mt.call(shared, "files", {"path":"PersonalWiki"})
    assert not shared.policy.allowed_file(page["file"])
    assert len(seen) == 1

def test_cli_search_needs_opt_in(vault, monkeypatch, capsys):
    import json
    from link_brain import ai_config
    write_pages(vault)
    config = vault / "settings.json"
    monkeypatch.setattr(ai_config, "data_json_path", lambda: config)
    assert pw.main_fast(["list"]) == 2
    assert json.loads(capsys.readouterr().out)["code"] == "DISABLED"
    storage.write_json(config, {"features": {"personalWiki": True}})
    assert pw.main_fast(["search", "--", "机场交通"]) == 0
    assert json.loads(capsys.readouterr().out)["results"][0]["title"] == "机场交通"


def test_revoked_wiki_context_not_replayed_from_thread(tmp_path, monkeypatch):
    from link_brain import ai_config
    seen = _setup(monkeypatch, tmp_path, answer="私有偏好测试 [来源1]")
    config = tmp_path / "plugin-settings.json"
    monkeypatch.setattr(ai_config, "data_json_path", lambda: config)
    storage.write_json(config, {"features": {"personalWiki": True}})
    write_pages(tmp_path)
    initial = ask.answer("机场到市区怎么走", mode="direct")
    assert initial["wiki"] and initial["turn_id"]
    storage.write_json(config, {"features": {"personalWiki": False}})
    seen.clear()
    result = ask.answer("机场交通", thread_id=initial["thread_id"], mode="direct")
    assert seen and not result.get("wiki")
    assert all("私有偏好测试" not in material for _, material in seen)

@pytest.mark.parametrize("ident", ["tr-stay", "aios-7", "airport", None])
def test_wiki_ids_are_opaque_through_followup_and_revocation(tmp_path, monkeypatch, ident):
    from link_brain import ai_config, ask_turns
    seen = _setup(monkeypatch, tmp_path, answer="私密结论 [来源1]")
    monkeypatch.setattr(ask, "load_items", lambda: [])
    config = tmp_path / "settings.json"
    monkeypatch.setattr(ai_config, "data_json_path", lambda: config)
    storage.write_json(config, {"features": {"personalWiki": True}, "mcpFeatures": {"annotations": True}})   # 插件里问的那轮能看批注，AI 也得能看才接得上
    if ident:
        write_pages(tmp_path, [(ident, "私有机场交通", [], "机场交通要坐机场快线")])
    else:
        root = tmp_path / "PersonalWiki"
        root.mkdir()
        (root / "私有机场交通.md").write_text("机场交通要坐机场快线", encoding="utf-8")
        ident = pws.list_pages(tmp_path)[0]["id"]
        assert ident.startswith("pf-")
    local = ctx(tmp_path, local=True)
    remote = ctx(tmp_path)
    first = ask.answer("机场交通", mode="direct")
    assert first["source_ids"] == [ident]
    tid = first["thread_id"]
    assert ask.answer("需要提前买票吗", thread_id=tid)["source_ids"] == [ident]
    for field in ("source_ids", "pin_ids"):
        reply = ask.answer("需要提前买票吗", **{field: [ident]})
        assert reply["source_ids"] == [ident]
    args = {"question":"那第一篇呢", "thread_id":tid}
    assert mt.call(local, "ask", args)["source_ids"] == [ident]
    assert "私有机场交通" not in str(mt.call(remote, "ask", args))
    context = {"previous_question": "机场交通", "source_ids": [ident]}
    bare = {"question": "那第一篇呢", "context": context}
    new_client = ctx(tmp_path, folders=("@xhs", "PersonalWiki"))
    new_client.who = "another-connection"
    assert mt.call(new_client, "ask", bare)["source_ids"] == [ident]
    assert "私有机场交通" not in str(mt.call(remote, "ask", bare))
    assert ask_turns.get(first["turn_id"])["wiki_ids"] == [ident]
    storage.write_json(config, {"features": {"personalWiki": False}})
    seen.clear()
    assert "私有机场交通" not in str(mt.call(local, "ask", args))
    assert not ask.answer("继续", parent_turn_id=first["turn_id"])["sources"]
    assert not seen


def test_old_turn_without_source_metadata_cannot_replay_private_text(tmp_path, monkeypatch):
    from link_brain import ask_turns
    seen = _setup(monkeypatch, tmp_path)
    ask_turns.record("legacy", {"thread_id":"old", "ids":["tr-stay"], "head":"旧的私密结论",
                     "q":"旧问题", "ordered_sources":[{"id":"tr-stay", "n":1, "title":"隐私标题"}]})
    reply = mt.call(ctx(tmp_path), "ask", {"thread_id":"old","question":"那第一篇呢"})
    assert "隐私标题" not in str(reply)
    ask.answer("机场交通", mode="direct", thread_id="old")
    assert seen and all("旧的私密结论" not in material for _, material in seen)
