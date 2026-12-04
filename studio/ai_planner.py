"""Gemini 4 Hydrogen planner for K-POP trend discovery and dual-mode short production scripts."""

from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

import requests
from dotenv import load_dotenv
from google import genai
from pydantic import BaseModel

from studio.artist_rotation import detect_artist, pick_priority_artists
from studio.utm_helper import attach_utm_to_biasmate_links, sanitize_utm_value
from studio.yt_research import extract_youtube_research, find_youtube_url, format_research_context

PROJECT_ROOT = Path(__file__).resolve().parent.parent

OMNI_PRESETS = {
    "economy": {
        "id": "economy",
        "label": "절약형 (720p · 10초)",
        "resolution": "720p",
        "duration": "10s",
        "duration_sec": 10,
        "usd": 0.70,
        "krw": 1000,
        "note": "빠른 티저 · 로컬 1080p 업스케일 포함",
    },
    "standard": {
        "id": "standard",
        "label": "표준형 추천 (720p · 15초)",
        "resolution": "720p",
        "duration": "15s",
        "duration_sec": 15,
        "usd": 1.04,
        "krw": 1450,
        "note": "가성비 + 충분한 대화 전개 · 로컬 1080p 업스케일",
    },
    "pro": {
        "id": "pro",
        "label": "최고화질 (1080p · 15초)",
        "resolution": "1080p",
        "duration": "15s",
        "duration_sec": 15,
        "usd": 1.56,
        "krw": 2200,
        "note": "네이티브 1080p 생성 · 대표/특집 영상용",
    },
}


class TopicSuggestion(BaseModel):
    topic: str
    category: str
    hook: str
    summary: str
    artist: str = ""


class TopicSuggestionList(BaseModel):
    topics: list[TopicSuggestion]


class DialogueLinePlan(BaseModel):
    speaker: Literal["fan_male", "fan_female"]
    expression: Literal["smile", "surprised"]
    text: str
    pause_after: float = 0.2


class NewsCardPlan(BaseModel):
    badge: str
    headline: str
    points: list[str]


class ProductionPlan(BaseModel):
    hook_top: str
    hook_sub: str
    cta_sub: str
    news_card: NewsCardPlan
    dialogue_lines: list[DialogueLinePlan]
    omni_prompt: str
    title: str
    youtube_title: str = ""
    youtube_description: str
    instagram_caption: str
    facebook_description: str = ""
    threads_caption: str = ""
    tiktok_caption: str
    x_text: str
    x_reply_text: str = ""
    pinned_comment: str


class XTextPostPlan(BaseModel):
    x_text: str
    x_reply_text: str
    threads_caption: str = ""
    topic: str = ""


def _get_client() -> genai.Client:
    load_dotenv(PROJECT_ROOT / ".env", override=True)
    if not os.environ.get("GEMINI_API_KEY"):
        raise RuntimeError("GEMINI_API_KEY is not configured in .env")
    return genai.Client()


def _get_biasmate_context() -> str:
    """Fetch today's K-POP news, schedules, and popup updates from BIASMATE Supabase."""
    try:
        load_dotenv(PROJECT_ROOT / ".env", override=True)
        supabase_url = (os.environ.get("SUPABASE_URL") or "").strip().rstrip("/")
        service_key = (os.environ.get("SUPABASE_SERVICE_KEY") or "").strip()
        if not supabase_url or not service_key:
            return ""

        headers = {
            "apikey": service_key,
            "Authorization": f"Bearer {service_key}",
        }

        kst = timezone(timedelta(hours=9))
        now_kst = datetime.now(kst)
        today_kst = now_kst.strftime("%Y-%m-%d")
        today_start_utc = (
            now_kst.replace(hour=0, minute=0, second=0, microsecond=0)
            .astimezone(timezone.utc)
            .strftime("%Y-%m-%dT%H:%M:%SZ")
        )
        recent_48h_utc = (now_kst - timedelta(hours=48)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        recent_14d_utc = (now_kst - timedelta(days=14)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        plus_3d = (now_kst + timedelta(days=3)).strftime("%Y-%m-%d")
        plus_14d = (now_kst + timedelta(days=14)).strftime("%Y-%m-%d")

        sections: list[str] = []

        # 1. Today's Top 10 News (fallback to recent 48h if empty)
        news_resp = requests.get(
            f"{supabase_url}/rest/v1/kpop_news_items",
            headers=headers,
            params=[
                ("select", "artist_name,title_i18n,published_at,is_verified,review_status"),
                ("published_at", f"gte.{today_start_utc}"),
                ("order", "is_verified.desc,published_at.desc"),
                ("limit", "10"),
            ],
            timeout=15,
        )
        news_resp.raise_for_status()
        news_rows = news_resp.json() or []
        if not news_rows:
            news_resp = requests.get(
                f"{supabase_url}/rest/v1/kpop_news_items",
                headers=headers,
                params=[
                    ("select", "artist_name,title_i18n,published_at,is_verified,review_status"),
                    ("published_at", f"gte.{recent_48h_utc}"),
                    ("order", "published_at.desc"),
                    ("limit", "10"),
                ],
                timeout=15,
            )
            news_resp.raise_for_status()
            news_rows = news_resp.json() or []

        news_lines: list[str] = []
        for row in news_rows:
            t_i18n = row.get("title_i18n") or {}
            title = (t_i18n.get("ko") or t_i18n.get("en") or "").strip()
            artist = (row.get("artist_name") or "").strip()
            if title:
                prefix = f"[{artist}] " if artist else ""
                news_lines.append(f"- {prefix}{title}")
        if news_lines:
            sections.append("### 오늘 뉴스 Top 10\n" + "\n".join(news_lines))

        # 2. Schedules (today ~ +3 days)
        sched_resp = requests.get(
            f"{supabase_url}/rest/v1/artist_public_activities",
            headers=headers,
            params=[
                ("select", "title,activity_type,local_date,city,venue,artists(name,korean_name)"),
                ("published", "eq.true"),
                ("local_date", f"gte.{today_kst}"),
                ("local_date", f"lte.{plus_3d}"),
                ("order", "local_date.asc"),
                ("limit", "15"),
            ],
            timeout=15,
        )
        sched_resp.raise_for_status()
        sched_rows = sched_resp.json() or []
        sched_lines: list[str] = []
        for row in sched_rows:
            ar = row.get("artists") or {}
            artist = (ar.get("korean_name") or ar.get("name") or "").strip()
            title = (row.get("title") or "").strip()
            local_date = (row.get("local_date") or "").strip()
            loc_parts = [p.strip() for p in (row.get("venue") or "", row.get("city") or "") if p and p.strip()]
            loc_str = f" ({', '.join(loc_parts)})" if loc_parts else ""
            if title:
                artist_part = f"{artist}: " if artist else ""
                sched_lines.append(f"- [{local_date}] {artist_part}{title}{loc_str}")
        if sched_lines:
            sections.append("### 오늘 및 임박 스케줄\n" + "\n".join(sched_lines))

        # 3. Popup opening / closing soon (activities + recent popup news)
        popup_lines: list[str] = []
        pop_act_resp = requests.get(
            f"{supabase_url}/rest/v1/artist_public_activities",
            headers=headers,
            params=[
                ("select", "title,activity_type,local_date,city,venue,artists(name,korean_name)"),
                ("published", "eq.true"),
                ("local_date", f"gte.{today_kst}"),
                ("local_date", f"lte.{plus_14d}"),
                ("or", "(title.ilike.*팝업*,title.ilike.*pop-up*,title.ilike.*popup*,details.ilike.*팝업*,details.ilike.*pop-up*)"),
                ("order", "local_date.asc"),
                ("limit", "10"),
            ],
            timeout=15,
        )
        pop_act_resp.raise_for_status()
        for row in pop_act_resp.json() or []:
            ar = row.get("artists") or {}
            artist = (ar.get("korean_name") or ar.get("name") or "").strip()
            title = (row.get("title") or "").strip()
            local_date = (row.get("local_date") or "").strip()
            if title:
                artist_part = f"{artist}: " if artist else ""
                popup_lines.append(f"- [일정 {local_date}] {artist_part}{title}")

        pop_news_resp = requests.get(
            f"{supabase_url}/rest/v1/kpop_news_items",
            headers=headers,
            params=[
                ("select", "artist_name,title_i18n,published_at"),
                ("published_at", f"gte.{recent_14d_utc}"),
                ("or", "(title_i18n->>ko.ilike.*팝업*,title_i18n->>en.ilike.*pop-up*,title_i18n->>en.ilike.*popup*)"),
                ("order", "published_at.desc"),
                ("limit", "10"),
            ],
            timeout=15,
        )
        pop_news_resp.raise_for_status()
        for row in pop_news_resp.json() or []:
            t_i18n = row.get("title_i18n") or {}
            title = (t_i18n.get("ko") or t_i18n.get("en") or "").strip()
            artist = (row.get("artist_name") or "").strip()
            if title:
                prefix = f"[{artist}] " if artist else ""
                popup_lines.append(f"- [뉴스] {prefix}{title}")

        if popup_lines:
            sections.append("### 팝업 오픈 / 마감 임박\n" + "\n".join(popup_lines))

        return "\n\n".join(sections).strip()
    except Exception:  # noqa: BLE001
        return ""


def suggest_kpop_topics(
    count: int = 5,
    lang: str = "ko",
    exclude_artists: list[str] | None = None,
) -> list[dict]:
    """Use BIASMATE Supabase data first (with Google Search as fallback/auxiliary) to suggest diverse popular-artist K-POP short topics."""
    biasmate_context = _get_biasmate_context()
    client = _get_client()
    today = datetime.now().strftime("%Y-%m-%d")
    lang_norm = "en" if str(lang).lower() == "en" else "ko"
    rot = pick_priority_artists(
        count=max(count + 2, 6),
        biasmate_context=biasmate_context,
        extra_exclude=exclude_artists,
    )
    rec_artists = ", ".join(rot["recommended"])
    avoid_artists = ", ".join(rot["avoid"]) or "없음"

    search_context = ""
    try:
        if lang_norm == "en":
            search_query = (
                f"Today is {today}. Prioritize top popular K-POP acts ({rec_artists}) and avoid repeating ({avoid_artists}). "
                "Search recent global K-POP news, trending idol comebacks, viral fancams, "
                "music show wins, Billboard/Spotify K-POP milestones, and global fandom buzz this week. "
                "Summarize 6 concrete, verified trending K-POP topics in English across distinct artists."
            )
        else:
            search_query = (
                f"Today is {today}. 인기 K-POP 아티스트({rec_artists})를 우선으로 하고 최근 중복 아티스트({avoid_artists})는 피해서, "
                "이번 주 최신 K-POP 컴백, 화제 직캠, 음방 1위, 글로벌 차트 이슈를 검색해 아티스트가 겹치지 않게 6가지 핵심 주제로 요약해 줘."
            )
        search_res = client.interactions.create(
            model="gemini-4-hydrogen",
            input=search_query,
            tools=[{"type": "google_search"}],
        )
        search_context = (search_res.output_text or "").strip()
    except Exception:  # noqa: BLE001
        search_context = ""

    priority_header = (
        "최우선 소스: 아래 BIASMATE 실제 데이터와 최신 검색 결과를 근거로 주제를 골라라. 없는 사실은 지어내지 마라.\n"
        "인기 아티스트 우선 & 멀티 아티스트 로테이션 규칙 (필수):\n"
        f"- 우선 선정 인기 아티스트 풀: {rec_artists}\n"
        f"- 최근 겹치는 아티스트 (이번 배치에서 제외): {avoid_artists}\n"
        f"- 반드시 {count}개 주제 모두 **서로 다른 인기 K-POP 아티스트**로 분산 작성하라 (한 아티스트 2개 이상 중복 금지, 각 item의 `artist` 필드에 정확한 그룹/아티스트명 기입).\n"
    )
    biasmate_block = f"[BIASMATE 실제 사이트 데이터]\n{biasmate_context}\n\n" if biasmate_context else ""

    if lang_norm == "en":
        prompt = (
            priority_header
            + biasmate_block
            + f"You are the global K-POP short-form content director for BIASMATE (biasmate.com).\n"
            f"Today's date: {today}.\n"
            + (f"Auxiliary K-POP context from search:\n{search_context}\n\n" if search_context else "")
            + f"Generate {count} high-retention English YouTube Shorts / Instagram Reels topic ideas featuring {count} DIFFERENT popular K-POP artists "
            "(prioritize active trending Tier-1 groups/soloists, avoid repeating excluded recent artists). "
            "Write `topic`, `category`, `hook`, `summary` all in natural, punchy global K-POP fan English and fill `artist` with the main artist name "
            "(avoid sounding like a blatant ad — focus on trending comebacks, viral stage moments, fandom relatable tips, or chart surprises, "
            "and naturally connect to BIASMATE at the end)."
        )
    else:
        prompt = (
            priority_header
            + biasmate_block
            + f"You are the K-POP short-form content director for BIASMATE (biasmate.com).\n"
            f"Today's date: {today}.\n"
            + (f"Auxiliary K-POP context from search:\n{search_context}\n\n" if search_context else "")
            + f"Generate {count} high-retention Korean YouTube Shorts / Instagram Reels topic ideas featuring {count} DIFFERENT popular K-POP artists "
            "(prioritize top popular K-POP groups first, do not repeat excluded recent artists). "
            "Write `topic`, `category`, `hook`, `summary` in engaging Korean K-POP fan tone and fill `artist` with the featured group/idol name "
            "(avoid sounding like a blatant ad — focus on trending comebacks, viral stage moments, fandom relatable tips, or chart surprises, "
            "and naturally connect to BIASMATE at the end)."
        )

    interaction = client.interactions.create(
        model="gemini-4-hydrogen",
        input=prompt,
        response_format={
            "type": "text",
            "mime_type": "application/json",
            "schema": TopicSuggestionList.model_json_schema(),
        },
    )
    parsed = TopicSuggestionList.model_validate_json(interaction.output_text)
    items: list[dict] = []
    seen_artists: set[str] = set()
    deferred: list[dict] = []
    for t in parsed.topics:
        d = t.model_dump()
        canon = detect_artist(f"{d.get('artist','')} {d.get('topic','')} {d.get('hook','')}") or (d.get("artist") or "").strip()
        if canon:
            d["artist"] = canon
        if canon and canon in seen_artists:
            deferred.append(d)
        else:
            if canon:
                seen_artists.add(canon)
            items.append(d)
    items.extend(deferred)
    return items[:count]


def generate_production_plan(
    topic: str,
    mode: str = "gemini_omni",
    duration_sec: int = 15,
    style_note: str = "",
    lang: str = "ko",
    speech_rate: str = "+20%",
    reference_url: str = "",
) -> dict:
    """Generate a full editable script, news card, Omni prompt, and 3-channel SNS metadata."""
    client = _get_client()
    today = datetime.now().strftime("%Y-%m-%d")
    lang_norm = "en" if str(lang).lower() == "en" else "ko"
    rate_str = (speech_rate or "+20%").strip()
    if rate_str in {"+30%", "+40%"}:
        tempo_instruction = "Very fast-paced, high-energy TikTok/Shorts delivery with rapid-fire snappy banter and zero slow pauses."
    elif rate_str == "+20%":
        tempo_instruction = "Fast-paced, energetic Shorts/Reels tempo with crisp, punchy back-and-forth delivery and tight pauses."
    else:
        tempo_instruction = "Natural, lively conversational K-POP fan pace."

    yt_research_notes = ""
    yt_url = (reference_url or "").strip() or find_youtube_url(topic) or find_youtube_url(style_note)
    if yt_url:
        try:
            yt_data = extract_youtube_research(yt_url)
            yt_research_notes = format_research_context(yt_data)
        except Exception:  # noqa: BLE001
            yt_research_notes = ""

    search_notes = ""
    try:
        search_prompt = (
            f"Search brief accurate K-POP facts for today ({today}) about: {topic}. Reply in 4 concise English bullet points."
            if lang_norm == "en"
            else f"Search brief accurate K-POP facts for today ({today}) about: {topic}. Reply in 4 concise Korean bullet points."
        )
        search_res = client.interactions.create(
            model="gemini-4-hydrogen",
            input=search_prompt,
            tools=[{"type": "google_search"}],
        )
        search_notes = (search_res.output_text or "").strip()
    except Exception:  # noqa: BLE001
        search_notes = ""

    combined_notes = "\n\n".join(part for part in (yt_research_notes, search_notes) if part).strip()

    if lang_norm == "en":
        effective_style = style_note or 'Friendly, witty global K-POP fan banter ("Wait, you did not know? / Everyone uses BIASMATE now" native non-ad vibe)'
        context_block = (
            f"Verified context (prioritize official subtitle/metadata facts verbatim for dates, quotes, and titles; never fabricate):\n{combined_notes}"
            if combined_notes
            else ""
        )
        prompt = f"""You are producing a viral vertical 9:16 English K-POP short for global fans on BIASMATE (biasmate.com), target duration ~{duration_sec} seconds.
Topic: {topic}
Mode: {mode}
Style notes: {effective_style}
{context_block}

Requirements (ALL user-facing strings MUST be in natural global K-POP fan English):
1. hook_top: Ultra-punchy English top hook (<=26 chars, e.g. "WAIT, YOU DIDN'T KNOW?!")
2. hook_sub: Short supporting English line (<=40 chars, e.g. "Where K-POP fans find every fancam")
3. cta_sub: Short English tagline under BIASMATE.COM at finale (<=40 chars, e.g. "Bias news & iconic fancams in one place")
4. news_card:
   - badge: Short uppercase English tag (e.g. "K-POP HOT ISSUE")
   - headline: Crisp English headline for top 65% broadcast card (<=42 chars)
   - points: Exactly 3 concise English bullet points (<=52 chars each) summarizing key facts/hooks
5. dialogue_lines: 4 to 5 snappy spoken English lines alternating `fan_male` and `fan_female` (`expression` = "smile" or "surprised"), conversational friend-to-friend global K-POP fan tone, ending with a comment-bait question about the viewer's bias + natural mention of BIASMATE.
6. omni_prompt: A complete timed prompt for `gemini-omni-1.2-flash` lasting {duration_sec}s:
   - MUST begin with: "CRITICAL VISUAL RULE: Absolutely NO on-screen text, NO subtitles, NO logos, NO letters, NO UI overlays, and NO watermarks anywhere in the video. Use the three uploaded images as character identity references rather than literal starting frames, replacing the green background with rich cinematic 3D environments in consistent semi-3D animation style."
   - Refer explicitly to: female fan from the first reference image (pink knit cardigan, lavender headphones, pink lightstick), male fan from the second reference image (navy-and-cream varsity jacket), and female idol from the third reference image (lavender sequined stage outfit, in-ear monitor).
   - Structure timed blocks summing to {duration_sec}s, embedding the exact short natural English dialogue inside single quotes spoken in clear natural American English over upbeat K-POP synth-pop music ({tempo_instruction}), and leave clean dark bokeh headroom in the top third during the final 3 seconds for overlaid graphics.
7. title & youtube_title: Search-optimized YouTube Shorts title with artist + song/event + search keywords (e.g. "aespa Karina Fancam | Jingle Bell Rock #KPOP #Shorts").
8. youtube_description: Searchable keywords + naturally include https://biasmate.com link for evergreen discovery.
9. instagram_caption: Engaging Reels caption + MUST include the exact phrase "Save this for later" to boost saves (#KPOP #KpopReels #Biasmate).
10. facebook_description: Empty string "" (Facebook paused, keep field).
11. tiktok_caption: Ultra-short 1-line hook + 8-10 rich trending K-POP hashtags (#KPOP #Fancam #aespa #Karina #BIASMATE #FYP #Shorts).
12. x_text: STRICTLY <= 220 chars text-only fan post with ZERO URLs or links (never put biasmate.com or https:// in x_text).
13. x_reply_text: First-reply text with https://biasmate.com link to drop under the X post.
14. threads_caption: Copy x_text word-for-word (no URLs).
15. pinned_comment: Comment-bait question for YouTube/TikTok pinned comment with https://biasmate.com."""
    else:
        prompt = f"""You are producing a viral vertical 9:16 Korean K-POP short for BIASMATE (biasmate.com), target duration ~{duration_sec} seconds.
Topic: {topic}
Mode: {mode}
Style notes: {style_note or 'Friendly, witty K-POP fan banter ("아직도 몰랐어? / 바이어스메이트라는 곳이 있더라" native non-ad vibe)'}
{f"Verified context (공식 자막·메타데이터의 날짜·발언·곡명은 사실 그대로 반영하고 지어내지 마라):{chr(10)}{combined_notes}" if combined_notes else ""}

Requirements:
1. hook_top: Ultra-punchy 1-second TikTok/Shorts scroll-stopper hook (<=14 chars, e.g. "아직도 몰랐어?!")
2. hook_sub: Short supporting Korean line (<=22 chars)
3. cta_sub: Short Korean tagline under BIASMATE.COM at finale (<=20 chars, e.g. "최애 소식 · 레전드 직캠 한곳에")
4. news_card:
   - badge: Short uppercase/Korean tag (e.g. "K-POP HOT ISSUE")
   - headline: Crisp Korean headline for top 65% broadcast card (<=26 chars)
   - points: Exactly 3 concise Korean bullet points (<=28 chars each) summarizing key facts/hooks
5. dialogue_lines: 4 to 5 snappy spoken Korean lines alternating `fan_male` and `fan_female` (`expression` = "smile" or "surprised"), conversational friend-to-friend tone, ending with a comment-bait question about the viewer's bias + natural mention of 바이어스메이트(BIASMATE).
6. omni_prompt: A complete timed English+Korean prompt for `gemini-omni-1.2-flash` lasting {duration_sec}s:
   - MUST begin with: "CRITICAL VISUAL RULE: Absolutely NO on-screen text, NO subtitles, NO logos, NO letters, NO UI overlays, and NO watermarks anywhere in the video. Use the three uploaded images as character identity references rather than literal starting frames, replacing the green background with rich cinematic 3D environments in consistent semi-3D animation style."
   - Refer explicitly to: female fan from the first reference image (pink knit cardigan, lavender headphones, pink lightstick), male fan from the second reference image (navy-and-cream varsity jacket), and female idol from the third reference image (lavender sequined stage outfit, in-ear monitor).
   - Structure timed blocks summing to {duration_sec}s, embedding the exact short natural Korean lines inside single quotes so the characters speak them naturally over upbeat K-POP synth-pop music ({tempo_instruction}), and leave clean dark bokeh headroom in the top third during the final 3 seconds for overlaid graphics.
7. title & youtube_title: 검색 유입용 유튜브 쇼츠 제목 — 반드시 가수명·멤버명·곡/무대 키워드·'직캠'/'쇼츠' 검색어 포함 (예: "에스파 카리나 직캠 | Jingle Bell Rock 산타걸 무대 모음 #쇼츠 #카리나")
8. youtube_description: 검색 키워드 + 자연스러운 안내와 https://biasmate.com 링크 반드시 포함.
9. instagram_caption: 예쁜 첫 화면 릴스 저장 유도를 위해 반드시 `"저장해두고 봐"` 한 줄을 포함하고 관련 태그(#에스파 #카리나 #케이팝 등) 작성.
10. facebook_description: 빈 문자열 `""` 유지 (페이스북 중지 상태, 필드만 보존).
11. tiktok_caption: 아주 짧은 1~2줄 한줄평 + 해시태그 풍부하게 8~10개 이상 (#케이팝 #직캠 #에스파 #카리나 #윈터 #바이어스메이트 #쇼츠 #fyp).
12. x_text: STRICTLY 220자 이내 팬덤 감성 텍스트 전용 글 — **본문에 링크(http, https, biasmate.com) 절대 넣지 말 것.**
13. x_reply_text: X 첫 답글에 달 짧은 안내 + https://biasmate.com 링크 (예: "👉 최신 직캠·일정 모아보기: https://biasmate.com").
14. threads_caption: X 본문(`x_text`)과 동일하게 작성 (링크 없음).
15. pinned_comment: 팬 참여 질문/투표 형태 고정 댓글 + https://biasmate.com."""

    interaction = client.interactions.create(
        model="gemini-4-hydrogen",
        input=prompt,
        response_format={
            "type": "text",
            "mime_type": "application/json",
            "schema": ProductionPlan.model_json_schema(),
        },
    )
    parsed = ProductionPlan.model_validate_json(interaction.output_text)
    out = parsed.model_dump()
    return _enforce_channel_differentiation(out, topic=topic, lang=lang_norm)


def _strip_urls(text: str) -> str:
    cleaned = re.sub(r"https?://\S+", "", text or "", flags=re.IGNORECASE)
    cleaned = re.sub(r"(?:www\.)?biasmate\.com\S*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned.strip(" -·|")


def _enforce_channel_differentiation(
    plan: dict[str, Any],
    topic: str = "",
    lang: str = "ko",
    campaign: str = "",
) -> dict[str, Any]:
    """Post-process generated plan so every platform satisfies its exact differentiation rules."""
    eff_campaign = (campaign or "").strip() or datetime.now().strftime("%Y%m%d")

    yt_title = (plan.get("youtube_title") or plan.get("title") or topic).strip()
    plan["youtube_title"] = yt_title
    plan["title"] = yt_title

    yt_desc = (plan.get("youtube_description") or "").strip()
    if "biasmate.com" not in yt_desc.lower():
        yt_desc = (yt_desc + "\n\n👉 https://biasmate.com").strip()
    plan["youtube_description"] = attach_utm_to_biasmate_links(
        yt_desc,
        source="youtube",
        medium="shorts",
        campaign=eff_campaign,
    )

    ig_cap = (plan.get("instagram_caption") or "").strip()
    save_phrase = "Save this for later" if lang == "en" else "저장해두고 봐"
    if save_phrase not in ig_cap:
        prefix = "📌 Save this for later!\n" if lang == "en" else "📌 저장해두고 봐 💙\n"
        ig_cap = (prefix + ig_cap).strip()
    plan["instagram_caption"] = ig_cap

    x_clean = _strip_urls(plan.get("x_text") or "")
    if not x_clean:
        x_clean = _strip_urls(topic)[:220]
    plan["x_text"] = x_clean[:240]

    x_reply = (plan.get("x_reply_text") or "").strip()
    if not x_reply or "biasmate.com" not in x_reply.lower():
        x_reply = (
            "👉 All fancams & schedules in one place: https://biasmate.com"
            if lang == "en"
            else "👉 최신 직캠·일정 모아보기: https://biasmate.com"
        )
    plan["x_reply_text"] = attach_utm_to_biasmate_links(
        x_reply,
        source="x",
        medium="reply",
        campaign=eff_campaign,
    )

    pinned = (plan.get("pinned_comment") or "").strip()
    if pinned:
        plan["pinned_comment"] = attach_utm_to_biasmate_links(
            pinned,
            source="youtube",
            medium="pinned_comment",
            campaign=eff_campaign,
        )

    # Threads strictly mirrors X main text with zero extra effort
    plan["threads_caption"] = plan["x_text"]
    return plan


def generate_x_text_post(topic: str, slot: str = "0900", lang: str = "ko", campaign: str = "") -> dict[str, Any]:
    """Generate a morning/evening text-only X post (+ Threads mirror + first-reply link)."""
    client = _get_client()
    biasmate_context = _get_biasmate_context()
    lang_norm = "en" if str(lang).lower() == "en" else "ko"
    slot_label = "아침(09:00)" if slot == "0900" else "저녁(19:00)"
    ctx_block = f"\n[BIASMATE 실제 데이터]\n{biasmate_context}\n" if biasmate_context else ""

    if lang_norm == "en":
        prompt = (
            f"Write 1 short text-only X (Twitter) K-POP fan post for the {slot} slot about: {topic}.{ctx_block}\n"
            "Rules:\n"
            "- x_text: <=220 chars, conversational K-POP stan voice (NO video promo, NO links/URLs anywhere in x_text!).\n"
            "- x_reply_text: Short first-reply callout with https://biasmate.com link.\n"
            "- threads_caption: Copy x_text."
        )
    else:
        prompt = (
            f"오늘 {slot_label} X(트위터)에 올릴 텍스트 전용 K-POP 팬덤 글 1건을 작성해 주세요.\n주제: {topic}{ctx_block}\n"
            "규칙:\n"
            "- x_text: 220자 이내 자연스러운 덕질 감성 구어체 (영상 홍보 티 X, **본문에 http/https/biasmate.com 링크 절대 금지**).\n"
            "- x_reply_text: 첫 답글로 달 짧은 링크 안내 (`https://biasmate.com` 포함).\n"
            "- threads_caption: x_text와 동일하게 복사."
        )

    interaction = client.interactions.create(
        model="gemini-4-hydrogen",
        input=prompt,
        response_format={
            "type": "text",
            "mime_type": "application/json",
            "schema": XTextPostPlan.model_json_schema(),
        },
    )
    out = XTextPostPlan.model_validate_json(interaction.output_text).model_dump()
    out["x_text"] = _strip_urls(out.get("x_text") or topic)[:240]
    x_reply = (out.get("x_reply_text") or "").strip()
    if "biasmate.com" not in x_reply.lower():
        x_reply = (
            "👉 Full archive: https://biasmate.com"
            if lang_norm == "en"
            else "👉 최신 직캠·일정 모아보기: https://biasmate.com"
        )
    eff_campaign = (campaign or "").strip() or f"{datetime.now().strftime('%Y%m%d')}_{slot}"
    out["x_reply_text"] = attach_utm_to_biasmate_links(
        x_reply,
        source="x",
        medium="reply",
        campaign=eff_campaign,
    )
    out["threads_caption"] = out["x_text"]
    out["topic"] = out.get("topic") or topic
    return out


X_ALERT_TYPES = ("broadcast_1h", "birthday_00", "comeback_dday", "ticket_open")


def _build_x_alert_fallback(
    alert_type: str,
    artist: str,
    event_title: str,
    event_time: str = "",
    lang: str = "ko",
) -> tuple[str, str]:
    """Deterministic template fallback for X real-time alert posts."""
    time_bit = f" ({event_time.strip()})" if event_time.strip() else ""
    if lang == "en":
        templates = {
            "broadcast_1h": (
                f"⏰ 1 HOUR LEFT! {artist} — {event_title}{time_bit} starts soon. Ready to watch live? Drop your bias hype below!",
                f"👉 {artist} full schedule & live alerts: https://biasmate.com",
            ),
            "birthday_00": (
                f"🎂 Happy Birthday {artist}! Midnight KST celebration for {event_title}{time_bit} — drop your favorite stage or birthday wish!",
                f"👉 Celebrate {artist}'s profile & iconic stages: https://biasmate.com",
            ),
            "comeback_dday": (
                f"🔥 IT'S D-DAY! {artist} — {event_title}{time_bit} drops today! Which track or stage are you waiting for most?",
                f"👉 {artist} comeback schedule & stages: https://biasmate.com",
            ),
            "ticket_open": (
                f"🎟️ TICKET OPEN ALERT! {artist} — {event_title}{time_bit} opens soon. Wishing every fan good luck securing seats!",
                f"👉 {artist} tour & ticket schedule: https://biasmate.com",
            ),
        }
    else:
        templates = {
            "broadcast_1h": (
                f"⏰ 방송 1시간 전! {artist} — {event_title}{time_bit} 곧 시작합니다. 본방사수 준비되셨나요?",
                f"👉 {artist} 전체 일정·알림 한눈에 보기: https://biasmate.com",
            ),
            "birthday_00": (
                f"🎂 00:00 KST! {artist} 생일 축하합니다! {event_title}{time_bit} 기념, 여러분의 최애 레전드 무대는?",
                f"👉 {artist} 프로필·레전드 무대 아카이브: https://biasmate.com",
            ),
            "comeback_dday": (
                f"🔥 드디어 D-DAY! {artist} — {event_title}{time_bit} 오늘 공개! 가장 기대되는 포인트는?",
                f"👉 {artist} 컴백 일정·직캠 모아보기: https://biasmate.com",
            ),
            "ticket_open": (
                f"🎟️ 티켓팅 알림! {artist} — {event_title}{time_bit} 예매 곧 오픈! 모든 팬분들 포도알 성공 기원합니다!",
                f"👉 {artist} 공연·티켓 일정 모아보기: https://biasmate.com",
            ),
        }
    return templates[alert_type]


def generate_x_alert_post(
    alert_type: str,
    artist: str,
    event_title: str,
    event_time: str = "",
    lang: str = "ko",
    campaign: str = "",
    use_ai: bool = True,
) -> dict[str, Any]:
    """Generate a real-time X alert post (+ Threads mirror + UTM-tagged first reply)."""
    norm_type = (alert_type or "").strip().lower()
    if norm_type not in X_ALERT_TYPES:
        raise ValueError(f"Unsupported alert_type: {alert_type!r}. Must be one of {X_ALERT_TYPES}")

    clean_artist = (artist or "").strip()
    clean_title = (event_title or "").strip()
    if not clean_artist or not clean_title:
        raise ValueError("artist and event_title are required")

    clean_time = (event_time or "").strip()
    lang_norm = "en" if str(lang).lower() == "en" else "ko"
    fb_x_text, fb_x_reply = _build_x_alert_fallback(
        norm_type, clean_artist, clean_title, clean_time, lang=lang_norm
    )

    x_text = fb_x_text
    x_reply = fb_x_reply
    topic_label = f"[{norm_type}] {clean_artist} - {clean_title}"

    if use_ai:
        try:
            client = _get_client()
            time_note = f" ({clean_time})" if clean_time else ""
            if lang_norm == "en":
                prompt = (
                    f"Write a real-time K-POP X (Twitter) alert post.\n"
                    f"Alert type: {norm_type}\nArtist: {clean_artist}\nEvent: {clean_title}{time_note}\n"
                    "Rules:\n"
                    "- x_text: <=220 chars, urgent friendly K-POP fan-alert tone with 1-2 relevant hashtags, ZERO URLs or links.\n"
                    "- x_reply_text: Short first-reply callout including https://biasmate.com.\n"
                    "- threads_caption: Exact copy of x_text."
                )
            else:
                prompt = (
                    f"실시간 K-POP X(트위터) 알림 글을 작성하세요.\n"
                    f"알림 유형: {norm_type}\n아티스트: {clean_artist}\n일정: {clean_title}{time_note}\n"
                    "규칙:\n"
                    "- x_text: 220자 이내 팬덤 실시간 알림 톤(해시태그 1~2개 포함, http/https/biasmate.com 링크 절대 금지).\n"
                    "- x_reply_text: 첫 답글로 달 짧은 링크 안내 (`https://biasmate.com` 포함).\n"
                    "- threads_caption: x_text와 동일하게 복사."
                )
            interaction = client.interactions.create(
                model="gemini-4-hydrogen",
                input=prompt,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": XTextPostPlan.model_json_schema(),
                },
            )
            parsed = XTextPostPlan.model_validate_json(interaction.output_text).model_dump()
            x_text = parsed.get("x_text") or fb_x_text
            x_reply = parsed.get("x_reply_text") or fb_x_reply
            topic_label = parsed.get("topic") or topic_label
        except Exception:  # noqa: BLE001
            x_text = fb_x_text
            x_reply = fb_x_reply

    x_text = _strip_urls(x_text)[:240] or _strip_urls(fb_x_text)[:240]
    if "biasmate.com" not in x_reply.lower():
        x_reply = fb_x_reply

    artist_slug = sanitize_utm_value(clean_artist, "kpop")
    eff_campaign = (campaign or "").strip() or f"{datetime.now().strftime('%Y%m%d')}_{artist_slug}"
    x_reply_tagged = attach_utm_to_biasmate_links(
        x_reply,
        source="x",
        medium="alert",
        campaign=eff_campaign,
        content=norm_type,
    )

    return {
        "alert_type": norm_type,
        "artist": clean_artist,
        "event_title": clean_title,
        "event_time": clean_time,
        "lang": lang_norm,
        "topic": topic_label,
        "x_text": x_text,
        "x_reply_text": x_reply_tagged,
        "threads_caption": x_text,
    }
