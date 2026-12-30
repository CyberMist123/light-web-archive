"""本机 MCP 后台任务。接入断开后，独立进程继续处理已写入磁盘的队列。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from contextlib import ExitStack
from pathlib import Path

from . import domain, procs, storage
from .errtext import errtext
from .remote.policy import Denied

ACTIVE = {"queued", "running"}


def _load():
    try:
        return storage.read_json(storage.archive_root() / "mcp-jobs.json")
    except FileNotFoundError:
        return {}


def _save(data):
    storage.write_json(storage.archive_root() / "mcp-jobs.json", data)


def _public(job):
    return {k: v for k, v in job.items() if k not in ("url", "pid", "by", "paid_reserved", "retry_at")}


def _speech_status(item_id):
    parsed = domain.parse_item_id(item_id)
    if not parsed:
        return None
    try:
        doc = storage.read_json(storage.object_dir(*parsed) / "derived/transcript.json")
    except (OSError, ValueError):
        return None
    if doc.get("status") in ("no_speech", "no_audio") and not doc.get("screen_only"):
        return "no_speech"
    if doc.get("status") == "ok" and doc.get("text") and not doc.get("screen_only"):
        return "completed"
    return None


def _has_cowatch(item_id):
    from . import cowatch
    return cowatch.load(item_id) is not None


def transcription_cost():
    from . import pricing, providers
    cfg = providers.resolve("asrAI")
    return bool(cfg and cfg.get("mode") == "http" and pricing.is_paid(cfg))


def _spawn():
    if storage.FileLock(storage.locks_dir() / "mcp-jobs-worker.lock").holder():
        return
    env = {**os.environ, storage.ENV_VAULT: str(storage.vault_root())}
    procs.spawn_detached([sys.executable, "-m", "link_brain.mcp_jobs"], env=env,
                         cwd=Path(__file__).resolve().parent.parent)


def call(ctx, args):
    from . import mcp_tools as mcp, mcp_video, sources
    action = mcp._action("media_job", args)
    mcp._require_xhs(ctx)
    if action == "status":
        job_id = mcp._str(args, "job_id", required=True)
        job = _load().get(job_id)
        if job is None:
            raise Denied("NOT_FOUND", "找不到这个任务")
        if not mcp.tool_enabled("media_job", job["kind"]):
            raise Denied("DISABLED", "这项 MCP 功能已在设置里关闭")
        if job["status"] in ACTIVE:
            if job["kind"] == "transcribe" and job["status"] == "running":
                ready = _speech_status(job["item_id"])
                if ready:
                    return _public({**job, "status": ready})
            _spawn()
        return _public(job)

    request = {}
    if action in ("transcribe", "cowatch"):
        it = mcp._collection_item(ctx, args)
        request = {"item_id": it["id"], "title": it.get("title", ""),
                   "may_cost": action == "transcribe" and transcription_cost()}
        try:
            mcp_video.video_path(ctx.policy, it)
        except Denied as exc:
            if exc.code != "NO_VIDEO":
                raise
            terminal = {"status": "no_video", "message": exc.message}
        else:
            if action == "cowatch":
                from . import cowatch
                total = mcp_video.duration(ctx.policy, it)
                if total and total > cowatch.MAX_SECONDS:
                    raise Denied("INVALID_ARGUMENT", f"共看稿只做 {cowatch.MAX_SECONDS // 60} 分钟以内的视频，这条可以用 timeline 和 frame 看")
                ready = "completed" if _has_cowatch(it["id"]) else None
                note = "已经有共看稿了，read 就能读到"
            else:
                ready, note = _speech_status(it["id"]), "库里已有转写结论"
            terminal = {"status": ready, "message": note} if ready else None
        target = it["id"]
    else:
        link = mcp._str(args, "url", required=True, limit=4000)
        hits = sources.detect(link)
        if len(hits) != 1 or not link.startswith(("https://", "http://")) or any(c.isspace() for c in link):
            raise Denied("INVALID_ARGUMENT", "每次给一条小红书或 B 站链接")
        target = hits[0][1]
        request = {"url": target, "may_cost": True}
        terminal = None

    if action == "catch":
        from .note import ai_actor
        request["by"] = ai_actor(ctx.actor) if ctx.actor else "ai"
    with storage.file_lock("mcp-jobs-state", wait_s=5):
        jobs = _load()
        for old in jobs.values():
            if old["kind"] == action and old.get("item_id", old.get("url")) == target and old["status"] in ACTIVE:
                job = old
                break
        else:
            if action == "catch":
                mcp.consume_hourly("catch", 6)
            if action == "cowatch" and not terminal:
                mcp.consume_hourly("cowatch", 3)
            job = {"job_id": uuid.uuid4().hex, "kind": action, "status": "queued", "created_at": time.time(), **request}
            if terminal:
                job.update(terminal)
            jobs[job["job_id"]] = job
            _save(jobs)
    if job["status"] in ACTIVE:
        try:
            _spawn()
        except OSError:
            return _public({**job, "message": "后台进程没启动，任务已保留，查询进度时可重试"})
    return _public(job)


def _dispatched(argv):
    out = subprocess.run([sys.executable, "-m", "link_brain", *argv], capture_output=True,
                         encoding="utf-8", errors="replace", timeout=4 * 3600,
                         env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    lines = out.stdout.strip().splitlines()
    return json.loads(lines[-1]) if lines else {"error": out.stderr.strip().splitlines()[-1] if out.stderr.strip() else "命令没有返回结果"}


def _finish(job):
    from . import mcp_tools as mcp
    if not mcp.tool_enabled("media_job", job["kind"]):
        return {"status": "failed", "message": "这项 MCP 功能已在设置里关闭"}
    if job["kind"] == "catch":
        out = _dispatched(["catch", "--wait-lock-min", "0", "--actor", job.get("by", "ai"), "--", job["url"]])
        items = out.get("items") or []
        result = next((row for row in items if row.get("status") in ("busy", "blocked", "error")),
                      next(iter(items), {}))
        article = next((row for row in items if row.get("item_id")), result)
        status = result.get("status")
        return {"status": {"new": "completed", "hit": "already_in_library", "busy": "account_busy",
                           "blocked": "needs_human", "trashed": "trashed"}.get(status, "failed"),
                "message": result.get("error") or out.get("message") or out.get("error") or status,
                **{k: article[k] for k in ("item_id", "title", "has_video", "transcript_status") if k in article},
                **({"code": result["code"]} if result.get("code") else {})}

    item_id = job["item_id"]
    if job["kind"] == "cowatch":
        row = next(iter(_dispatched(["cowatch", item_id]).get("results", [])), {})
        status = row.get("status")
        return {"status": {"ok": "completed", "hit": "completed", "busy": "queued", "no_video": "no_video"}.get(status, "failed"),
                "message": {"ok": "做好了，read 就能读到", "hit": "已经有共看稿了", "busy": "另一条正在做，稍后接着"}.get(status)
                or (row.get("error") or "没做成") + ("；做好的几段已保存，再提交会接着做" if row.get("done") else "")}
    ready = _speech_status(item_id)
    if ready:
        return {"status": ready}
    if storage.FileLock(storage.locks_dir() / "nightly.lock").holder():
        return {"status": "queued", "message": "等夜跑结束"}
    paid = transcription_cost()
    if paid and not job.get("paid_reserved"):
        mcp.consume_hourly("transcribe-paid", 6)
    out = _dispatched(["videos", item_id, "--transcribe", "--defer-catalog"])
    row = next(iter(out.get("results", [])), {})
    status = row.get("status")
    ready = _speech_status(item_id)
    state = ready or {"ok": "completed", "hit": "completed", "no_video": "no_video",
                      "no_audio": "no_speech", "no_speech": "no_speech", "busy": "queued",
                      "deferred": "queued"}.get(status, "failed")
    return {"status": state, "message": row.get("error") or out.get("error") or (
        "另一条视频正在转写，稍后接着跑" if state == "queued" else status or "命令没有返回该视频的转写结果"),
        "may_cost": paid, **({"paid_reserved": True} if paid else {})}


def work():
    from . import mcp_tools
    try:
        with ExitStack() as worker:
            worker.enter_context(storage.file_lock("mcp-jobs-worker", wait_s=0))
            while True:
                with storage.file_lock("mcp-jobs-state", wait_s=5):
                    jobs = _load()
                    pending = [row for row in jobs.values() if row["status"] in ACTIVE]
                    if not pending:
                        worker.close()
                        return
                    night = storage.FileLock(storage.locks_dir() / "nightly.lock").holder()
                    now = time.time()
                    job = None
                    for row in pending:
                        if row["status"] == "running" and row["kind"] == "catch":
                            # 取得 worker 锁意味着旧 worker 已退出。
                            row.update(status="failed", message="导入进程中断，请先确认入库状态")
                            continue
                        if row["kind"] == "transcribe" and night:
                            row.update(status="queued", message="等夜跑结束")
                            continue
                        if job is None and row.get("retry_at", 0) <= now:
                            job = row
                    if job is not None:
                        job.update(status="running", message="正在处理", pid=os.getpid())
                    _save(jobs)
                if job is None:
                    time.sleep(5)
                    continue
                try:
                    result = _finish(job)
                except Denied as exc:
                    result = {"status": "failed", "message": exc.message, "code": exc.code}
                except (OSError, ValueError, subprocess.SubprocessError) as exc:
                    result = {"status": "failed", "message": errtext(exc)}
                if result["status"] == "queued":
                    result["retry_at"] = time.time() + 5
                with storage.file_lock("mcp-jobs-state", wait_s=5):
                    jobs = _load()
                    jobs[job["job_id"]].update(result)
                    _save(jobs)
                if job["kind"] == "transcribe" and result["status"] in ("completed", "no_speech"):
                    mcp_tools.rebuild_catalog_async()
    except storage.LockBusy:
        return


if __name__ == "__main__":
    work()
