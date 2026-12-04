"""Publish a rendered BIASMATE short MP4 + multi-platform captions to a Make.com Custom Webhook."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any

for _stream in (sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass

import imageio_ffmpeg
import numpy as np
import requests
from dotenv import load_dotenv
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STRATEGY_FILE = PROJECT_ROOT / "studio" / "channel_strategy.json"
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from publish_to_buffer import (  # noqa: E402
    TARGET_SERVICES,
    publish_text_to_buffer,
    publish_video_to_buffer,
    strip_urls_from_x_text,
)
from studio.tiktok_api import get_tiktok_api_status, upload_video_to_tiktok  # noqa: E402
from studio.utm_helper import attach_utm_to_biasmate_links  # noqa: E402


def load_channel_strategy() -> dict[str, Any]:
    default = {
        "publish_facebook": False,
        "active_channels": ["tiktok", "youtube", "instagram", "twitter"],
        "paused_channels": ["facebook"],
        "mirror_channels": {"threads": "twitter"},
    }
    if STRATEGY_FILE.exists():
        try:
            loaded = json.loads(STRATEGY_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                default.update(loaded)
        except Exception:  # noqa: BLE001
            pass
    return default


def extract_instagram_cover(video_path: Path, out_jpg: Path) -> Path:
    """Extract a crisp, bright early frame (1080x1920 JPEG) as a dedicated Instagram Reels cover."""
    ffmpeg_exe = shutil.which("ffmpeg") or imageio_ffmpeg.get_ffmpeg_exe()
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    candidates: list[tuple[float, Image.Image]] = []
    with tempfile.TemporaryDirectory(prefix="biasmate_ig_cov_") as tmp:
        for idx, ts in enumerate(("0.80", "1.80", "3.20"), start=1):
            probe_png = Path(tmp) / f"cov_{idx}.png"
            res = subprocess.run(
                [
                    ffmpeg_exe,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-ss",
                    ts,
                    "-i",
                    str(video_path),
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2",
                    str(probe_png),
                ],
                capture_output=True,
                text=True,
            )
            if res.returncode != 0 or not probe_png.exists():
                continue
            with Image.open(probe_png) as im:
                rgb = im.convert("RGB")
                arr = np.array(rgb, dtype=np.float32)
                # Score focus + brightness inside the top fancam hero zone (y=210..1350)
                hero = arr[210:1350, 24:1056, :]
                luma = 0.299 * hero[..., 0] + 0.587 * hero[..., 1] + 0.114 * hero[..., 2]
                grad_x = np.abs(np.diff(luma, axis=1)).mean()
                grad_y = np.abs(np.diff(luma, axis=0)).mean()
                score = float(grad_x + grad_y) + 0.15 * float(np.mean(luma))
                candidates.append((score, rgb.copy()))

    if not candidates:
        raise RuntimeError(f"Failed to extract Instagram cover frame from {video_path}")
    candidates.sort(key=lambda x: x[0], reverse=True)
    best_im = candidates[0][1]
    best_im.save(out_jpg, format="JPEG", quality=92, optimize=True)
    return out_jpg

STAGING_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) BIASMATE-Publisher/1.0"
}


def mask_webhook_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}/***"


def _mask_url_query(url: str) -> str:
    if "?" in url:
        return url.split("?", 1)[0] + "?token=***"
    return url


def _verify_direct_mp4_url(url: str) -> bool:
    resp = requests.get(
        url,
        headers={**STAGING_HEADERS, "Range": "bytes=0-15"},
        stream=True,
        allow_redirects=True,
        timeout=20,
    )
    try:
        ctype = resp.headers.get("Content-Type", "").lower()
        return resp.status_code in (200, 206) and not ctype.startswith("text/html")
    finally:
        resp.close()


def _upload_tmpfiles(video_path: Path) -> str:
    with open(video_path, "rb") as f:
        resp = requests.post(
            "https://tmpfiles.org/api/v1/upload",
            headers=STAGING_HEADERS,
            files={"file": (video_path.name, f, "video/mp4")},
            timeout=180,
        )
    resp.raise_for_status()
    raw_url = resp.json()["data"]["url"].strip()
    if raw_url.startswith("http://tmpfiles.org/"):
        return "https://tmpfiles.org/dl/" + raw_url[len("http://tmpfiles.org/"):]
    if raw_url.startswith("https://tmpfiles.org/"):
        return "https://tmpfiles.org/dl/" + raw_url[len("https://tmpfiles.org/"):]
    return raw_url


def _upload_uguu(video_path: Path) -> str:
    with open(video_path, "rb") as f:
        resp = requests.post(
            "https://uguu.se/upload",
            headers=STAGING_HEADERS,
            files={"files[]": (video_path.name, f, "video/mp4")},
            timeout=180,
        )
    resp.raise_for_status()
    return resp.json()["files"][0]["url"].strip()


def _upload_litterbox(video_path: Path, retention: str = "24h") -> str:
    with open(video_path, "rb") as f:
        resp = requests.post(
            "https://litterbox.catbox.moe/resources/internals/api.php",
            headers=STAGING_HEADERS,
            data={"reqtype": "fileupload", "time": retention},
            files={"fileToUpload": (video_path.name, f, "video/mp4")},
            timeout=180,
        )
    resp.raise_for_status()
    url = resp.text.strip()
    if not url.startswith("https://"):
        raise RuntimeError(f"Unexpected staging response: {url[:200]}")
    return url


def _upload_supabase_file(file_path: Path, content_type: str = "video/mp4", expires_in: int = 172800) -> str:
    """Upload file to Supabase Storage `shorts` bucket and return a 48h Signed URL."""
    load_dotenv(PROJECT_ROOT / ".env", override=True)
    supabase_url = (os.environ.get("SUPABASE_URL") or "").strip().rstrip("/")
    service_key = (os.environ.get("SUPABASE_SERVICE_KEY") or "").strip()
    if not supabase_url or not service_key:
        raise RuntimeError("SUPABASE_URL or SUPABASE_SERVICE_KEY not configured")

    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", file_path.stem).strip("._-") or "short"
    short_hash = hashlib.md5(file_path.name.encode("utf-8")).hexdigest()[:8]
    suffix = file_path.suffix.lower() or ".bin"
    object_path = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{safe_stem}_{short_hash}{suffix}"
    auth_headers = {
        "Authorization": f"Bearer {service_key}",
        "apikey": service_key,
    }
    with open(file_path, "rb") as f:
        upload_resp = requests.post(
            f"{supabase_url}/storage/v1/object/shorts/{object_path}",
            headers={
                **auth_headers,
                "Content-Type": content_type,
                "x-upsert": "true",
            },
            data=f,
            timeout=300,
        )
    upload_resp.raise_for_status()

    sign_resp = requests.post(
        f"{supabase_url}/storage/v1/object/sign/shorts/{object_path}",
        headers={**auth_headers, "Content-Type": "application/json"},
        json={"expiresIn": int(expires_in)},
        timeout=30,
    )
    sign_resp.raise_for_status()
    sign_data = sign_resp.json() or {}
    signed = (sign_data.get("signedURL") or sign_data.get("signedUrl") or "").strip()
    if not signed:
        raise RuntimeError(f"Empty signedURL from Supabase Storage: {sign_data}")
    if signed.startswith("http://") or signed.startswith("https://"):
        return signed
    if signed.startswith("/storage/v1/"):
        return f"{supabase_url}{signed}"
    if signed.startswith("/"):
        return f"{supabase_url}/storage/v1{signed}"
    return f"{supabase_url}/storage/v1/{signed}"


def _upload_supabase_storage(video_path: Path, expires_in: int = 172800) -> str:
    """Upload MP4 to Supabase Storage `shorts` bucket and return a 48h Signed URL."""
    return _upload_supabase_file(video_path, content_type="video/mp4", expires_in=expires_in)


def stage_video_to_temp_url(video_path: Path, return_provider: bool = False) -> str | tuple[str, str]:
    """Upload MP4 to Supabase Storage (48h Signed URL) first, then fallback temporary HTTPS hosts."""
    size_mb = video_path.stat().st_size / (1024 * 1024)
    print(f"[STAGE] Uploading {video_path.name} ({size_mb:.2f} MB) for direct HTTPS MP4 URL ...", flush=True)

    providers = [
        ("supabase-storage", _upload_supabase_storage),
        ("uguu.se", _upload_uguu),
        ("tmpfiles.org", _upload_tmpfiles),
        ("litterbox.catbox.moe", _upload_litterbox),
    ]
    errors: list[str] = []
    for name, uploader in providers:
        try:
            url = uploader(video_path)
            if _verify_direct_mp4_url(url):
                print(f"[STAGE] Verified direct MP4 URL ({name}): {_mask_url_query(url)}", flush=True)
                return (url, name) if return_provider else url
            errors.append(f"{name}: URL returned HTML or non-200/206 ({_mask_url_query(url)})")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name}: {exc}")
        print(f"[WARN] Staging provider {name} failed: {errors[-1]}", flush=True)

    raise RuntimeError("All temporary staging providers failed:\n" + "\n".join(errors))


def publish_meta_file(
    meta_path: Path | str,
    *,
    video_override: str | None = None,
    video_url_override: str | None = None,
    stage_url: bool = True,
    target: str = "all",
    webhook_override: str | None = None,
    dry_run: bool = False,
    buffer_services: tuple[str, ...] | None = None,
    enable_facebook: bool | None = None,
) -> dict[str, Any]:
    """Publish one .meta.json entry to Make (YT/IG; FB paused) and Buffer (TikTok video; X/Threads text-only)."""
    load_dotenv(PROJECT_ROOT / ".env", override=True)
    resolved_meta = Path(meta_path) if Path(meta_path).is_absolute() else (PROJECT_ROOT / meta_path)
    if not resolved_meta.exists():
        raise FileNotFoundError(f"Metadata file not found: {resolved_meta}")

    meta = json.loads(resolved_meta.read_text(encoding="utf-8"))
    strategy = load_channel_strategy()
    lang_norm = "en" if str(meta.get("lang") or "ko").lower() == "en" else "ko"
    post_type = str(meta.get("post_type") or "video").lower()
    campaign = str(meta.get("campaign") or resolved_meta.stem)

    # Text-only post path (morning / evening X + Threads mirror)
    if post_type == "text_only":
        buffer_key = os.environ.get("BUFFER_API_KEY", "").strip()
        if not dry_run and not buffer_key:
            raise RuntimeError("BUFFER_API_KEY is not set in .env.")
        x_body = strip_urls_from_x_text(str(meta.get("x_text") or meta.get("title") or ""))[:240]
        x_reply = str(meta.get("x_reply_text") or "").strip()
        if "biasmate.com" not in x_reply.lower():
            x_reply = "👉 https://biasmate.com"
        x_reply = attach_utm_to_biasmate_links(
            x_reply,
            source="x",
            medium="reply",
            campaign=campaign,
        )
        text_payload = {
            "title": str(meta.get("title") or x_body),
            "x_text": x_body,
            "x_reply_text": x_reply,
            "threads_caption": x_body,
        }
        selected_svcs = tuple(buffer_services) if buffer_services else ("twitter", "threads")
        if dry_run:
            print(f"[DRY-RUN TEXT] Target Buffer services: {selected_svcs}")
            print(json.dumps(text_payload, ensure_ascii=False, indent=2))
            return {
                "ok": True,
                "dry_run": True,
                "post_type": "text_only",
                "staging_provider": "text-only",
                "channels": {},
                "failed_channels": [],
            }
        buffer_items = publish_text_to_buffer(
            meta=text_payload,
            api_key=buffer_key,
            services=selected_svcs,
            mode="addToQueue",
            raise_on_error=False,
        )
        channels_result: dict[str, dict[str, Any]] = {}
        failed_channels: list[str] = []
        ok_posts: list[dict[str, Any]] = []
        for item in buffer_items:
            svc = item.get("service", "unknown")
            if item.get("ok"):
                ok_posts.append(item)
                channels_result[svc] = {
                    "ok": True,
                    "post_id": item.get("post_id", ""),
                    "status": item.get("status", ""),
                    "external_link": item.get("external_link", ""),
                    "x_reply_text": item.get("x_reply_text", ""),
                    "error": "",
                }
            else:
                channels_result[svc] = {
                    "ok": False,
                    "post_id": "",
                    "status": "failed",
                    "error": item.get("error", "Unknown Buffer error"),
                }
                failed_channels.append(svc)
        if ok_posts:
            meta["buffer_posts"] = ok_posts
        result_obj = {
            "ok": len(failed_channels) == 0 and bool(channels_result),
            "published_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "post_type": "text_only",
            "staging_provider": "text-only",
            "channels": channels_result,
            "failed_channels": failed_channels,
        }
        meta["publish_results"] = result_obj
        resolved_meta.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return result_obj

    video_rel = video_override or meta.get("video")
    if not video_rel:
        raise ValueError("No video path specified in --video or metadata JSON.")

    video_path = Path(video_rel) if Path(video_rel).is_absolute() else (PROJECT_ROOT / video_rel)
    if not video_path.exists() or video_path.stat().st_size == 0:
        raise FileNotFoundError(f"Video file missing or empty: {video_path}")

    webhook_url = (webhook_override or os.environ.get("MAKE_WEBHOOK_URL", "")).strip()
    buffer_key = os.environ.get("BUFFER_API_KEY", "").strip()
    want_make = target in ("all", "make")
    want_buffer = target in ("all", "buffer")

    if not dry_run:
        if target == "make" and not webhook_url:
            raise RuntimeError("MAKE_WEBHOOK_URL is not set in .env.")
        if target == "buffer" and not buffer_key:
            raise RuntimeError("BUFFER_API_KEY is not set in .env.")
        if target == "all" and not webhook_url and not buffer_key:
            raise RuntimeError("Neither MAKE_WEBHOOK_URL nor BUFFER_API_KEY is set in .env.")

    # Separate crisp cover thumbnail for Instagram Reels (3rd-priority save rate driver)
    ig_cover_path = video_path.with_name(f"{video_path.stem}_ig_cover.jpg")
    extract_instagram_cover(video_path, ig_cover_path)

    staging_provider = "override"
    ig_thumb_url = (meta.get("instagram_thumbnail_url") or "").strip()
    if video_url_override:
        video_url = video_url_override.strip()
        if not ig_thumb_url:
            ig_thumb_url = f"https://example.invalid/staged/{ig_cover_path.name}" if dry_run else ""
    elif dry_run:
        staging_provider = "dry-run"
        video_url = f"https://example.invalid/staged/{video_path.name}"
        if not ig_thumb_url:
            ig_thumb_url = f"https://example.invalid/staged/{ig_cover_path.name}"
    elif stage_url:
        video_url, staging_provider = stage_video_to_temp_url(video_path, return_provider=True)  # type: ignore[misc]
        if not ig_thumb_url and ig_cover_path.exists():
            try:
                ig_thumb_url = _upload_supabase_file(ig_cover_path, content_type="image/jpeg", expires_in=172800)
                print(f"[STAGE] Uploaded IG Reels cover thumbnail: {_mask_url_query(ig_thumb_url)}", flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"[WARN] IG cover upload skipped ({exc})", flush=True)
    else:
        raise ValueError("--no-stage-url requires --video-url.")

    publish_facebook = (
        bool(enable_facebook)
        if enable_facebook is not None
        else (bool(meta.get("publish_facebook")) if "publish_facebook" in meta else bool(strategy.get("publish_facebook", False)))
    )

    youtube_title = (meta.get("youtube_title") or meta.get("title") or "").strip()
    yt_desc = (meta.get("youtube_description") or "").strip()
    if "biasmate.com" not in yt_desc.lower():
        yt_desc = (yt_desc + "\n\n👉 https://biasmate.com").strip()
    yt_desc = attach_utm_to_biasmate_links(
        yt_desc,
        source="youtube",
        medium="shorts",
        campaign=campaign,
    )

    ig_cap = (meta.get("instagram_caption") or "").strip()
    save_phrase = "Save this for later" if lang_norm == "en" else "저장해두고 봐"
    if save_phrase not in ig_cap:
        ig_cap = (("📌 Save this for later!\n" if lang_norm == "en" else "📌 저장해두고 봐 💙\n") + ig_cap).strip()

    x_body = strip_urls_from_x_text((meta.get("x_text") or "").strip() or youtube_title)[:240]
    x_reply = (meta.get("x_reply_text") or "").strip() or (
        "👉 Full archive & schedule: https://biasmate.com"
        if lang_norm == "en"
        else "👉 최신 직캠·일정 모아보기: https://biasmate.com"
    )
    x_reply = attach_utm_to_biasmate_links(
        x_reply,
        source="x",
        medium="reply",
        campaign=campaign,
    )
    pinned_comment = str(meta.get("pinned_comment") or "")
    if pinned_comment:
        pinned_comment = attach_utm_to_biasmate_links(
            pinned_comment,
            source="youtube",
            medium="pinned_comment",
            campaign=campaign,
        )
    threads_cap = x_body  # Threads copies X text directly

    payload = {
        "video_url": video_url,
        "filename": video_path.name,
        "title": youtube_title,
        "youtube_title": youtube_title,
        "youtube_description": yt_desc,
        "instagram_caption": ig_cap,
        "instagram_thumbnail_url": ig_thumb_url,
        "publish_youtube": True,
        "publish_instagram": True,
        "publish_facebook": publish_facebook,
        "facebook_description": (meta.get("facebook_description", "") if publish_facebook else ""),
        "threads_caption": threads_cap,
        "tiktok_caption": meta.get("tiktok_caption") or ig_cap or youtube_title,
        "x_text": x_body,
        "x_reply_text": x_reply,
        "pinned_comment": pinned_comment,
    }

    if buffer_services:
        selected_services = tuple(buffer_services)
    elif meta.get("video_only_channels"):
        selected_services = ("tiktok",)
    else:
        selected_services = TARGET_SERVICES

    if dry_run:
        print(f"[DRY-RUN] Verified video: {video_path} ({video_path.stat().st_size / (1024 * 1024):.2f} MB)")
        print(f"[DRY-RUN] Verified IG cover: {ig_cover_path} ({ig_cover_path.stat().st_size / 1024:.1f} KB)")
        print(
            f"[DRY-RUN] Target: {target} | make={bool(webhook_url)} (FB={'ON' if publish_facebook else 'PAUSED'}) | "
            f"buffer_services={selected_services} (buffer_key={bool(buffer_key)})"
        )
        if webhook_url and want_make:
            print(f"[DRY-RUN] Make webhook: {mask_webhook_url(webhook_url)}")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return {
            "ok": True,
            "dry_run": True,
            "staging_provider": staging_provider,
            "instagram_cover": str(ig_cover_path),
            "publish_facebook": publish_facebook,
            "buffer_services": list(selected_services),
            "channels": {},
            "failed_channels": [],
        }

    channels_result: dict[str, dict[str, Any]] = {}
    failed_channels: list[str] = []

    if want_make and webhook_url:
        try:
            fb_label = "active" if publish_facebook else "PAUSED"
            print(f"[POST] Sending payload to Make webhook (YT=active, IG=active, FB={fb_label}) ({mask_webhook_url(webhook_url)}) ...", flush=True)
            resp = requests.post(webhook_url, json=payload, timeout=30)
            resp.raise_for_status()
            channels_result["make"] = {
                "ok": True,
                "status_code": resp.status_code,
                "response": resp.text.strip()[:200],
                "publish_facebook": publish_facebook,
                "error": "",
            }
            print(f"[OK] Make webhook accepted ({resp.status_code}): {resp.text.strip()[:200]}", flush=True)
        except Exception as exc:  # noqa: BLE001
            channels_result["make"] = {
                "ok": False,
                "status_code": 0,
                "error": str(exc),
            }
            failed_channels.append("make")
            print(f"[MAKE ERR] {exc}", file=sys.stderr, flush=True)

    # Route TikTok video uploads permanently through our own TikTok Developer App (Content Posting API)
    if "tiktok" in selected_services and video_path.exists():
        tt_st = get_tiktok_api_status()
        if tt_st.get("can_upload"):
            try:
                print("[TIKTOK APP] Uploading MP4 directly via TikTok Content Posting API v2 ...", flush=True)
                tt_res = upload_video_to_tiktok(
                    video_path,
                    caption=str(payload.get("tiktok_caption") or payload.get("title") or ""),
                )
                channels_result["tiktok"] = {
                    "ok": True,
                    "post_id": tt_res.get("publish_id", ""),
                    "status": tt_res.get("status", "SEND_TO_USER_INBOX"),
                    "provider": "tiktok_content_posting_api",
                    "mode": tt_res.get("mode", "inbox"),
                    "error": "",
                }
                print(
                    f"[TIKTOK APP OK] publish_id={tt_res.get('publish_id')} status={tt_res.get('status')} mode={tt_res.get('mode')}",
                    flush=True,
                )
            except Exception as exc:  # noqa: BLE001
                channels_result["tiktok"] = {
                    "ok": False,
                    "post_id": "",
                    "status": "failed",
                    "provider": "tiktok_content_posting_api",
                    "error": str(exc),
                }
                failed_channels.append("tiktok")
                print(f"[TIKTOK APP ERR] {exc}", file=sys.stderr, flush=True)
            selected_services = tuple(s for s in selected_services if s != "tiktok")

    if want_buffer and buffer_key and selected_services:
        print(f"[BUFFER] Queueing to Buffer channels ({', '.join(selected_services)}) ...", flush=True)
        try:
            buffer_items = publish_video_to_buffer(
                video_url=video_url,
                meta=payload,
                api_key=buffer_key,
                services=selected_services,
                mode="addToQueue",
                raise_on_error=False,
            )
            ok_posts: list[dict[str, Any]] = []
            for item in buffer_items:
                svc = item.get("service", "unknown")
                if item.get("ok"):
                    ok_posts.append(
                        {
                            "service": svc,
                            "channel_id": item.get("channel_id", ""),
                            "channel_name": item.get("channel_name", ""),
                            "post_id": item.get("post_id", ""),
                            "status": item.get("status", ""),
                            "external_link": item.get("external_link", ""),
                        }
                    )
                    channels_result[svc] = {
                        "ok": True,
                        "post_id": item.get("post_id", ""),
                        "status": item.get("status", ""),
                        "external_link": item.get("external_link", ""),
                        "error": "",
                    }
                else:
                    channels_result[svc] = {
                        "ok": False,
                        "post_id": "",
                        "status": "failed",
                        "error": item.get("error", "Unknown Buffer error"),
                    }
                    failed_channels.append(svc)

            if ok_posts:
                existing = meta.get("buffer_posts")
                merged_by_svc = {
                    p.get("service"): p for p in (existing if isinstance(existing, list) else []) if p.get("service")
                }
                for p in ok_posts:
                    merged_by_svc[p["service"]] = p
                meta["buffer_posts"] = list(merged_by_svc.values())
                print(f"[OK] Saved {len(ok_posts)} Buffer post records into {resolved_meta.name}", flush=True)
        except Exception as exc:  # noqa: BLE001
            for svc in selected_services:
                channels_result[svc] = {
                    "ok": False,
                    "post_id": "",
                    "status": "failed",
                    "error": str(exc),
                }
                failed_channels.append(svc)
            print(f"[BUFFER ERR] {exc}", file=sys.stderr, flush=True)

    result_obj = {
        "ok": len(failed_channels) == 0 and bool(channels_result),
        "published_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "staging_provider": staging_provider,
        "channels": channels_result,
        "failed_channels": failed_channels,
    }
    meta["publish_results"] = result_obj
    resolved_meta.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    if failed_channels:
        result_path = resolved_meta.with_name(f"{resolved_meta.stem}.publish_result.json")
        result_path.write_text(json.dumps(result_obj, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[WARN] Partial failure ({', '.join(failed_channels)}). Saved log: {result_path.name}", file=sys.stderr, flush=True)

    return result_obj


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Send BIASMATE short MP4 & captions to Make.com (YT/IG/FB) and Buffer (Threads/TikTok/X)"
    )
    parser.add_argument(
        "--meta",
        default="output/sns_01_biasmate_first.meta.json",
        help="Path to .meta.json file",
    )
    parser.add_argument("--video", default=None, help="Override local MP4 path")
    parser.add_argument("--video-url", default=None, help="Direct public HTTPS MP4 URL (skips temporary staging)")
    parser.add_argument(
        "--stage-url",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Automatically stage local MP4 to a 48h/24h HTTPS URL when --video-url is omitted (default: true)",
    )
    parser.add_argument(
        "--target",
        choices=("all", "make", "buffer"),
        default="all",
        help="Publish target: all (6ch), make (YT/IG/FB), or buffer (Threads/TikTok/X)",
    )
    parser.add_argument(
        "--buffer-services",
        nargs="+",
        choices=TARGET_SERVICES,
        default=None,
        help="Optional subset of Buffer services (for retrying specific failed channels)",
    )
    parser.add_argument("--webhook", default=None, help="Override MAKE_WEBHOOK_URL from .env")
    parser.add_argument(
        "--enable-facebook",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Override Facebook publish status (default paused via channel_strategy.json)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Validate files and print JSON payload without sending")
    args = parser.parse_args()

    try:
        res = publish_meta_file(
            args.meta,
            video_override=args.video,
            video_url_override=args.video_url,
            stage_url=args.stage_url,
            target=args.target,
            webhook_override=args.webhook,
            dry_run=args.dry_run,
            buffer_services=tuple(args.buffer_services) if args.buffer_services else None,
            enable_facebook=args.enable_facebook,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
