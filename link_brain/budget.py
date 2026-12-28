"""北京时间每日后台 API 预算。显式订阅和免费池不扣款，自动付费前重读账本。"""
from __future__ import annotations

import time
from contextlib import nullcontext
from datetime import datetime
from typing import Any

DEFAULT_YUAN = 3.0
GATED_FEATURES = ("vision", "refine", "summary", "other", "embed", "asr", "classify", "expand")
CODE = "TRANSIENT.BUDGET"
CACHE_S = 60.0
_cache: dict[str, Any] = {"at": 0.0, "day": "", "spent": 0.0}


def daily_cap(settings: dict[str, Any] | None = None) -> float:
    """元；0 = 不限。读不到设置按默认。"""
    if settings is None:
        try:
            from . import ai_config
            settings = ai_config.load()
        except Exception:  # noqa: BLE001
            settings = {}
    raw = (settings.get("budget") or {}).get("dailyYuan") if isinstance(settings.get("budget"), dict) else None
    if raw is None or raw == "":
        return DEFAULT_YUAN
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return DEFAULT_YUAN


def bj_day(now: datetime | None = None) -> str:
    from .pricing import bj
    return (now or datetime.now().astimezone()).astimezone(bj()).strftime("%Y-%m-%d")


def spent_today(*, now: datetime | None = None, fresh: bool = False) -> float:
    """北京时间今天到现在花了多少元（估算）。"""
    day = bj_day(now)
    if not fresh and _cache["day"] == day and time.time() - _cache["at"] < CACHE_S:
        return float(_cache["spent"])
    from . import pricing, usage
    table = pricing.table()
    total = 0.0
    for r in usage.load(2, now=now, strict=True):
        if r["_ts"].astimezone(pricing.bj()).strftime("%Y-%m-%d") != day:
            continue
        total += pricing.cost_of(r, table) or 0.0   # 未计价的这里只能按 0 加（不知道多少），拦不拦由 is_paid 决定
    _cache.update(at=time.time(), day=day, spent=total)
    return total


def is_paid(cfg: dict[str, Any] | None) -> bool:
    from . import pricing
    return pricing.is_paid(cfg)


def payment_lock(cfg, feature=""):
    """Only serialize metered background work, through its ledger write."""
    from . import storage, usage
    feature = feature or (usage._TAG.get() or {}).get("f")
    if (feature in GATED_FEATURES or cfg.get("_automatic")) and is_paid(cfg):
        return storage.file_lock("paid-api", wait_s=300)
    return nullcontext()


def blocked(cfg: dict[str, Any] | None, *, feature: str = "") -> dict[str, Any] | None:
    from . import ai_config, providers, usage

    def stop(why):
        return providers.result("failed", code=CODE, api_error=True, error=why)

    feature = feature or (usage._TAG.get() or {}).get("f")
    if feature not in GATED_FEATURES and not (cfg or {}).get("_automatic"):
        return None
    try:
        if not is_paid(cfg):
            return None
        settings = ai_config.load()
        policy = settings.get("budget") or {}
        if "modelRoutes" in settings or "allowPaid" in policy:
            if not policy.get("allowPaid") or not 0 < float(policy.get("dailyYuan") or 0) < float("inf"):
                return stop("未允许自动付费或未设置每日上限")
        cap = daily_cap(settings)
        if cap <= 0:
            return None
        spent = spent_today(fresh=True)
        if spent < cap:
            return None
        return stop(f"今天（北京时间）已花约 ¥{spent:.2f}，到了你设的每天上限 ¥{cap:g}，明天接着补")
    except (OSError, ValueError, TypeError, RuntimeError, KeyError):
        return stop("无法核实今日花费，已暂停自动付费")


def status(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    from . import ai_config
    settings = ai_config.load() if settings is None else settings
    policy = settings.get("budget") or {}
    cap = daily_cap(settings)
    if "modelRoutes" in settings and (not policy.get("allowPaid") or not policy.get("dailyYuan")):
        cap = 0
    try:
        spent = spent_today(fresh=True)
    except (OSError, ValueError, TypeError, KeyError):
        return {"daily_yuan": cap, "spent_today": None, "day": bj_day(), "over": False, "unavailable": True}
    return {"daily_yuan": cap, "spent_today": round(spent, 4), "day": bj_day(), "over": bool(cap > 0 and spent >= cap)}
