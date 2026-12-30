"""新 MCP 能力走真实 stdio，所有内容和视频均由测试生成。"""
from __future__ import annotations

import base64
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

import pytest

from link_brain import ai_config, asr, catalog, domain, index, mcp_jobs, mcp_tools, note, render, storage
from link_brain.remote.policy import Denied
from test_archive_layout import _mk_synthetic_item

ACTOR = "ReviewBot"
BILI = "BV1mcpdemo1"
ALIASES = {"search": ["lb_search", "lb_retrieve"], "ask": ["lb_ask"], "files": ["list"],
           "image": ["read_asset"], "selections_read": ["lb_selections", "lb_selection", "read_selection"]}


def make_video(path, length=6):
    ff = shutil.which("ffmpeg")
    if not ff:
        pytest.skip("ffmpeg unavailable")
    subprocess.run([ff, "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=480x270:r=12",
                    "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-t", str(length),
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)],
                   check=True, timeout=30, capture_output=True)


def archive_video(source, sid, timeline, video=None, *, text=""):
    vault = storage.vault_root()
    _mk_synthetic_item(vault, source, sid, with_attachment=False)
    obj = storage.object_dir(source, sid)
    raw = obj / "raw/v0001"
    doc = storage.read_json(raw / "source.json")
    doc["note"]["video"] = {"duration_sec": 6, "downloaded": bool(video)}
    manifest = storage.read_json(raw / "manifest.json")
    meta = storage.read_json(obj / "meta.json")
    meta["kind"] = "video"
    if video:
        shutil.copyfile(video, raw / "assets/video.mp4")
        manifest["media"].append({"role": "video", "file": "raw/v0001/assets/video.mp4",
                                  "duration_sec": 6, "download_status": "ok", "mime": "video/mp4"})
    if timeline == "subtitle":
        (raw / "assets/subtitle.en.srt").write_text(
            "1\n00:00:01,000 --> 00:00:03,250\nStation caption\n\n2\n00:00:04,400 --> 00:00:05,900\nEnd card\n",
            encoding="utf-8")
        manifest["media"].append({"role": "subtitle", "file": "raw/v0001/assets/subtitle.en.srt",
                                  "lang": "en", "download_status": "ok"})
    elif timeline == "danmaku":
        (raw / "assets/danmaku.xml").write_text('<i><d p="2.5,1">Public cue</d><d p="2.7,1">Next cue</d></i>', encoding="utf-8")
        manifest["media"].append({"role": "danmaku", "file": "raw/v0001/assets/danmaku.xml", "download_status": "ok"})
    trans = {"status": "ok", "text": text, "engine": "fixture"} if text else {}
    if timeline == "screen":
        trans.update(status="ok", screen_only=True, text="", screen={"status": "ok", "text": "Screen cue",
                     "segments": [{"t": 2, "text": "Screen cue"}]})
    if trans:
        storage.write_json(obj / "derived/transcript.json", trans)
    storage.write_json(raw / "source.json", doc)
    storage.write_json(raw / "manifest.json", manifest)
    storage.write_json(obj / "meta.json", meta)
    conn = index.connect()
    try:
        index.upsert_object(conn, meta, doc)
    finally:
        conn.close()
    render.render_object(source, sid, llm=False)
    return meta["item_id"]


# 1230 起新功能默认关；这里的用例测功能本身，只读的几项先打开
READS = dict.fromkeys(("annotations", "browse", "whats_new", "timeline", "frame"), True)


def preferences(flags, **extra):
    storage.write_json(ai_config.data_json_path(), {"mcpFeatures": {**READS, **flags}, **extra})


@contextmanager
def stdio(actor=ACTOR):
    env = {**os.environ, "LINK_BRAIN_AI_NAME": actor, "PYTHONIOENCODING": "utf-8",
           "LINK_BRAIN_OBSIDIAN_DIR": str(storage.vault_root() / ".obsidian")}
    with subprocess.Popen([sys.executable, "-m", "link_brain", "mcp"], env=env, text=True,
                          encoding="utf-8", stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as proc:
        seq = 0

        def request(method, params=None):
            nonlocal seq
            seq += 1
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": seq, "method": method, "params": params or {}}) + "\n")
            proc.stdin.flush()
            line = proc.stdout.readline()
            assert line, f"stdio exited before {method} returned"
            return json.loads(line)["result"]

        def tool(name, **args):
            out = request("tools/call", {"name": name, "arguments": args})
            payload = json.loads(out["content"][0]["text"])
            images = [base64.b64decode(i["data"]) for i in out["content"][1:] if i["type"] == "image"]
            return payload, images, out.get("isError", False)

        request("initialize", {"protocolVersion": "2024-11-05"})
        try:
            yield request, tool
        finally:
            proc.stdin.close()
            proc.wait(timeout=25)


@pytest.fixture
def library(tmp_path):
    video = tmp_path / "fixture.mp4"
    make_video(video)
    ids = {
        "subtitle": archive_video("bilibili", BILI, "subtitle", video),
        "screen": archive_video("xiaohongshu", "demo-screen", "screen", video),
        "danmaku": archive_video("bilibili", "BV1mcpdemo2", "danmaku", video),
        "none": archive_video("xiaohongshu", "demo-none", "none", video),
        "missing": archive_video("xiaohongshu", "demo-novideo", "none"),
    }
    catalog.build()
    return ids


def test_named_stdio_notes_and_live_switches(library):
    prefs = dict(comment=True, danmaku=True, mention=True, delete_annotation=True)
    preferences(prefs)
    target = library["subtitle"]
    source, sid = domain.parse_item_id(target)
    notes_path = note.notes_path(source, sid)
    owner = {"id": "owner-line", "text": f"@{ACTOR}画面上这是什么？", "ts": "2026-01-01T00:00:00.000Z",
             "video_t": 2.5, "to_fable": True}
    note.save_notes(source, sid, {"annotations": [owner, {"id": "other", "text": "我的随手一记"}], "draft": "draft only"})
    with stdio() as (rpc, tool):
        mentions, _, fail = tool("annotations", action="pending")
        assert not fail and mentions["mentions"][0]["annot_id"] == owner["id"]
        opened, _, _ = tool("annotations", action="open", id=target, annot_id=owner["id"], max_chars=15)
        assert opened["mention"]["text"] == owner["text"] and len(opened["annotations"]) == 2
        assert opened["article"]["continue_with"]["offset"] == 15
        assert opened["timeline"]["source"] == "subtitle" and opened["frame_hint"]["second"] == 2.5
        different, _, _ = tool("browse")
        next_one, _, _ = tool("browse")
        assert len({different["id"], next_one["id"], target}) == 3   # 刚打开过的那篇算看过，先翻没看过的
        comment, _, fail = tool("annotations", action="comment", id=target, text="windmillchromatic")
        assert not fail and comment["annotation"]["by"] == "ai:reviewbot"
        same, _, _ = tool("annotations", action="comment", id=target, text="windmillchromatic")
        assert same["duplicate"] and same["annotation"]["id"] == comment["annotation"]["id"]
        dm, _, fail = tool("annotations", action="danmaku", id=target, second=3, text="滚动合成弹幕", style="neon")
        assert not fail and dm["second"] == 3 and dm["annotation"]["dm_style"] == "neon"
        assert tool("annotations", action="danmaku", id=target, second=3, text="样式不对", style="<b>")[0]["error"] == "INVALID_ARGUMENT"
        assert tool("annotations", action="danmaku", id=target, second=7, text="不越界")[0]["error"] == "OUT_OF_RANGE"
        assert tool("annotations", action="danmaku", id=target, second=3, text="长" * 201)[0]["error"] == "INVALID_ARGUMENT"
        reply, _, fail = tool("annotations", action="reply", id=target, annot_id=owner["id"], text="@test 这是合成图案")
        assert not fail and reply["annotation"]["reply_to"] == owner["id"] and not reply["annotation"]["to_fable"]
        assert tool("annotations", action="pending")[0]["mentions"] == []
        readout, _, _ = tool("read", id=target)
        assert len(readout["annotations"]) == 5 and "draft only" not in str(readout["annotations"])
        hits, _, _ = tool("search", query="windmillchromatic")
        assert any(hit.get("type") == "ai_notes" for row in (hits.get("results") or hits.get("items") or []) for hit in row["hits"])
        before = notes_path.read_bytes()
        assert tool("annotations", action="delete", id=target, annot_id=owner["id"])[0]["error"] == "FORBIDDEN"
        assert notes_path.read_bytes() == before
        assert tool("annotations", action="delete", id=target, annot_id=dm["annotation"]["id"])[0]["second"] == 3
        assert dm["annotation"]["id"] in note.load_notes(source, sid)["deleted"]
        preferences({**prefs, "comment": False})
        schema = next(t for t in rpc("tools/list")["tools"] if t["name"] == "annotations")
        assert "comment" not in schema["inputSchema"]["properties"]["action"]["enum"]
        assert tool("annotations", action="comment", id=target, text="closed")[0]["error"] == "DISABLED"
        preferences(prefs)
        assert not tool("annotations", action="comment", id=target, text="opened")[2]
        notes_path.write_bytes(b'{"annotations":broken')
        assert tool("annotations", action="comment", id=target, text="blocked")[0]["error"] == "CORRUPT"
        assert notes_path.read_bytes() == b'{"annotations":broken'
    with stdio("") as (rpc, tool):
        schema = next(t for t in rpc("tools/list")["tools"] if t["name"] == "annotations")
        assert "comment" in schema["inputSchema"]["properties"]["action"]["enum"]   # 没起名字就叫 AI（1230 作者）
        assert tool("annotations", action="comment", id=target, text="anonymous")[0]["error"] == "CORRUPT"
    print("stdio: comment, dedupe, danmaku, @ with pagination, direct read, browse, AI search, ownership, tombstone, hot switch, corrupt file, anonymous denial")


def test_stdio_timeline_frame_and_aliases(library, monkeypatch):
    preferences({})
    with stdio() as (_, tool):
        for family in ("subtitle", "screen", "danmaku", "none"):
            out, _, fail = tool("timeline", id=library[family], start=1, end=4)
            assert not fail and out.get("source") == (family if family != "none" else None)
        frame, images, err = tool("frame", id=library["subtitle"], second=1.5)
        assert not err and frame["seconds"] == [1.5] and images[0][:2] == b"\xff\xd8"
        sheet, images, err = tool("frame", id=library["screen"], start=0.25, end=5.5)
        assert not err and len(sheet["seconds"]) == 9 and images[0][:2] == b"\xff\xd8"
        assert tool("frame", id=library["missing"], second=0)[0]["error"] == "NO_VIDEO"
        assert tool("frame", id=library["subtitle"], second=20)[0]["error"] == "OUT_OF_RANGE"
    from link_brain import mcp_video
    monkeypatch.setattr(mcp_video.screentext, "_ffmpeg_cmd", lambda: "nonexistent-ffmpeg")
    with pytest.raises(Denied, match="ffmpeg") as failure:
        mcp_tools.call(mcp_tools.local_context(), "frame", {"id": library["subtitle"], "second": 0})
    assert failure.value.code == "MISSING_FFMPEG"
    print("stdio: subtitle, OCR, grouped public danmaku, missing timeline; Bilibili frame, Xiaohongshu nine-grid, missing file, out of range; missing ffmpeg")


def test_flags_for_ordinary_local_remote_cli_and_legacy(library):
    ctx = mcp_tools.local_context()
    ctx.actor = ACTOR
    remote = mcp_tools.Ctx(ctx.policy, local=False, allow_edit=True, allow_model=True)
    preferences(dict.fromkeys(mcp_tools.MCP_DEFAULTS, False))
    for name in mcp_tools.HANDLERS:
        for action, flag in mcp_tools.ACTION_FEATURES.get(name, {None: name}).items():
            args = {"action": action} if action else {}
            if name == "frame":
                args["describe"] = action == "describe"
            with pytest.raises(Denied) as denied:
                mcp_tools.call(ctx, name, args)
            assert denied.value.code == "DISABLED", (name, flag)
            if name != "media_job" and name != "whats_new" and not (name == "annotations" and action != "list"):
                with pytest.raises(Denied) as denied:
                    mcp_tools.call(remote, name, args)
                assert denied.value.code == "DISABLED"
    for aliases in ALIASES.values():
        for alias in aliases:
            with pytest.raises(Denied) as denied:
                mcp_tools.call(ctx, alias, {})
            assert denied.value.code == "DISABLED"
            got = subprocess.run([sys.executable, "-m", "link_brain", "tool", alias],
                                 capture_output=True, encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
            assert got.returncode == 2 and json.loads(got.stdout)["error"] == "DISABLED"
    storage.write_json(ai_config.data_json_path(), {"legacy": {"keep": True}})
    assert mcp_tools._mcp_features() == mcp_tools.MCP_DEFAULTS
    # 收藏、批注、Wiki 是私人内容：今天新加的（只读的也算）都要用户自己打开，老功能照旧
    assert {k for k, v in mcp_tools.MCP_DEFAULTS.items() if v} == {
        "search", "ask", "read", "image", "files", "recent", "history", "index", "pwiki", "guide", "skills",
        "topics_read", "topics_edit", "selections_read", "selections_edit"}
    print("all action gates and legacy aliases blocked; old settings use historical defaults")


def test_read_marks_old_cli_reply_and_alignment(library, monkeypatch):
    preferences(dict(mention=True))
    target = library["screen"]
    parsed = domain.parse_item_id(target)
    note.save_notes(*parsed, {"annotations": [{"id": "old", "text": f"@{ACTOR} 有想法吗？", "to_fable": True}]})
    monkeypatch.setenv("PYTHONIOENCODING", "utf-8")
    def cli(*args):
        proc = subprocess.run([sys.executable, "-m", "link_brain", "note", *args],
                              text=True, encoding="utf-8", capture_output=True, check=True, timeout=15)
        return json.loads(proc.stdout)
    assert cli("notify", "--dry-run")["pending"] == 1
    assert cli("reply", target, "old", "旧入口回复", "--as", "ai:" + ACTOR)["annotation"]["by"] == "ai:reviewbot"
    with stdio() as (_, tool):
        assert tool("annotations", action="pending")[0]["mentions"] == []
    fake = [round(i * 90 / 295, 2) for i in range(295)]
    assert not asr.aligned_segments({"tokens": ["字"] * 295, "timestamps": fake}, 0, 90 * asr.RATE)
    result = asr.aligned_segments({"tokens": list("真对齐了。"), "timestamps": [.1, .2, .9, 1.0, 1.8]}, 8 * asr.RATE, 10 * asr.RATE)
    assert result == [{"t": 8.1, "end": 9.8, "text": "真对齐了。"}]
    print("legacy CLI notify and reply; false evenly spaced CapsWriter timings rejected; real segment offset added")


def test_detached_transcription_survives_stdio_and_serializes(library):
    from websockets.sync.server import serve

    seen = []
    release = threading.Event()

    def caps(ws):
        req = json.loads(ws.recv())
        seen.append(req["task_id"])
        release.wait(20)
        ws.send(json.dumps({"task_id": req["task_id"], "is_final": True, "text": "Synthetic transcription",
                            "tokens": ["Synthetic ", "trans", "cription"], "timestamps": [0.1, 0.8, 1.0]}))

    with serve(caps, "127.0.0.1", 0, subprotocols=["binary"]) as fake:
        t = threading.Thread(target=fake.serve_forever, daemon=True)
        t.start()
        port = fake.socket.getsockname()[1]
        preferences(dict(transcribe=True), asrAI={"mode": "capswriter", "port": port, "enabled": True})
        with stdio() as (_, tool):
            first, _, error = tool("media_job", action="transcribe", id=library["none"])
            assert not error and first["status"] in ("queued", "running")
            again, _, _ = tool("media_job", action="transcribe", id=library["none"])
            assert again["job_id"] == first["job_id"]
            second, _, error = tool("media_job", action="transcribe", id=library["danmaku"])
            assert not error and second["job_id"] != first["job_id"]
        try:
            with stdio() as (_, tool):
                until = time.monotonic() + 18
                while time.monotonic() < until:
                    a = tool("media_job", job_id=first["job_id"])[0]
                    b = tool("media_job", job_id=second["job_id"])[0]
                    if a["status"] == "running":
                        break
                    time.sleep(.2)
                assert a["status"] == "running" and b["status"] == "queued", (a, b)
                release.set()
                until = time.monotonic() + 25
                while time.monotonic() < until:
                    a = tool("media_job", job_id=first["job_id"])[0]
                    b = tool("media_job", job_id=second["job_id"])[0]
                    if a["status"] == b["status"] == "completed":
                        break
                    if any(job["status"] == "failed" for job in (a, b)):
                        break
                    time.sleep(.15)
                assert a["status"] == b["status"] == "completed", (a, b)
                assert len(seen) == 2 and "Synthetic transcription" in tool("read", id=library["none"])[0]["text"]
        finally:
            release.set()
            fake.shutdown()
        t.join(timeout=5)
    with stdio() as (_, tool):
        pending = tool("media_job", action="transcribe", id=library["subtitle"])[0]
        until = time.monotonic() + 25
        while time.monotonic() < until:
            status = tool("media_job", job_id=pending["job_id"])[0]
            if status["status"] == "failed":
                break
            time.sleep(.2)
        assert status["status"] == "failed" and "语音识别没开" in status["message"], status
    print("stdio disconnect/reconnect while detached videos CLI ran; job deduplicated and next video queued; fresh transcript readable")


def test_timing_backfill_only_updates_seconds_and_resumes(library, monkeypatch, capsys):
    from types import SimpleNamespace
    from link_brain import video_timing
    parsed = domain.parse_item_id(library["none"])
    path = storage.object_dir(*parsed) / "derived/transcript.json"
    original = {"status": "ok", "text": "Original words", "engine": "fixture", "custom": "kept"}
    storage.write_json(path, original)
    dry = SimpleNamespace(target=library["none"], dry_run=True)
    assert video_timing.run(dry) == 0
    assert json.loads(capsys.readouterr().out)["results"][0]["status"] == "planned"
    assert storage.read_json(path) == original
    preferences({}, asrAI={"mode": "capswriter", "enabled": True})
    seen = []
    timed = [{"t": 0.12, "end": 1.1, "text": "New aligned words"}]
    def fake(audio, cfg, *, resume, on_progress):
        del audio, cfg
        seen.append(resume)
        if resume is None:
            on_progress({"segments": 2, "bytes": 12, "texts": ["first"], "speech_segments": timed})
            raise KeyboardInterrupt
        return {"status": "ok", "text": "New text never overwrites the original", "speech_segments": timed}
    monkeypatch.setattr(asr, "transcribe", fake)
    run = SimpleNamespace(target=library["none"], dry_run=False)
    with pytest.raises(KeyboardInterrupt):
        video_timing.run(run)
    assert storage.read_json(path) == original
    assert video_timing.run(run) == 0
    assert seen[1]["speech_segments"] == timed
    assert storage.read_json(path) == {**original, "speech_segments": timed}
    assert not (path.parent / "transcript-timing-partial.json").exists()
    print("video-timing dry-run and interrupted checkpoint verified; source text, engine and extra metadata unchanged")


def test_background_catch_reuses_cli_results(tmp_path, monkeypatch, capsys):
    from contextlib import redirect_stdout
    from io import StringIO
    from link_brain import cli, catch as catch_mod, enrich
    from test_catch import load_fixture, setup_env, XHS_URL
    import httpx

    setup_env(tmp_path, monkeypatch)
    preferences(dict(catch=True))
    monkeypatch.setattr(enrich, "enrich_one", lambda *args, **kwargs: {"status": "skipped"})
    monkeypatch.setattr(catch_mod.xhs, "fetch_detail", lambda *args, **kwargs: load_fixture())

    def offline(*args, **kwargs):
        raise httpx.ConnectError("synthetic, no external network")
    monkeypatch.setattr(httpx.Client, "send", offline)

    def call_cli(argv):
        with redirect_stdout(StringIO()) as captured:
            cli.main(argv)
        return json.loads(captured.getvalue())

    monkeypatch.setattr(mcp_jobs, "_dispatched", call_cli)
    job = {"kind": "catch", "url": XHS_URL, "by": "ai:reviewbot"}
    first, second = mcp_jobs._finish(job), mcp_jobs._finish(job)
    assert first["status"] == "completed" and first["has_video"] is False
    assert second["status"] == "already_in_library" and first["item_id"] == second["item_id"]

    url = "https://www.xiaohongshu.com/explore/000000000000000000000abc?xsec_token=SYNTH"
    other = {**job, "url": url}
    monkeypatch.setattr(catch_mod.xhs, "parse_input", lambda text, client=None: {
        "note_id": "000000000000000000000abc", "xsec_token": "SYNTH",
        "canonical_url": url.partition("?")[0], "input_url": text, "input_kind": "url"})
    from link_brain import accounts, sources
    def busy(*args, **kwargs):
        raise accounts.AccountBusyError({"owner": "synthetic sync"})
    with monkeypatch.context() as temporary:
        temporary.setattr(catch_mod.accounts, "account_session", busy)
        result = mcp_jobs._finish(other)
        assert result["status"] == "account_busy", result

    def needs_human(*args, **kwargs):
        raise sources.AccountBlocked("CAPTCHA_REQUIRED", "合成账号需要处理")
    monkeypatch.setattr(catch_mod.xhs, "fetch_detail", needs_human)
    result = mcp_jobs._finish(other)
    assert result["status"] == "needs_human", result
    monkeypatch.setattr(mcp_jobs, "_dispatched", lambda _: {"items": [
        {"status": "new", "item_id": "xhs-synthetic", "has_video": True, "transcript_status": "pending"},
        {"status": "blocked", "code": "RISK_HOLD", "error": "附件需要人工处理"},
    ]})
    partial = mcp_jobs._finish(other)
    assert partial["status"] == "needs_human" and partial["item_id"] == "xhs-synthetic" and partial["has_video"]
    capsys.readouterr()
    print("background catch: existing CLI and fake source produced new, already in library, account busy, needs human")


def test_highlight_and_named_stdio_merge_under_one_notes_lock(library, monkeypatch):
    target = library["subtitle"]
    parsed = domain.parse_item_id(target)
    note.save_notes(*parsed, {"annotations": [], "draft": ""})
    preferences(dict(comment=True))
    read = threading.Event()
    release = threading.Event()
    from threading import current_thread
    original = note.load_notes

    def pause_highlight(*args):
        data = original(*args)
        if current_thread().name == "synthetic-highlight":
            read.set()
            assert release.wait(6)
        return data

    monkeypatch.setattr(note, "load_notes", pause_highlight)
    captured = []
    with stdio() as (_, tool):
        highlight = threading.Thread(target=render._record_highlight_times, args=(*parsed, ["合成重点"]),
                                     kwargs={"remove": False}, name="synthetic-highlight")
        highlight.start()
        try:
            assert read.wait(3), "highlight did not read the annotation file"
            request = threading.Thread(target=lambda: captured.append(
                tool("annotations", action="comment", id=target, text="同一份批注的 AI 内容")))
            request.start()
            request.join(timeout=.75)
            assert request.is_alive(), "MCP must wait for the highlight's notes transaction"
        finally:
            release.set()
            highlight.join(timeout=5)
        request.join(timeout=5)
        assert not request.is_alive() and captured and not captured[0][2]
    data = original(*parsed)
    assert data["highlights"][0]["text"] == "合成重点"
    assert data["annotations"][0]["text"] == "同一份批注的 AI 内容"


@pytest.mark.parametrize("nightly", [True, False])
def test_waiting_transcription_does_not_block_catch(monkeypatch, nightly):
    from types import SimpleNamespace

    now = 100
    night_active = nightly
    completed = []
    jobs = {
        "first": {"job_id": "first", "kind": "transcribe", "status": "queued"},
        "second": {"job_id": "second", "kind": "catch", "status": "queued"},
    }
    mcp_jobs._save(jobs)

    def sleep(seconds):
        nonlocal now, night_active
        now += seconds
        night_active = False
    monkeypatch.setattr(mcp_jobs, "time", SimpleNamespace(time=lambda: now, sleep=sleep))
    monkeypatch.setattr(storage.FileLock, "holder", lambda self: {"owner": "synthetic nightly"} if night_active else None)
    monkeypatch.setattr(mcp_tools, "rebuild_catalog_async", lambda: None)

    def finish(row):
        completed.append(row["job_id"])
        if not nightly and completed == ["first"]:
            return {"status": "queued", "message": "synthetic video is busy"}
        return {"status": "completed"}
    monkeypatch.setattr(mcp_jobs, "_finish", finish)
    mcp_jobs.work()
    assert completed == (["second", "first"] if nightly else ["first", "second", "first"])
    assert all(row["status"] == "completed" for row in mcp_jobs._load().values())


def test_hardlinked_archive_media_is_readable_but_other_paths_are_not(library, tmp_path):
    """正式库里相同的媒体会被去重成硬链接：看画面和时间轴要能用，其余入口仍不读多链接文件。"""
    preferences({})
    for key, name in (("subtitle", "video.mp4"), ("subtitle", "subtitle.en.srt"), ("danmaku", "danmaku.xml")):
        obj = storage.object_dir(*domain.parse_item_id(library[key]))
        os.link(obj / "raw/v0001/assets" / name, tmp_path / f"{key}-{name}")
    # 重抓过：当前版本 v0002 的 manifest 仍指着 v0001 里的媒体
    obj = storage.object_dir(*domain.parse_item_id(library["subtitle"]))
    (obj / "raw/v0002").mkdir()
    for name in ("manifest.json", "source.json"):
        shutil.copyfile(obj / "raw/v0001" / name, obj / "raw/v0002" / name)
    storage.write_json(obj / "meta.json", {**storage.read_json(obj / "meta.json"), "current_version": 2})
    with stdio() as (_, tool):
        _, images, fail = tool("frame", id=library["subtitle"], second=2)
        assert images and not fail
        assert tool("timeline", id=library["subtitle"])[0]["source"] == "subtitle"
        assert tool("timeline", id=library["danmaku"])[0]["source"] == "danmaku"
    ctx = mcp_tools.local_context()
    source, sid = domain.parse_item_id(library["subtitle"])
    os.link(storage.object_dir(source, sid) / "meta.json", tmp_path / "meta-link.json")
    for relative in ("meta.json", "raw/v0001/assets/../source.json"):
        with pytest.raises(Denied):
            ctx.policy.collection_input(source, sid, relative)


def test_long_timeline_pages_without_losing_rows(library):
    """长时间轴分段给：每段有上限，照 next_start 接着读能拿全；同一秒的双语字幕不拆开。"""
    preferences({})
    target = library["subtitle"]
    srt = storage.object_dir(*domain.parse_item_id(target)) / "raw/v0001/assets/subtitle.en.srt"
    stamp = lambda n: f"{n // 3600:02}:{n % 3600 // 60:02}:{n % 60:02}"
    cues = [(n, f"第{n}句{lang}" + "字" * 30) for n in range(0, 600, 2) for lang in ("中", "英")]
    srt.write_text("\n\n".join(f"{i}\n{stamp(n)},000 --> {stamp(n + 1)},500\n{text}"
                               for i, (n, text) in enumerate(cues, 1)), encoding="utf-8")
    seen, args, pages = [], {}, 0
    with stdio() as (_, tool):
        while True:
            page, _, fail = tool("timeline", id=target, **args)
            assert not fail and page["truncated"] == ("next_start" in page)
            assert sum(len(json.dumps(row, ensure_ascii=False)) for row in page["rows"]) <= 6400
            seen += [row["text"] for row in page["rows"]]
            pages += 1
            if not page["truncated"]:
                break
            assert page["next_start"] > args.get("start", 0)
            args = {"start": page["next_start"]}
    assert pages > 3 and seen == [text for _, text in cues]


def test_settings_page_lists_every_permission_with_the_same_default():
    import re
    page = (Path(__file__).resolve().parents[1] / "obsidian-plugins/link-brain-actions/mcp-modes.js").read_text("utf-8")
    table = page[page.index("const MCP_FEATURES = ["):]
    rows = re.findall(r"^  \['(\w+)', '[^']+', '[^']+', (true|false), '(\w+)'\],$", table[:table.index("\n];")], re.M)
    assert {k: v == "true" for k, v, _ in rows} == mcp_tools.MCP_DEFAULTS
