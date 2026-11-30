"""Live multi-channel view count and engagement analytics for BIASMATE Shorts Studio."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

BUFFER_API_URL = "https://api.buffer.com"
CHANNEL_ORDER = ("youtube", "tiktok", "threads", "twitter", "instagram", "facebook")
META_AUTO_MAX_JOBS = 4  # Hard cap: 4 videos * 1/day * 5 ops * 30d = 600 ops/month max


def compute_meta_cache_minutes(meta_job_count: int) -> int:
    """Keep automatic Make Meta Insights calls <= 600 ops/month (5 ops/call).

    - 1..2 videos: every 12h (2x/day -> 300..600 ops/month)
    - 3+ videos (capped to newest 4): every 24h (1x/day -> 450..600 ops/month)
    """
    return 720 if meta_job_count <= 2 else 1440

BUFFER_POST_STATS_QUERY = """
query($id: PostId!) {
  post(input: { id: $id }) {
    id
    channelService
    status
    externalLink
    metricsUpdatedAt
    metrics {
      name
      type
      value
    }
    error {
      message
    }
  }
}
"""


def extract_youtube_id(raw: str) -> str:
    val = (raw or "").strip()
    if not val:
        return ""
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", val):
        return val
    for pat in (
        r"youtube\.com/shorts/([A-Za-z0-9_-]{11})",
        r"[?&]v=([A-Za-z0-9_-]{11})",
        r"youtu\.be/([A-Za-z0-9_-]{11})",
        r"youtube\.com/embed/([A-Za-z0-9_-]{11})",
    ):
        m = re.search(pat, val)
        if m:
            return m.group(1)
    return ""


def fetch_youtube_stats(video_id_or_url: str, api_key: str = "") -> dict[str, Any]:
    vid = extract_youtube_id(video_id_or_url)
    if not vid:
        raise ValueError(f"Invalid YouTube video ID or URL: {video_id_or_url}")

    url = f"https://www.youtube.com/shorts/{vid}"
    key = (api_key or os.environ.get("YOUTUBE_API_KEY", "")).strip()

    if key:
        resp = requests.get(
            "https://www.googleapis.com/youtube/v3/videos",
            params={"part": "statistics", "id": vid, "key": key},
            timeout=15,
        )
        resp.raise_for_status()
        items = resp.json().get("items") or []
        if not items:
            raise RuntimeError(f"YouTube video not found: {vid}")
        st = items[0].get("statistics") or {}
        return {
            "id": vid,
            "url": url,
            "views": int(st.get("viewCount") or 0),
            "likes": int(st.get("likeCount") or 0),
            "comments": int(st.get("commentCount") or 0),
            "status": "live",
            "metric_label": "조회",
            "source": "youtube_api",
        }

    resp = requests.get(
        f"https://www.youtube.com/watch?v={vid}",
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept-Language": "en-US,en;q=0.9",
        },
        timeout=15,
    )
    resp.raise_for_status()
    html = resp.text

    m_views = re.search(r'"viewCount":"(\d+)"', html)
    views = int(m_views.group(1)) if m_views else 0

    likes: int | None = None
    m_like1 = re.search(r'"likeCount":(\d+)', html)
    m_like2 = re.search(r"like this video along with ([\d,]+)", html)
    if m_like1:
        likes = int(m_like1.group(1))
    elif m_like2:
        likes = int(m_like2.group(1).replace(",", "")) + 1

    return {
        "id": vid,
        "url": url,
        "views": views,
        "likes": likes,
        "comments": None,
        "status": "live",
        "metric_label": "조회",
        "source": "youtube_public",
    }


def fetch_tiktok_public_stats(video_url: str) -> dict[str, Any]:
    m_vid = re.search(r"/video/(\d+)", video_url)
    if not m_vid:
        raise ValueError(f"Invalid TikTok video URL: {video_url}")
    vid = m_vid.group(1)
    norm_url = video_url.replace("https://tiktok.com/", "https://www.tiktok.com/")

    resp = requests.get(
        norm_url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept-Language": "en-US,en;q=0.9",
        },
        timeout=15,
    )
    resp.raise_for_status()
    html = resp.text

    m_stats = re.search(rf'"id":"{vid}".*?"stats":(\{{[^}}]+\}})', html, re.S)
    if not m_stats:
        m_stats = re.search(r'"stats":(\{[^}]*"playCount":\d+[^}]*\})', html)
    if not m_stats:
        raise RuntimeError(f"TikTok stats JSON not found for video {vid}")

    st = json.loads(m_stats.group(1))
    return {
        "views": int(st.get("playCount") or 0),
        "likes": int(st.get("diggCount") or 0),
        "comments": int(st.get("commentCount") or 0),
        "shares": int(st.get("shareCount") or 0),
        "metric_label": "조회",
        "source": "tiktok_public",
    }


def fetch_buffer_post_stats(post_id: str, api_key: str) -> dict[str, Any]:
    resp = requests.post(
        BUFFER_API_URL,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "BIASMATE-Studio/1.0",
        },
        json={"query": BUFFER_POST_STATS_QUERY, "variables": {"id": post_id}},
        timeout=20,
    )
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("errors"):
        raise RuntimeError("; ".join(str(e.get("message", e)) for e in payload["errors"]))
    post = (payload.get("data") or {}).get("post")
    if not post:
        raise RuntimeError(f"Buffer post not found: {post_id}")

    service = post.get("channelService") or ""
    raw_metrics = post.get("metrics") or []
    by_type = {m.get("type"): m.get("value") for m in raw_metrics if m.get("type")}

    views = by_type.get("views")
    if views is None and service == "twitter":
        views = by_type.get("impressions")

    likes = by_type.get("reactions")
    comments = by_type.get("comments")
    shares = by_type.get("shares") if by_type.get("shares") is not None else by_type.get("reposts")

    err_obj = post.get("error") or {}
    return {
        "post_id": post_id,
        "service": service,
        "status": post.get("status") or "",
        "url": post.get("externalLink") or "",
        "views": int(views) if views is not None else None,
        "likes": int(likes) if likes is not None else None,
        "comments": int(comments) if comments is not None else None,
        "shares": int(shares) if shares is not None else None,
        "metric_label": "노출" if service == "twitter" else "조회",
        "updated_at": post.get("metricsUpdatedAt") or "",
        "error": err_obj.get("message") or "",
        "source": "buffer_api",
    }


def _collect_channel_records(job: dict[str, Any], project_root: Path) -> dict[str, dict[str, Any]]:
    channels: dict[str, dict[str, Any]] = {}
    for k, v in (job.get("channels") or {}).items():
        if isinstance(v, dict):
            channels[k] = dict(v)

    buffer_posts: list[dict[str, Any]] = []
    meta_buf = (job.get("meta") or {}).get("buffer_posts")
    if isinstance(meta_buf, list):
        buffer_posts.extend(meta_buf)

    meta_file = project_root / "output" / f"{job.get('id', '')}.meta.json"
    if meta_file.exists():
        try:
            disk_meta = json.loads(meta_file.read_text(encoding="utf-8"))
            if isinstance(disk_meta.get("buffer_posts"), list):
                buffer_posts = disk_meta["buffer_posts"]
        except Exception:  # noqa: BLE001
            pass

    for bp in buffer_posts:
        svc = bp.get("service")
        if not svc:
            continue
        cur = channels.setdefault(svc, {})
        if bp.get("post_id") and not cur.get("post_id"):
            cur["post_id"] = bp["post_id"]
        if bp.get("channel_name") and not cur.get("channel_name"):
            cur["channel_name"] = bp["channel_name"]
        if bp.get("external_link") and not cur.get("url"):
            cur["url"] = bp["external_link"]
        if bp.get("status") and not cur.get("status"):
            cur["status"] = bp["status"]

    return channels


def _is_stale(ts_str: str, minutes: int) -> bool:
    raw = (ts_str or "").strip()
    if not raw:
        return True
    try:
        dt = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return True
    return (datetime.now() - dt).total_seconds() >= minutes * 60


def _safe_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return int(val)
    raw = str(val).strip()
    if not raw:
        return None
    try:
        return int(float(raw))
    except ValueError:
        return None


def fetch_meta_insights(ig_media_id: str, fb_video_id: str, webhook_url: str) -> dict[str, Any]:
    resp = requests.post(
        webhook_url,
        json={"ig_media_id": ig_media_id, "fb_video_id": fb_video_id},
        timeout=25,
    )
    resp.raise_for_status()
    data = resp.json()

    ig_permalink = str(data.get("ig_permalink") or "").strip()
    fb_permalink = str(data.get("fb_permalink") or "").strip()
    if fb_permalink.startswith("/"):
        fb_permalink = f"https://www.facebook.com{fb_permalink}"
    fb_status = str(data.get("fb_status") or "").strip()

    result: dict[str, Any] = {}
    if ig_media_id:
        result["instagram"] = {
            "id": ig_media_id,
            "views": _safe_int(data.get("ig_views")),
            "likes": _safe_int(data.get("ig_likes")),
            "comments": _safe_int(data.get("ig_comments")),
            "url": ig_permalink,
            "status": "live",
            "metric_label": "조회",
            "source": "make_meta_api",
            "error": "",
        }
    if fb_video_id:
        result["facebook"] = {
            "id": fb_video_id,
            "url": fb_permalink,
            "status": fb_status or "published",
            "metric_label": "조회",
            "source": "make_meta_api",
            "error": "",
        }
    return result


def refresh_job_analytics(
    job: dict[str, Any],
    project_root: Path,
    force: bool = False,
    meta_cache_minutes: int = 1440,
    allow_meta_fetch: bool = True,
) -> dict[str, Any]:
    load_dotenv(project_root / ".env", override=True)
    buffer_key = os.environ.get("BUFFER_API_KEY", "").strip()
    yt_key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    meta_webhook = os.environ.get("MAKE_INSIGHTS_WEBHOOK_URL", "").strip()

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    channels = _collect_channel_records(job, project_root)
    prev_an = job.get("analytics") or {}
    prev_channels = prev_an.get("channels") or {}
    prev_buf_ts = str(prev_an.get("buffer_fetched_at") or "")
    prev_meta_ts = str(prev_an.get("meta_fetched_at") or "")
    out_channels: dict[str, dict[str, Any]] = {}

    # YouTube
    yt_cfg = channels.get("youtube") or {}
    yt_ref = yt_cfg.get("id") or yt_cfg.get("url") or ""
    if yt_ref:
        try:
            st = fetch_youtube_stats(yt_ref, api_key=yt_key)
            out_channels["youtube"] = {**yt_cfg, **st}
        except Exception as exc:  # noqa: BLE001
            prev = dict(prev_channels.get("youtube") or yt_cfg)
            prev["error"] = str(exc)
            out_channels["youtube"] = prev

    # Buffer channels: tiktok, threads, twitter (15-min cache guard unless forced)
    should_fetch_buffer = bool(buffer_key) and (force or _is_stale(prev_buf_ts, 15))
    fetched_buffer_any = False
    for svc in ("tiktok", "threads", "twitter"):
        cfg = channels.get(svc) or {}
        prev = prev_channels.get(svc) or {}
        pid = cfg.get("post_id") or ""
        merged: dict[str, Any] | None = None
        if pid and buffer_key and (should_fetch_buffer or not prev.get("status")):
            try:
                st = fetch_buffer_post_stats(pid, buffer_key)
                fetched_buffer_any = True
                merged = {**cfg, **st}
                if st.get("url"):
                    cfg["url"] = st["url"]
                if st.get("status"):
                    cfg["status"] = st["status"]
                channels[svc] = cfg
            except Exception as exc:  # noqa: BLE001
                merged = dict(prev or cfg)
                merged["error"] = str(exc)
        elif cfg or prev:
            merged = {**prev, **cfg}

        if merged is not None:
            if svc == "tiktok":
                tt_url = merged.get("url") or ""
                if "tiktok.com" in tt_url and "/video/" in tt_url:
                    try:
                        tt_live = fetch_tiktok_public_stats(tt_url)
                        merged.update(tt_live)
                        merged["error"] = ""
                    except Exception:  # noqa: BLE001
                        pass

            # Monotonic high-water mark so stale 0 snapshots never erase higher observed counts
            for field in ("views", "likes", "comments", "shares"):
                candidates = [
                    x.get(field)
                    for x in (cfg, prev, merged)
                    if isinstance(x.get(field), (int, float))
                ]
                if candidates:
                    merged[field] = int(max(candidates))

            out_channels[svc] = merged

    new_buf_ts = now_str if fetched_buffer_any else prev_buf_ts

    # Meta channels: instagram, facebook (adaptive cache guard unless forced or IG views missing)
    ig_cfg = channels.get("instagram") or {}
    fb_cfg = channels.get("facebook") or {}
    ig_id = str(ig_cfg.get("id") or "").strip()
    fb_id = str(fb_cfg.get("id") or "").strip()
    prev_ig = prev_channels.get("instagram") or {}
    prev_fb = prev_channels.get("facebook") or {}
    ig_missing_views = bool(ig_id) and prev_ig.get("views") is None
    should_fetch_meta = bool(
        allow_meta_fetch
        and meta_webhook
        and (ig_id or fb_id)
        and (force or _is_stale(prev_meta_ts, meta_cache_minutes) or ig_missing_views)
    )

    meta_live_map: dict[str, dict[str, Any]] = {}
    meta_error = ""
    new_meta_ts = prev_meta_ts
    if should_fetch_meta:
        try:
            meta_live_map = fetch_meta_insights(ig_id, fb_id, meta_webhook)
            new_meta_ts = now_str
        except Exception as exc:  # noqa: BLE001
            meta_error = str(exc)

    for svc in ("instagram", "facebook"):
        cfg = channels.get(svc) or {}
        prev = prev_channels.get(svc) or {}
        live = meta_live_map.get(svc) or {}
        if not (cfg or prev or live):
            continue

        merged_meta = {**prev, **cfg}
        for key in ("id", "source"):
            if live.get(key):
                merged_meta[key] = live[key]
        if live.get("url"):
            merged_meta["url"] = live["url"]
            cfg["url"] = live["url"]
        if live.get("status"):
            merged_meta["status"] = live["status"]
            cfg["status"] = live["status"]
        if cfg:
            channels[svc] = cfg

        for field in ("views", "likes", "comments"):
            candidates = [
                val
                for val in (
                    _safe_int(cfg.get(field)),
                    _safe_int(prev.get(field)),
                    _safe_int(live.get(field)),
                )
                if val is not None
            ]
            merged_meta[field] = int(max(candidates)) if candidates else None

        merged_meta["metric_label"] = "조회"
        merged_meta["status"] = (
            merged_meta.get("status")
            or ("published" if (merged_meta.get("id") or merged_meta.get("url")) else "")
        )
        if meta_error:
            merged_meta["error"] = meta_error
        elif should_fetch_meta:
            merged_meta["error"] = ""

        out_channels[svc] = merged_meta

    total_views = sum(int(c["views"]) for c in out_channels.values() if isinstance(c.get("views"), (int, float)))
    total_likes = sum(int(c["likes"]) for c in out_channels.values() if isinstance(c.get("likes"), (int, float)))
    total_comments = sum(int(c["comments"]) for c in out_channels.values() if isinstance(c.get("comments"), (int, float)))

    job["channels"] = channels
    analytics = {
        "total_views": total_views,
        "total_likes": total_likes,
        "total_comments": total_comments,
        "refreshed_at": now_str,
        "buffer_fetched_at": new_buf_ts,
        "meta_fetched_at": new_meta_ts,
        "channels": out_channels,
    }
    return analytics


def build_summary(jobs: list[dict[str, Any]]) -> dict[str, Any]:
    by_channel = {ch: {"views": 0, "likes": 0, "posts": 0} for ch in CHANNEL_ORDER}
    total_views = 0
    total_likes = 0
    total_comments = 0
    published_count = 0
    top_job: dict[str, Any] | None = None
    last_refreshed = ""

    for job in jobs:
        has_channels = bool(job.get("channels")) or bool((job.get("meta") or {}).get("buffer_posts"))
        if job.get("published_at") or has_channels:
            published_count += 1

        an = job.get("analytics") or {}
        ref_at = an.get("refreshed_at") or ""
        if ref_at > last_refreshed:
            last_refreshed = ref_at

        jv = int(an.get("total_views") or 0)
        jl = int(an.get("total_likes") or 0)
        jc = int(an.get("total_comments") or 0)
        total_views += jv
        total_likes += jl
        total_comments += jc

        if (an or job.get("published_at") or has_channels) and (top_job is None or jv > top_job["total_views"]):
            top_job = {
                "id": job.get("id", ""),
                "title": (job.get("meta") or {}).get("title") or job.get("topic", ""),
                "total_views": jv,
            }

        ch_map = an.get("channels") or job.get("channels") or {}
        for svc in CHANNEL_ORDER:
            info = ch_map.get(svc)
            if not isinstance(info, dict):
                continue
            if info.get("id") or info.get("post_id") or info.get("url") or info.get("views") is not None:
                by_channel[svc]["posts"] += 1
            if isinstance(info.get("views"), (int, float)):
                by_channel[svc]["views"] += int(info["views"])
            if isinstance(info.get("likes"), (int, float)):
                by_channel[svc]["likes"] += int(info["likes"])

    return {
        "total_views": total_views,
        "total_likes": total_likes,
        "total_comments": total_comments,
        "published_count": published_count,
        "by_channel": by_channel,
        "top_job": top_job,
        "last_refreshed": last_refreshed,
    }


HISTORY_FILENAME = "analytics_history.json"


def _seed_baseline_history() -> dict[str, Any]:
    zero_ch = {ch: 0 for ch in CHANNEL_ORDER}
    end_ch = {ch: 0 for ch in CHANNEL_ORDER}
    end_ch["youtube"] = 142
    delta_ch = dict(end_ch)
    return {
        "days": {
            "2026-11-27": {
                "date": "2026-11-27",
                "window": "00:00~23:59",
                "start_total_views": 0,
                "end_total_views": 142,
                "delta_views": 142,
                "start_total_likes": 0,
                "end_total_likes": 5,
                "delta_likes": 5,
                "start_by_channel": zero_ch,
                "end_by_channel": end_ch,
                "delta_by_channel": delta_ch,
                "first_recorded_at": "2026-11-27 22:05:02",
                "last_recorded_at": "2026-11-27 23:59:00",
                "snapshots_count": 1,
            }
        }
    }


def load_history(history_path: Path) -> dict[str, Any]:
    history_path.parent.mkdir(parents=True, exist_ok=True)
    if history_path.exists():
        try:
            data = json.loads(history_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("days"), dict):
                return data
        except Exception:  # noqa: BLE001
            pass
    seeded = _seed_baseline_history()
    history_path.write_text(json.dumps(seeded, ensure_ascii=False, indent=2), encoding="utf-8")
    return seeded


def get_daily_history(history_path: Path, limit: int = 30) -> list[dict[str, Any]]:
    data = load_history(history_path)
    days = [v for v in data.get("days", {}).values() if isinstance(v, dict) and v.get("date")]
    days.sort(key=lambda x: x["date"], reverse=True)
    return days[:limit]


def record_daily_snapshot(
    history_path: Path,
    summary: dict[str, Any],
    jobs: list[dict[str, Any]],
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    cur_dt = now or datetime.now()
    today_str = cur_dt.strftime("%Y-%m-%d")
    ts_str = cur_dt.strftime("%Y-%m-%d %H:%M:%S")

    data = load_history(history_path)
    days_map: dict[str, dict[str, Any]] = data.setdefault("days", {})

    prior_dates = sorted(d for d in days_map.keys() if d < today_str)
    prior_rec = days_map.get(prior_dates[-1]) if prior_dates else None

    existing = days_map.get(today_str)
    if existing:
        start_ch = {
            ch: int((existing.get("start_by_channel") or {}).get(ch, 0))
            for ch in CHANNEL_ORDER
        }
        start_likes = int(existing.get("start_total_likes") or 0)
        first_at = existing.get("first_recorded_at") or ts_str
        snap_cnt = int(existing.get("snapshots_count") or 0) + 1
    else:
        prior_end_ch = (prior_rec or {}).get("end_by_channel") or {}
        start_ch = {ch: int(prior_end_ch.get(ch, 0)) for ch in CHANNEL_ORDER}
        start_likes = int((prior_rec or {}).get("end_total_likes") or 0)
        first_at = ts_str
        snap_cnt = 1

    prev_end_ch = (existing or {}).get("end_by_channel") or {}
    by_ch = summary.get("by_channel") or {}
    end_ch = {
        ch: max(
            start_ch[ch],
            int(prev_end_ch.get(ch, 0)),
            int((by_ch.get(ch) or {}).get("views") or 0),
        )
        for ch in CHANNEL_ORDER
    }

    delta_ch = {ch: max(0, end_ch[ch] - start_ch[ch]) for ch in CHANNEL_ORDER}
    start_total_views = sum(start_ch.values())
    end_total_views = sum(end_ch.values())
    delta_views = sum(delta_ch.values())

    prev_end_likes = int((existing or {}).get("end_total_likes") or 0)
    end_likes = max(start_likes, prev_end_likes, int(summary.get("total_likes") or 0))
    delta_likes = max(0, end_likes - start_likes)

    days_map[today_str] = {
        "date": today_str,
        "window": "00:00~23:59",
        "start_total_views": start_total_views,
        "end_total_views": end_total_views,
        "delta_views": delta_views,
        "start_total_likes": start_likes,
        "end_total_likes": end_likes,
        "delta_likes": delta_likes,
        "start_by_channel": start_ch,
        "end_by_channel": end_ch,
        "delta_by_channel": delta_ch,
        "first_recorded_at": first_at,
        "last_recorded_at": ts_str,
        "snapshots_count": snap_cnt,
    }

    tmp_path = history_path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(history_path)
    return get_daily_history(history_path, limit=30)
