"""FastAPI backend for BIASMATE Shorts Studio."""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from studio.ai_planner import OMNI_PRESETS, generate_production_plan, suggest_kpop_topics
from studio.job_manager import JobManager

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


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/status")
def api_status() -> dict[str, Any]:
    return {
        **manager.get_system_status(),
        "presets": list(OMNI_PRESETS.values()),
    }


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
        )
        return {"plan": plan}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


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
