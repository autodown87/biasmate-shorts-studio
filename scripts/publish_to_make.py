"""Publish a rendered BIASMATE short MP4 + multi-platform captions to a Make.com Custom Webhook."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
from pathlib import Path

import requests
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from publish_to_buffer import publish_video_to_buffer  # noqa: E402

STAGING_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) BIASMATE-Publisher/1.0"
}


def mask_webhook_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}/***"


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


def stage_video_to_temp_url(video_path: Path) -> str:
    """Upload MP4 to a temporary direct-link HTTPS host so Make/Instagram/Facebook can fetch raw bytes."""
    size_mb = video_path.stat().st_size / (1024 * 1024)
    print(f"[STAGE] Uploading {video_path.name} ({size_mb:.2f} MB) for direct HTTPS MP4 URL ...", flush=True)

    providers = [
        ("uguu.se", _upload_uguu),
        ("tmpfiles.org", _upload_tmpfiles),
        ("litterbox.catbox.moe", _upload_litterbox),
    ]
    errors: list[str] = []
    for name, uploader in providers:
        try:
            url = uploader(video_path)
            if _verify_direct_mp4_url(url):
                print(f"[STAGE] Verified direct MP4 URL ({name}): {url}", flush=True)
                return url
            errors.append(f"{name}: URL returned HTML or non-200/206 ({url})")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name}: {exc}")
        print(f"[WARN] Staging provider {name} failed: {errors[-1]}", flush=True)

    raise RuntimeError("All temporary staging providers failed:\n" + "\n".join(errors))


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
        help="Automatically stage local MP4 to a 24h HTTPS URL when --video-url is omitted (default: true)",
    )
    parser.add_argument(
        "--target",
        choices=("all", "make", "buffer"),
        default="all",
        help="Publish target: all (6ch), make (YT/IG/FB), or buffer (Threads/TikTok/X)",
    )
    parser.add_argument("--webhook", default=None, help="Override MAKE_WEBHOOK_URL from .env")
    parser.add_argument("--dry-run", action="store_true", help="Validate files and print JSON payload without sending")
    args = parser.parse_args()

    load_dotenv(PROJECT_ROOT / ".env", override=True)
    meta_path = Path(args.meta) if Path(args.meta).is_absolute() else (PROJECT_ROOT / args.meta)
    if not meta_path.exists():
        print(f"ERROR: Metadata file not found: {meta_path}", file=sys.stderr)
        return 1

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    video_rel = args.video or meta.get("video")
    if not video_rel:
        print("ERROR: No video path specified in --video or metadata JSON.", file=sys.stderr)
        return 1

    video_path = Path(video_rel) if Path(video_rel).is_absolute() else (PROJECT_ROOT / video_rel)
    if not video_path.exists() or video_path.stat().st_size == 0:
        print(f"ERROR: Video file missing or empty: {video_path}", file=sys.stderr)
        return 1

    webhook_url = (args.webhook or os.environ.get("MAKE_WEBHOOK_URL", "")).strip()
    buffer_key = os.environ.get("BUFFER_API_KEY", "").strip()
    want_make = args.target in ("all", "make")
    want_buffer = args.target in ("all", "buffer")

    if not args.dry_run:
        if args.target == "make" and not webhook_url:
            print("ERROR: MAKE_WEBHOOK_URL is not set in .env.", file=sys.stderr)
            return 1
        if args.target == "buffer" and not buffer_key:
            print("ERROR: BUFFER_API_KEY is not set in .env.", file=sys.stderr)
            return 1
        if args.target == "all" and not webhook_url and not buffer_key:
            print("ERROR: Neither MAKE_WEBHOOK_URL nor BUFFER_API_KEY is set in .env.", file=sys.stderr)
            return 1

    if args.video_url:
        video_url = args.video_url.strip()
    elif args.dry_run:
        video_url = f"https://example.invalid/staged/{video_path.name}"
    elif args.stage_url:
        video_url = stage_video_to_temp_url(video_path)
    else:
        print("ERROR: --no-stage-url requires --video-url.", file=sys.stderr)
        return 1

    ig_cap = meta.get("instagram_caption", "")
    title = meta.get("title", "")
    payload = {
        "video_url": video_url,
        "filename": video_path.name,
        "title": title,
        "youtube_description": meta.get("youtube_description", ""),
        "instagram_caption": ig_cap,
        "facebook_description": meta.get("facebook_description", ""),
        "threads_caption": meta.get("threads_caption") or ig_cap or title,
        "tiktok_caption": meta.get("tiktok_caption") or ig_cap or title,
        "x_text": meta.get("x_text") or f"{title}\nhttps://biasmate.com #KPOP #BIASMATE"[:270],
        "pinned_comment": meta.get("pinned_comment", ""),
    }

    if args.dry_run:
        print(f"[DRY-RUN] Verified video: {video_path} ({video_path.stat().st_size / (1024 * 1024):.2f} MB)")
        print(f"[DRY-RUN] Target: {args.target} | make={bool(webhook_url)} | buffer={bool(buffer_key)}")
        if webhook_url and want_make:
            print(f"[DRY-RUN] Make webhook: {mask_webhook_url(webhook_url)}")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if want_make and webhook_url:
        print(f"[POST] Sending payload to Make webhook ({mask_webhook_url(webhook_url)}) ...", flush=True)
        resp = requests.post(webhook_url, json=payload, timeout=30)
        resp.raise_for_status()
        print(f"[OK] Make webhook accepted ({resp.status_code}): {resp.text.strip()[:200]}", flush=True)

    if want_buffer and buffer_key:
        print("[BUFFER] Publishing to Buffer channels (Threads · TikTok · X) ...", flush=True)
        buffer_results = publish_video_to_buffer(video_url=video_url, meta=payload, api_key=buffer_key)
        meta["buffer_posts"] = buffer_results
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[OK] Saved {len(buffer_results)} Buffer post records into {meta_path.name}", flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
