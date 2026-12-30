"""LWA 专属 MCP 的**唯一一份**工具定义：本机 stdio（`python -m link_brain mcp`）和远程（`remote serve`）共用。

两个入口只管协议（stdio 的 JSON-RPC / 远程的 OAuth + Streamable HTTP），工具是什么、参数怎么校验、
返回什么，全在这里；换句话说「本机能做的，远程也能做；远程拒的路径，本机也拒」。

工具（名字 → 做什么）：
- search    搜收藏（关键词 + 语义 + 扩词缓存，和问收藏同一个召回核心）：标题 · 作者 · 一句概要 · 日期 · 类型 · id · agent.md 路径
            + 命中原文段 hits（来源类型 / 说话人 / 图号楼号）；可按作者 / 收藏时间 / 类型过滤；
            每次搜索（第一页）追加一行到 `_archive/search-history.md`（按日期分节）。
- ask       问收藏：检索后调已配置的文本模型作答，**会花模型钱**。
- read      按 id 读一篇：默认机读版（概要 / 原文 / 图片 OCR / 视频文字稿 / 评论 + 附件全文），
            头部给本地 raw 包路径和文件清单、可选 part 只取一段。
- image     看一篇里的一张原图（read 结果 images 给的路径）。
- files     列 / 读开放的文件夹（白名单：设置 remote.folders；路径越界一律拒）。
- topics    星标主题：list / get / create / update / delete。
- selections 暗号（选集）：list / get / save。get 认「最新」、编号「2」、多个「3,4,5」/「345」、名字。
- recent    最近新增（标题 · 概要 · 日期）+ 最近几次同步记录。
- whats_new 用户新写的批注（这个 AI 没看过的）+ 按它留过言的题材推没看过的；阅读记录见 visits.py。
- history   搜索历史 md 的尾部。
- index     索引树（10-10）：无参数 = 整棵树带篇数；带节点路径 = 这个节点的笔记（id · 标题 · 日期 · 一句概要）；
            `unclassified` = 未归类。读 `_archive/index-data.json`（和 索引.md 对不上就当场重算，解析 / 归类只在 indextree）。
- wiki      节点 wiki：无参数列出有哪些（已生成 / 标了还没生成）；带节点路径读全文（分页）。
- pwiki     个人 Wiki（10-31，作者自己写的 vault/PersonalWiki/）：无参数列页面；query 搜；id 读整页。检索在 personal_wiki_search。
- guide     收藏深度报告的方法（link_brain/assets/deep-report.md）：GPT 要自己写某个节点的汇总时先取它；带 skill = 取某个问答技能。
- skills    问收藏的技能（1015 第二批）：list 列出 / get 取正文（写法要求，只读）。

上下文 `Ctx`：policy（路径白名单，见 remote/policy.py）、local（本机 stdio 给绝对路径，远程给 vault 相对路径）、
who（谁在调，进搜索历史）。返回值是可 JSON 化的 dict；拒绝抛 `policy.Denied`；带图的结果另有私有键
`_images: [{"data": bytes, "mime": str}]`，两个入口各自翻成图片块。

写操作（topics / selections / 搜索历史）一律「进程内线程锁 + storage.file_lock 跨进程锁 + 原子写」，
不和插件 / 夜跑 / 另一个入口并发写坏文件。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import random
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from . import domain, layout, storage
from .errtext import errtext
from .mcp_modes import FEATURE_NAMES, LOOKUP, MCP_DEFAULTS
from .remote.policy import Denied, Policy, MAX_READ_BYTES

HISTORY_FILE = "search-history.md"
HISTORY_TOP = 3            # 搜索历史每条记前几个命中标题
HISTORY_TAIL_DEFAULT = 60
HISTORY_TAIL_MAX = 500
SEARCH_DEFAULT = 15        # 1015 第二批：十几个合适来源都列一行防漏（E 节）
SEARCH_MAX = 50            # 1018：brief 一页 30–50 篇当目录翻
BRIEF_SUMMARY_CHARS = 120  # 目录行概要上限（用户 / Fable 定 80–120 字）
ROW_TAGS = 8
SEARCH_HITS = 3            # 每篇最多几段命中原文
SEARCH_HIT_CHARS = 240
READ_DEFAULT = 30000
READ_MAX = 100000
RAW_FILES_MAX = 200
RECENT_DAYS = 7
RECENT_LIMIT = 20
LOCK_WAIT = 15

_THREAD_LOCKS: dict[str, threading.Lock] = {}
_THREAD_GUARD = threading.Lock()


@dataclass
class Ctx:
    policy: Policy
    local: bool = True
    who: str = "本机"
    allow_model: bool = False
    allow_edit: bool = False
    allow_annotate: bool = False
    actor: str = ""
    browsed: set[str] = field(default_factory=set)

    @property
    def model_enabled(self):
        return self.local or self.allow_model

    @property
    def vectors_enabled(self):
        """语义检索可能走收费的向量服务：没让用插件的问答模型，就只按关键词搜。新老工具名都看这里。"""
        return self.model_enabled and tool_enabled("ask")


# ---------------------------------------------------------------- 小工具

def _int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        v = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def _str(args: dict[str, Any], key: str, *, required: bool = False, limit: int = 500) -> str:
    v = args.get(key)
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise Denied("INVALID_ARGUMENT", f"{key} 不能为空")
        return ""
    if not isinstance(v, (str, int)):
        raise Denied("INVALID_ARGUMENT", f"{key} 要是文字")
    return str(v).strip()[:limit]


def _str_list(value: Any, key: str) -> list[str]:
    """数组或逗号分隔的字符串都收。"""
    if value is None or value == "":
        return []
    if isinstance(value, str):
        value = [x for x in re.split(r"[,，、\n]+", value)]
    if not isinstance(value, list) or not all(isinstance(x, (str, int)) for x in value):
        raise Denied("INVALID_ARGUMENT", f"{key} 要是文字数组")
    return [str(x).strip() for x in value if str(x).strip()]


@contextmanager
def write_guard(name: str):
    """写临界区：同进程多线程（远程服务）用线程锁，跨进程（插件 / 夜跑 / 另一个入口）用 storage.file_lock。
    file_lock 同进程可重入，挡不住同进程的两个线程，所以两层都要。"""
    with _THREAD_GUARD:
        lock = _THREAD_LOCKS.setdefault(name, threading.Lock())
    if not lock.acquire(timeout=LOCK_WAIT):
        raise Denied("BUSY", "另一个写入正在进行，稍后再试")
    try:
        try:
            with storage.file_lock(name, wait_s=LOCK_WAIT, owner=f"mcp:{name}"):
                yield
        except storage.LockBusy:
            raise Denied("BUSY", "另一个程序正在写这个文件，稍后再试") from None
    finally:
        lock.release()


def _write_json(path: Path, payload: Any) -> None:
    storage.atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=1))


def _items() -> list[dict[str, Any]]:
    """目录里的各篇。读不出来明说（CATALOG_UNREADABLE），不伪装成「没找到」。"""
    try:
        from .ask import load_items
        return [it for it in load_items() if isinstance(it, dict)]
    except Exception as exc:  # noqa: BLE001
        from .errtext import errtext
        raise Denied("CATALOG_UNREADABLE",
                     f"目录数据读不出来（{errtext(exc)}）：在 Obsidian 里刷新一次目录，或命令行跑 catalog 后再试") from exc


def _short_id(item_id: Any) -> str:
    return domain.short_id(item_id)


_URL_ID = re.compile(r"/(?:explore|discovery/item|item)/([0-9A-Za-z]{8,64})")


def find_item(ref: Any, items: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """id（带不带 xhs- 都行）或原文链接 → 目录里的那一篇。"""
    text = str(ref or "").strip()
    if not text:
        return None
    items = _items() if items is None else items
    m = _URL_ID.search(text)
    want = _short_id(m.group(1) if m else text)
    for it in items:
        if _short_id(it.get("id")) == want:
            return it
    return None


def _one_sentence(text: Any, limit: int = 80) -> str:
    s = " ".join(str(text or "").split())
    m = re.search(r"[。！？!?；;]|\.(\s|$)", s)
    if m and m.end() <= limit:
        return s[:m.end()].strip()
    return s[:limit] + ("…" if len(s) > limit else "")


def _abs(ctx: Ctx, rel: str | None) -> str | None:
    if not rel:
        return None
    if not ctx.local:
        return rel
    try:
        return str(ctx.policy.abspath(rel))
    except Denied:
        return rel


def _to_rel(ctx: Ctx, path: str) -> str:
    """本机允许写绝对路径（必须在 vault 里），统一换成 vault 相对路径再过白名单。远程只收相对路径。"""
    if ctx.local and path and (os.path.isabs(path) or re.match(r"^[A-Za-z]:", path)):
        rel = ctx.policy.rel_for_abs(path)
        if rel is None:
            raise Denied("NOT_SHARED", "不在 vault 或开放的库外文件夹里")
        return rel
    return path


# ---------------------------------------------------------------- search + 搜索历史

def history_path() -> Path:
    return storage.archive_root() / HISTORY_FILE


def _clean_line(text: str, limit: int) -> str:
    return " ".join(str(text or "").replace("|", "/").split())[:limit]


def record_search(query: str, titles: list[str], found: int, who: str, *, now: datetime | None = None) -> None:
    """追加一行到搜索历史 md：按日期分节（`## 2026-10-09`），一行 = 时间 · 查询 · 来源 · 命中数 · 前几条标题。"""
    now = now or datetime.now().astimezone()
    day = now.strftime("%Y-%m-%d")
    line = (f"- {now:%H:%M} · {_clean_line(query, 120)} · {_clean_line(who, 40)} · 命中 {found}"
            + (("：" + "；".join(_clean_line(t, 40) for t in titles[:HISTORY_TOP])) if titles else "") + "\n")
    path = history_path()
    with write_guard("search-history"):
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            text = "# 搜索历史\n\nMCP 搜索（search 工具）每次的查询和前几条命中，按日期分节、新的在下面。\n"
        last = None
        for m in re.finditer(r"^## (\d{4}-\d{2}-\d{2})\s*$", text, re.M):
            last = m.group(1)
        if not text.endswith("\n"):
            text += "\n"
        if last != day:
            text += f"\n## {day}\n\n"
        storage.atomic_write_text(path, text + line)


def _parse_day(value: str, key: str, *, now: datetime | None = None) -> str:
    """解析 YYYY-MM-DD，兼容 today/今天、yesterday/昨天（按本机时区当天算）。"""
    v = value.strip()
    low = v.casefold()
    base = (now or datetime.now().astimezone()).date()
    if low in ("today", "今天", "今日"):
        return base.isoformat()
    if low in ("yesterday", "昨天", "昨日"):
        return (base - timedelta(days=1)).isoformat()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        raise Denied("INVALID_ARGUMENT", f"{key} 要是 YYYY-MM-DD（或 today/今天、yesterday/昨天）")
    try:
        datetime.strptime(v, "%Y-%m-%d")
    except ValueError:
        raise Denied("INVALID_ARGUMENT", f"{key} 日期无效：{v}") from None
    return v


def _search_filters(args: dict[str, Any]) -> dict[str, Any]:
    from .ask_intent import KINDS
    out: dict[str, Any] = {}
    author = _str(args, "author", limit=40)
    if author:
        out["author"] = author
    for key in ("since", "until", "added_on", "added_since", "added_until"):
        v = _str(args, key, limit=20)
        if v:
            out[key] = _parse_day(v, key)
    day = out.pop("added_on", None)
    if day:
        out["added_since"] = out["added_until"] = day
    tag = _str(args, "tag", limit=40)
    if tag:
        out["tag"] = tag
    album = _str(args, "album", limit=60)
    if album:
        out["album"] = album
    kinds = _str_list(args.get("kinds"), "kinds")
    bad = [k for k in kinds if k not in KINDS]
    if bad:
        raise Denied("INVALID_ARGUMENT", f"kinds 只能是 {'/'.join(KINDS)}：{'、'.join(bad)}")
    if kinds:
        out["kind"] = kinds
    return out


def _hits_for(cand: dict[str, Any]) -> list[dict[str, Any]]:
    from . import ask as ask_mod
    try:
        return [{k: (v[:SEARCH_HIT_CHARS] if k == "text" else v) for k, v in h.items()}
                for h in ask_mod.search_hits(cand["item"], cand.get("terms") or [], cand.get("sem"), SEARCH_HITS, SEARCH_HIT_CHARS)]
    except Exception as exc:  # noqa: BLE001 - 命中段只是加成，取不到照样列这一篇
        print(f"[mcp] 命中段没取到：{errtext(exc)}", file=sys.stderr)
        return []


def _row_summary(it: dict[str, Any], limit: int) -> str:
    """目录行的概要：有概要用概要；没有（还没跑 enrich）退回正文开头，不为目录现调模型。"""
    if it.get("summary"):
        return _one_sentence(it["summary"], limit)
    body = (it.get("search_fields") or {}).get("body") if isinstance(it.get("search_fields"), dict) else None
    s = " ".join(re.sub(r"#[^#\n]{1,30}?\[话题\]#", " ", str(body or "")).split())   # 正文里的话题串已在 tags 里，不占概要
    return s[:limit] + ("…" if len(s) > limit else "")


def _tag_suggestions(tag: str, limit: int = 12) -> list[str]:
    """tag 一篇都没筛到：给几个库里真有的、长得像的标签（都不像就给最常用的）。"""
    from collections import Counter
    from .ask_intent import item_tag_list, _norm_tag
    counts = Counter(t for it in _items() for t in item_tag_list(it))
    key = _norm_tag(tag)
    near = [t for t, _ in counts.most_common() if key and (key in _norm_tag(t) or _norm_tag(t) in key)]
    return (near or [t for t, _ in counts.most_common()])[:limit]


def _album_names() -> list[str]:
    """库里出现过的专辑名，篇数多的在前。"""
    from collections import Counter
    return [n for n, _ in Counter(a for it in _items() for a in it.get("albums") or []).most_common()]


def _wiki_allowed(ctx: Ctx) -> bool:
    # Remote connections must be granted the personal folder explicitly.
    return tool_enabled("pwiki") and ((ctx.local and ctx.policy.xhs) or "PersonalWiki" in ctx.policy.user_folders)


def _folder_open(rel: str) -> bool:
    """这个开放文件夹里的路径现在让不让看：个人 Wiki 归「看个人 Wiki」管，其余归「读开放文件夹」。列、读、搜都问这一处。"""
    return tool_enabled("pwiki" if rel.split("/")[0] == "PersonalWiki" else "files")


def _check_folder(ctx: Ctx, rel: str) -> None:
    if any(rel == f or rel.startswith(f + "/") for f in ctx.policy.user_folders) and not _folder_open(rel):
        raise Denied("DISABLED", "这个文件夹现在不让 AI 看，在设置里打开才行")


def search(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    from .remote import tools as rtools
    from .ask_intent import item_kinds, item_tag_list
    filters = _search_filters(args)
    query = _str(args, "query")
    limit = _int(args.get("limit"), SEARCH_DEFAULT, 1, SEARCH_MAX)
    offset = _int(args.get("offset"), 0, 0, 10 ** 6)
    detail = _str(args, "detail", limit=10) or "hits"
    if detail not in ("hits", "brief"):
        raise Denied("INVALID_ARGUMENT", "detail 只能是 hits 或 brief")
    pol = ctx.policy
    library = rtools._library_candidates(pol, query, filters, semantic=ctx.vectors_enabled) if pol.xhs else []
    # 带过滤条件时只搜收藏库（文件夹没有作者 / 收藏时间）
    folders = [] if filters or not query else rtools._search_folders(pol, query, rtools.SCAN_FILES_MAX, ("Web/Xiaohongshu",) if pol.xhs else ())
    folders = [f for f in folders if _folder_open(f["path"])]
    if query and not filters and _wiki_allowed(ctx):
        from . import personal_wiki_search as pws
        pages = pws.search(query, pol.root, limit=None)
        folders = [{"title": p["title"], "wiki_id": p["id"]} for p in pages] + [
            f for f in folders if not f["path"].startswith("PersonalWiki/")]
    total = len(library) + len(folders)
    rows: list[dict[str, Any]] = []
    pos = offset
    while len(rows) < limit and pos < total:
        if pos < len(library):
            cand = library[pos]
            it = cand["item"]
            agent = it.get("agent_md") if isinstance(it.get("agent_md"), str) and pol.allowed_file(it["agent_md"]) else None
            row = {"id": _short_id(it.get("id")), "title": it.get("title") or "", "author": it.get("author") or "",
                   "summary": _row_summary(it, BRIEF_SUMMARY_CHARS if detail == "brief" else 80), "date": it.get("date") or "",
                   "tags": item_tag_list(it)[:ROW_TAGS], **({"albums": it["albums"]} if it.get("albums") else {}),
                   **({"src": it["src"]} if it.get("src") else {}),
                   "kinds": item_kinds(it), "source_url": it.get("url") or None,
                   "score": round(float(cand.get("score") or 0), 4), "agent_md": _abs(ctx, agent)}
            if detail == "hits":
                row["hits"] = _hits_for(cand)
            rows.append(row)
        else:
            f = folders[pos - len(library)]
            if "wiki_id" in f:
                rows.append({"title": f["title"], "id": f["wiki_id"], "source_kind": "wiki", "tool": "pwiki"})
            else:
                rows.append({"title": f["title"], "path": _abs(ctx, f["path"])})
        pos += 1
    if offset == 0 and pol.xhs:
        try:
            label = query or (("过滤：" + json.dumps(filters, ensure_ascii=False)) if filters else "浏览全部")
            record_search(label, [r["title"] for r in rows if r.get("source_kind") != "wiki"], total, ctx.who)
        except Exception as exc:  # noqa: BLE001 - 历史只是记录，写不上不影响搜索
            print(f"[mcp] 搜索历史没写上：{errtext(exc)}", file=sys.stderr)
    out = {"found": total, "offset": offset, "next_offset": pos if pos < total else None, "results": rows,
           **({"filters": filters} if filters else {})}
    if not pol.xhs:
        return out
    if not total and filters.get("album"):
        names = _album_names()
        out["note"] = (f"没有在「{filters['album']}」专辑里的篇；用户的专辑：" + "、".join(names[:30])) if names \
            else "专辑还没同步过（albums sync 还没跑过）"
    elif not total and filters.get("tag"):
        out["note"] = f"没有带「{filters['tag']}」标签的篇；库里相近 / 常用的标签：" + "、".join(_tag_suggestions(filters["tag"]))
    elif not total and filters.get("added_since"):
        out["note"] = "这段入库日期里没有新进库的篇（入库日期 = 第一次归档那天）"
    return out


# ---------------------------------------------------------------- ask

NO_PARENT_TEXT = "找不到上一轮，告诉我是哪篇？（追问时带上一轮返回的 thread_id，或在 context 里给 previous_question / source_ids）"
_LOCAL_PATH_KEYS = ("agent_md", "markdown_path", "delivery", "history")


def ask(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    """问收藏（1018 v2.1 §5：有会话状态）。
    thread_id：上一轮返回的 turn.thread_id，追问带它最准；context:{previous_question, source_ids}：存不了状态的客户端带这个。
    都没带时只在问句是追问（第 N 篇 / 刚才 / 其他 / 那 X 呢）才取**同一凭据** 15 分钟内的最后一轮，回答第一行写明接的是哪一问；
    绑不到又是指代型 → 不检索，直接问用户是哪篇。指代解析（第 N 篇 → 单篇；其他 → 排除上一轮；那 X 呢 → 换对象）见 ask_followup。"""
    from . import ask as ask_mod, ask_followup
    if not ctx.policy.xhs:
        raise Denied("NOT_OPEN", "收藏库没有开放给你")
    question = _str(args, "question", required=True, limit=2000)
    thread_id = _str(args, "thread_id", limit=64) or None
    context = args.get("context") if isinstance(args.get("context"), dict) else None
    parent, how = ask_followup.bind_parent(question, thread_id=thread_id, who=ctx.who)
    allow_wiki = _wiki_allowed(ctx)
    if parent is None and context:
        items = _items()
        if allow_wiki:
            items = items + ask_mod.personal_wiki_hits("", {}, ids=context.get("source_ids") or [], search=False)
        parent, how = ask_followup.parent_from_context(context, items), "context"
    if parent and not allow_wiki and ask_mod.turn_uses_wiki(parent):
        parent = thread_id = None
    lead = ""
    if parent is None:
        if ask_followup.is_deictic(question) and not thread_id:
            return {"status": "ok", "kind": "answer", "mode": "direct", "markdown": NO_PARENT_TEXT, "sources": [], "related": [],
                    "model_called": False, "needs_context": True, **({"thread_id": thread_id} if thread_id else {})}
        return _remote_shape(ctx, ask_mod.answer(question, thread_id=thread_id, who=ctx.who, allow_wiki=allow_wiki))
    plan = ask_followup.resolve(question, parent)
    if how == "fallback":
        lead = f"（接着上一问「{str(parent.get('q') or '')[:40]}」）"
    if plan.get("note") and plan["kind"] in ("expand", "object"):
        lead = (lead + " " if lead else "") + plan["note"]
    history = [{"role": "user", "content": str(parent.get("q") or "")}, {"role": "assistant", "content": str(parent.get("head") or "（上一答略）")}]
    kwargs: dict[str, Any] = {"history": history, "who": ctx.who, "thread_id": thread_id or parent.get("thread_id"),
                              "parent_turn_id": parent.get("turn_id")}
    if plan["kind"] in ("single", "object"):
        kwargs["source_ids"] = plan["source_ids"]
    elif plan["kind"] == "expand":
        kwargs["exclude_ids"] = plan.get("exclude_ids") or []
        kwargs["avoid"] = plan.get("avoid") or []
    elif plan["kind"] == "missing":
        return {"status": "ok", "kind": "answer", "mode": "direct", "markdown": plan["note"] + "。要看哪一篇？", "sources": [], "related": [],
                "model_called": False, "needs_context": True, "thread_id": kwargs["thread_id"]}
    result = ask_mod.answer(plan.get("question") or question, allow_wiki=allow_wiki, **kwargs)
    if lead and result.get("status", "ok") == "ok" and result.get("markdown"):
        result["markdown"] = lead + "\n\n" + result["markdown"]
    result["followup"] = {"bound": how, "kind": plan["kind"], "parent_turn_id": parent.get("turn_id"),
                          **({"question": plan.get("question")} if plan.get("question") and plan.get("question") != question else {})}
    return _remote_shape(ctx, result)


def _remote_shape(ctx: Ctx, result: dict[str, Any]) -> dict[str, Any]:
    """远程渠道（ctx.local=False）：剥本机绝对路径（agent_md / markdown_path / 附件文件路径 / delivery / history），
    `![[rel|360]]` 换回「（图：来源N 图M）」+ images 列表（客户端用 image 工具取）。本机 stdio 原样。"""
    if ctx.local or not isinstance(result, dict):
        return result
    from . import ask as ask_mod
    out = {k: v for k, v in result.items() if k not in _LOCAL_PATH_KEYS}
    if out.get("markdown"):
        out["markdown"] = ask_mod.remote_images(out["markdown"], out.get("images"))
    for key in ("sources", "related"):
        rows = []
        for src in out.get(key) or []:
            if not isinstance(src, dict):
                continue
            row = {k: v for k, v in src.items() if k not in ("agent_md", "markdown_path", "attachments")}
            atts = [{"name": Path(str(a.get("file") or "")).name} for a in (src.get("attachments") or []) if isinstance(a, dict) and a.get("file")]
            if atts:
                row["attachments"] = atts
            rows.append(row)
        out[key] = rows
    return out


# ---------------------------------------------------------------- read

_SECTION = re.compile(r"^## +(.+?)\s*$", re.M)


def split_sections(text: str) -> tuple[str, list[tuple[str, str]]]:
    """(# 标题那段, [(小节名, 小节全文含标题行)])。"""
    marks = list(_SECTION.finditer(text))
    if not marks:
        return text, []
    head = text[:marks[0].start()]
    out = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        out.append((m.group(1).strip(), text[m.start():end]))
    return head, out


def _object_files(obj: Path) -> list[str]:
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(obj):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for fn in sorted(filenames):
            if fn.startswith("."):
                continue
            out.append(os.path.relpath(os.path.join(dirpath, fn), obj).replace("\\", "/"))
            if len(out) >= RAW_FILES_MAX:
                return out
    return out


def read(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    from .remote import tools as rtools
    if args.get("id") in (None, "") and isinstance(args.get("path"), str):
        rel = _to_rel(ctx, args["path"])
        _check_folder(ctx, rel)
        return rtools.read(ctx.policy, {**args, "path": rel})   # 旧客户端：read(path) = 读文件
    ref = _str(args, "id", required=True, limit=300)
    pol = ctx.policy
    if not pol.xhs:
        raise Denied("NOT_OPEN", "收藏库没有开放给你")
    it = find_item(ref)
    if not it:
        raise Denied("NOT_FOUND", f"没有这篇：{ref}（id 用 search / recent / selections 给出的）")
    agent = it.get("agent_md") if isinstance(it.get("agent_md"), str) else None
    if agent:
        agent = layout.rebase(agent, pol.root)   # 1202：目录数据可能是迁移前建的，前缀换成当前布局
    if not agent:
        raise Denied("NOT_FOUND", "这篇还没有机读版（agent.md），等下次同步渲染")
    try:
        target = pol.resolve_file(agent)
    except Denied as exc:
        if exc.code != "NOT_FOUND":
            raise
        # 1219：目录里总写着机读版路径，文件在不在要到这儿才知道
        raise Denied("NOT_FOUND", "这篇还没有机读版（agent.md），等下次同步渲染") from None
    if os.path.getsize(target) > MAX_READ_BYTES:
        raise Denied("TOO_LARGE", "机读版太大，不提供")
    text = target.read_bytes().decode("utf-8", errors="replace")
    from .mcp_video import fresh_transcript
    speech = fresh_transcript(pol, it, target)
    if speech:
        sections = list(_SECTION.finditer(text))
        old = next((i for i, mark in enumerate(sections) if mark[1].strip() == "视频文字稿"), None)
        if old is None:
            text = text.rstrip() + "\n\n## 视频文字稿\n\n" + speech + "\n"
        else:
            end = sections[old + 1].start() if old + 1 < len(sections) else len(text)
            text = text[:sections[old].start()] + "## 视频文字稿\n\n" + speech + "\n\n" + text[end:]
    from . import cowatch, visits
    annotations, annotations_error = [], ""
    if tool_enabled("annotations", "list"):
        try:
            annotations = public_annotations(ctx, it)
        except Denied as exc:
            if exc.code != "CORRUPT":
                raise
            annotations_error = exc.message
    script = cowatch.compose(pol, it, annotations)
    if script:
        first = _SECTION.search(text)
        at = first.start() if first else len(text)
        text = text[:at].rstrip() + "\n\n## 共看稿\n\n" + script + "\n\n" + text[at:]
    _, atts = rtools._archive_paths(it)
    for a in atts:
        if not pol.allowed_file(a):
            continue
        try:
            body = pol.resolve_file(a).read_bytes().decode("utf-8", errors="replace")
        except (Denied, OSError):
            continue
        # 1209：附件 md 里自己的标题（PDF 每页「## 第 N 页」、Word 的 ## 小标题）降两级——不然 split_sections 把它们切成新段，
        # part="附件全文" 只剩「# x.pdf（N 页）」一行
        body = re.sub(r"^(#{1,6})(?=\s)", r"##\1", body.strip(), flags=re.M)
        text = text.rstrip("\n") + f"\n\n## 附件全文：{a.rsplit('/', 1)[-1]}\n\n" + body + "\n"
    text = text.replace("需要看原图用 read_asset", "需要看原图用 image")   # 1101：看图的工具叫 image；1218 起新渲染的机读版直接写 image，这行只给还没重渲染的旧 agent.md
    from .agentmd import public_links
    text = public_links(text)
    head, sections = split_sections(text)
    names = [s[0] for s in sections]
    if "评论" in names:
        names.append("全部评论")   # 1209：机读版只放精选的评论（读得轻），全部的按需现拼（信息不丢）
    part = _str(args, "part", limit=60)
    if part:
        key = part.casefold().lstrip("#").strip()
        floor = re.fullmatch(r"(?:评论\s*)?(c\d+(?:\.\d+)?)(?:的图\d+)?", key)   # 1219：search 的 loc 原样拿来就能取那一楼
        if key == "全部评论" or floor:
            from . import domain, render
            parsed = domain.parse_item_id(it.get("id"))
            text = render.all_comments_section(*parsed, floor[1] if floor else "") if parsed else ""
            if not text:
                raise Denied("NOT_FOUND", f"这篇没有 {floor[1]} 这一楼" if floor else "这篇没有评论")
        else:
            hits = [s for s in sections if s[0].casefold() == key] or [s for s in sections if key in s[0].casefold()]
            if not hits:
                raise Denied("NOT_FOUND", f"没有「{part}」这一段；有：{'、'.join(names)}")
            text = "".join(s[1] for s in hits)
    elif script:
        # 共看稿里已经按秒排好了画面文字，整篇读时不再重复给；要原样的用 part 取
        text = head + "".join(s[1] for s in sections if s[0] != "视频画面文字")
    offset = _int(args.get("offset"), 0, 0, len(text))
    limit = _int(args.get("max_chars"), READ_DEFAULT, 1, READ_MAX)
    chunk = text[offset:offset + limit]
    end = offset + len(chunk)
    sid = _short_id(it.get("id"))
    obj = (pol.root.joinpath(*agent.split("/")[:3]) if layout.is_archive_head(agent.split("/")[0])
           else pol.root.joinpath(*pol.xhs_archive.split("/"), sid))   # 1101：B 站在 <归档根>/bilibili/
    out: dict[str, Any] = {
        "id": sid, "title": it.get("title") or "", "date": it.get("date") or "", "source_url": public_links(it.get("url") or "") or None,
        "agent_md": _abs(ctx, agent), "note": _abs(ctx, it.get("note") if isinstance(it.get("note"), str) else None),
        # 1218：远程只给收藏库内相对路径（本机 stdio 给本机 agent 绝对路径，是有意的）
        "raw_dir": str(obj) if ctx.local else obj.relative_to(pol.root).as_posix(),
        "raw_files": _object_files(obj) if obj.is_dir() else [],
        "parts": names, "part": part or None,
        "total_chars": len(text), "offset": offset, "next_offset": end if end < len(text) else None, "text": chunk}
    images = rtools.image_list(pol, agent)
    if images:
        out["images"] = images
    m = _BV_PART.match(sid)   # 1101：B 站多 P 每 P 一篇——告诉对方同一个视频还有哪几 P（各自用 read 读），不用自己去猜
    if m:
        sib = sorted((int(mm.group(2) or 1), _short_id(x.get("id"))) for x in _items()
                     for mm in [_BV_PART.match(_short_id(x.get("id")))] if mm and mm.group(1) == m.group(1))
        if len(sib) > 1:
            out["same_video_parts"] = [i for _, i in sib]
    if annotations:
        out["annotations"] = annotations
    if annotations_error:
        out["annotations_error"] = annotations_error
    if tool_enabled("whats_new"):
        before = visits.of(ctx.actor).get(it["id"])
        if before:
            out["last_read"] = before["at"]
        visits.mark(ctx.actor, it["id"], annotations)
    return out


def image(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    from .remote import tools as rtools
    p = args.get("path")
    return rtools.read_asset(ctx.policy, {"path": _to_rel(ctx, p) if isinstance(p, str) else p})


# ---------------------------------------------------------------- files

def files(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    from .remote import tools as rtools
    raw = args.get("path")
    path = _to_rel(ctx, raw.strip() if isinstance(raw, str) else "")
    pol = ctx.policy
    _check_folder(ctx, path)
    is_file = False
    if path:
        try:
            pol.resolve_dir(path)
        except Denied:
            is_file = True
    if is_file:
        out = rtools.read(pol, {**args, "path": path})
        out["kind"] = "file"
    else:
        out = rtools.list_dir(pol, {"path": path, "offset": args.get("offset"), "limit": args.get("limit")})
        out["kind"] = "dir"
        if not path and not tool_enabled("pwiki"):
            out["entries"] = [e for e in out["entries"] if e["path"].split("/")[0] != "PersonalWiki"]
            out["total"] = len(out["entries"])
        if ctx.local:
            out["vault"] = str(pol.root)
    return out


# ---------------------------------------------------------------- topics

def _live_hits(t: dict[str, Any], items: list[dict[str, Any]], *, allow_model=True) -> list[dict[str, Any]] | None:
    """重算主题命中。未授权模型时只能使用已有向量。"""
    try:
        from . import topics as tmod
        member = tmod.memberships(items, [t], live=allow_model)
    except Exception:  # noqa: BLE001 - fail-open：退回目录里的旧结果
        return None
    return [it for it in items if t["name"] in member.get(str(it.get("id")), [])]


def _topics_stale() -> bool:
    """主题文件比目录数据新 = 目录里的命中还是改之前算的。"""
    from . import topics as tmod
    try:
        return tmod.topics_path().stat().st_mtime > (storage.archive_root() / "catalog-data.json").stat().st_mtime
    except OSError:
        return False


def _topic_public(t: dict[str, Any], items: list[dict[str, Any]], with_items: bool, live: bool = False, *, allow_model=True) -> dict[str, Any]:
    by_id = {str(it.get("id")): it for it in items}
    srcs = []
    for s in t.get("sources") or []:
        it = by_id.get(s)
        srcs.append({"id": _short_id(s), "title": (it or {}).get("title") or "（已不在库里）"})
    hit = _live_hits(t, items, allow_model=allow_model) if live else None
    fresh = hit is not None
    if hit is None:
        hit = [it for it in items if t["name"] in (it.get("topics") or []) or str(it.get("id")) in (t.get("sources") or [])]
    out = {"id": t["id"], "name": t["name"], "keywords": t["keywords"], "sources": srcs, "count": len(hit),
           "created": t.get("created") or "", "count_fresh": fresh}
    if with_items:
        hit.sort(key=lambda it: str(it.get("ts") or it.get("date") or ""), reverse=True)
        out["items"] = [{"id": _short_id(it.get("id")), "title": it.get("title") or "", "date": it.get("date") or "",
                         "summary": _one_sentence(it.get("summary"))} for it in hit[:100]]
    return out


def rebuild_catalog_async(vault: str | os.PathLike | None = None) -> str:
    """主题改了：后台重算目录（命中篇目写在目录数据里），不让这次调用等它。
    1218：子进程显式带上**这次请求的那个库**（LINK_BRAIN_VAULT），不落到默认库（远程服务开的库可以不是本机默认库）。"""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    env = {**os.environ, "LINK_BRAIN_VAULT": str(vault or storage.vault_root())}
    try:
        subprocess.Popen([sys.executable, "-m", "link_brain", "catalog"], cwd=str(storage.repo_root()),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=flags, close_fds=True, env=env)
        return "queued"
    except OSError as exc:
        return f"failed: {exc}"


def _resolve_sources(refs: list[str], items: list[dict[str, Any]]) -> list[str]:
    out, bad = [], []
    for r in refs:
        it = find_item(r, items)
        (out.append(str(it["id"])) if it else bad.append(r))
    if bad:
        raise Denied("NOT_FOUND", "这些 id 不在库里：" + "、".join(bad[:10]))
    return out


def topics(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    from . import topics as tmod
    if not ctx.policy.xhs:
        raise Denied("NOT_OPEN", "收藏库没有开放给你")
    action = _str(args, "action") or "list"
    items = _items()
    if action == "list":
        stale = _topics_stale()
        out = {"topics": [_topic_public(t, items, False) for t in tmod.load()]}
        if stale:
            out["note"] = "主题刚改过、目录还在后台重建：这里的 count 可能是旧的；get 某个主题会当场重算"
        return out
    ref = _str(args, "topic", limit=60)
    if action == "get":
        t = tmod.find(tmod.load(), ref) if ref else None
        if not t:
            raise Denied("NOT_FOUND", f"没有这个主题：{ref}；有：{'、'.join(x['name'] for x in tmod.load())}")
        pub = _topic_public(t, items, True, live=True, allow_model=ctx.vectors_enabled)
        return {"topic": pub, "note": "命中篇目是刚刚当场算的" if pub["count_fresh"]
                else "命中篇目按上次目录重建算（当场重算没成功）" + ("；目录正在后台重建" if _topics_stale() else "")}
    if action not in ("create", "update", "delete"):
        raise Denied("INVALID_ARGUMENT", "action 只能是 list / get / create / update / delete")
    with write_guard("topics"):
        current = tmod.load()
        if action == "create":
            name = tmod.clean_name(_str(args, "name", required=True, limit=200))
            if not name:
                raise Denied("INVALID_ARGUMENT", f"主题名要 1-{tmod.MAX_NAME_CHARS} 个字、不含换行")
            if tmod.find(current, name):
                raise Denied("EXISTS", f"已经有主题「{name}」了，要改用 action=update")
            given = _str_list(args.get("keywords"), "keywords")
            kw_from = "given"
            if not given:
                if ctx.model_enabled:
                    given, kw_from = (tmod.expand_keywords(name) or []), "model"
                else:
                    given, kw_from = [name], "name"
            topic = {"id": tmod._next_id(current), "name": name,
                     "keywords": tmod.clean_keywords(given, name=name, strict=False) or [name],
                     "sources": _resolve_sources(_str_list(args.get("add_sources"), "add_sources"), items),
                     "created": datetime.now().astimezone().isoformat(timespec="seconds")}
            tmod.save(current + [topic])
            result: dict[str, Any] = {"created": _topic_public(topic, items, False, live=True, allow_model=ctx.vectors_enabled), "keywords_from": kw_from}
        else:
            t = tmod.find(current, ref)
            if not t:
                raise Denied("NOT_FOUND", f"没有这个主题：{ref}")
            if action == "delete":
                tmod.save([x for x in current if x["id"] != t["id"]])
                result = {"deleted": {"id": t["id"], "name": t["name"]}}
            else:
                new = dict(t)
                if _str(args, "new_name", limit=200):
                    nn = tmod.clean_name(_str(args, "new_name", limit=200))
                    if not nn:
                        raise Denied("INVALID_ARGUMENT", f"新名字要 1-{tmod.MAX_NAME_CHARS} 个字")
                    clash = tmod.find(current, nn)
                    if clash and clash["id"] != t["id"]:
                        raise Denied("EXISTS", f"已有同名主题：{clash['name']}")
                    new["name"] = nn
                drop = {k.casefold() for k in _str_list(args.get("remove_keywords"), "remove_keywords")}
                kws = [k for k in new["keywords"] if k.casefold() not in drop]
                kws += _str_list(args.get("add_keywords"), "add_keywords")
                new["keywords"] = tmod.clean_keywords(kws, strict=False) or [new["name"]]
                srcs = list(new.get("sources") or [])
                drop_src = set(_resolve_sources(_str_list(args.get("remove_sources"), "remove_sources"), items)) \
                    if args.get("remove_sources") else set()
                srcs = [s for s in srcs if s not in drop_src and _short_id(s) not in {_short_id(d) for d in drop_src}]
                for s in _resolve_sources(_str_list(args.get("add_sources"), "add_sources"), items):
                    if s not in srcs:
                        srcs.append(s)
                new["sources"] = srcs
                if new == t:
                    raise Denied("INVALID_ARGUMENT", "没有要改的：给 new_name / add_keywords / remove_keywords / add_sources / remove_sources")
                tmod.save([new if x["id"] == t["id"] else x for x in current])
                result = {"updated": _topic_public(new, items, False, live=True, allow_model=ctx.vectors_enabled)}
    result["catalog"] = rebuild_catalog_async(ctx.policy.root)
    result["note"] = ("这个主题的命中数是刚刚当场算的；目录页 / 其他主题的统计在后台重建，约一两分钟" if action != "delete"
                      else "已删除；目录在后台重建，约一两分钟")
    return result


# ---------------------------------------------------------------- selections（暗号）

def _parse_time(s: Any) -> datetime:
    try:
        dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    return dt if dt.tzinfo else dt.astimezone()


def numbered_selections() -> list[dict[str, Any]]:
    """所有暗号，带编号（按创建时间从 1 编起，最早的是 1），新的在前。"""
    from . import selections as smod
    # 新选集插在最前。同毫秒时保留文件顺序，编号与列表从同一次排序得出。
    newest = sorted(smod.load(), key=lambda r: _parse_time(r["created_at"]), reverse=True)
    for i, row in enumerate(reversed(newest), 1):
        row["no"] = i
    return newest


_LATEST = {"latest", "最新", "最近", "最新的", "最近的", "上一个", "刚才", "刚存的", "last", "newest"}


def resolve_selection_ref(ref: str, rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """暗号 → 选集列表。顺序：名字原样 → 最新 → 编号（精确优先；单数字编号 <10 时连写拆开）→ 宽松名字。
    返回 (命中, 候选名)。"""
    from . import selections as smod
    text = str(ref or "").strip()
    for r in rows:
        if r["name"] == text:
            return [r], []
    core = re.sub(r"^(暗号|选集|编号|第|#|no\.?)\s*", "", text, flags=re.I).strip()
    core = re.sub(r"\s*(号|个)$", "", core)
    if not rows:
        return [], []
    if core.casefold() in _LATEST or text.casefold() in _LATEST:
        return [rows[0]], []
    by_no = {r["no"]: r for r in rows}
    if re.fullmatch(r"\d+", core):
        if int(core) in by_no:                            # 有歧义时精确优先：「12」有 12 号就是 12 号
            return [by_no[int(core)]], []
        digits = [int(c) for c in core]
        if len(digits) > 1 and all(d in by_no and d < 10 for d in digits):
            return [by_no[d] for d in dict.fromkeys(digits)], []
        return [], []
    if re.fullmatch(r"\d+(\s*[,，、/\s]\s*\d+)+", core):
        nums = [int(x) for x in re.split(r"[,，、/\s]+", core) if x]
        missing = [n for n in nums if n not in by_no]
        if missing:
            return [], [f"没有编号 {', '.join(map(str, missing))}"]
        return [by_no[n] for n in dict.fromkeys(nums)], []
    hit, maybe = smod.find(core or text, rows)
    return ([hit] if hit else []), maybe


def _selection_rows(sel: dict[str, Any], ctx: Ctx, by_id: dict[str, dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    from .remote import tools as rtools
    out, missing = [], []
    for i in sel["ids"]:
        it = by_id.get(i) or by_id.get(domain.item_id("xiaohongshu", _short_id(i)))
        if not it:
            missing.append(_short_id(i))
            continue
        agent, atts = rtools._archive_paths(it)
        note = it.get("note") if isinstance(it.get("note"), str) else None
        out.append({"id": _short_id(it.get("id")), "title": it.get("title") or "",
                    "added_at": (sel.get("added") or {}).get(i) or sel.get("created_at"),
                    "agent_md": _abs(ctx, agent if agent and ctx.policy.allowed_file(agent) else None),
                    "note": _abs(ctx, note if note and ctx.policy.allowed_file(note) else None),
                    "source_url": it.get("url")})
    return out, missing


def _sel_summary(r: dict[str, Any]) -> dict[str, Any]:
    return {"no": r["no"], "name": r["name"], "count": len(r["ids"]), "created_at": r["created_at"],
            "updated_at": r.get("updated_at") or r["created_at"]}


def selections(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    from . import selections as smod
    if not ctx.policy.xhs:
        raise Denied("NOT_OPEN", "收藏库没有开放给你，暗号也读不到")
    action = _str(args, "action") or "list"
    if action == "list":
        rows = numbered_selections()
        limit = _int(args.get("limit"), 50, 1, 500)
        return {"count": len(rows), "selections": [_sel_summary(r) for r in rows[:limit]]}
    if action == "get":
        ref = _str(args, "ref", required=True, limit=200)
        rows = numbered_selections()
        hits, maybe = resolve_selection_ref(ref, rows)
        if not hits:
            raise Denied("NOT_FOUND", f"没有暗号「{ref}」" + (("；可能是：" + "、".join(maybe)) if maybe else "")
                         + "；现有：" + "、".join(f"{r['no']}.{r['name']}" for r in rows[:15]))
        by_id = {str(it.get("id")): it for it in _items()}
        groups = []
        for sel in hits:
            items, missing = _selection_rows(sel, ctx, by_id)
            g = {**_sel_summary(sel), "items": items}
            if missing:
                g["missing"] = missing
            groups.append(g)
        return {"selections": groups, "note": "用 read 按 id 读全文"}
    if action == "save":
        refs = _str_list(args.get("ids"), "ids")
        if not refs:
            raise Denied("INVALID_ARGUMENT", "ids 不能为空：给一组文章 id")
        items = _items()
        ids = list(dict.fromkeys(_resolve_sources(refs, items)))
        name = " ".join(_str(args, "name", limit=200).split())[:40]
        overwrite = args.get("overwrite") is True
        path = smod.path()
        with write_guard("selections"):
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                doc = {}
            except (OSError, ValueError):
                raise Denied("CORRUPT", "selections.json 读不了（坏了），先修好再存") from None
            if not isinstance(doc, dict):
                doc = {}
            raw_rows = [r for r in (doc.get("selections") or []) if isinstance(r, dict)] \
                if isinstance(doc.get("selections"), list) else []
            no = len(smod.load()) + 1
            if not name:
                taken = {str(r.get("name")) for r in raw_rows}
                name = f"暗号{no}"
                while name in taken:
                    no += 1
                    name = f"暗号{no}"
            now = datetime.now(timezone.utc)
            stamp = now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"
            prev = next((r for r in raw_rows if r.get("name") == name), None)
            if prev and not overwrite:
                # 1019 作者：同名合并（abc + bd = abcd），不覆盖；overwrite=true 才整组替换
                old_ids = [str(i) for i in prev.get("ids") or []]
                added = dict(prev.get("added") or {})
                for i in old_ids:
                    added.setdefault(i, prev.get("created_at") or stamp)
                for i in ids:
                    if i not in old_ids:
                        old_ids.append(i)
                        added[i] = stamp
                row = {"name": name, "ids": old_ids, "added": added, "created_at": prev.get("created_at") or stamp,
                       "updated_at": stamp}
            else:
                row = {"name": name, "ids": ids, "added": {i: stamp for i in ids}, "created_at": stamp}
            doc["selections"] = [row] + [r for r in raw_rows if r.get("name") != name]
            _write_json(path, doc)
        saved = next(r for r in numbered_selections() if r["name"] == name)
        return {"saved": _sel_summary(saved),
                "hint": f"以后说「暗号 {saved['no']}」或「{name}」就能取回"}
    raise Denied("INVALID_ARGUMENT", "action 只能是 list / get / save")


# ---------------------------------------------------------------- recent / history

_BV_PART = re.compile(r"^(BV[0-9A-Za-z]+)(?:_p(\d+))?$")
_P_SUFFIX = re.compile(r"\s*·\s*P\d+(?:\s.*)?$")


def _fold_bili_parts(rows: list[tuple[Any, dict[str, Any]]]) -> list[tuple[Any, dict[str, Any]]]:
    """1101 作者「多 P 合成 1 条」：同步把多 P 拆成每 P 一篇（BV…、BV…_p2）——这里同一个 BV 只留一条（最小的 P），
    标题去掉「 · P1 …」，记 parts = 几个 P；位置按这组里最新的那篇。"""
    groups: dict[str, list[tuple[int, int]]] = {}
    for i, (_, it) in enumerate(rows):
        m = _BV_PART.match(_short_id(it.get("id")))
        if m:
            groups.setdefault(m.group(1), []).append((int(m.group(2) or 1), i))
    drop: set[int] = set()
    head: dict[int, dict[str, Any]] = {}
    for parts in groups.values():
        if len(parts) < 2:
            continue
        parts.sort()
        base = rows[parts[0][1]][1]
        first = min(i for _, i in parts)   # rows 新的在前：这组里最靠前的位置
        head[first] = {**base, "title": _P_SUFFIX.sub("", str(base.get("title") or "")) or base.get("title"), "_parts": len(parts)}
        drop.update(i for _, i in parts if i != first)
    return [(dt, head.get(i, it)) for i, (dt, it) in enumerate(rows) if i not in drop]


def recent(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    if not ctx.policy.xhs:
        raise Denied("NOT_OPEN", "收藏库没有开放给你")
    limit = _int(args.get("limit"), RECENT_LIMIT, 1, 200)
    offset = _int(args.get("offset"), 0, 0, 100_000)
    raw_date = _str(args, "date", limit=20)
    raw_since = _str(args, "since", limit=20)
    raw_until = _str(args, "until", limit=20)
    by_day = bool(raw_date or raw_since or raw_until)
    d_on = _parse_day(raw_date, "date") if raw_date else ""
    d_since = d_on or (_parse_day(raw_since, "since") if raw_since else "")
    d_until = d_on or (_parse_day(raw_until, "until") if raw_until else "")
    if d_since and d_until and d_since > d_until:
        raise Denied("INVALID_ARGUMENT", f"since ({d_since}) 不能晚于 until ({d_until})")
    days = _int(args.get("days"), RECENT_DAYS, 1, 3650)
    cutoff = datetime.now().astimezone() - timedelta(days=days)
    rows = []
    for it in _items():
        ts = it.get("ts") or it.get("date")
        dt = _parse_time(ts)
        if by_day:
            item_day = str(it.get("date") or "")[:10]
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", item_day) and dt > datetime.min.replace(tzinfo=timezone.utc):
                item_day = dt.astimezone().strftime("%Y-%m-%d")
            if not item_day:
                continue
            if (d_since and item_day < d_since) or (d_until and item_day > d_until):
                continue
            rows.append((dt, it))
        elif dt >= cutoff:
            rows.append((dt, it))
    rows.sort(key=lambda x: x[0], reverse=True)
    rows = _fold_bili_parts(rows)
    # 1101 作者：只是给 AI 分享生活——不带同步记录那些行（不污染注意力）；没有概要就不写空的 summary 键
    out = []
    for _, it in rows[offset:offset + limit]:
        row = {"id": _short_id(it.get("id")), "title": it.get("title") or "", "date": it.get("date") or ""}
        if it.get("_parts"):
            row["parts"] = it["_parts"]
        summ = _one_sentence(it.get("summary"), 120)
        if summ:
            row["summary"] = summ
        out.append(row)
    next_off = (offset + len(out)) if (offset + len(out)) < len(rows) else None
    if by_day:
        meta: dict[str, Any] = {"date": d_on} if d_on else {k: v for k, v in (("since", d_since), ("until", d_until)) if v}
        return {**meta, "found": len(rows), "offset": offset, "next_offset": next_off, "items": out}
    res: dict[str, Any] = {"days": days, "found": len(rows), "items": out}
    if offset or next_off is not None:
        res["offset"] = offset
        res["next_offset"] = next_off
    return res


def history(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    if not ctx.local and not ctx.policy.xhs:
        raise Denied("NOT_OPEN", "未共享收藏库，无法读取搜索历史")
    n = _int(args.get("lines"), HISTORY_TAIL_DEFAULT, 1, HISTORY_TAIL_MAX)
    try:
        lines = history_path().read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return {"text": "", "total_lines": 0, "note": "还没有搜索历史"}
    tail = lines[-n:]
    # 尾部没带上日期标题时补一个，免得看不出是哪天
    if tail and not any(l.startswith("## ") for l in tail[:1]):
        for l in reversed(lines[:len(lines) - n]):
            if l.startswith("## "):
                tail = [l, "（…前面略…）"] + tail
                break
    return {"text": "\n".join(tail), "total_lines": len(lines), "path": _abs(ctx, f"{storage.archive_rel(ctx.policy.root)}/{HISTORY_FILE}")}


# ---------------------------------------------------------------- index / wiki / guide（10-10 索引树）

INDEX_LIST_DEFAULT = 50
INDEX_LIST_MAX = 200
WIKI_READ_DEFAULT = 30000


def _compact(it: dict[str, Any]) -> dict[str, Any]:
    return {"id": _short_id(it.get("id")), "title": it.get("title") or "", "date": it.get("date") or "",
            "summary": _one_sentence(it.get("summary"))}


def index(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    from . import indextree
    if not ctx.policy.xhs:
        raise Denied("NOT_OPEN", "收藏库没有开放给你")
    data = indextree.load()
    path = _str(args, "path", limit=300)
    wiki_rows = data.get("wiki") or {}
    if not path:
        nodes = [{"path": n.get("path"), "name": n.get("name"), "depth": n.get("depth"), "count": n.get("count"),
                  **({"wiki": True, "wiki_page": bool((wiki_rows.get(n.get("path")) or {}).get("exists"))} if n.get("wiki") else {})}
                 for n in data.get("nodes") or []]
        out = {"generated_at": data.get("generated_at"), "total": data.get("total"), "classified": data.get("classified"),
               "unclassified": (data.get("unclassified") or {}).get("count", 0), "nodes": nodes,
               "note": "path 给节点路径（如「美食/菜谱」）看这个节点的笔记；path='unclassified' 看未归类；"
                       "一篇可以在几个节点里，父节点的篇数含子节点"}
        if data.get("warnings"):
            out["warnings"] = [w.get("text") for w in data["warnings"] if isinstance(w, dict)][:20]
        return out
    limit = _int(args.get("limit"), INDEX_LIST_DEFAULT, 1, INDEX_LIST_MAX)
    offset = _int(args.get("offset"), 0, 0, 10 ** 6)
    if indextree.norm_path(path) in {indextree.norm_path(x) for x in indextree.UNCLASSIFIED_REFS}:
        ids, head = list((data.get("unclassified") or {}).get("items") or []), {"path": indextree.UNCLASSIFIED}
    else:
        node, near = indextree.find_node(data, path)
        if node is None:
            raise Denied("NOT_FOUND", f"索引里没有「{path}」" + (f"；是不是：{'、'.join(near[:8])}" if near else "")
                         + "（不带 path 调用看整棵树）")
        ids = list(node.get("items") or [])
        by_path = {n.get("path"): n for n in data.get("nodes") or []}
        head = {"path": node["path"], "tags": node.get("tags") or [], "wiki": bool(node.get("wiki")),
                "children": [{"path": c, "count": (by_path.get(c) or {}).get("count", 0)} for c in node.get("children") or []]}
        if node.get("wiki"):
            head["wiki_page"] = bool((wiki_rows.get(node["path"]) or {}).get("exists"))
    by_id = {str(it.get("id")): it for it in _items()}
    page = [by_id[i] for i in ids[offset:offset + limit] if i in by_id]
    end = offset + limit
    return {**head, "count": len(ids), "offset": offset, "next_offset": end if end < len(ids) else None,
            "items": [_compact(it) for it in page], "note": "要看全文用 read(id)"}


def wiki(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    from . import wiki as wiki_mod
    if not tool_enabled("wiki"):
        raise Denied("DISABLED", "分类 Wiki 暂未开放")
    if not ctx.policy.xhs:
        raise Denied("NOT_OPEN", "收藏库没有开放给你")
    path = _str(args, "path", limit=300)
    if not path:
        rows = wiki_mod.pages()
        return {"pages": [{**r, "file": _abs(ctx, r.get("file")) if r.get("exists") else None} for r in rows],
                "note": "path 给节点路径读全文；标了 wiki 还没生成的，可以照 guide 的方法用 index + read 自己整理"}
    row, text, cands = wiki_mod.read_page(path)
    if row is None:
        raise Denied("NOT_FOUND", f"没有「{path}」的 wiki" + (f"；有：{'、'.join(cands[:10])}" if cands else ""))
    if text is None:
        return {"path": row["path"], "exists": False,
                "note": "这个节点标了 wiki，还没生成：可以照 guide 的方法，用 index(path) 拿篇目、read 逐篇读，自己写一份"}
    offset = _int(args.get("offset"), 0, 0, len(text))
    limit = _int(args.get("max_chars"), WIKI_READ_DEFAULT, 1, READ_MAX)
    chunk = text[offset:offset + limit]
    end = offset + len(chunk)
    return {"path": row["path"], "exists": True, "file": _abs(ctx, row.get("file")), "based": row.get("based"),
            "new_since": row.get("new_since"), "generated_at": row.get("generated_at"), "total_chars": len(text),
            "offset": offset, "next_offset": end if end < len(text) else None, "text": chunk}


PWIKI_LIST_MAX = 500
PWIKI_SEARCH_DEFAULT = 5
PWIKI_SEARCH_MAX = 20


def _pwiki_file(ctx: Ctx, name: str) -> str:
    """页面文件：本机给绝对路径，远程给 vault 相对路径（不露本机路径）。"""
    from . import wiki_page as wp
    return str(ctx.policy.root / wp.DIR_NAME / name) if ctx.local else f"{wp.DIR_NAME}/{name}"


def pwiki(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    """个人 Wiki（10-31）：作者自己写的知识页 vault/PersonalWiki/。只读。
    无参数 = 列出页面；query = 搜（标题 / 标签 / 正文）；id = 读整页（id 或标题都认，长页分页）。
    和 `wiki`（索引树的节点 wiki，vault/wiki/）不是一回事。本机沿用收藏库授权，远程须单独开放 PersonalWiki。"""
    from . import personal_wiki_search as pws
    if not tool_enabled("pwiki"):   # 1218：功能关着——老客户端缓存了工具表照样调，回一句清楚的话，不报错栈
        raise Denied("DISABLED", "个人 Wiki 已关闭")
    if not _wiki_allowed(ctx):
        raise Denied("NOT_OPEN", "个人 Wiki 没有开放给你")
    vault = ctx.policy.root
    ref = _str(args, "id", limit=200)
    query = _str(args, "query", limit=500)
    if ref:
        page = pws.get(ref, vault)
        if page is None:
            near = [r["title"] for r in pws.search(ref, vault, limit=5)]
            raise Denied("NOT_FOUND", f"个人 Wiki 里没有「{ref}」" + (f"；是不是：{'、'.join(near)}" if near else "")
                         + "（不带参数调用看全部页面）")
        body = page.pop("body")
        offset = _int(args.get("offset"), 0, 0, len(body))
        limit = _int(args.get("max_chars"), WIKI_READ_DEFAULT, 1, READ_MAX)
        chunk = body[offset:offset + limit]
        end = offset + len(chunk)
        return {**page, "file": _pwiki_file(ctx, page["file"]), "total_chars": len(body), "offset": offset,
                "next_offset": end if end < len(body) else None, "text": chunk,
                "note": "这是用户自己写的判断和偏好；正文里 [标题](lwa:<id>) 是用户引用的收藏，可以用 read(id) 看原文"}
    if query:
        rows = pws.search(query, vault, limit=_int(args.get("limit"), PWIKI_SEARCH_DEFAULT, 1, PWIKI_SEARCH_MAX))
        return {"query": query, "found": len(rows),
                "results": [{**{k: r[k] for k in ("id", "title", "tags", "snippet", "score", "updated")},
                             "file": _pwiki_file(ctx, r["file"])} for r in rows],
                "note": "id 读整页：pwiki(id=…)" if rows else "个人 Wiki 里没搜到；收藏原文用 search"}
    rows = pws.list_pages(vault)
    limit = _int(args.get("limit"), PWIKI_LIST_MAX, 1, PWIKI_LIST_MAX)
    return {"count": len(rows), "pages": [{k: r[k] for k in ("id", "title", "role", "tags", "lead", "updated")} for r in rows[:limit]],
            "note": ("用户自己写的知识页（role=topic 是文件夹页）。query 搜、id 读整页；里面是用户的判断和偏好，和收藏原文冲突时以这里为准"
                     if rows else "用户还没写个人 Wiki")}


def skills(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    """问收藏的技能（1015 第二批）：list = 有哪些（id · 名字 · 一句说明 · 内置 / 用户）；get = 某个技能的正文（写法要求）。只读。"""
    if not ctx.local and not ctx.policy.xhs:
        raise Denied("NOT_OPEN", "未共享收藏库，无法读取问收藏技能")
    from . import skills as skills_mod
    action = _str(args, "action", limit=10) or "list"
    if action == "list":
        rows = skills_mod.list_skills()["skills"]
        return {"skills": [{k: r.get(k) for k in ("id", "title", "description", "source", "ok", "error") if r.get(k) is not None}
                           for r in rows],
                "how": "回答某类问题前用 skills(action='get', id=…) 取那个技能的写法要求，照它组织；收藏内容用 search / read 取。"}
    if action == "get":
        sid = _str(args, "id", required=True, limit=40)
        s = skills_mod.get(sid)
        if not s:
            raise Denied("NOT_FOUND", f"没有这个技能：{sid}（先 skills(action='list')）")
        return {"id": s["id"], "title": s.get("title"), "description": s["description"], "source": s.get("source"),
                "text": s.get("body") or ""}
    raise Denied("INVALID_ARGUMENT", "action 只能是 list 或 get")


SEARCH_GUIDE = ("搜我的收藏（小红书归档 + 开放的文件夹）：关键词或一句话都行，和「问收藏」同一套召回（词法 + 语义 + 扩词缓存），"
                     "不花模型钱。每条一行：id · 标题 · 作者 · 一句话概要 · 收藏日期 · kinds（video / attachment / pdf / image）· "
                     "hits（命中的原文段，每段标来源类型 type：body 正文 / ocr 图片文字 / comment_ocr 评论区图片 / comments 评论区（带 speaker 说话人）/ "
                     "transcript 视频文字稿 / screen 视频画面文字 / attachments 附件 / notes 用户的批注 / ai_notes AI 的批注 / highlights 用户划的重点；"
                     "loc = 图N / 楼号 cN，speaker 是第一个楼号的说话人；楼号可以直接当 read 的 part 取那一楼全文，"
                     "图可以用 read 的 images 路径交给 image 看原图）· agent_md。"
                     "每条还带 tags（标签）、albums（用户在小红书里放进的专辑，有才给）和 source_url（原帖链接）。"
                     "**当目录翻**：不给 query、detail='brief'、limit 30–50 = 按入库时间新→旧一页页翻（不加载正文，概要 ≤120 字，"
                     "没概要的用正文开头）；先自己扫一圈挑感兴趣的再 read(id)，别只靠检索替你筛。"
                     "过滤：added_on（某天入库）/ added_since / added_until（入库日期段）/ tag（按标签）/ album（按用户的专辑）——这几个筛空就是空；"
                     "author / since / until（发帖日期，一篇都没有时退回入库日期）/ kinds 筛空时那一维不算。"
                     "默认一页 15 条；found = 一共几条，next_offset 不为 null 时带 offset 续取。"
                     "要看全文用 read(id)（别去 files 读 Web/Xiaohongshu 下给人看的页面）。每次搜索会记进搜索历史。")


def guide(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    topic = _str(args, "topic", limit=40)
    if topic:
        if topic != "search":
            raise Denied("INVALID_ARGUMENT", "topic 现在只有 search")
        return {"name": "search 怎么用", "text": SEARCH_GUIDE}
    skill = _str(args, "skill", limit=40)
    if skill:
        return skills(ctx, {"action": "get", "id": skill})
    from . import wiki as wiki_mod
    text = wiki_mod.method_text()
    if text is None:
        raise Denied("NOT_FOUND", "方法文档（link_brain/assets/deep-report.md）不在这个安装里")
    return {"name": "收藏深度报告 / 节点 wiki 的方法", "text": text,
            "how": "index 看树、index(path) 拿某个节点的篇目 → read 逐篇读（核心帖连评论区、图片文字一起读）→ 按方法写；"
                   "已经生成过的用 wiki(path) 先看"}


# ---------------------------------------------------------------- 工具表

def _ann(read_only: bool, *, open_world: bool = False, destructive: bool = False) -> dict[str, Any]:
    return {"readOnlyHint": read_only, "destructiveHint": destructive, "idempotentHint": read_only,
            "openWorldHint": open_world}


_ID_DESC = "文章 id（search / recent / selections 给出的；带不带 xhs- 都行，也可以直接贴原文链接）"

TOOLS: list[dict[str, Any]] = [
    {"name": "search",
     # 1230 试用反馈：说明书搬进 guide(topic="search")，这里只留怎么搜；全量注入工具说明的客户端每轮少背几百字
     "description": ("搜我的收藏（小红书 / B 站归档 + 开放的文件夹）：关键词或一句话都行，不花模型钱。每条给 id、标题、概要、收藏日期和命中的原文段 hits，"
                     "要看全文用 read(id)。不给 query、detail='brief'、limit 30–50 = 按入库时间翻目录，适合自己逛。"
                     "next_offset 不为 null 就带 offset 续取。hits 每个字段什么意思、楼号怎么当 part 用、各个筛选的细则：guide(topic=\"search\")。"
                     "每次搜索会记进搜索历史。"),
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
         "query": {"type": "string", "maxLength": 500, "description": "要找什么：关键词或一句话（不给 = 按入库时间新→旧翻目录）"},
         "author": {"type": "string", "description": "只要这个作者（小红书昵称，原样）"},
         "added_on": {"type": "string", "description": "只要这一天入库的（YYYY-MM-DD，或 today/今天、yesterday/昨天）；「今天 / 昨天进了什么」用这个"},
         "added_since": {"type": "string", "description": "入库日期从（YYYY-MM-DD，或 today/yesterday）"},
         "added_until": {"type": "string", "description": "入库日期到（YYYY-MM-DD，或 today/yesterday）"},
         "tag": {"type": "string", "maxLength": 40, "description": "只要带这个标签的（整词优先，没有再按包含；筛空会给相近标签）"},
         "album": {"type": "string", "maxLength": 60, "description": "只要用户放进这个小红书专辑的（专辑是用户自己分的组，和标签不同；筛空会列出用户有哪些专辑）"},
         "since": {"type": "string", "description": "发帖日期从（YYYY-MM-DD；一篇都没有时退回入库日期）"},
         "until": {"type": "string", "description": "发帖日期到（YYYY-MM-DD）"},
         "kinds": {"type": "array", "items": {"type": "string", "enum": ["video", "attachment", "pdf", "image"]},
                   "description": "只要这些类型：video 视频 / attachment 带附件 / pdf 带 PDF 附件 / image 图文"},
         "detail": {"type": "string", "enum": ["hits", "brief"], "default": "hits",
                    "description": "hits = 每条带最多 3 段命中原文（默认）；brief = 只要标题、概要、标签（翻目录用这个）"},
         "limit": {"type": "integer", "minimum": 1, "maximum": SEARCH_MAX, "default": SEARCH_DEFAULT, "description": "这一页最多几条"},
         "offset": {"type": "integer", "minimum": 0, "default": 0, "description": "从第几条开始（续取用上一页的 next_offset）"}}},
     "annotations": _ann(False)},
    {"name": "ask",
     "description": ("问收藏：先检索，再调用已配置的文本模型写一段「判断＋来源导读」的回答（结尾 ## 来源导读 每篇一行说看哪里）。**每次都会花模型钱**；"
                     "只想找资料、自己组织答案时用 search + read，不要用它。"
                     "**追问时带上一轮返回的 turn.thread_id**（「只看刚才第一篇」「那其他旅游呢」这类问法没有它就接不上）；"
                     "存不了状态就在 context 里给 previous_question 和上一轮的 source_ids。结果里 turn.ordered_sources 是「第 N 篇」的编号依据，"
                     "images 是回答里放的图（用 image 工具按 asset 取）。"),
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
         "question": {"type": "string", "minLength": 1, "maxLength": 2000, "description": "自然语言问题"},
         "thread_id": {"type": "string", "maxLength": 64, "description": "上一轮返回的 turn.thread_id；追问带它"},
         "context": {"type": "object", "additionalProperties": False, "description": "没法保存 thread_id 时：上一轮的问题和来源 id",
                     "properties": {"previous_question": {"type": "string", "maxLength": 2000},
                                    "source_ids": {"type": "array", "items": {"type": "string"}, "maxItems": 40}}}},
         "required": ["question"]},
     "annotations": _ann(True, open_world=True)},
    {"name": "read",
     "description": ("按 id 读一篇收藏的机读版：概要 · 重要细节 · 原文 · 图片 OCR · 视频文字稿 / 画面文字 · 评论区 · 附件全文。"
                     "头部给 raw_dir（原始包目录：本机连接是绝对路径，远程是收藏库内相对路径）和 raw_files（包里的文件清单，原图 / 附件 / 抓取原始 JSON），"
                     "要翻原件照清单去找，不用一张张读。parts 是可选的段名，part='评论' 只取那一段。"
                     "长文分页：next_offset 不为 null 就带 offset 续读。有批注时返回 annotations（含作者、回复关系和弹幕秒数）。"),
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
         "id": {"type": "string", "minLength": 1, "description": _ID_DESC},
         "part": {"type": "string", "description": "只取某一段：概要 / 重要细节 / 原文 / 图片 OCR / 视频文字稿 / 评论（精选）/ 全部评论（不限条数，只去水话）/ 某一楼（楼号如 c13、c13.2，含它的全部回复，一条不略）/ 附件全文 …（包含匹配）"},
         "offset": {"type": "integer", "minimum": 0, "default": 0, "description": "从第几个字符开始"},
         "max_chars": {"type": "integer", "minimum": 1, "maximum": READ_MAX, "default": READ_DEFAULT, "description": "这一页最多多少字符"}},
         "required": ["id"]},
     "annotations": _ann(True)},
    {"name": "image",
     "description": ("看收藏里的一张原图（返回图片本身 + 尺寸）。path 用 read 结果 images 里给的原样路径；"
                     "大图会等比缩到长边 2048 再给。OCR 有错字时以原图为准。"),
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
         "path": {"type": "string", "minLength": 1, "description": "图片路径（read 结果 images[].path）"}},
         "required": ["path"]},
     "annotations": _ann(True)},
    {"name": "files",
     "description": ("浏览开放给你的本地文件夹（Obsidian 库里设置开放的文件夹 + 收藏库）：path 留空列出开放的根；"
                     "给文件夹就列里面（分页）；给 .md / .txt 文件就读全文（分页）。只读；越界、隐藏目录、程序内部文件一律拒。"
                     "小红书收藏不要从这里翻（Web/Xiaohongshu 下是给人看的页面，夹着 HTML）：目录用 search(detail='brief')，全文用 read(id)。"),
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
         "path": {"type": "string", "description": "vault 内相对路径（/ 分隔，照列表给出的原样写）；留空 = 列根"},
         "offset": {"type": "integer", "minimum": 0, "default": 0, "description": "分页起点（文件夹按项、文件按字符）"},
         "limit": {"type": "integer", "minimum": 1, "maximum": 1000, "description": "列文件夹时这一页最多几项"},
         "max_chars": {"type": "integer", "minimum": 1, "maximum": 100000, "description": "读文件时这一页最多多少字符"}}},
     "annotations": _ann(True)},
    {"name": "topics",
     "description": ("星标主题（目录页上那排主题 chip）。action=list 列全部；get 看一个主题的关键词、钉住的文章（sources）和命中文章；"
                     "create 新建（不给 keywords 时用文本模型扩 5-10 个关键词，花一点点模型钱）；"
                     "update 改名 / 加减关键词 / 加减钉住的文章；delete 删除。改完目录在后台重算命中。"),
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
         "action": {"type": "string", "enum": ["list", "get", "create", "update", "delete"], "default": "list"},
         "topic": {"type": "string", "description": "get / update / delete：主题 id（t1）或名字"},
         "name": {"type": "string", "description": "create：主题名（≤30 字）"},
         "keywords": {"type": "array", "items": {"type": "string"}, "description": "create：关键词（不给就让模型扩）"},
         "new_name": {"type": "string", "description": "update：改成这个名字"},
         "add_keywords": {"type": "array", "items": {"type": "string"}, "description": "update：加这些关键词"},
         "remove_keywords": {"type": "array", "items": {"type": "string"}, "description": "update：去掉这些关键词"},
         "add_sources": {"type": "array", "items": {"type": "string"}, "description": "create / update：钉进这个主题的文章 id"},
         "remove_sources": {"type": "array", "items": {"type": "string"}, "description": "update：从这个主题拿掉的文章 id"}}},
     "annotations": _ann(False)},
    {"name": "selections",
     "description": ("暗号（选集）：用户把几篇存成一组，给名字或编号，之后一句话取回。action=list 按日期倒序列出（编号 · 名字 · 篇数）；"
                     "get 取回每篇的标题和源文档路径——ref 可以是「最新」、编号「2」、多个「3,4,5」或连写「345」"
                     "（编号都小于 10 时拆成 3、4、5；正好有 345 号就取 345 号）、或名字；"
                     "save 把一组文章 id 存成新暗号（name 可选，不给就自动叫「暗号N」）。"),
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
         "action": {"type": "string", "enum": ["list", "get", "save"], "default": "list"},
         "ref": {"type": "string", "description": "get：最新 / 编号 / 多个编号 / 名字"},
         "ids": {"type": "array", "items": {"type": "string"}, "minItems": 1, "description": "save：文章 id 列表"},
         "name": {"type": "string", "maxLength": 40, "description": "save：暗号名字（可选）"},
         "overwrite": {"type": "boolean", "default": False, "description": "save：同名时覆盖"},
         "limit": {"type": "integer", "minimum": 1, "maximum": 500, "description": "list：最多几条"}}},
     "annotations": _ann(False)},
    {"name": "recent",
     "description": ("查新进库的收藏（标题 · 一句概要 · 入库日期，新的在前；B 站多 P 合成一条，parts = 几个 P）。"
                     "默认看最近 days 天；也可传 date='today'（当天入库）/ 'yesterday' / 'YYYY-MM-DD' 看指定某天，"
                     "或传 since / until 按入库日期段查看；超过一页时用 offset 续取。"),
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
         "days": {"type": "integer", "minimum": 1, "maximum": 3650, "default": RECENT_DAYS, "description": "看最近几天（未给 date/since/until 时生效）"},
         "date": {"type": "string", "description": "只要这一天入库的（YYYY-MM-DD，或 today/今天、yesterday/昨天）"},
         "since": {"type": "string", "description": "入库日期从（YYYY-MM-DD，含当天）"},
         "until": {"type": "string", "description": "入库日期到（YYYY-MM-DD，含当天）"},
         "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": RECENT_LIMIT, "description": "最多几篇"},
         "offset": {"type": "integer", "minimum": 0, "maximum": 100000, "default": 0, "description": "分页起点（续取用 next_offset）"}}},
     "annotations": _ann(True)},
    {"name": "history",
     "description": "搜索历史（search-history.md）的最后几行：按日期分节，每行 = 时间 · 查询 · 谁搜的 · 命中数 · 前几条标题。",
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
         "lines": {"type": "integer", "minimum": 1, "maximum": HISTORY_TAIL_MAX, "default": HISTORY_TAIL_DEFAULT,
                   "description": "要最后几行"}}},
     "annotations": _ann(True)},
    {"name": "index",
     "description": ("用户的收藏「索引树」（用户自己在库根 索引.md 里写的多级分类，一个节点按标签 / 名字收笔记）。"
                     "不带 path = 整棵树和每个节点的篇数（先看这个，知道收藏大概分布）；path=节点路径（如「美食/菜谱」，也可以只写唯一的名字）"
                     " = 这个节点的笔记：id · 标题 · 日期 · 一句概要（分页）；path='unclassified' = 哪个节点都没收的。"
                     "一篇可以在几个节点里，父节点含子节点。要看全文用 read(id)。"),
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
         "path": {"type": "string", "description": "节点路径（/ 分隔）；'unclassified' = 未归类；不给 = 整棵树"},
         "limit": {"type": "integer", "minimum": 1, "maximum": INDEX_LIST_MAX, "default": INDEX_LIST_DEFAULT, "description": "这一页最多几篇"},
         "offset": {"type": "integer", "minimum": 0, "default": 0, "description": "从第几篇开始（续取用 next_offset）"}}},
     "annotations": _ann(True)},
    {"name": "wiki",
     "description": ("节点 wiki：索引里标了 [wiki] 的节点，按 guide 的方法从这个节点的笔记里整理出的清单"
                     "（名字 · 链接 · 出自哪篇 · 帖里怎么说 · 借鉴，分类排好，顶部「先看这几个」）。"
                     "不带 path = 列出有哪些（已生成 / 标了还没生成，new_since = 生成之后这个节点又多了几篇）；"
                     "带 path = 读全文（分页）。"),
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
         "path": {"type": "string", "description": "节点路径；不给 = 列出全部"},
         "offset": {"type": "integer", "minimum": 0, "default": 0, "description": "从第几个字符开始"},
         "max_chars": {"type": "integer", "minimum": 1, "maximum": READ_MAX, "default": WIKI_READ_DEFAULT,
                       "description": "这一页最多多少字符"}}},
     "annotations": _ann(True)},
    {"name": "pwiki",
     "description": ("用户的个人 Wiki（vault/PersonalWiki/，用户自己写的知识页：判断、偏好、结论、待办，正文里引用收藏）。"
                     "**这是用户自己写的判断和偏好，优先于收藏原文**：回答涉及用户的口味 / 选择 / 计划时先看这里，"
                     "和收藏里别人说的冲突时以用户写的为准（可以指出收藏里有不同说法）。"
                     "不带参数 = 列出全部页面（id · 标题 · 标签 · 首句 · 更新时间；role=topic 是文件夹页）；"
                     "query = 按标题 / 标签 / 正文搜（每条带命中附近一段 snippet 和分数）；id = 读整页正文（id 或标题都行，长页分页）。"
                     "正文里 [标题](lwa:<id>) 是用户引用的收藏，用 read(id) 看原文。"
                     "只读。"),
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
         "query": {"type": "string", "maxLength": 500, "description": "要找什么：关键词或一句话"},
         "id": {"type": "string", "maxLength": 200, "description": "页面 id（列表 / 搜索给出的）或标题：读整页"},
         "limit": {"type": "integer", "minimum": 1, "maximum": PWIKI_LIST_MAX, "description": "搜索最多几条（默认 5，最多 20）/ 列表最多几页"},
         "offset": {"type": "integer", "minimum": 0, "default": 0, "description": "读整页：从第几个字符开始"},
         "max_chars": {"type": "integer", "minimum": 1, "maximum": READ_MAX, "default": WIKI_READ_DEFAULT,
                       "description": "读整页：这一页最多多少字符"}}},
     "annotations": _ann(True)},
    {"name": "guide",
     "description": ("取「收藏深度报告 / 节点 wiki」的方法全文：用户让你从收藏里整理一个主题（「我收藏里关于 X 有什么」"
                     "「给 X 做个汇总 / wiki」）时，先取这个照着做：广搜、通读核心帖、抽具体对象、每条写出处和借鉴、7 类左右。"
                     "带 skill = 取某个问答技能的写法要求（同 skills get）；topic='search' = search 的详细用法。"),
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
         "topic": {"type": "string", "enum": ["search"], "description": "可选：某个工具的详细用法"},
         "skill": {"type": "string", "description": "可选：技能 id（skills list 给出的），取它的写法要求"}}},
     "annotations": _ann(True)},
    {"name": "skills",
     "description": ("问收藏的技能（写法要求）：action=list 列出有哪些（通用 / 菜谱 / wiki / 旅行攻略 / 调研对比 / 灵感陈列 + 用户导入的）；"
                     "action=get + id 取正文。回答菜谱、攻略、汇总这类问题前先取对应技能，照它组织；内容从 search / read 拿。"),
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
         "action": {"type": "string", "enum": ["list", "get"], "default": "list"},
         "id": {"type": "string", "description": "get：技能 id"}}},
     "annotations": _ann(True)},
]

def annotation_name(value: str) -> str:
    name = str(value or "").strip()
    return name if len(name) <= 64 and not re.search(r"[:\x00-\x1f\x7f]", name) else ""


def local_context(*, who="本机", policy=None) -> Ctx:
    own = annotation_name(os.environ.get("LINK_BRAIN_AI_NAME", ""))
    return Ctx(policy=policy or local_policy(), who=own or who, actor=own or default_name())


def default_name() -> str:
    """连接自己没带名字时用设置里「TA 的名字」；留空就叫 AI（作者 1230）。"""
    try:
        raw = json.loads(_settings_text()).get("mcpName")
    except (OSError, ValueError, AttributeError):
        raw = ""
    return annotation_name(raw if isinstance(raw, str) else "") or "AI"


def remote_context(scope, policy, *, actor="", who=""):
    grants = scope.split()
    return Ctx(policy, local=False, who="远程·" + (who or "?"), allow_model="model" in grants,
               allow_edit="edit" in grants, allow_annotate="annotate" in grants,
               actor=(annotation_name(actor) or default_name()) if "annotate" in grants else "")


def _collection_item(ctx, args):
    _require_xhs(ctx)
    ref = _str(args, "id", required=True, limit=300)
    it = find_item(ref)
    if not it:
        raise Denied("NOT_FOUND", "收藏库里没有这篇")
    return it


def public_annotations(ctx, it):
    from . import note
    parsed = domain.parse_item_id(it.get("id"))
    if not parsed:
        return []
    rel = f"{ctx.policy.archive_name}/{parsed[0]}/{parsed[1]}/notes.json"
    try:
        ctx.policy.resolve_file(rel)
        data = note.load_notes(*parsed)
    except note.NotesCorrupt:
        raise Denied("CORRUPT", "批注文件读不了，原文件已保留") from None
    except Denied as exc:
        if exc.code == "NOT_FOUND":
            return []
        raise
    return note.public_annotations(data)


def _mentions_for(ctx, it, annotations):
    from .note import ai_actor, is_ai, owns_annotation
    by = ai_actor(ctx.actor)
    replied = {a.get("reply_to") for a in annotations if owns_annotation(a, by)}
    mention = re.compile(r"^@" + re.escape(ctx.actor) + r"(?![A-Za-z0-9_.-])", re.I)
    return [a for a in annotations if not is_ai(a) and not a.get("reply_to")
            and a["id"] not in replied and mention.match(a["text"].lstrip())]


def _read_context(ctx, it, args):
    if not tool_enabled("read"):
        return {"status": "disabled", "message": "机读版功能已关闭"}
    try:
        data = read(ctx, {**args, "id": it["id"]})
    except Denied as exc:
        if exc.code != "NOT_FOUND":
            raise
        return {"status": "missing", "message": exc.message}
    data.pop("annotations", None)
    if data.get("next_offset") is not None:
        data["continue_with"] = {"id": it["id"], "offset": data["next_offset"]}
        if data.get("part"):
            data["continue_with"]["part"] = data["part"]
    return data


def consume_hourly(name, limit):
    with write_guard("mcp-hourly"):
        path = storage.archive_root() / "mcp-hourly.json"
        try:
            rows = storage.read_json(path)
        except FileNotFoundError:
            rows = {}
        now = time.time()
        rows = {key: [x for x in values if x > now - 3600] for key, values in rows.items()}
        times = rows.setdefault(name, [])
        if len(times) >= limit:
            raise Denied("RATE_LIMITED", f"每小时最多 {limit} 次，稍后再试")
        times.append(now)
        storage.write_json(path, {key: values for key, values in rows.items() if values})


# 和 danmaku.js 的 AI_STYLES 同一张表（少一个 auto：不传就是跟随默认的蓝底）
DANMAKU_STYLES = ("blue", "warm", "rainbow", "neon", "bounce")


def annotations(ctx, args):
    from . import note, mcp_video
    action = _action("annotations", args)
    if action == "pending":
        _require_xhs(ctx)
        rows = []
        for it in _items():
            try:
                pending = _mentions_for(ctx, it, public_annotations(ctx, it))
            except Denied as exc:
                if exc.code != "CORRUPT":
                    raise
                continue
            rows.extend({"id": it["id"], "title": it.get("title", ""), "annot_id": a["id"], **{
                k: a[k] for k in ("text", "author", "ts", "video_t") if k in a}} for a in pending)
        rows.sort(key=lambda a: str(a.get("ts") or ""))
        return {"mentions": rows}
    it = _collection_item(ctx, args)
    base = {"id": it["id"], "title": it.get("title") or ""}
    if action in ("list", "open"):
        rows = public_annotations(ctx, it)
        if action == "list":
            return {**base, "annotations": rows}
        aid = _str(args, "annot_id", required=True)
        mention = next((a for a in _mentions_for(ctx, it, rows) if a["id"] == aid), None)
        if not mention:
            raise Denied("NOT_FOUND", "没有这条尚未回复给你的 @")
        if not tool_enabled("annotations", "list"):
            rows = [a for a in rows if aid in (a["id"], a.get("reply_to"))]   # 只开了 @：给它的那条和下面的回复，同篇别的批注不给
        result = {**base, "annot_id": aid, "mention": mention, "annotations": rows,
                  "article": _read_context(ctx, it, args)}
        if "video_t" in mention:
            t = mention["video_t"]
            if tool_enabled("timeline"):
                result["timeline"] = mcp_video.timeline(ctx.policy, it, max(0, t - 15), t + 15)
            if tool_enabled("frame"):
                result["frame_hint"] = {"id": it["id"], "second": t}
        return result

    parsed = domain.parse_item_id(it["id"])
    if not parsed:
        raise Denied("NOT_FOUND", "这篇没有归档批注")
    rel = f"{ctx.policy.archive_name}/{parsed[0]}/{parsed[1]}"
    ctx.policy._real_ok(rel, want_dir=True)
    try:
        ctx.policy.resolve_file(rel + "/notes.json")
    except Denied as exc:
        if exc.code != "NOT_FOUND":
            raise
    aid = _str(args, "annot_id", required=True) if action in ("reply", "delete") else None
    text = args.get("text") if action != "delete" else ""
    if action != "delete" and (not isinstance(text, str) or not text.strip() or len(text) > 10000):
        raise Denied("INVALID_ARGUMENT", "text 要有内容，最多 10000 字")
    seconds = None
    style = args.get("style") if action == "danmaku" else None
    if style is not None and style not in DANMAKU_STYLES:
        raise Denied("INVALID_ARGUMENT", "style 只能是 " + " / ".join(DANMAKU_STYLES))
    if action == "danmaku":
        if parsed[0] != "bilibili" or "video" not in (it.get("kinds") or [it.get("kind")]):
            raise Denied("INVALID_ARGUMENT", "只有 B 站视频可以发弹幕")
        if len(text.strip()) > 200:
            raise Denied("INVALID_ARGUMENT", "弹幕最多 200 字，这段可以改成评论")
        seconds = mcp_video.seconds(args.get("second"))
        mcp_video.check_duration(seconds, mcp_video.duration(ctx.policy, it))
    try:
        result = note.write_ai_annotation(
            dict(zip(("source", "source_id"), parsed), item_id=it["id"], title=base["title"]),
            text, by=note.ai_actor(ctx.actor), author=ctx.actor, video_t=seconds, dm_style=style,
            reply_to=aid if action == "reply" else None, delete_id=aid if action == "delete" else None,
            limit=lambda: consume_hourly("annotation:" + note.ai_actor(ctx.actor), 30))
    except note.NotesCorrupt:
        raise Denied("CORRUPT", "批注读写校验失败，未用空文件覆盖") from None
    except storage.LockBusy:
        raise Denied("BUSY", "这篇批注正在保存，稍后再试") from None
    if result["status"] == "not_owner":
        raise Denied("FORBIDDEN", "只能删除你自己写的批注")
    if result["status"] == "no_such_annotation":
        raise Denied("NOT_FOUND", "没有这条批注")
    if result["status"] == "duplicate_text":
        raise Denied("DUPLICATE", "你已在这篇收藏写过同样的话")
    if "video_t" in result["annotation"]:
        result["second"] = result["annotation"]["video_t"]
    return result


def browse(ctx, args):
    from . import visits
    from .note import ai_actor, is_ai, owns_annotation
    _require_xhs(ctx)
    visited = visits.of(ctx.actor) if tool_enabled("whats_new") else {}
    excluded = set(_str_list(args.get("seen"), "seen")) | ctx.browsed
    candidates = []
    show_notes = tool_enabled("annotations", "list")
    for it in _items():
        if it["id"] in excluded:
            continue
        try:
            rows = public_annotations(ctx, it) if show_notes else []
        except Denied as exc:
            if exc.code != "CORRUPT":
                raise
            rows = []
        owned = bool(ctx.actor and any(owns_annotation(a, ai_actor(ctx.actor)) for a in rows))
        preferred = it.get("starred") or it.get("fav_ts") or it.get("accounts") or any(not is_ai(a) for a in rows)
        candidates.append(((owned, it["id"] in visited, not preferred), it, rows))
    if not candidates:
        return {"status": "end", "message": "这轮已翻完"}
    tier = min(priority for priority, _, _ in candidates)
    it, rows = random.choice([(item, rows) for priority, item, rows in candidates if priority == tier])
    ctx.browsed.add(it["id"])
    return {"id": it["id"], "title": it.get("title", ""), "article": _read_context(ctx, it, args),
            **({"annotations": rows} if rows else {})}


def whats_new(ctx, args):
    from . import visits
    return visits.whats_new(ctx, args)


def timeline(ctx, args):
    from . import mcp_video
    return mcp_video.timeline(ctx.policy, _collection_item(ctx, args), args.get("start"), args.get("end"))


def frame(ctx, args):
    from . import mcp_video
    return mcp_video.frame(ctx.policy, _collection_item(ctx, args), args)


def media_job(ctx, args):
    from . import mcp_jobs
    return mcp_jobs.call(ctx, args)


def _new_tool(name, description, properties, *, required=(), readonly=True):
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "additionalProperties": False, "properties": properties,
                            **({"required": list(required)} if required else {})},
            "annotations": _ann(readonly)}


_ID = {"type": "string", "description": _ID_DESC}
_WINDOW = {"start": {"type": "number", "minimum": 0}, "end": {"type": "number", "minimum": 0}}
_PAGING = {"offset": {"type": "integer", "minimum": 0}, "max_chars": {"type": "integer", "minimum": 1}}
TOOLS.extend([
    _new_tool("annotations", "收藏批注：list 列一篇；pending 找还没回的 @；open 连原文打开；comment 评论；danmaku B 站弹幕；reply 回复；delete 删除自己写的。",
              {"action": {"type": "string", "enum": ["list", "pending", "open", "comment", "danmaku", "reply", "delete"], "default": "list"},
               "id": _ID, "annot_id": {"type": "string"}, "text": {"type": "string"},
               "second": {"type": "number", "minimum": 0},
               "style": {"type": "string", "enum": list(DANMAKU_STYLES),
                         "description": "弹幕样式，可不填：blue 蓝底 / warm 暖色底 / rainbow 彩虹字 / neon 霓虹 / bounce 跳动。用户可在播放器里统一改掉"},
               **_PAGING}, readonly=False),
    _new_tool("browse", "随便翻一篇收藏，优先翻用户说过话或收藏过、你还没写过的篇目。可传 seen 排除已读 id。",
              {"seen": {"type": "array", "items": {"type": "string"}}, **_PAGING}),
    _new_tool("whats_new", "看看有什么新的：用户新写的评论和弹幕（你没看过的），带标题、题材、概要和日期；再按你留过言的题材推几篇没看过的。"
              "topic 只看某个题材或关键词。读过一篇就不再算新的。",
              {"topic": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 30}}),
    _new_tool("timeline", "读视频时间轴，可给起止秒数。按字幕、画面文字、公开弹幕、对齐语音的顺序返回可用来源。太长会分段：有 next_start 就把它当 start 续读。",
              {"id": _ID, **_WINDOW}, required=("id",)),
    _new_tool("frame", "看本地视频画面。second 取单帧；start 和 end 取最多九格的拼图。截帧免费；describe 使用已配置的识图模型，可能收费。",
              {"id": _ID, "second": {"type": "number", "minimum": 0}, **_WINDOW,
               "count": {"type": "integer", "minimum": 2, "maximum": 9}, "describe": {"type": "boolean"}}, required=("id",)),
    _new_tool("media_job", "本机后台任务。transcribe 按 id 转写，cowatch 按 id 做共看稿（把画面和声音从头到尾写成稿子，几分钟到二十几分钟），"
              "catch 按 url 收一条链接，status 按 job_id 查进度。",
              {"action": {"type": "string", "enum": ["transcribe", "cowatch", "catch", "status"], "default": "status"},
               "id": _ID, "url": {"type": "string"}, "job_id": {"type": "string"}}, readonly=False),
])


HANDLERS: dict[str, Callable[[Ctx, dict[str, Any]], dict[str, Any]]] = {
    "search": search, "ask": ask, "read": read, "image": image, "files": files, "topics": topics,
    "selections": selections, "recent": recent, "history": history,
    "index": index, "wiki": wiki, "pwiki": pwiki, "guide": guide, "skills": skills,
    "annotations": annotations, "browse": browse, "whats_new": whats_new,
    "timeline": timeline, "frame": frame, "media_job": media_job,
}
NAMES = [t["name"] for t in TOOLS]

# 开关按动作分，三个入口与旧别名都从这张表过。
FEATURE_TOOLS = {"pwiki": "personalWiki"}
ACTION_FEATURES = {
    "annotations": {"list": "annotations", "pending": "mention", "open": "mention", "reply": "mention",
                    "comment": "comment", "danmaku": "danmaku", "delete": "delete_annotation"},
    "topics": {"list": "topics_read", "get": "topics_read", "create": "topics_edit",
               "update": "topics_edit", "delete": "topics_edit"},
    "selections": {"list": "selections_read", "get": "selections_read", "save": "selections_edit"},
    "media_job": {"transcribe": "transcribe", "cowatch": "cowatch", "catch": "catch", "status": None},
    "frame": {"frame": "frame", "describe": "frame_describe"},
}
ALIASES = {
    "lb_search": ("search", None), "lb_retrieve": ("search", None), "lb_ask": ("ask", None),
    "lb_selections": ("selections", "list"), "lb_selection": ("selections", "get"),
    "read_selection": ("selections", "get"), "read_asset": ("image", None), "list": ("files", None),
}
_ACTOR_ACTIONS = {"pending", "open", "reply", "comment", "danmaku", "delete"}


def _settings_text() -> str:
    from . import ai_config
    return ai_config.data_json_path().read_text(encoding="utf-8-sig")


PERMISSIONS_FILE = "ai-permissions.json"
_COPY: dict[str, tuple[Any, dict[str, bool]]] = {}      # 副本的内容，按文件时间认：别的连接改过就重读
_UNSAVED: dict[str, dict[str, bool]] = {}               # 副本写不进去时，这个进程自己记着的


def _last_features() -> dict[str, bool] | None:
    """上一次有效的权限：以归档里那份副本为准——好几个 AI 同时连着时，谁都不能拿自己记得的旧权限说事。"""
    path = storage.archive_root() / PERMISSIONS_FILE
    key, own = str(path), _UNSAVED.get(str(path))
    try:
        info = path.stat()
        stamp = (info.st_mtime_ns, info.st_size, info.st_ino)
        if _COPY.get(key, (None,))[0] != stamp:
            saved = storage.read_json(path)
            _COPY[key] = (stamp, {k: isinstance(saved, dict) and saved.get(k) is True for k in MCP_DEFAULTS})
        saved = _COPY[key][1]
    except FileNotFoundError:
        return own
    except (OSError, ValueError):
        saved = dict.fromkeys(MCP_DEFAULTS, False)      # 副本也坏了：什么都不给，设置恢复就好
    return {k: v and own[k] for k, v in saved.items()} if own else saved


def _remember_features(found: dict[str, bool]) -> None:
    path = storage.archive_root() / PERMISSIONS_FILE
    if str(path) not in _UNSAVED and _last_features() == found:   # 上次没写进去的，这次一定补写
        return
    try:
        storage.write_json(path, found)
        _UNSAVED.pop(str(path), None)
    except OSError:
        _UNSAVED[str(path)] = dict(found)


def _mcp_features():
    """现在的权限。用户选过的照他选的；老用户从没选过 = 老功能照旧。
    设置读不出来、文件不见了、权限字段被写坏：沿用上一次有效的，绝不因此变宽；从没有过记录的，坏了只给「查资料」。"""
    raw, missing = None, False
    try:
        raw = json.loads(_settings_text())
    except FileNotFoundError:
        from . import ai_config
        missing = not ai_config.plugin_installed()   # 插件的文件夹在、设置没了 = 丢了，不是从没用过插件
    except (OSError, ValueError):
        pass
    if isinstance(raw, dict):
        if "mcpFeatures" not in raw:
            return MCP_DEFAULTS.copy()
        chosen = raw["mcpFeatures"]
        if isinstance(chosen, dict):
            found = {k: chosen[k] is True if k in chosen else v for k, v in MCP_DEFAULTS.items()}
            _remember_features(found)
            return found
    last = _last_features()
    if last is not None:
        if str(storage.archive_root() / PERMISSIONS_FILE) in _UNSAVED:
            _remember_features(last)                 # 设置丢了也要补写，不然新连接只看得到旧副本
        return dict(last)
    return MCP_DEFAULTS.copy() if missing else {k: k in LOOKUP for k in MCP_DEFAULTS}


def _action(name, args):
    if name == "frame":
        return "describe" if args.get("describe") is True else "frame"
    default = "status" if name == "media_job" else "list"
    return _str(args, "action") or default


def tool_enabled(name: str, action=None, features=None) -> bool:
    features = _mcp_features() if features is None else features
    if name in FEATURE_TOOLS:
        from . import ai_config
        return features[name] and ai_config.feature(FEATURE_TOOLS[name])
    if action is not None and name in ACTION_FEATURES:
        return features.get(ACTION_FEATURES[name].get(action), True)
    return features.get(name, True)


def _access(ctx, name, action, features):
    if name == "media_job":
        if not ctx.local:
            raise Denied("INSUFFICIENT_SCOPE", "后台任务只开放给本机连接")
        if action != "status" and not ctx.actor:
            raise Denied("INSUFFICIENT_SCOPE", "需要配置本机 AI 名字才能提交后台任务")
        if action == "status" and not (features["catch"] or features["transcribe"] or features["cowatch"]):
            raise Denied("DISABLED", "后台任务已在设置里关闭")
    if name == "whats_new" and not ctx.actor:
        raise Denied("INSUFFICIENT_SCOPE", "请先给这个连接配置 AI 名字")
    if name == "annotations" and action in _ACTOR_ACTIONS:
        if not ctx.local and not ctx.allow_annotate:
            raise Denied("INSUFFICIENT_SCOPE", "当前远程连接没有批注写入授权")
        if not ctx.actor:
            raise Denied("INSUFFICIENT_SCOPE", "请配置 AI 名字或重新授权")
    if name in ("topics", "selections") and action not in ("list", "get") and not (ctx.local or ctx.allow_edit):
        raise Denied("INSUFFICIENT_SCOPE", "当前连接未获准编辑主题和选集，请重新授权")
    if (name == "ask" or name == "frame" and action == "describe") and not ctx.model_enabled:
        raise Denied("INSUFFICIENT_SCOPE", "当前连接未获准调用模型，请重新授权")
    if not tool_enabled(name, action, features):
        raise Denied("DISABLED", "这项 MCP 功能已在设置里关闭")
    if name in ("annotations", "browse", "whats_new", "timeline", "frame", "media_job"):
        _require_xhs(ctx)


def listed_tools(ctx=None) -> list[dict[str, Any]]:
    ctx = ctx or local_context()
    features = _mcp_features()
    shown = []
    for schema in TOOLS:
        name = schema["name"]
        if name == "pwiki" and not ctx.local and "PersonalWiki" not in ctx.policy.user_folders:
            continue
        possible = ACTION_FEATURES.get(name, {None: None})
        allowed = []
        for action in possible:
            try:
                _access(ctx, name, action, features)
            except Denied:
                continue
            allowed.append(action)
        if not allowed:
            continue
        tool = schema
        if name in ACTION_FEATURES and len(allowed) != len(possible):
            props = dict(schema["inputSchema"]["properties"])
            if name == "frame":
                if "describe" not in allowed:
                    props.pop("describe")
                elif "frame" not in allowed:
                    props["describe"] = {"type": "boolean", "const": True}
            else:
                default = props["action"].get("default")
                props["action"] = {"type": "string", "enum": allowed}
                if default in allowed:
                    props["action"]["default"] = default
                fields = {
                    "annotations": {"text": {"reply", "comment", "danmaku"}, "second": {"danmaku"}, "style": {"danmaku"},
                                    "annot_id": {"open", "reply", "delete"}, "offset": {"open"}, "max_chars": {"open"}},
                    "topics": {k: {"create", "update", "delete"} for k in props if k not in ("topic", "action")},
                    "selections": {k: {"save"} for k in ("ids", "name", "overwrite")},
                    "media_job": {"id": {"transcribe", "cowatch"}, "url": {"catch"}, "job_id": {"status"}},
                }[name]
                for key, actions in fields.items():
                    if not actions.intersection(allowed):
                        props.pop(key, None)
            description = {
                "annotations": "本机收藏的批注操作。当前可用动作：" + " / ".join(allowed),
                "topics": "星标主题。当前可用动作：" + " / ".join(allowed),
                "selections": "收藏选集。当前可用动作：" + " / ".join(allowed),
                "media_job": "本机后台任务。当前可用动作：" + " / ".join(allowed),
                "frame": ("看本地视频画面。second 取单帧；start 和 end 取拼图。截帧免费。"
                          if "frame" in allowed else "调用已配置的识图模型描述视频画面，可能收费。必须给 describe=true。"),
            }[name]
            modified = {**schema["inputSchema"], "properties": props}
            if name == "frame" and "frame" not in allowed:
                modified["required"] = [*modified.get("required", []), "describe"]
            elif name != "frame" and "default" not in props["action"]:
                modified["required"] = ["action"]
            tool = {**schema, "description": description, "inputSchema": modified}
            if set(allowed) <= {"list", "get", "pending", "open", "status", "frame"}:
                tool["annotations"] = _ann(True)
        if (name == "frame" and "describe" in allowed) or (name == "media_job" and "catch" in allowed):
            tool = {**tool, "annotations": _ann(name == "frame", open_world=True)}
        shown.append(tool)
    return shown


def remote_tools(scope: str, policy=None, *, actor=""):
    return iter(listed_tools(remote_context(scope, policy or local_policy(), actor=actor)))


def _remote_rel(ctx: Ctx, value: Any) -> Any:
    """1218：远程渠道把结果里落在收藏库 / 开放文件夹内的本机绝对路径换成相对路径（旧工具是按本机写的）；本机原样。"""
    if ctx.local:
        return value
    if isinstance(value, dict):
        return {k: _remote_rel(ctx, v) for k, v in value.items()}
    if isinstance(value, list):
        return [_remote_rel(ctx, v) for v in value]
    if isinstance(value, str) and (os.path.isabs(value) or re.match(r"^[A-Za-z]:[\\/]", value)):
        rel = ctx.policy.rel_for_abs(value)
        return value if rel is None else rel
    return value


def _require_xhs(ctx: Ctx) -> None:
    """1218 验收退回：旧工具名和新工具同一道授权——收藏库没开放给这个连接就拒（以前旧名只做了路径脱敏、没查开放）。"""
    if not ctx.policy.xhs:
        raise Denied("NOT_OPEN", "收藏库没有开放给你")


def _legacy_lb_search(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    from . import retrieval
    _require_xhs(ctx)
    q = _str(args, "query", required=True)
    results = retrieval.search(q, _int(args.get("limit"), 20, 1, 200),
                               _int(args.get("offset"), 0, 0, 10 ** 6), allow_wiki=_wiki_allowed(ctx))
    return _remote_rel(ctx, results)


def _legacy_lb_retrieve(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    from . import retrieval
    _require_xhs(ctx)
    q = _str(args, "question", required=True, limit=2000)
    return retrieval.retrieve_payload(q, _int(args.get("top_k"), 8, 1, 20), _int(args.get("offset"), 0, 0, 10 ** 6), semantic=ctx.vectors_enabled)


def _legacy_read_selection(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    from .remote import tools as rtools
    return rtools.read_selection(ctx.policy, args)


def _legacy_lb_selections() -> dict[str, Any]:
    from . import selections as smod
    return smod.list_selections()


def _legacy_lb_selection(args: dict[str, Any]) -> dict[str, Any]:
    from . import selections as smod
    root = storage.vault_root()
    paths = lambda it: {"visible_note": str(root / it["note"]) if it.get("note") else None,  # noqa: E731
                        "agent_md": str(storage.vault_path(it["agent_md"], root)) if it.get("agent_md") else None}
    return smod.get_selection(args.get("name"), paths=paths, read_text=smod.read_agent)


LEGACY: dict[str, Callable[[Ctx, dict[str, Any]], dict[str, Any]]] = {
    "lb_search": _legacy_lb_search,
    "lb_retrieve": _legacy_lb_retrieve,
    "lb_ask": ask,
    "lb_selections": lambda ctx, a: (_require_xhs(ctx), _legacy_lb_selections())[1],
    "lb_selection": lambda ctx, a: (_require_xhs(ctx), _remote_rel(ctx, _legacy_lb_selection(a)))[1],
    "list": lambda ctx, a: files(ctx, {**a, "path": a.get("path") or ""}),
    "read_asset": image,
    "read_selection": _legacy_read_selection,
}


def call(ctx: Ctx, name: str, args: dict[str, Any], *, model_quota=None) -> dict[str, Any]:
    handler = HANDLERS.get(name) or LEGACY.get(name)
    if handler is None:
        raise KeyError(name)
    args = args if isinstance(args, dict) else {}
    canonical, action = ALIASES.get(name, (name, None))
    if action is None and canonical in ACTION_FEATURES:
        action = _action(canonical, args)
    if canonical in ACTION_FEATURES and action not in ACTION_FEATURES[canonical]:
        raise Denied("INVALID_ARGUMENT", "这个工具不支持该 action")
    features = _mcp_features()
    _access(ctx, canonical, action, features)
    path = args.get("path")
    if canonical in ("read", "files") and isinstance(path, str) and Path(path).name.casefold() == "notes.json":
        _access(ctx, "annotations", "list", features)
    if model_quota and (canonical == "ask" or canonical == "frame" and action == "describe" or
                        canonical == "topics" and action == "create" and ctx.model_enabled and
                        not _str_list(args.get("keywords"), "keywords")):
        model_quota()
    from .note import HIDDEN
    token = HIDDEN.set(not tool_enabled("annotations", "list", features))
    try:
        return handler(ctx, args)
    finally:
        HIDDEN.reset(token)


_dispatch = call   # 下面两个命令行入口里 call 是参数名


def run_browse(args) -> int:
    """命令行 `browse`（1018，给 TG 端 lwa --list）：和 MCP search 同一个函数，detail=brief。
    一行一篇：id｜入库日期｜标题｜#标签｜概要；末行说一共几篇、下一页从哪开始。"""
    call = {"query": args.query or "", "detail": "brief", "limit": args.limit, "offset": args.offset}
    for key, flag in (("added_on", "date"), ("added_since", "since"), ("added_until", "until"), ("tag", "tag"),
                      ("album", "album")):
        if getattr(args, flag, None):
            call[key] = getattr(args, flag)
    try:
        res = _dispatch(Ctx(policy=local_policy(), local=True, who="命令行"), "search", call)
    except Denied as exc:
        print(f"{exc.code}: {exc.message}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(res, ensure_ascii=False))
        return 0
    for r in res["results"]:
        if "id" not in r:
            continue
        tags = " ".join("#" + t for t in (r.get("tags") or [])[:5])
        albums = " ".join("〔" + a + "〕" for a in r.get("albums") or [])
        src = f"〈{r['src']}〉" if r.get("src") else ""   # 1020：不是用户自己收藏的标谁收的
        print("｜".join(x for x in (r["id"], r.get("date") or "", r.get("title") or "", src, albums, tags, r.get("summary") or "") if x))
    if res.get("note"):
        print(res["note"])
    nxt = res.get("next_offset")
    print(f"共 {res['found']} 篇" + (f"，下一页 --offset {nxt}" if nxt is not None else ""))
    return 0


def run_item(args) -> int:
    """命令行 `item`（1019，给 TG 端 lwa --full --part / --image）：和 MCP read 同一个函数。
    --image N：只打印第 N 张图的绝对路径（一行）；否则打印一行头（标题 · 有哪些段）+ 正文，长文末行给续读 offset。"""
    ctx = local_context(who="命令行")
    call: dict[str, Any] = {"id": args.target, "offset": args.offset, "max_chars": args.max_chars}
    if args.part and not args.image:
        call["part"] = args.part
    try:
        res = _dispatch(ctx, "read", call)
    except Denied as exc:
        print(f"{exc.code}: {exc.message}", file=sys.stderr)
        return 2
    if args.image:
        imgs = res.get("images") or []
        hit = next((im for im in imgs if im.get("n") == args.image), None)
        if not hit:
            print(f"NOT_FOUND: 这篇只有 {len(imgs)} 张图（图号 1–{len(imgs)}）" if imgs else "NOT_FOUND: 这篇没有存下来的图", file=sys.stderr)
            return 2
        path = str(ctx.policy.root.joinpath(*hit["path"].split("/")))
        if args.json:
            print(json.dumps({**hit, "abs_path": path, "total": len(imgs)}, ensure_ascii=False))
        else:
            print(path)
        return 0
    if args.json:
        print(json.dumps(res, ensure_ascii=False))
        return 0
    n_img = len(res.get("images") or [])
    print(f"{res['title']}｜{res['id']}｜段：{'、'.join(res['parts'])}" + (f"｜图 {n_img} 张" if n_img else ""))
    print(res["text"].strip())
    if res.get("next_offset") is not None:
        print(f"（还没完：共 {res['total_chars']} 字，续读 --offset {res['next_offset']}）")
    return 0


def _cli_value(text: str) -> Any:
    """命令行 k=v 的值：像 JSON（数字 / true / [..] / {..}）就按 JSON，否则原样当字符串。"""
    try:
        return json.loads(text)
    except ValueError:
        return text


def run_tool(args) -> int:
    """命令行 `tool`（1101，给 Claude Code / Codex / OpenCode 这类在终端里干活的 AI）：和 MCP 同一张工具表、同一个函数、
    同一张开放名单（设置页「外部 AI 接入」里开放的文件夹），不接 MCP 也能问收藏。
    不给工具名 = 列出有哪些工具；参数写 k=v（值像 JSON 就按 JSON），或一整段 JSON，或 --stdin 从标准输入读 JSON。
    输出一律 JSON；image 不吐图片字节，给本机绝对路径（终端里的 AI 自己打开看）。"""
    if not args.name:
        print("用法：python -m link_brain tool <工具名> [k=v ...]    例：tool search query=火锅 limit=5 · tool read id=xhs-… · tool ask question=…")
        for t in listed_tools():
            first = t["description"].split("。", 1)[0]
            props = ", ".join((t.get("inputSchema") or {}).get("properties") or {})
            print(f"- {t['name']}：{first}" + (f"（参数：{props}）" if props else ""))
        return 0
    call_args: dict[str, Any] = {}
    try:
        if args.stdin:
            call_args = json.loads(sys.stdin.read() or "{}")
        elif len(args.params) == 1 and args.params[0].lstrip().startswith("{"):
            call_args = json.loads(args.params[0])
        else:
            for kv in args.params:
                key, eq, val = kv.partition("=")
                if not eq or not key:
                    print(f"BAD_ARGS: 参数要写成 k=v：{kv}", file=sys.stderr)
                    return 2
                call_args[key] = _cli_value(val)
    except ValueError as exc:
        print(f"BAD_ARGS: JSON 读不懂：{exc}", file=sys.stderr)
        return 2
    if not isinstance(call_args, dict):
        print("BAD_ARGS: 参数要是一个 JSON 对象", file=sys.stderr)
        return 2
    ctx = local_context(who="命令行")
    try:
        res = call(ctx, args.name, call_args)
    except KeyError:
        print(f"UNKNOWN_TOOL: 没有「{args.name}」，不带工具名运行可以看全部", file=sys.stderr)
        return 2
    except Denied as exc:
        print(json.dumps({"status": "error", "error": exc.code, "message": exc.message}, ensure_ascii=False))
        return 2
    if isinstance(res, dict) and "_images" in res:
        images = res.pop("_images")
        img = images[0]
        if args.name == "frame":
            import base64
            res["image_base64"] = base64.b64encode(img["data"]).decode("ascii")
            res["mime_type"] = img["mime"]
        if res.get("path"):
            res["abs_path"] = str(ctx.policy.root.joinpath(*str(res["path"]).split("/")))
    print(json.dumps(res, ensure_ascii=False, indent=None if args.compact else 1))
    return 0


def local_policy() -> Policy:
    """本机 stdio 的白名单：和远程同一份设置（data.json 的 remote.folders）；设置读不到就只开收藏库。
    1101：用户把「开放收藏库」也关了（folders = []）就是什么都不开——以前 `or [XHS]` 把空名单当没设置，又开回收藏库。"""
    from .remote import config as cfg_mod
    try:
        cfg, _ = cfg_mod.load()
        folders = cfg.get("folders", [cfg_mod.XHS])
    except Exception:  # noqa: BLE001
        folders = [cfg_mod.XHS]
    return Policy.build(storage.vault_root(), folders)
