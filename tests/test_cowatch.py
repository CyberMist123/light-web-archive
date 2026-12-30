"""共看稿、阅读记录和「有什么新的」：命令行模型用假的，视频和批注都是合成的。"""
from __future__ import annotations

import json

import pytest

from link_brain import catalog, cowatch, domain, mcp_jobs, mcp_tools, note, storage, visits
from link_brain.remote.policy import Denied
from test_mcp_participation import ACTOR, archive_video, library, make_video, preferences, stdio  # noqa: F401


SCENES = ("一座花园", "猫跳上窗台", "大雨里的断桥", "车里四个人", "黑底白字", "海边日落", "满墙的屏幕")


def _notes(item_id, *rows):
    note.save_notes(*domain.parse_item_id(item_id), {"annotations": list(rows)})


def _row(key, text, ts="2026-12-01T00:00:00.000Z", **extra):
    return {"id": key, "text": text, "ts": ts, **extra}


def _fake_clip(monkeypatch, calls=None, fail=()):
    def watch(folder, length):
        assert (folder / "clip.mp4").stat().st_size > 0
        if calls is not None:
            calls.append(length)
        if len(calls or []) in fail:
            raise ValueError("返回的内容不完整")
        return [{"t": t, "see": SCENES[t // 4 % len(SCENES)], "hear": "有人在唱"} for t in range(0, max(1, int(length)), 4)]
    monkeypatch.setattr(cowatch, "_watch_clip", watch)


def test_model_reply_is_checked_and_second_marks_removed():
    good = '说明 [{"t":0,"画面":"约3秒后切到花园","声音":"钢琴"},{"t":4,"画面":"一只猫","声音":""}] 完'
    assert cowatch._rows(good, 8) == [{"t": 0, "see": "切到花园", "hear": "钢琴"}, {"t": 4, "see": "一只猫", "hear": ""}]
    for bad in ("CANNOT", "[]", '[{"t":0,"画面":"只有开头","声音":""}]', '[{"t":99,"画面":"越界","声音":""}]'):
        with pytest.raises(ValueError):
            cowatch._rows(bad, 28)


def test_script_is_read_with_live_notes_and_original_parts_stay(library, monkeypatch):
    target = library["danmaku"]
    _fake_clip(monkeypatch, [])
    assert cowatch.make(target)["status"] == "ok" and cowatch.make(target)["status"] == "hit"
    preferences({"comment": True})
    _notes(target, _row("mine", "喜欢这里", video_t=5))
    ctx = mcp_tools.local_context()
    text = mcp_tools.read(ctx, {"id": target})["text"]
    assert text.index("## 共看稿") < text.index("一座花园") < text.index("Public cue") < text.index("猫跳上窗台") < text.index("0:05：喜欢这里")
    # 新写的批注不用重做稿子就在里面
    _notes(target, _row("mine", "喜欢这里", video_t=5), _row("later", "又看一遍", video_t=1))
    assert "又看一遍" in mcp_tools.read(ctx, {"id": target, "part": "共看稿"})["text"]
    screen = library["screen"]
    assert cowatch.make(screen)["status"] == "ok"
    whole = mcp_tools.read(ctx, {"id": screen})
    assert "词 Screen cue" in whole["text"] and "## 视频画面文字" not in whole["text"]
    assert "cue" in mcp_tools.read(ctx, {"id": screen, "part": "视频画面文字"})["text"]


def test_interrupted_script_continues_from_saved_segments(tmp_path, monkeypatch):
    video = tmp_path / "long.mp4"
    make_video(video, length=64)
    target = archive_video("bilibili", "BV1mcpdemo9", "none", video)
    obj = storage.object_dir(*domain.parse_item_id(target))
    doc = storage.read_json(obj / "raw/v0001/manifest.json")
    next(m for m in doc["media"] if m["role"] == "video")["duration_sec"] = 64
    storage.write_json(obj / "raw/v0001/manifest.json", doc)
    monkeypatch.setattr(cowatch, "WORKERS", 1)
    calls = []
    _fake_clip(monkeypatch, calls, fail=(2, 3))       # 第二段两次都没成
    first = cowatch.make(target)
    assert (first["status"], first["done"], first["total"]) == ("partial", 2, 3) and cowatch.load(target) is None
    calls.clear()
    _fake_clip(monkeypatch, calls)
    assert cowatch.make(target)["status"] == "ok" and calls == [28]
    rows = cowatch.load(target)["rows"]
    assert [r["t"] for r in rows] == sorted(r["t"] for r in rows) and rows[-1]["t"] >= 56
    assert not (obj / "derived/cowatch-partial.json").exists()


def test_new_notes_visits_and_suggestions(library):
    target, other = library["subtitle"], library["screen"]
    preferences({"comment": True, "mention": True})
    # 时间写法混着：本地时区、UTC 都要认得，最近的排前面
    _notes(target, _row("old", "早写的", ts="2026-12-01T10:00:00+11:00"))
    _notes(other, _row("new", "晚写的", ts="2026-12-01T00:30:00.000Z"))
    with stdio() as (_, tool):
        news = tool("whats_new")[0]
        assert [n["id"] for n in news["new_notes"]] == [other, target] and not news["new_notes"][0]["seen_before"]
        tool("read", id=other)
        assert [n["id"] for n in tool("whats_new")[0]["new_notes"]] == [target]
        # 看过之后用户又写一条，只把新的那条列出来；AI 自己写的不算
        _notes(other, _row("new", "晚写的"), _row("again", "又想到一句", ts="2026-12-02T00:00:00.000Z", video_t=2))
        assert not tool("annotations", action="comment", id=other, text="我也看到了")[2]
        row = next(n for n in tool("whats_new")[0]["new_notes"] if n["id"] == other)
        assert row["seen_before"] and [n["text"] for n in row["notes"]] == ["又想到一句"] and row["notes"][0]["video_t"] == 2
        assert tool("whats_new", topic="没有这个题材")[0]["new_notes"] == []
    # 换一个连接还记得；别的 AI 各记各的
    with stdio() as (_, tool):
        assert tool("read", id=other)[0]["last_read"]
    assert set(json.loads((storage.archive_root() / visits.FILE).read_text("utf-8"))) == {note.ai_actor(ACTOR)}


def test_legacy_replies_count_as_seen_and_switch_stops_recording(library):
    target = library["none"]
    _notes(target, _row("q", "以前问的", ts="2026-11-01T00:00:00.000Z"),
           _row("a", "以前回的", ts="2026-11-02T00:00:00.000Z", by=note.ai_actor(ACTOR), author=ACTOR, reply_to="q"),
           _row("n", "后来写的", ts="2026-11-03T00:00:00.000Z"))
    ctx = mcp_tools.Ctx(mcp_tools.local_policy(), local=True, actor=ACTOR)
    preferences({})
    row = next(n for n in visits.whats_new(ctx, {})["new_notes"] if n["id"] == target)
    assert [n["text"] for n in row["notes"]] == ["后来写的"]
    preferences({"whats_new": False})
    mcp_tools.read(ctx, {"id": target})
    assert not (storage.archive_root() / visits.FILE).exists()
    with pytest.raises(Denied):
        mcp_tools.call(ctx, "whats_new", {})


def test_auto_picks_only_noted_or_starred_and_respects_switch(library, monkeypatch, capsys):
    _notes(library["subtitle"], _row("a", "留过言", ts="2026-12-03T00:00:00.000Z"))
    _notes(library["danmaku"], _row("b", "只有 AI 写过", by="ai:x"))
    items = [{**it, "duration": 6, "starred": it["id"] == library["screen"]} for it in mcp_tools._items()]
    monkeypatch.setattr(mcp_tools, "_items", lambda: items)
    assert cowatch.candidates() == [library["subtitle"], library["screen"]]
    items[0]["duration"] = 7200
    assert items[0]["id"] not in cowatch.candidates()
    made = []
    monkeypatch.setattr(cowatch, "make", lambda x, deadline=None: made.append(x) or {"item_id": x, "status": "partial"})
    args = type("A", (), dict(item_id=None, auto=True, limit=1, budget_min=1, dry_run=False))
    preferences({})
    assert cowatch.run(args) == 0 and not made
    preferences({"cowatch": True})
    assert cowatch.run(args) == 0 and len(made) == 1


def test_job_reports_existing_and_too_long(library, monkeypatch):
    preferences({"cowatch": True})
    ctx = mcp_tools.Ctx(mcp_tools.local_policy(), local=True, actor=ACTOR)
    monkeypatch.setattr(mcp_jobs, "_spawn", lambda: None)
    job = mcp_tools.call(ctx, "media_job", {"action": "cowatch", "id": library["none"]})
    assert job["status"] == "queued" and not job["may_cost"]
    monkeypatch.setattr(mcp_jobs, "_dispatched", lambda argv: {"results": [{"status": "partial", "error": "超时", "done": 2}]})
    assert "接着做" in mcp_jobs._finish(job)["message"]
    monkeypatch.setattr(cowatch, "MAX_SECONDS", 3)
    with pytest.raises(Denied):
        mcp_tools.call(ctx, "media_job", {"action": "cowatch", "id": library["subtitle"]})
    _fake = {"status": "ok", "rows": [{"t": 0, "see": "x", "hear": ""}]}
    storage.write_json(storage.object_dir(*domain.parse_item_id(library["missing"])) / "derived/cowatch.json", _fake)
    assert cowatch.load(library["missing"])


def test_screen_text_drops_watermarks_and_half_faded_lines():
    cues = [(0, "QOX-MING bilibili"), (0, "灯亮在桥"), (3, "灯亮在桥边"), (6, "QCX-NING Dilibili"), (6, "RFI I"),
            (9, "雨声盖过了脚步"), (12, "1A1497"), (40, "灯亮在桥边"), (44, "ING bilib"), (48, "Kola mirei ta no ves")]
    assert cowatch._tidy_screen(cues, "QOX-MING") == [
        (0, "灯亮在桥边"), (9, "雨声盖过了脚步"), (40, "灯亮在桥边"), (48, "Kola mirei ta no ves")]


def test_repeated_rows_merge_but_new_action_notes_and_jumps_stay():
    def slot(**kw):
        return {"词": [], "弹": [], "批": [], **kw}
    rows = [
        {"t": 0, "see": "蓝色夜空下的城堡", "hear": "女声连着唱，没有停顿", "db": -10},
        {"t": 4, "see": "没换图，还是蓝色夜空下的城堡", "hear": "女声连着唱，中间没停顿", "db": -10},
        {"t": 8, "see": "没换图，城堡的铁链突然挣断", "hear": "女声连着唱，没停", "db": -10},
        {"t": 12, "see": "没换图，画面静止", "hear": "女声连着唱", "db": -20},
        {"t": 16, "see": "没换图，画面静止", "hear": "女声连着唱", "db": -20},
    ]
    out = cowatch._thin(rows, [slot(), slot(词=["一句词"]), slot(), slot(), slot(批=["留言"])])
    assert [r["t"] for r in out] == [0, 8, 12, 16]
    assert out[0]["slot"]["词"] == ["一句词"] and out[0]["hear"] == "女声连着唱"
    assert out[1]["see"] == "城堡的铁链突然挣断" and out[1]["hear"] == "" and out[2]["see"] == ""


def test_unchanged_items_may_be_left_blank():
    text = '[{"t":0,"画面":"花园","声音":"钢琴"},{"t":4,"画面":"","声音":"人声进来"},{"t":8,"画面":"","声音":""}]'
    assert [r["t"] for r in cowatch._rows(text, 12)] == [0, 4]


def test_search_manual_lives_in_guide():
    tools = {t["name"]: t for t in mcp_tools.TOOLS}
    assert len(tools["search"]["description"]) < 320 and 'guide(topic="search")' in tools["search"]["description"]
    ctx = mcp_tools.Ctx(mcp_tools.local_policy(), local=True)
    assert "楼号可以直接当 read 的 part" in mcp_tools.guide(ctx, {"topic": "search"})["text"]


def test_finished_segments_are_saved_while_an_earlier_one_is_still_running(tmp_path, monkeypatch):
    import threading
    video = tmp_path / "two.mp4"
    make_video(video, length=40)
    target = archive_video("bilibili", "BV1mcpdemo8", "none", video)
    obj = storage.object_dir(*domain.parse_item_id(target))
    doc = storage.read_json(obj / "raw/v0001/manifest.json")
    next(m for m in doc["media"] if m["role"] == "video")["duration_sec"] = 40
    storage.write_json(obj / "raw/v0001/manifest.json", doc)
    later_saved = threading.Event()
    monkeypatch.setattr(cowatch, "WORKERS", 2)

    def segment(ff, path, start, length):
        if start == 0:
            assert later_saved.wait(20)
            raise ValueError("第一段没成")
        return [{"t": start, "see": "后面的画面", "hear": ""}]
    monkeypatch.setattr(cowatch, "_segment", segment)

    real = storage.write_json
    def write(path, data, *a, **kw):
        real(path, data, *a, **kw)
        if path.name == "cowatch-partial.json" and "28" in data["parts"]:
            later_saved.set()
    monkeypatch.setattr(storage, "write_json", write)
    assert cowatch.make(target)["status"] == "partial"
    assert list(storage.read_json(obj / "derived/cowatch-partial.json")["parts"]) == ["28"]
