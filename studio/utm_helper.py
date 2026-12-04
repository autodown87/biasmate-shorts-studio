"""UTM parameter helpers for tracking outbound BIASMATE links across SNS channels."""

from __future__ import annotations

import re
import urllib.parse

_BIASMATE_URL_RE = re.compile(
    r"https?://(?:www\.)?biasmate\.com(?:[/?#][^\s)\]}\"'<>]*)?",
    re.IGNORECASE,
)
_TRAILING_PUNCT = ".,!?;:"


def sanitize_utm_value(value: str, fallback: str = "general") -> str:
    """Normalize a value into a safe lowercase UTM parameter token (<= 64 chars)."""
    raw = str(value or "").strip().lower()
    cleaned = re.sub(r"[^a-z0-9_-]+", "_", raw)
    cleaned = re.sub(r"_+", "_", cleaned).strip("_-")
    if not cleaned:
        return fallback
    return cleaned[:64].rstrip("_-") or fallback


def build_biasmate_utm_url(
    source: str,
    medium: str,
    campaign: str,
    content: str = "",
    base_url: str = "https://biasmate.com",
) -> str:
    """Build or augment a BIASMATE URL with UTM tracking parameters without duplicating utm_source."""
    parsed = urllib.parse.urlsplit(base_url.strip() or "https://biasmate.com")
    query_pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    if any(k.lower() == "utm_source" for k, _ in query_pairs):
        return base_url

    params = list(query_pairs)
    params.append(("utm_source", sanitize_utm_value(source, "social")))
    params.append(("utm_medium", sanitize_utm_value(medium, "post")))
    params.append(("utm_campaign", sanitize_utm_value(campaign, "daily")))
    if content and content.strip():
        params.append(("utm_content", sanitize_utm_value(content)))

    path = parsed.path or "/"
    new_query = urllib.parse.urlencode(params)
    return urllib.parse.urlunsplit(
        (parsed.scheme or "https", parsed.netloc or "biasmate.com", path, new_query, parsed.fragment)
    )


def attach_utm_to_biasmate_links(
    text: str,
    *,
    source: str,
    medium: str,
    campaign: str,
    content: str = "",
) -> str:
    """Attach UTM tracking parameters to every biasmate.com URL inside text."""
    if not text:
        return text

    def _replace(match: re.Match[str]) -> str:
        full = match.group(0)
        url = full.rstrip(_TRAILING_PUNCT)
        trailing = full[len(url) :]
        if "utm_source=" in url.lower():
            return full
        tagged = build_biasmate_utm_url(
            source=source,
            medium=medium,
            campaign=campaign,
            content=content,
            base_url=url,
        )
        return f"{tagged}{trailing}"

    return _BIASMATE_URL_RE.sub(_replace, text)
