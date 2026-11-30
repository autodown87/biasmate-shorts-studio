"""Publish a staged MP4 video URL + channel-specific captions to Buffer (Threads, TikTok, X)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BUFFER_API_URL = "https://api.buffer.com"
TARGET_SERVICES = ("threads", "tiktok", "twitter")

CREATE_POST_MUTATION = """
mutation CreateVideoPost($input: CreatePostInput!) {
  createPost(input: $input) {
    __typename
    ... on PostActionSuccess {
      post {
        id
        status
        externalLink
        channelService
      }
    }
    ... on NotFoundError {
      message
    }
    ... on UnauthorizedError {
      message
    }
    ... on UnexpectedError {
      message
    }
    ... on RestProxyError {
      message
    }
    ... on LimitReachedError {
      message
    }
    ... on InvalidInputError {
      message
    }
  }
}
"""


def _gql(api_key: str, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "BIASMATE-Studio/1.0",
    }
    resp = requests.post(
        BUFFER_API_URL,
        headers=headers,
        json={"query": query, "variables": variables or {}},
        timeout=60,
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("errors"):
        msgs = "; ".join(str(e.get("message", e)) for e in data["errors"])
        raise RuntimeError(f"Buffer GraphQL error: {msgs}")
    return data.get("data") or {}


def get_buffer_channels(api_key: str, org_id: str | None = None) -> list[dict[str, Any]]:
    resolved_org = (org_id or "").strip()
    if not resolved_org:
        acct = _gql(api_key, "query { account { organizations { id name } } }")
        orgs = (acct.get("account") or {}).get("organizations") or []
        if not orgs:
            raise RuntimeError("No organizations found on Buffer account.")
        resolved_org = orgs[0]["id"]

    res = _gql(
        api_key,
        """
        query GetChannels($orgId: OrganizationId!) {
          channels(input: { organizationId: $orgId }) {
            id
            name
            service
          }
        }
        """,
        {"orgId": resolved_org},
    )
    return res.get("channels") or []


def _caption_for_service(service: str, meta: dict[str, Any]) -> str:
    title = (meta.get("title") or "").strip()
    ig_cap = (meta.get("instagram_caption") or "").strip()
    if service == "threads":
        return ((meta.get("threads_caption") or "").strip() or ig_cap or title)[:500]
    if service == "tiktok":
        return ((meta.get("tiktok_caption") or "").strip() or ig_cap or title)[:2200]
    if service == "twitter":
        raw_x = (meta.get("x_text") or "").strip() or f"{title}\nhttps://biasmate.com #KPOP #BIASMATE".strip()
        return raw_x[:280]
    return ig_cap or title


def publish_video_to_buffer(
    video_url: str,
    meta: dict[str, Any],
    api_key: str | None = None,
    org_id: str | None = None,
    services: tuple[str, ...] = TARGET_SERVICES,
    mode: str = "shareNow",
) -> list[dict[str, Any]]:
    load_dotenv(PROJECT_ROOT / ".env", override=True)
    token = (api_key or os.environ.get("BUFFER_API_KEY", "")).strip()
    if not token:
        raise RuntimeError("BUFFER_API_KEY is not configured in .env")
    eff_org = (org_id or os.environ.get("BUFFER_ORG_ID", "")).strip() or None

    channels = get_buffer_channels(token, org_id=eff_org)
    selected = [ch for ch in channels if ch.get("service") in services]
    if not selected:
        raise RuntimeError(f"No matching Buffer channels found for {services}; got {[c.get('service') for c in channels]}")

    results: list[dict[str, Any]] = []
    failures: list[str] = []

    for ch in selected:
        service = ch["service"]
        text = _caption_for_service(service, meta)
        post_input = {
            "channelId": ch["id"],
            "text": text,
            "schedulingType": "automatic",
            "mode": mode,
            "needsApproval": False,
            "assets": [{"video": {"url": video_url}}],
        }
        try:
            data = _gql(token, CREATE_POST_MUTATION, {"input": post_input})
            payload = data.get("createPost") or {}
            typename = payload.get("__typename", "")
            if typename == "PostActionSuccess":
                post = payload.get("post") or {}
                item = {
                    "service": service,
                    "channel_id": ch["id"],
                    "channel_name": ch.get("name", ""),
                    "post_id": post.get("id", ""),
                    "status": post.get("status", ""),
                    "external_link": post.get("externalLink") or "",
                }
                results.append(item)
                print(
                    f"[BUFFER OK] {service} ({ch.get('name')}): post_id={item['post_id']} status={item['status']}",
                    flush=True,
                )
            else:
                msg = payload.get("message") or typename or "Unknown Buffer error"
                failures.append(f"{service} ({ch.get('name')}): {msg}")
                print(f"[BUFFER ERR] {failures[-1]}", file=sys.stderr, flush=True)
        except Exception as exc:  # noqa: BLE001
            failures.append(f"{service} ({ch.get('name')}): {exc}")
            print(f"[BUFFER ERR] {failures[-1]}", file=sys.stderr, flush=True)

    if failures:
        raise RuntimeError("Buffer publishing failed for one or more channels:\n" + "\n".join(failures))
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Publish staged MP4 video URL to Buffer channels")
    parser.add_argument("--meta", default="output/sns_01_biasmate_first.meta.json", help="Metadata JSON path")
    parser.add_argument("--video-url", required=True, help="Direct HTTPS MP4 URL")
    parser.add_argument("--mode", choices=("shareNow", "addToQueue"), default="shareNow")
    args = parser.parse_args()

    meta_path = Path(args.meta) if Path(args.meta).is_absolute() else (PROJECT_ROOT / args.meta)
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    results = publish_video_to_buffer(video_url=args.video_url, meta=meta, mode=args.mode)
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
