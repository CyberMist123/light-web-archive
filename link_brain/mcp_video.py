"""从当前归档版本读取时间轴及视频帧。"""
from __future__ import annotations

import io
import json
import math
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from xml.etree import ElementTree

from . import domain, screentext, storage
from .remote.policy import MEDIA_FILE, Denied

MAX_IMAGE_BYTES = 2 * 1024 * 1024
FRAME_TIMEOUT = 25
MAX_ROWS = 200
MAX_TIMELINE_CHARS = 6000   # 一次返回的行合计多少字符（JSON 计），长视频分段读
_VIDEO_FORMATS = {".mp4": "mov", ".m4v": "mov", ".flv": "flv", ".mov": "mov", ".mkv": "matroska", ".webm": "matroska"}
_CUE = re.compile(r"(\d+:\d\d:\d\d[,.]\d+)\s*-->\s*(\d+:\d\d:\d\d[,.]\d+)[^\n]*\n(.+)", re.S)


def _get(policy, it, relative):
    parsed = domain.parse_item_id(it.get("id"))
    if not parsed:
        raise Denied("NOT_FOUND", "没有这篇收藏")
    return policy.collection_input(*parsed, relative)


def _json(policy, it, relative):
    try:
        return storage.read_json(_get(policy, it, relative))
    except Denied as exc:
        if exc.code != "NOT_FOUND":
            raise
    except (OSError, ValueError):
        pass
    return {}


def version(policy, it):
    val = _json(policy, it, "meta.json").get("current_version")
    return f"raw/v{val:04d}" if type(val) is int and val > 0 else ""


def entries(policy, it, role):
    raw = version(policy, it)
    if not raw:
        return
    for entry in _json(policy, it, raw + "/manifest.json").get("media", []):
        if entry.get("role") != role:
            continue
        rel = entry.get("file") or ""
        # 重抓后没变的媒体不再存一份，新版 manifest 直接指着旧版目录里的文件
        if MEDIA_FILE.fullmatch(rel):
            yield entry, rel


def video_path(policy, it):
    for _, rel in entries(policy, it, "video"):
        if Path(rel).suffix.lower() in _VIDEO_FORMATS:
            try:
                return _get(policy, it, rel)
            except Denied as exc:
                if exc.code != "NOT_FOUND":
                    raise
    raise Denied("NO_VIDEO", "这篇收藏的视频文件不在归档里")


def duration(policy, it):
    raw = version(policy, it)
    candidates = [entry.get("duration_sec") for entry, _ in entries(policy, it, "video")]
    if raw:
        info = _json(policy, it, raw + "/source.json").get("note") or {}
        candidates.append((info.get("video") or {}).get("duration_sec"))
    for d in candidates:
        if isinstance(d, (float, int)) and math.isfinite(d) and d > 0:
            return d
    return None


def seconds(value):
    if type(value) not in (int, float) or value < 0 or value > 1e8 or not math.isfinite(value):
        raise Denied("INVALID_ARGUMENT", "秒数要是有限的非负数字")
    return round(value, 3)


def check_duration(second, total):
    if total is not None and second > total:
        raise Denied("OUT_OF_RANGE", f"秒数超出视频时长（{total:g} 秒）")


def _stamp(token):
    hh, mm, ss = token.replace(",", ".").split(":")
    return int(hh) * 3600 + int(mm) * 60 + float(ss)


def _subtitles(policy, it):
    for entry, rel in entries(policy, it, "subtitle"):
        if not rel.endswith(".srt"):
            continue
        try:
            data = _get(policy, it, rel).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            continue
        except Denied as exc:
            if exc.code != "NOT_FOUND":
                raise
            continue
        for block in re.split(r"\n\s*\n", data):
            match = _CUE.search(block)
            if match:
                yield {"t": _stamp(match[1]), "end": _stamp(match[2]),
                       "text": match[3].strip(), "source": "subtitle", "lang": entry.get("lang")}


def danmaku_cues(policy, it):
    """公开弹幕逐条 (秒, 文字)；读不懂的文件当没有。"""
    for _, rel in entries(policy, it, "danmaku"):
        try:
            path = _get(policy, it, rel)
            with path.open("rb") as stream:
                if path.stat().st_size > 32 * 1024 * 1024 or b"<!DOCTYPE" in stream.read(8192).upper():
                    continue
                stream.seek(0)
                for _, node in ElementTree.iterparse(stream, events=("end",)):
                    if node.tag == "d" and node.text:
                        try:
                            sec = float(node.get("p", "").partition(",")[0])
                        except ValueError:
                            sec = -1
                        if math.isfinite(sec) and sec >= 0:
                            yield sec, node.text[:160]
                    node.clear()
        except (OSError, ElementTree.ParseError):
            continue
        except Denied as exc:
            if exc.code != "NOT_FOUND":
                raise


def _public_danmaku(policy, it, start, end):
    groups, samples = {}, []
    for sec, text in danmaku_cues(policy, it):
        if not start <= sec <= end:
            continue
        t = int(sec // 10) * 10
        group = groups.setdefault(t, {"t": t, "end": t + 10, "source": "danmaku", "count": 0, "samples": []})
        group["count"] += 1
        sample = {"t": sec, "text": text, "source": "danmaku"}
        if len(samples) <= 80:
            samples.append(sample)
        if len(group["samples"]) < 5:
            group["samples"].append(sample)
    yield from samples if len(samples) <= 80 else groups.values()


def _timed(segments, source):
    for seg in segments or []:
        if isinstance(seg, dict) and isinstance(seg.get("t"), (int, float)) and seg.get("text"):
            yield {**seg, "source": source}


def _page(rows, start):
    """一页放得下的行，和下一页从第几秒接（None = 完了）。同一秒的行不拆开，下一页的起点一定往后走。"""
    size = 0
    for i, row in enumerate(rows):
        size += len(json.dumps(row, ensure_ascii=False))
        if (size > MAX_TIMELINE_CHARS or i >= MAX_ROWS) and i and row["t"] > max(start, rows[i - 1]["t"]):
            return rows[:i], row["t"]
    return rows, None


def timeline(policy, it, first=None, last=None):
    start = seconds(first) if first is not None else 0
    end = seconds(last) if last is not None else math.inf
    if end < start:
        raise Denied("INVALID_ARGUMENT", "结束秒数不能早于开始秒数")
    transcript = _json(policy, it, "derived/transcript.json")
    candidates = (_subtitles(policy, it), _timed((transcript.get("screen") or {}).get("segments"), "screen"),
                  _public_danmaku(policy, it, start, end), _timed(transcript.get("speech_segments"), "speech"))
    for source in candidates:
        rows = sorted((r for r in source if r["t"] <= end and r.get("end", r["t"]) >= start), key=lambda row: row["t"])
        if rows:
            page, following = _page(rows, start)
            return {"id": it["id"], "title": it.get("title", ""), "status": "ok",
                    "source": rows[0]["source"], "rows": page, "truncated": following is not None,
                    **({"next_start": following, "message": f"内容较长，先给到这里；要接着看就用 start={following:g} 再读"}
                       if following is not None else {})}
    return {"id": it["id"], "title": it.get("title", ""), "status": "no_timeline", "rows": [],
            "message": "这个范围没有带时间的字幕、画面文字、公开弹幕或对齐语音"}


def _ffmpeg():
    ff = screentext._ffmpeg_cmd()
    if not shutil.which(ff):
        raise Denied("MISSING_FFMPEG", "找不到 ffmpeg，安装后请重试")
    return ff


def extract_frame(ff, video, sec, bound, deadline):
    size = f"scale={bound}:{bound}:force_original_aspect_ratio=decrease"
    argv = [ff, "-v", "error", "-nostdin", "-protocol_whitelist", "file,pipe", "-f",
            _VIDEO_FORMATS[video.suffix.lower()], "-ss", str(sec), "-i", str(video),
            "-frames:v", "1", "-vf", size, "-q:v", "3", "-f", "image2pipe", "-vcodec", "mjpeg", "-"]
    try:
        out = subprocess.run(argv, check=True, capture_output=True, timeout=max(0.05, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        raise Denied("TIMEOUT", "截取视频画面超时") from None
    except FileNotFoundError:
        raise Denied("MISSING_FFMPEG", "找不到 ffmpeg，安装后请重试") from None
    except subprocess.CalledProcessError:
        raise Denied("FRAME_FAILED", "视频打不开或这处画面解码失败") from None
    if not out.stdout:
        raise Denied("OUT_OF_RANGE", "该秒数没有可显示的画面，可能已到片尾")
    return out.stdout


def _sheet(frames, times):
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.load_default()
    if isinstance(font, ImageFont.FreeTypeFont):
        font = font.font_variant(size=16)
    columns = min(3, len(frames))
    out = Image.new("RGB", (columns * 420, math.ceil(len(frames) / columns) * 264), "#17191c")
    draw = ImageDraw.Draw(out)
    for i, (data, sec) in enumerate(zip(frames, times)):
        with Image.open(io.BytesIO(data)) as image:
            image.thumbnail((420, 240))
            x, y = (i % columns) * 420, (i // columns) * 264
            out.paste(image, (x + (420 - image.width) // 2, y + (240 - image.height) // 2))
            draw.text((x + 10, y + 241), f"{sec:g} s", font=font, fill="white")
    buf = io.BytesIO()
    out.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def fresh_transcript(policy, it, agent):
    if "video" not in (it.get("kinds") or [it.get("kind")]):
        return ""
    try:
        path = _get(policy, it, "derived/transcript.json")
        if path.stat().st_mtime_ns <= agent.stat().st_mtime_ns:
            return ""
        doc = storage.read_json(path)
        if doc.get("status") == "ok" and not doc.get("screen_only"):
            return str(doc.get("text") or "").strip()
    except Denied as exc:
        if exc.code != "NOT_FOUND":
            raise
    except (OSError, ValueError):
        pass
    return ""


def frame(policy, it, args):
    ff = _ffmpeg()
    video = video_path(policy, it)
    total = duration(policy, it) or screentext.probe_duration(video, time.monotonic() + 5)
    if args.get("second") is not None:
        times = [seconds(args["second"])]
    else:
        start, end = seconds(args.get("start")), seconds(args.get("end"))
        count = args.get("count", 9)
        if type(count) is not int or not 2 <= count <= 9 or end <= start:
            raise Denied("INVALID_ARGUMENT", "拼图须给递增的起止秒数和 2–9 格")
        times = [round(start + (end - start) * i / (count - 1), 3) for i in range(count)]
    check_duration(times[-1], total)
    deadline = time.monotonic() + FRAME_TIMEOUT
    frames, seeks = [], []
    for sec in times:
        # 视频时长处可能只有容器结束标记。取结束前最后可显示的一帧。
        seek = min(sec, max(0, total - 0.05)) if total is not None else sec
        seeks.append(round(seek, 3))
        frames.append(extract_frame(ff, video, seeks[-1], 1280 if len(times) == 1 else 420, deadline))
    data = frames[0] if len(times) == 1 else _sheet(frames, seeks)
    if len(data) > MAX_IMAGE_BYTES:
        raise Denied("TOO_LARGE", "截图超过 2 MB，请缩小时间范围或减少格数")
    out = {"id": it["id"], "title": it.get("title", ""), "seconds": seeks, "duration": total}
    if seeks != times:
        out["requested_seconds"] = times
    if args.get("describe") is True:
        from . import mcp_tools, providers, visual
        cfg = providers.resolve("visionAI")
        if cfg is None:
            raise Denied("NOT_CONFIGURED", "请先在设置中配置识图模型")
        mcp_tools.consume_hourly("frame-description", 12)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "frame.jpg"
            path.write_bytes(data)
            result = visual.describe_video_frame(path, cfg)
        if result.get("status") != "ok":
            raise Denied(result.get("code") or "MODEL_FAILED", result.get("error") or "识图模型没返回描述")
        return {**out, "description": result["text"], "cost_yuan": result.get("cost_yuan")}
    return {**out, "_images": [{"data": data, "mime": "image/jpeg"}]}
