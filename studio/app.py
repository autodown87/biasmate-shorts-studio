"""FastAPI backend for BIASMATE Shorts Studio."""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from studio.ai_planner import (
    OMNI_PRESETS,
    generate_production_plan,
    generate_x_alert_post,
    suggest_kpop_topics,
)
from studio.auto_queue import (
    approve_queue_item,
    get_approval_state,
    list_pending_queue_items,
    reject_queue_item,
)
from studio.fancam_finder import discover_fancam_candidates, download_fancam_clip
from studio.job_manager import JobManager
from studio.promo_loader import load_promo_ideas
from studio.tiktok_api import build_authorize_url, exchange_code_for_token, get_tiktok_api_status, upload_video_to_tiktok
from studio.yt_research import extract_youtube_research

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"
OUTPUT_DIR = PROJECT_ROOT / "output"
FANCAMS_DIR = PROJECT_ROOT / "fancams"
CHARACTERS_DIR = PROJECT_ROOT / "characters"

STATIC_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
FANCAMS_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="BIASMATE Shorts Studio", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

manager = JobManager()

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/media/output", StaticFiles(directory=str(OUTPUT_DIR)), name="media_output")
app.mount("/media/fancams", StaticFiles(directory=str(FANCAMS_DIR)), name="media_fancams")
app.mount("/media/characters", StaticFiles(directory=str(CHARACTERS_DIR)), name="media_characters")


class TopicSuggestReq(BaseModel):
    count: int = 5
    lang: str = "ko"


class PlanReq(BaseModel):
    topic: str
    mode: str = "gemini_omni"
    preset: str = "standard"
    style_note: str = ""
    lang: str = "ko"
    speech_rate: str = "+20%"
    reference_url: str = ""


class YouTubeResearchReq(BaseModel):
    url_or_query: str
    max_sub_chars: int = 2500


class FancamDiscoverReq(BaseModel):
    artist: str = ""
    kind: str = "all"
    limit: int = 6


class FancamImportReq(BaseModel):
    url: str
    artist: str = ""
    title: str = ""


class ReoverlayReq(BaseModel):
    hook_top: str
    hook_sub: str
    cta_sub: str
    transcript_segments: list[dict[str, Any]] | None = None
    meta: dict[str, Any] | None = None
    lang: str | None = None


class PublishReq(BaseModel):
    meta: dict[str, Any] | None = None


class AnalyticsRefreshReq(BaseModel):
    job_id: str | None = None
    force: bool = True


class ChannelsUpdateReq(BaseModel):
    youtube_url: str = ""
    tiktok_views: int | None = None
    instagram_url: str = ""
    instagram_views: int | None = None
    facebook_url: str = ""
    facebook_views: int | None = None


class ApproveQueueReq(BaseModel):
    publish_now: bool = True


class TikTokExchangeReq(BaseModel):
    code_or_url: str


class TikTokUploadReq(BaseModel):
    video_path: str
    caption: str = ""
    mode: str = ""


class XAlertReq(BaseModel):
    alert_type: str = "broadcast_1h"
    artist: str
    event_title: str
    event_time: str = ""
    lang: str = "ko"
    use_ai: bool = True


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/status")
def api_status() -> dict[str, Any]:
    return {
        **manager.get_system_status(),
        "presets": list(OMNI_PRESETS.values()),
    }


@app.get("/api/promo-ideas")
def api_promo_ideas(date: str | None = None, limit: int = 10) -> dict[str, Any]:
    return load_promo_ideas(date=date, limit=max(1, min(30, limit)))


@app.get("/api/queue/pending")
def api_queue_pending() -> dict[str, Any]:
    return {
        "approval": get_approval_state(),
        "items": list_pending_queue_items(),
    }


@app.post("/api/queue/{slot_stem}/approve")
def api_queue_approve(slot_stem: str, req: ApproveQueueReq) -> dict[str, Any]:
    try:
        out = approve_queue_item(slot_stem, publish_now=req.publish_now)
        manager.sync_published_queue()
        return out
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/queue/{slot_stem}/reject")
def api_queue_reject(slot_stem: str) -> dict[str, Any]:
    try:
        return reject_queue_item(slot_stem)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/topics/suggest")
def api_suggest_topics(req: TopicSuggestReq) -> dict[str, Any]:
    try:
        topics = suggest_kpop_topics(count=max(3, min(8, req.count)), lang=req.lang)
        return {"topics": topics}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/plan")
def api_plan(req: PlanReq) -> dict[str, Any]:
    if not req.topic.strip():
        raise HTTPException(status_code=400, detail="주제를 입력해 주세요.")
    preset_info = OMNI_PRESETS.get(req.preset, OMNI_PRESETS["standard"])
    dur = preset_info["duration_sec"] if req.mode == "gemini_omni" else 20
    try:
        plan = generate_production_plan(
            topic=req.topic.strip(),
            mode=req.mode,
            duration_sec=dur,
            style_note=req.style_note,
            lang=req.lang,
            speech_rate=req.speech_rate,
            reference_url=req.reference_url,
        )
        return {"plan": plan}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/research/youtube")
def api_research_youtube(req: YouTubeResearchReq) -> dict[str, Any]:
    if not req.url_or_query.strip():
        raise HTTPException(status_code=400, detail="YouTube URL 또는 검색어를 입력해 주세요.")
    try:
        max_chars = max(300, min(6000, int(req.max_sub_chars or 2500)))
        return extract_youtube_research(req.url_or_query.strip(), max_sub_chars=max_chars)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/fancams/discover")
def api_discover_fancams(req: FancamDiscoverReq) -> dict[str, Any]:
    try:
        return discover_fancam_candidates(
            artist=req.artist,
            kind=req.kind,
            limit=max(1, min(12, int(req.limit or 6))),
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/fancams/import")
def api_import_fancam(req: FancamImportReq) -> dict[str, Any]:
    if not req.url.strip():
        raise HTTPException(status_code=400, detail="가져올 YouTube URL이 필요합니다.")
    try:
        dl = download_fancam_clip(req.url.strip(), artist=req.artist)
        research: dict[str, Any] = {}
        try:
            research = extract_youtube_research(req.url.strip(), max_sub_chars=2000)
        except Exception:  # noqa: BLE001
            research = {}
        return {**dl, "title": req.title or research.get("title") or "", "research": research}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/fancams/upload")
async def api_upload_fancam(file: UploadFile = File(...)) -> dict[str, Any]:
    raw_name = Path(file.filename or "fancam.mp4").name
    ext = Path(raw_name).suffix.lower()
    if ext not in {".mp4", ".mov", ".mkv", ".webm"}:
        raise HTTPException(status_code=400, detail="MP4, MOV, MKV, WEBM 영상만 업로드할 수 있습니다.")
    safe_stem = re.sub(r"[^a-zA-Z0-9_\-]+", "_", Path(raw_name).stem).strip("_") or "fancam"
    dst = FANCAMS_DIR / f"{safe_stem}{ext}"
    with open(dst, "wb") as out:
        shutil.copyfileobj(file.file, out)
    return {"name": dst.name, "size_mb": round(dst.stat().st_size / (1024 * 1024), 2)}


@app.get("/api/jobs")
def api_list_jobs() -> dict[str, Any]:
    return {"jobs": manager.list_jobs()}


@app.get("/api/jobs/{job_id}")
def api_get_job(job_id: str) -> dict[str, Any]:
    job = manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"job": job}


@app.post("/api/jobs/render")
def api_render_job(payload: dict[str, Any]) -> dict[str, Any]:
    job = manager.create_and_start_job(payload)
    return {"job": job}


@app.post("/api/jobs/{job_id}/reoverlay")
def api_reoverlay_job(job_id: str, req: ReoverlayReq) -> dict[str, Any]:
    try:
        job = manager.reoverlay_job(
            job_id=job_id,
            hook_top=req.hook_top,
            hook_sub=req.hook_sub,
            cta_sub=req.cta_sub,
            transcript_segments=req.transcript_segments,
            meta_updates=req.meta,
            lang=req.lang,
        )
        return {"job": job}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/jobs/{job_id}/publish")
def api_publish_job(job_id: str, req: PublishReq) -> dict[str, Any]:
    try:
        result = manager.publish_job(job_id, req.meta)
        return result
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/analytics/summary")
def api_analytics_summary() -> dict[str, Any]:
    return manager.get_analytics_summary()


@app.get("/api/analytics/history")
def api_analytics_history(days: int = 30) -> dict[str, Any]:
    return {"days": manager.get_analytics_history(days=max(1, min(90, days)))}


@app.post("/api/analytics/refresh")
def api_analytics_refresh(req: AnalyticsRefreshReq) -> dict[str, Any]:
    try:
        return manager.refresh_analytics(req.job_id, force=req.force)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/jobs/{job_id}/channels")
def api_update_job_channels(job_id: str, req: ChannelsUpdateReq) -> dict[str, Any]:
    try:
        return manager.update_job_channels(job_id, req.model_dump())
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/tiktok/status")
def api_tiktok_status() -> dict[str, Any]:
    return get_tiktok_api_status()


@app.get("/api/tiktok/auth-url")
def api_tiktok_auth_url() -> dict[str, Any]:
    try:
        st = get_tiktok_api_status()
        return {"url": build_authorize_url(), "redirect_uri": st.get("redirect_uri", "")}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/tiktok/callback")
def api_tiktok_callback(code: str = "", error: str = "", error_description: str = ""):
    if error:
        msg = error_description or error
        return HTMLResponse(f"<h3>TikTok OAuth Error</h3><p>{msg}</p>", status_code=400)
    if not code:
        return HTMLResponse("<h3>TikTok OAuth</h3><p>Missing authorization code.</p>", status_code=400)
    try:
        exchange_code_for_token(code)
        return RedirectResponse(url="/?tiktok=connected", status_code=302)
    except Exception as exc:  # noqa: BLE001
        return HTMLResponse(f"<h3>TikTok Token Error</h3><p>{exc}</p>", status_code=400)


@app.post("/api/tiktok/exchange")
def api_tiktok_exchange(req: TikTokExchangeReq) -> dict[str, Any]:
    try:
        return exchange_code_for_token(req.code_or_url)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/tiktok/upload")
def api_tiktok_upload(req: TikTokUploadReq) -> dict[str, Any]:
    vp = Path(req.video_path)
    if not vp.is_absolute():
        vp = PROJECT_ROOT / vp
    try:
        return upload_video_to_tiktok(vp, caption=req.caption, mode=req.mode)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/x/alert")
def api_x_alert(req: XAlertReq) -> dict[str, Any]:
    try:
        post = generate_x_alert_post(
            alert_type=req.alert_type,
            artist=req.artist,
            event_title=req.event_title,
            event_time=req.event_time,
            lang=req.lang,
            use_ai=req.use_ai,
        )
        return {"post": post}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc
