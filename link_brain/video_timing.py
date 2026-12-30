"""只补已有转写的时间，原文字稿与状态原样保留。"""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from . import asr, index, mcp_video, providers, read, storage
from .errtext import errtext
from .remote.policy import Denied, Policy
from .remote.config import XHS


def _existing(path):
    try:
        doc = storage.read_json(path)
    except FileNotFoundError:
        return {}
    return doc


def _eligible(doc):
    return doc.get("status") == "ok" and bool(doc.get("text")) and not doc.get("screen_only") and not doc.get("speech_segments")


def _one(row, cfg):
    source, sid = row["source"], row["source_id"]
    item = {"id": row["item_id"]}
    obj = storage.object_dir(source, sid)
    output = obj / "derived" / "transcript.json"
    checkpoint = obj / "derived" / "transcript-timing-partial.json"
    policy = Policy(storage.vault_root(), (XHS,))
    with storage.file_lock("video-transcribe", wait_s=0), storage.file_lock(f"transcribe-{item['id']}", wait_s=0):
        doc = _existing(output)
        if not _eligible(doc):
            return "skipped"
        epoch = storage.object_epoch(source, sid)
        video = mcp_video.video_path(policy, item)
        path = str(video.relative_to(obj))
        video_stamp = [path, video.stat().st_mtime_ns, video.stat().st_size]
        resume = _existing(checkpoint)
        if resume.get("video") != video_stamp:
            resume = None

        def progress(data):
            with storage.write_back(source, sid, epoch=epoch):
                storage.write_json(checkpoint, {**data, "video": video_stamp})

        with tempfile.TemporaryDirectory() as folder:
            wav = Path(folder) / "timing.wav"
            subprocess.run([mcp_video._ffmpeg(), "-v", "error", "-nostdin", "-i", str(video),
                            "-vn", "-ac", "1", "-ar", "16000", str(wav)],
                           timeout=900, capture_output=True, check=True)
            result = asr.transcribe(wav, cfg, resume=resume, on_progress=progress)
        if result["status"] != "ok":
            raise ValueError(result.get("error") or "没补完，可接着跑")
        timed = result.get("speech_segments")
        with storage.write_back(source, sid, epoch=epoch):
            doc = _existing(output)
            if timed and _eligible(doc):
                storage.write_json(output, {**doc, "speech_segments": timed})
            checkpoint.unlink(missing_ok=True)
        return "completed" if timed else "no_alignment"


def run(args):
    conn = index.connect()
    try:
        rows = index.live_objects(conn, where="o.kind='video'", order="")
    finally:
        conn.close()
    results = []
    cfg = None if args.dry_run else providers.resolve("asrAI")
    for row in rows:
        item_id = row["item_id"]
        if args.target and args.target not in (item_id, row["source_id"]):
            continue
        path = storage.object_dir(row["source"], row["source_id"]) / "derived" / "transcript.json"
        try:
            if not _eligible(_existing(path)):
                continue
            if args.dry_run:
                status = "planned"
            elif cfg and cfg.get("mode") == "capswriter":
                status = _one(row, cfg)
            else:
                raise ValueError("补时间需要已配置的 CapsWriter 对齐模型")
            results.append({"id": item_id, "status": status})
        except storage.LockBusy:
            results.append({"id": item_id, "status": "busy"})
        except (Denied, OSError, ValueError, subprocess.SubprocessError) as exc:
            results.append({"id": item_id, "status": "failed", "error": errtext(exc)})
    ok = not any(row["status"] == "failed" for row in results)
    message = "试跑清单已生成" if args.dry_run else ("补时间任务已结束" if ok else "部分视频没有补完")
    read.dump_json(read.outcome({"results": results}, ok=ok, message=message, code="" if ok else "PARTIAL"))
    return 0 if ok else 1
