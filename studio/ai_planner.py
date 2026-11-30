"""Gemini 4 Hydrogen planner for K-POP trend discovery and dual-mode short production scripts."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from google import genai
from pydantic import BaseModel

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
    youtube_description: str
    instagram_caption: str
    facebook_description: str
    threads_caption: str
    tiktok_caption: str
    x_text: str
    pinned_comment: str


def _get_client() -> genai.Client:
    load_dotenv(PROJECT_ROOT / ".env", override=True)
    if not os.environ.get("GEMINI_API_KEY"):
        raise RuntimeError("GEMINI_API_KEY is not configured in .env")
    return genai.Client()


def suggest_kpop_topics(count: int = 5, lang: str = "ko") -> list[dict]:
    """Use Gemini 4 Hydrogen (with Google Search grounding when supported) to suggest fresh K-POP short topics."""
    client = _get_client()
    today = datetime.now().strftime("%Y-%m-%d")
    lang_norm = "en" if str(lang).lower() == "en" else "ko"

    search_context = ""
    try:
        if lang_norm == "en":
            search_query = (
                f"Today is {today}. Search recent global K-POP news, trending idol comebacks, viral fancams, "
                "music show wins, Billboard/Spotify K-POP milestones, and global fandom buzz this week. "
                "Summarize 6 concrete, verified trending K-POP topics in English."
            )
        else:
            search_query = (
                f"Today is {today}. Search recent Korean K-POP news, trending idol comebacks, viral fancams, "
                "music show wins, and fandom buzz this week. Summarize 6 concrete, verified trending K-POP topics in Korean."
            )
        search_res = client.interactions.create(
            model="gemini-4-hydrogen",
            input=search_query,
            tools=[{"type": "google_search"}],
        )
        search_context = (search_res.output_text or "").strip()
    except Exception:  # noqa: BLE001
        search_context = ""

    if lang_norm == "en":
        prompt = (
            f"You are the global K-POP short-form content director for BIASMATE (biasmate.com).\n"
            f"Today's date: {today}.\n"
            + (f"Recent K-POP context from search:\n{search_context}\n\n" if search_context else "")
            + f"Generate {count} high-retention English YouTube Shorts / Instagram Reels topic ideas that global K-POP fans will stop scrolling for. "
            "Write `topic`, `category`, `hook`, and `summary` all in natural, punchy global K-POP fan English "
            "(avoid sounding like a blatant ad — focus on trending comebacks, viral stage moments, fandom relatable tips, or chart surprises, "
            "and naturally connect to BIASMATE at the end)."
        )
    else:
        prompt = (
            f"You are the K-POP short-form content director for BIASMATE (biasmate.com).\n"
            f"Today's date: {today}.\n"
            + (f"Recent K-POP context from search:\n{search_context}\n\n" if search_context else "")
            + f"Generate {count} high-retention Korean YouTube Shorts / Instagram Reels topic ideas that K-POP fans will stop scrolling for "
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
    return [t.model_dump() for t in parsed.topics]


def generate_production_plan(
    topic: str,
    mode: str = "gemini_omni",
    duration_sec: int = 15,
    style_note: str = "",
    lang: str = "ko",
    speech_rate: str = "+20%",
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

    if lang_norm == "en":
        effective_style = style_note or 'Friendly, witty global K-POP fan banter ("Wait, you did not know? / Everyone uses BIASMATE now" native non-ad vibe)'
        context_block = f"Verified context:\n{search_notes}" if search_notes else ""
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
7. title: Catchy English YouTube Shorts title with 2-3 hashtags (#KPOP #Shorts #BIASMATE)
8. youtube_description, instagram_caption, facebook_description, pinned_comment: Ready-to-publish global English copy mentioning https://biasmate.com, hashtags (#KPOP #Biasmate #KpopShorts #KpopReels), and encouraging comments about the viewer's bias.
9. threads_caption: Conversational English Threads post with 1-2 tags and https://biasmate.com.
10. tiktok_caption: Engaging English TikTok caption with K-POP hashtags (#KPOP #BIASMATE #Fancam #FYP) and https://biasmate.com.
11. x_text: Punchy English X (Twitter) post STRICTLY <= 240 characters including 2-3 K-POP hashtags and https://biasmate.com."""
    else:
        prompt = f"""You are producing a viral vertical 9:16 Korean K-POP short for BIASMATE (biasmate.com), target duration ~{duration_sec} seconds.
Topic: {topic}
Mode: {mode}
Style notes: {style_note or 'Friendly, witty K-POP fan banter ("아직도 몰랐어? / 바이어스메이트라는 곳이 있더라" native non-ad vibe)'}
{f"Verified context:{chr(10)}{search_notes}" if search_notes else ""}

Requirements:
1. hook_top: Ultra-punchy Korean top hook (<=14 chars, e.g. "아직도 몰랐어?!")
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
7. title: Catchy YouTube Shorts title with 1-2 hashtags (#쇼츠 #kpop)
8. youtube_description, instagram_caption, facebook_description, pinned_comment: Ready-to-publish Korean copy mentioning https://biasmate.com and encouraging comments.
9. threads_caption: Conversational Korean Threads post with 1-2 tags and https://biasmate.com.
10. tiktok_caption: Engaging Korean TikTok caption with K-POP hashtags (#케이팝 #직캠 #바이어스메이트 #쇼츠) and https://biasmate.com.
11. x_text: Punchy Korean X (Twitter) post STRICTLY <= 240 characters including 2-3 K-POP hashtags and https://biasmate.com."""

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
    return parsed.model_dump()
