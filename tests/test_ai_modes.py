"""「查资料 / 一起看」：没让看的东西，搜索、问收藏、直接读路径都带不出来。"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from link_brain import ask, domain, mcp_tools, note, semantic, storage
from link_brain.remote.policy import Denied, Policy
from test_mcp_participation import ACTOR, library, preferences, stdio  # noqa: F401

PAGE = (Path(__file__).resolve().parents[1] / "obsidian-plugins/link-brain-actions/mcp-modes.js").read_text("utf-8")
ROWS = re.findall(r"^  \['(\w+)', '([^']+)', '[^']+', (true|false), '(\w+)'\],", PAGE, re.M)
LOOKUP = {k for k, _, _, g in ROWS if g == "find"}
TOGETHER = LOOKUP | {k for k, _, _, g in ROWS if g in ("video", "talk")}


def mode(keys):
    preferences({k: k in keys for k in mcp_tools.MCP_DEFAULTS}, features={"personalWiki": True})


def ctx(*folders):
    return mcp_tools.Ctx(Policy.build(storage.vault_root(), ["@xhs", *folders]), local=True, actor=ACTOR)


def _note(item_id, *rows):
    note.save_notes(*domain.parse_item_id(item_id), {"annotations": list(rows)})


def test_presets_hold_what_the_cards_promise():
    assert len(ROWS) == 29 and {k: n for k, n, *_ in ROWS} == mcp_tools.FEATURE_NAMES
    assert LOOKUP == {"search", "read", "image", "recent", "index", "topics_read", "selections_read",
                      "guide", "skills"}   # search 的说明书在 guide 里，得一起开
    assert LOOKUP == set(mcp_tools.LOOKUP)
    assert TOGETHER - LOOKUP == {"browse", "annotations", "whats_new", "timeline", "frame", "comment", "danmaku",
                                 "mention", "delete_annotation"}


def test_lookup_never_surfaces_notes_through_search_or_ask(library, monkeypatch):
    target = library["none"]
    _note(target, {"id": "n", "text": "紫铜风铃鸟只在批注里", "ts": "2026-12-01T00:00:00.000Z"})
    find = lambda: mcp_tools.call(ctx(), "search", {"query": "紫铜风铃鸟"})["results"]
    mode(TOGETHER)
    assert any("紫铜" in h["text"] for r in find() for h in r["hits"])
    seen = []
    monkeypatch.setattr(ask, "answer", lambda *a, **kw: seen.append(ask.load_items()) or {"status": "ok", "markdown": "答"})
    mode(LOOKUP | {"ask"})
    assert "紫铜" not in str(find())
    mcp_tools.call(ctx(), "ask", {"question": "紫铜风铃鸟"})
    assert seen and "紫铜" not in str(seen[0])
    # 插件里自己搜不受影响，关掉之后也不会残留
    assert "紫铜" in str([it.get("search_fields") for it in ask.load_items()]) and not note.HIDDEN.get()


def test_semantic_hits_skip_private_chunks(tmp_path, monkeypatch):
    np = pytest.importorskip("numpy")
    db = tmp_path / "semantic.db"
    db.write_bytes(b"x")
    monkeypatch.setattr(semantic, "db_path", lambda: db)
    monkeypatch.setattr(semantic, "_load_matrix", lambda model: (np.array([[1.0, 0], [0.2, 1]]), [("a", "notes", "悄悄话"), ("a", "body", "正文")]))
    monkeypatch.setattr(semantic, "query_vector", lambda q, **kw: np.array([1.0, 0]))
    assert semantic.query_hits("x")["a"]["chunks"][0]["text"] == "悄悄话"
    token = note.HIDDEN.set(True)
    try:
        assert [c["text"] for c in semantic.query_hits("x")["a"]["chunks"]] == ["正文"]
    finally:
        note.HIDDEN.reset(token)


def test_mention_alone_shows_only_that_thread(library):
    target = library["none"]
    _note(target, {"id": "at", "text": f"@{ACTOR} 看这个", "ts": "2026-12-01T00:00:00.000Z", "to_fable": True},
          {"id": "other", "text": "不相干的私话", "ts": "2026-12-01T00:00:00.000Z"},
          {"id": "re", "text": "别人接的话", "ts": "2026-12-01T00:00:00.000Z", "reply_to": "at"})
    mode({"mention", "read"})
    opened = mcp_tools.call(ctx(), "annotations", {"action": "open", "id": target, "annot_id": "at"})
    assert [a["id"] for a in opened["annotations"]] == ["at", "re"] and "不相干" not in str(opened)
    with pytest.raises(Denied):
        mcp_tools.call(ctx(), "annotations", {"action": "list", "id": target})


def test_closed_folders_and_wiki_are_closed_everywhere(library):
    root = storage.vault_root()
    for folder, text in (("随记", "琥珀灯塔 随记正文"), ("PersonalWiki", "琥珀灯塔 日记正文")):
        (root / folder).mkdir(exist_ok=True)
        (root / folder / "一页.md").write_text(text, encoding="utf-8")
    c = ctx("随记", "PersonalWiki")
    paths = lambda: str(mcp_tools.call(c, "search", {"query": "琥珀灯塔"})["results"])
    mode(LOOKUP)
    assert "一页" not in paths()
    for path in ("随记/一页.md", "PersonalWiki/一页.md"):
        with pytest.raises(Denied):
            mcp_tools.call(c, "read", {"path": path})
    mode(LOOKUP | {"files"})
    assert "随记" in paths() and "PersonalWiki" not in paths()
    assert "随记正文" in mcp_tools.call(c, "files", {"path": "随记/一页.md"})["text"]
    with pytest.raises(Denied):
        mcp_tools.call(c, "files", {"path": "PersonalWiki/一页.md"})
    assert "PersonalWiki" not in str(mcp_tools.call(c, "files", {})["entries"])


def test_lookup_search_never_calls_paid_vectors(library, monkeypatch):
    from link_brain.remote import tools as rtools
    used = []
    real = rtools._library_candidates
    monkeypatch.setattr(rtools, "_library_candidates", lambda *a, **kw: used.append(kw["semantic"]) or real(*a, **{**kw, "semantic": False}))
    for keys in (LOOKUP, LOOKUP | {"ask"}):
        mode(keys)
        mcp_tools.call(ctx(), "search", {"query": "合成"})
    assert used == [False, True]


def test_name_comes_from_the_connection_then_settings_then_ai(library, monkeypatch):
    monkeypatch.delenv("LINK_BRAIN_AI_NAME", raising=False)
    target = library["none"]
    write = {k: True for k in TOGETHER}
    with stdio("") as (_, tool):
        for name, by in (("", "ai:ai"), ("小满", "ai:小满")):          # 设置里改名字，不用重连
            preferences(write, mcpName=name)
            got = tool("annotations", action="comment", id=target, text="留言" + by)[0]["annotation"]
            assert (got["author"], got["by"]) == (name or "AI", by)
        _note(target, {"id": "at", "text": "@小满 看这个", "ts": "2026-12-01T00:00:00.000Z"})
        assert [m["annot_id"] for m in tool("annotations", action="pending")[0]["mentions"]] == ["at"]
    with stdio() as (_, tool):                                         # 连接自己带了名字的优先
        assert tool("annotations", action="comment", id=target, text="带名字的")[0]["annotation"]["author"] == ACTOR
    # 没打开的时候，有没有名字都写不了
    mode(LOOKUP)
    with stdio("") as (rpc, tool):
        assert not {"annotations", "whats_new", "media_job"} & {t["name"] for t in rpc("tools/list")["tools"]}
        assert tool("annotations", action="comment", id=target, text="x")[0]["error"] == "DISABLED"


def test_installer_seeds_lookup_only_for_a_new_library(library):
    from link_brain import ai_config
    from link_brain.setup.common import apply_settings_patch
    path = ai_config.data_json_path()
    path.unlink(missing_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    assert apply_settings_patch({"ocr": {"mode": "local"}})["written"]
    assert {k for k, v in mcp_tools._mcp_features().items() if v} == LOOKUP
    storage.write_json(path, {"nickname": "老用户"})
    apply_settings_patch({"ocr": {"mode": "local"}})
    assert mcp_tools._mcp_features() == mcp_tools.MCP_DEFAULTS and "mcpFeatures" not in storage.read_json(path)


def _secret_note(library):
    target = library["none"]
    _note(target, {"id": "n", "text": "SECRET", "ts": "2026-12-01T00:00:00.000Z"})
    return note.notes_path(*domain.parse_item_id(target)).relative_to(storage.vault_root()).as_posix()


def test_notes_file_stays_closed_however_the_path_is_written(library):
    """GPT 验收时复现：路径末尾多一个空格就绕过了检查。"""
    path = _secret_note(library)
    mode(LOOKUP | {"files"})
    remote = mcp_tools.remote_context("read", ctx().policy)
    variants = (path, path + " ", " " + path, path + ".", path.replace("notes", "NOTES"), path.replace("/", "\\"), "./" + path,
                path.replace("/notes.json", "//notes.json"), str(storage.vault_root() / path), path + "\t", path + "::$DATA")
    for c in (ctx(), remote):
        for tool in ("files", "read", "list"):
            for p in variants:
                try:
                    assert "SECRET" not in str(mcp_tools.call(c, tool, {"path": p})), (tool, p)
                except Denied:
                    pass
    mode(LOOKUP | {"files", "annotations"})
    assert "SECRET" in str(mcp_tools.call(ctx(), "files", {"path": path}))


def test_followups_do_not_revive_answers_that_could_quote_notes(library, monkeypatch):
    from link_brain import ask_turns
    seen = []
    monkeypatch.setattr(ask, "answer", lambda q, **kw: seen.append(kw) or {"status": "ok", "markdown": "答", "history": kw.get("history")})
    old = {"thread_id": "old", "who": ACTOR, "q": "以前问的", "head": "SECRET", "ordered_sources": []}
    assert ask_turns.record("before", dict(old))
    mode(LOOKUP | {"ask"})
    for args in ({"question": "再说说细节", "thread_id": "old"}, {"question": "再说说细节"}):
        assert "SECRET" not in str(mcp_tools.call(ctx(), "ask", args))
    assert "SECRET" not in str(seen)
    token = note.HIDDEN.set(True)
    try:
        assert ask_turns.get("before") is None and ask_turns.latest_in_thread("old") is None
        ask_turns.record("after", {**old, "thread_id": "new", "head": "没用到批注的回答"})
        assert ask_turns.latest_in_thread("new")["head"] == "没用到批注的回答"      # 关着的时候问的，照样能追问
    finally:
        note.HIDDEN.reset(token)
    assert ask_turns.get("before")["head"] == "SECRET"                                # 记录没删，插件里自己用照旧


def test_no_tool_name_reaches_paid_vectors_in_lookup(library, monkeypatch):
    from link_brain import retrieval
    seen = []
    monkeypatch.setattr(retrieval, "semantic_hits", lambda q, *a, **k: seen.append(q))
    monkeypatch.setattr(retrieval, "semantic_hits_all", lambda q, *a, **k: seen.append(q), raising=False)
    monkeypatch.setattr(semantic, "query_vector", lambda q, **kw: seen.append(q))
    mode(LOOKUP)
    for tool, args in (("search", {"query": "合成 视频"}), ("lb_search", {"query": "合成 视频"}), ("lb_retrieve", {"question": "合成 视频"}),
                       ("topics", {"action": "list"})):
        mcp_tools.call(ctx(), tool, args)
    assert not seen
    mode(LOOKUP | {"ask"})                       # 反过来：让用问答模型时确实会走到，上面不是假绿
    mcp_tools.call(ctx(), "lb_retrieve", {"question": "合成 视频"})
    assert seen


GONE = object()


@pytest.mark.parametrize("keys", [frozenset(), frozenset({"search", "read"}), frozenset(LOOKUP), frozenset(TOGETHER)], ids=["全关", "两项", "查资料", "一起看"])
@pytest.mark.parametrize("broken", ["{", "[]", "", '{"mcpFeatures": null}', '{"mcpFeatures": []}', '{"mcpFeatures": "x"}', GONE])
def test_broken_or_missing_settings_keep_the_last_choice(library, broken, keys):
    from link_brain import ai_config
    mode(keys)
    assert {k for k, v in mcp_tools._mcp_features().items() if v} == keys
    path = ai_config.data_json_path()
    good = path.read_bytes()
    path.unlink() if broken is GONE else path.write_text(broken, encoding="utf-8")
    for restarted in (False, True):
        if restarted:
            mcp_tools._COPY.clear(), mcp_tools._UNSAVED.clear()
        assert {k for k, v in mcp_tools._mcp_features().items() if v} == keys
    path.write_bytes(good.replace(b'"search": false', b'"search": true'))      # 设置好了，马上跟上
    assert mcp_tools._mcp_features()["search"] is True


def test_library_in_a_subfolder_without_a_record_gets_lookup_only(tmp_path, monkeypatch):
    """收藏库是 Obsidian 库的子文件夹：插件在上一层，设置不见了会换位置找，不能因此当成没装过插件。"""
    from link_brain import ai_config
    vault = tmp_path / "库" / "资料" / "收藏"
    (vault / "_archive").mkdir(parents=True)
    monkeypatch.setenv("LINK_BRAIN_VAULT", str(vault))
    monkeypatch.delenv("LINK_BRAIN_OBSIDIAN_DIR", raising=False)
    on = lambda: {k for k, v in mcp_tools._mcp_features().items() if v}
    assert mcp_tools._mcp_features() == mcp_tools.MCP_DEFAULTS                 # 哪一层都没有插件
    data = tmp_path / "库" / ".obsidian" / "plugins" / ai_config.PLUGIN_ID / "data.json"
    data.parent.mkdir(parents=True)
    assert on() == LOOKUP                                                      # 插件在、设置不在、没有副本
    storage.write_json(data, {"mcpFeatures": {k: k == "search" for k in mcp_tools.MCP_DEFAULTS}})
    assert ai_config.data_json_path() == data and on() == {"search"}
    data.unlink()
    assert on() == {"search"}                                                  # 有副本就按上一次选的


def test_a_long_running_connection_cannot_bring_back_old_access(library):
    from link_brain import ai_config
    mode(LOOKUP)
    search = dict(query="合成")
    with stdio("") as (_a, first):
        assert first("search", **search)[0].get("error") is None
        mode(set())                                                            # 用户全关了，只有另一个连接看到
        with stdio("") as (_b, second):
            assert second("search", **search)[0]["error"] == "DISABLED"
            ai_config.data_json_path().unlink()
            for tool in (first, second):
                assert tool("search", **search)[0]["error"] == "DISABLED"
            mode(LOOKUP)
            for tool in (first, second):
                assert tool("search", **search)[0].get("error") is None


def test_unwritable_or_broken_record_only_gets_stricter(library, monkeypatch):
    from link_brain import ai_config
    mode(TOGETHER)
    mcp_tools._mcp_features()
    real = storage.write_json
    monkeypatch.setattr(storage, "write_json", lambda p, *a, **k: (_ for _ in ()).throw(OSError("只读")) if p.name == mcp_tools.PERMISSIONS_FILE else real(p, *a, **k))
    mode(LOOKUP)
    assert {k for k, v in mcp_tools._mcp_features().items() if v} == LOOKUP
    ai_config.data_json_path().unlink()
    assert {k for k, v in mcp_tools._mcp_features().items() if v} == LOOKUP
    (storage.archive_root() / mcp_tools.PERMISSIONS_FILE).write_text("{", encoding="utf-8")
    assert not any(mcp_tools._mcp_features().values())


@pytest.mark.parametrize("settings", ["在", "先丢了", "先坏了"])
def test_record_is_caught_up_once_it_can_be_written_again(library, monkeypatch, settings):
    from link_brain import ai_config
    mode(LOOKUP)
    mcp_tools._mcp_features()
    record, real = storage.archive_root() / mcp_tools.PERMISSIONS_FILE, storage.write_json
    with monkeypatch.context() as m:
        m.setattr(storage, "write_json", lambda p, *a, **k: (_ for _ in ()).throw(OSError("只读")) if p.name == record.name else real(p, *a, **k))
        mode(())
        assert not any(mcp_tools._mcp_features().values())
        assert storage.read_json(record)["search"] is True                  # 确实没写进去
    path = ai_config.data_json_path()
    if settings == "先丢了":
        path.unlink()
    elif settings == "先坏了":
        path.write_text("{", encoding="utf-8")
    assert not any(mcp_tools._mcp_features().values())
    assert not any(storage.read_json(record).values())                      # 能写了就补上
    path.unlink(missing_ok=True)
    with stdio("") as (_rpc, tool):                                         # 新连接只看得到磁盘上的副本
        assert tool("search", query="合成")[0].get("error") == "DISABLED"


def test_broken_settings_through_a_real_connection(library):
    from link_brain import ai_config
    path = _secret_note(library)
    mode(LOOKUP)
    for _ in range(2):                                                     # 第二轮 = 重启之后
        with stdio("") as (_rpc, tool):
            for broken in ("{", '{"mcpFeatures": null}', None):
                ai_config.data_json_path().unlink(missing_ok=True) if broken is None else ai_config.data_json_path().write_text(broken, encoding="utf-8")
                for name in ("files", "history", "ask"):
                    assert tool(name, path=path, question="x")[0].get("error") == "DISABLED", (name, broken)
                assert tool("search", query="合成")[0].get("error") is None


def test_never_chosen_and_never_recorded(library):
    from link_brain import ai_config
    path = ai_config.data_json_path()
    (storage.archive_root() / mcp_tools.PERMISSIONS_FILE).unlink(missing_ok=True)
    mcp_tools._COPY.clear(), mcp_tools._UNSAVED.clear()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    assert {k for k, v in mcp_tools._mcp_features().items() if v} == LOOKUP     # 装了插件、设置却不见了
    shutil.rmtree(path.parent)
    assert mcp_tools._mcp_features() == mcp_tools.MCP_DEFAULTS                 # 只用命令行、没装插件的老用户
    storage.write_json(path, {"nickname": "老用户"})
    assert mcp_tools._mcp_features() == mcp_tools.MCP_DEFAULTS
    path.write_text("{", encoding="utf-8")
    assert {k for k, v in mcp_tools._mcp_features().items() if v} == LOOKUP
