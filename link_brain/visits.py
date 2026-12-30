"""AI 看过什么：每个有名字的 AI 记一份「看过哪些收藏、当时有哪些批注」，用来找出新写的批注和还没看过的篇目。

存 `<归档根>/ai-visits.json`：{"ai:<名字>": {"<item_id>": {"at": 时间, "notes": [批注 key]}}}。只是阅读记录，丢了不影响收藏。
"""
from __future__ import annotations

import random
from collections import Counter
from datetime import datetime, timezone

from . import note, storage
from .remote.policy import Denied

FILE = "ai-visits.json"


def when(value):
    """批注时间有本地时区和 UTC 两种写法，统一成可比较的时间；认不出 → None。"""
    try:
        at = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return at if at.tzinfo else at.astimezone()


def _load():
    try:
        doc = storage.read_json(storage.archive_root() / FILE)
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def of(actor):
    return _load().get(note.ai_actor(actor)) or {} if actor else {}


def _known(record, rows, by):
    """这条收藏里它已经看过的批注。没有记录但以前留过言的：留言之前的都算看过。"""
    if record:
        return set(record.get("notes") or [])
    own = [t for a in rows if note.owns_annotation(a, by) for t in [when(a.get("ts"))] if t]
    return {a["id"] for a in rows if own and (when(a.get("ts")) or max(own)) <= max(own)}


def mark(actor, item_id, rows):
    if not actor:
        return
    from . import mcp_tools
    by = note.ai_actor(actor)
    try:
        with mcp_tools.write_guard("ai-visits"):
            doc = _load()
            mine = doc.setdefault(by, {})
            seen = _known(mine.get(item_id), rows, by) | {a["id"] for a in rows}
            mine[item_id] = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "notes": sorted(seen)}
            storage.write_json(storage.archive_root() / FILE, doc)
    except (OSError, Denied, storage.LockBusy):
        pass   # 记不上只影响「有什么新的」，不能让阅读失败


def _card(it):
    from . import cowatch, mcp_tools
    return {"id": it["id"], "title": it.get("title") or "", "kind": it.get("kind"), "date": it.get("date") or "",
            "about": it.get("cats") or [], "tags": (it.get("tags") or [])[:4],
            "summary": mcp_tools._one_sentence(it.get("summary")),
            **({"cowatch": True} if cowatch.load(it["id"]) else {})}


def whats_new(ctx, args):
    from . import mcp_tools as mcp
    mcp._require_xhs(ctx)
    topic = mcp._str(args, "topic", limit=60).casefold()
    limit = mcp._int(args.get("limit"), 8, 1, 30)
    by, seen = note.ai_actor(ctx.actor), of(ctx.actor)
    show_notes = mcp.tool_enabled("annotations", "list")
    fresh, unseen, liked = [], [], Counter()
    for it in mcp._items():
        try:
            rows = mcp.public_annotations(ctx, it) if show_notes else []
        except Denied as exc:
            if exc.code != "CORRUPT":
                raise
            rows = []
        own = any(note.owns_annotation(a, by) for a in rows)
        if own:
            liked.update(it.get("cats") or [])
        text = " ".join([it.get("title") or "", it.get("summary") or "", it.get("author") or "",
                         *(it.get("tags") or []), *(it.get("cats") or [])]).casefold()
        if topic and topic not in text:
            continue
        known = _known(seen.get(it["id"]), rows, by)
        new = [a for a in rows if a["id"] not in known and not note.owns_annotation(a, by)]
        if new:
            new.sort(key=lambda a: when(a.get("ts")) or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
            fresh.append((when(new[0].get("ts")) or datetime.min.replace(tzinfo=timezone.utc), it, new))
        elif it["id"] not in seen and not own:
            unseen.append(it)
    fresh.sort(key=lambda x: x[0], reverse=True)
    if not topic:
        unseen = [it for it in unseen if set(it.get("cats") or []) & set(liked)]
    # 同一档里随机，免得每次都推同样几篇
    random.shuffle(unseen)
    unseen.sort(key=lambda it: (-sum(liked[c] for c in it.get("cats") or []), not it.get("starred")))
    picks, used = [], Counter()
    for it in unseen:
        lead = next((c for c in it.get("cats") or [] if c in liked), "")
        if used[lead] < 2 or topic:
            used[lead] += 1
            picks.append(it)
        if len(picks) >= min(limit, 6):
            break
    return {
        "new_notes": [{**_card(it), "seen_before": it["id"] in seen, "notes": [
            {**{k: a[k] for k in ("id", "author", "ts", "video_t") if k in a}, "text": a["text"][:160]} for a in new[:3]],
            **({"more_notes": len(new) - 3} if len(new) > 3 else {})} for _, it, new in fresh[:limit]],
        "new_total": len(fresh),
        "for_you": [_card(it) for it in picks],
        "your_topics": [c for c, _ in liked.most_common(6)],
        "message": "读过一篇（read）就不再算新的。" + ("" if fresh else "现在没有你没看过的批注。")}
