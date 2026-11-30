"""Background job runner and persistent job store for BIASMATE Shorts Studio."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

from studio.analytics import (
    META_AUTO_MAX_JOBS,
    build_summary,
    compute_meta_cache_minutes,
    extract_youtube_id,
    get_daily_history,
    load_history,
    record_daily_snapshot,
    refresh_job_analytics,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STUDIO_DATA_DIR = PROJECT_ROOT / "studio" / "data"
JOBS_FILE = STUDIO_DATA_DIR / "jobs.json"
ANALYTICS_HISTORY_FILE = STUDIO_DATA_DIR / "analytics_history.json"
OUTPUT_DIR = PROJECT_ROOT / "output"
AUDIO_DIR = PROJECT_ROOT / "audio"
FANCAMS_DIR = PROJECT_ROOT / "fancams"
CHARACTERS_DIR = PROJECT_ROOT / "characters"
MOTIONS_DIR = CHARACTERS_DIR / "motions"
SADTALKER_PY = PROJECT_ROOT / ".venv-lipsync" / "Scripts" / "python.exe"
SADTALKER_INF = PROJECT_ROOT / "tools" / "SadTalker" / "inference.py"
COMFYUI_DIR = Path(os.environ.get("COMFYUI_DIR", r"E:\ComfyUI"))
COMFYUI_WAN_MODEL = (
    COMFYUI_DIR / "models" / "diffusion_models" / "Wan2_2-Animate-14B_fp8_scaled_e4m3fn_KJ_v2.safetensors"
)
COMFYUI_DEFAULT_URL = os.environ.get("COMFYUI_URL", "http://127.0.0.1:18188")

DEFAULT_VOICES_BY_LANG = {
    "ko": {
        "fan_male": "ko-KR-InJoonNeural",
        "fan_female": "ko-KR-SunHiNeural",
        "idol_male": "ko-KR-InJoonNeural",
        "idol_female": "ko-KR-SunHiNeural",
    },
    "en": {
        "fan_male": "en-US-AndrewNeural",
        "fan_female": "en-US-AvaNeural",
        "idol_male": "en-US-AndrewNeural",
        "idol_female": "en-US-AvaNeural",
    },
}
DEFAULT_VOICES = DEFAULT_VOICES_BY_LANG["ko"]

DEFAULT_COPY_BY_LANG = {
    "ko": {
        "hook_top": "아직도 몰랐어?!",
        "hook_sub": "K-POP 팬들 요즘 다 여기서 본대",
        "cta_sub": "최애 소식 · 레전드 직캠 한곳에",
    },
    "en": {
        "hook_top": "WAIT, YOU DIDN'T KNOW?!",
        "hook_sub": "Where K-POP fans find every fancam",
        "cta_sub": "Bias news & iconic fancams in one place",
    },
}

PAUSE_BY_RATE = {
    "+0%": 0.20,
    "+20%": 0.08,
    "+30%": 0.05,
    "+40%": 0.03,
}


class JobManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=1)
        STUDIO_DATA_DIR.mkdir(parents=True, exist_ok=True)
        self._jobs: dict[str, dict[str, Any]] = {}
        self._load()
        self._seed_existing_outputs()
        self._sync_known_channels()
        load_history(ANALYTICS_HISTORY_FILE)
        self._start_daily_analytics_scheduler()

    def _start_daily_analytics_scheduler(self) -> None:
        """Record 00:00~23:59 analytics snapshots every 30m and around midnight."""
        def _loop() -> None:
            last_slot = ""
            while True:
                time.sleep(20)
                now = datetime.now()
                hhmm = now.strftime("%H:%M")
                should_run = (now.minute in (0, 30)) or (hhmm in ("23:58", "00:01"))
                slot_key = now.strftime("%Y-%m-%d %H:%M")
                if should_run and slot_key != last_slot:
                    last_slot = slot_key
                    try:
                        self.refresh_analytics(None, force=False)
                    except Exception:  # noqa: BLE001
                        pass

        t = threading.Thread(target=_loop, name="analytics-daily-scheduler", daemon=True)
        t.start()

    def _sync_known_channels(self) -> None:
        """Backfill known published links/IDs and Buffer post records into jobs.json safely."""
        changed = False
        known_by_job = {
            "sns_01_biasmate_first": {
                "youtube": {"id": "JfsLzKCOpvE", "url": "https://www.youtube.com/shorts/JfsLzKCOpvE", "status": "live"},
                "instagram": {
                    "id": "17928169446449845",
                    "url": "https://www.instagram.com/biasmate.official/reels/",
                    "status": "published",
                },
                "facebook": {
                    "id": "4714703702181554",
                    "url": "https://www.facebook.com/4714703702181554",
                    "status": "published",
                },
            },
            "short_20261128_205858_f04d": {
                "youtube": {"id": "VSvbe6PZ_3w", "url": "https://www.youtube.com/shorts/VSvbe6PZ_3w", "status": "live"},
                "instagram": {
                    "id": "18096101645663370",
                    "url": "https://www.instagram.com/biasmate.official/reels/",
                    "status": "published",
                },
                "facebook": {
                    "id": "1719917119481392",
                    "url": "https://www.facebook.com/1719917119481392",
                    "status": "published",
                },
            },
        }
        for job_id, defaults in known_by_job.items():
            job_obj = self._jobs.get(job_id)
            if not job_obj:
                continue
            chs = job_obj.setdefault("channels", {})
            for svc, val in defaults.items():
                if svc not in chs:
                    chs[svc] = dict(val)
                    changed = True
                else:
                    cur = chs[svc]
                    for k, v in val.items():
                        if not cur.get(k):
                            cur[k] = v
                            changed = True

        for job_id, job in self._jobs.items():
            meta_file = OUTPUT_DIR / f"{job_id}.meta.json"
            if not meta_file.exists():
                continue
            try:
                disk_meta = json.loads(meta_file.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            bp_list = disk_meta.get("buffer_posts")
            if isinstance(bp_list, list) and bp_list:
                meta = job.setdefault("meta", {})
                if meta.get("buffer_posts") != bp_list:
                    meta["buffer_posts"] = bp_list
                    changed = True
                chs = job.setdefault("channels", {})
                for bp in bp_list:
                    svc = bp.get("service")
                    if svc and svc not in chs:
                        chs[svc] = {
                            "post_id": bp.get("post_id", ""),
                            "channel_name": bp.get("channel_name", ""),
                            "url": bp.get("external_link", ""),
                            "status": bp.get("status", ""),
                        }
                        changed = True

        if changed:
            self._save()

    def _load(self) -> None:
        if JOBS_FILE.exists():
            try:
                raw = json.loads(JOBS_FILE.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    for item in raw:
                        if item.get("id"):
                            self._jobs[item["id"]] = item
            except Exception:  # noqa: BLE001
                self._jobs = {}

    def _save(self) -> None:
        ordered = sorted(self._jobs.values(), key=lambda x: x.get("created_at", ""), reverse=True)
        JOBS_FILE.write_text(json.dumps(ordered, ensure_ascii=False, indent=2), encoding="utf-8")

    def _seed_existing_outputs(self) -> None:
        seeds = [
            {
                "id": "test_4_comfy_wan_animate",
                "topic": "로컬 RTX 3090 Wan2.2 모션 전송 숏폼 (0원 테스트)",
                "mode": "comfy_animate",
                "estimated_krw": 0,
                "created_at": "2026-11-30 22:17:00",
                "output_file": "test_4_comfy_wan_animate.mp4",
                "raw_file": "test_4_comfy_wan_animate_raw.mp4",
                "transcript_file": "audio/test_4_comfy_wan_animate/transcript.json",
                "wav_file": "audio/test_4_comfy_wan_animate/raw.wav",
                "hook_top": "로컬 AI 0원 숏폼!",
                "hook_sub": "RTX 3090 Wan2.2 모션 전송",
                "cta_sub": "최애 소식 · 레전드 직캠 한곳에",
            },
            {
                "id": "sns_01_biasmate_first",
                "topic": "아직도 최애 직캠 따로 찾아봐? (첫 SNS 업로드작)",
                "mode": "gemini_omni",
                "preset": "pro",
                "estimated_krw": 2200,
                "output_file": "sns_01_biasmate_first.mp4",
                "raw_file": "sns_01_raw_1080p.mp4",
                "transcript_file": "audio/sns_01/transcript.json",
                "wav_file": "audio/sns_01/raw_audio.wav",
                "hook_top": "아직도 몰랐어?!",
                "hook_sub": "K-POP 팬들 요즘 다 여기서 본대",
                "cta_sub": "최애 소식 · 레전드 직캠 한곳에",
                "published_at": "2026-11-27 09:49",
            },
            {
                "id": "test_2_omni_hybrid_short",
                "topic": "BIASMATE K-POP 뉴스 (Omni 모션 루프 테스트)",
                "mode": "local",
                "lipsync": "motion",
                "estimated_krw": 0,
                "output_file": "test_2_omni_hybrid_short.mp4",
            },
            {
                "id": "test_1_local_lipsync_short",
                "topic": "BIASMATE K-POP 뉴스 (RTX 3090 립싱크 테스트)",
                "mode": "local",
                "lipsync": "sadtalker",
                "estimated_krw": 0,
                "output_file": "test_1_local_lipsync_short.mp4",
            },
            {
                "id": "test_3_omni_full_ad",
                "topic": "K-POP 아티스트 스포트라이트 (Omni 초기 광고 테스트)",
                "mode": "gemini_omni",
                "preset": "pro",
                "estimated_krw": 1450,
                "output_file": "test_3_omni_full_ad.mp4",
            },
        ]
        changed = False
        for s in seeds:
            if s["id"] in self._jobs:
                continue
            out_path = OUTPUT_DIR / s["output_file"]
            if not out_path.exists():
                continue
            meta = {}
            meta_path = OUTPUT_DIR / f"{s['id']}.meta.json"
            if meta_path.exists():
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                except Exception:  # noqa: BLE001
                    meta = {}
            segments = []
            tr_rel = s.get("transcript_file")
            if tr_rel and (PROJECT_ROOT / tr_rel).exists():
                try:
                    segments = json.loads((PROJECT_ROOT / tr_rel).read_text(encoding="utf-8")).get("segments", [])
                except Exception:  # noqa: BLE001
                    segments = []

            self._jobs[s["id"]] = {
                "id": s["id"],
                "topic": s["topic"],
                "lang": "ko",
                "mode": s["mode"],
                "preset": s.get("preset", ""),
                "lipsync": s.get("lipsync", ""),
                "estimated_krw": s["estimated_krw"],
                "status": "done",
                "stage": "completed",
                "progress": 100,
                "created_at": s.get("created_at", "2026-11-27 09:50:00"),
                "output_url": f"/media/output/{s['output_file']}",
                "output_file": f"output/{s['output_file']}",
                "raw_file": f"output/{s['raw_file']}" if s.get("raw_file") else "",
                "transcript_file": tr_rel or "",
                "wav_file": s.get("wav_file", ""),
                "hook_top": s.get("hook_top", ""),
                "hook_sub": s.get("hook_sub", ""),
                "cta_sub": s.get("cta_sub", ""),
                "transcript_segments": segments,
                "meta": meta or {
                    "video": f"output/{s['output_file']}",
                    "title": s["topic"],
                    "youtube_description": f"{s['topic']}\n\nhttps://biasmate.com #BIASMATE #KPOP #Shorts",
                    "instagram_caption": f"{s['topic']}\n\n👉 BIASMATE.COM\n#BIASMATE #케이팝 #KPOP",
                    "facebook_description": f"{s['topic']}\n\nhttps://biasmate.com",
                    "threads_caption": f"{s['topic']} 💜 BIASMATE.COM #KPOP #BIASMATE",
                    "tiktok_caption": f"{s['topic']} 💜 #케이팝 #직캠 #바이어스메이트 #KPOP",
                    "x_text": f"{s['topic']}\n👉 https://biasmate.com #KPOP #BIASMATE"[:240],
                    "pinned_comment": "지금 최애 이름 댓글로 남겨주세요! 💜👇 https://biasmate.com",
                },
                "published_at": s.get("published_at", ""),
                "logs": ["[IMPORTED] 기존 제작 파일 불러옴"],
                "error": "",
            }
            changed = True
        if changed:
            self._save()

    def get_system_status(self) -> dict[str, Any]:
        load_dotenv(PROJECT_ROOT / ".env", override=True)
        fancams = []
        for ext in ("*.mp4", "*.mov", "*.mkv", "*.webm"):
            for p in sorted(FANCAMS_DIR.glob(ext)):
                fancams.append({"name": p.name, "size_mb": round(p.stat().st_size / (1024 * 1024), 2)})
        motion_ready = all(
            (MOTIONS_DIR / f).exists()
            for f in ("fan_male_talk.mp4", "fan_male_idle.mp4", "fan_female_talk.mp4", "fan_female_idle.mp4")
        )
        characters = [p.name for p in sorted(CHARACTERS_DIR.glob("*.png"))] if CHARACTERS_DIR.exists() else []
        motion_refs: list[dict[str, str]] = []
        if MOTIONS_DIR.exists():
            for p in sorted(MOTIONS_DIR.glob("*.mp4")):
                motion_refs.append({"label": f"[모션] {p.name}", "value": f"characters/motions/{p.name}"})
        for fc in fancams:
            motion_refs.append({"label": f"[직캠] {fc['name']}", "value": f"fancams/{fc['name']}"})

        comfyui_ready = (COMFYUI_DIR / "main.py").exists() and COMFYUI_WAN_MODEL.exists()
        comfyui_running = False
        active_comfy_url = COMFYUI_DEFAULT_URL
        for url_cand in (COMFYUI_DEFAULT_URL, "http://127.0.0.1:8188"):
            try:
                if requests.get(f"{url_cand.rstrip('/')}/system_stats", timeout=0.4).status_code == 200:
                    comfyui_running = True
                    active_comfy_url = url_cand.rstrip("/")
                    break
            except Exception:
                pass

        return {
            "gemini_configured": bool(os.environ.get("GEMINI_API_KEY", "").strip()),
            "make_webhook_configured": bool(os.environ.get("MAKE_WEBHOOK_URL", "").strip()),
            "meta_insights_configured": bool(os.environ.get("MAKE_INSIGHTS_WEBHOOK_URL", "").strip()),
            "buffer_configured": bool(os.environ.get("BUFFER_API_KEY", "").strip()),
            "sadtalker_ready": SADTALKER_PY.exists() and SADTALKER_INF.exists(),
            "motion_clips_ready": motion_ready,
            "comfyui_ready": comfyui_ready,
            "comfyui_running": comfyui_running,
            "comfyui_url": active_comfy_url,
            "characters": characters,
            "motion_refs": motion_refs,
            "fancams": fancams,
        }

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return sorted(self._jobs.values(), key=lambda x: x.get("created_at", ""), reverse=True)

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._jobs.get(job_id)

    def _update_job(self, job_id: str, **fields: Any) -> None:
        with self._lock:
            if job_id in self._jobs:
                self._jobs[job_id].update(fields)
                self._save()

    def _append_log(self, job_id: str, line: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            logs = job.setdefault("logs", [])
            logs.append(line.rstrip())
            if len(logs) > 80:
                job["logs"] = logs[-80:]
            self._save()

    def _run_subprocess(self, job_id: str, cmd: list[str]) -> None:
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.Popen(
            cmd,
            cwd=str(PROJECT_ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            if line.strip():
                self._append_log(job_id, line.strip())
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"Command failed (exit {rc}): {' '.join(cmd)}")

    def create_and_start_job(self, req: dict[str, Any]) -> dict[str, Any]:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        job_id = f"short_{ts}_{uuid.uuid4().hex[:4]}"
        mode = req.get("mode", "local")
        lang = "en" if str(req.get("lang", "ko")).lower() == "en" else "ko"
        speech_rate = (req.get("speech_rate") or "+20%").strip()
        copy_defaults = DEFAULT_COPY_BY_LANG[lang]
        preset = req.get("preset", "standard")
        estimated_krw = 0
        if mode == "gemini_omni":
            estimated_krw = {"economy": 1000, "standard": 1450, "pro": 2200}.get(preset, 1450)

        out_rel = f"output/{job_id}.mp4"
        default_title = req.get("topic", "BIASMATE K-POP Short" if lang == "en" else "BIASMATE K-POP 쇼츠")
        meta_obj = {
            "video": out_rel,
            "title": req.get("title") or default_title,
            "youtube_description": req.get("youtube_description", ""),
            "instagram_caption": req.get("instagram_caption", ""),
            "facebook_description": req.get("facebook_description", ""),
            "threads_caption": req.get("threads_caption", ""),
            "tiktok_caption": req.get("tiktok_caption", ""),
            "x_text": req.get("x_text", ""),
            "pinned_comment": req.get("pinned_comment", ""),
        }

        job: dict[str, Any] = {
            "id": job_id,
            "topic": req.get("topic", "BIASMATE Short" if lang == "en" else "BIASMATE 쇼츠"),
            "lang": lang,
            "speech_rate": speech_rate,
            "mode": mode,
            "preset": preset if mode == "gemini_omni" else "",
            "lipsync": req.get("lipsync", "motion") if mode == "local" else "",
            "estimated_krw": estimated_krw,
            "status": "queued",
            "stage": "queued",
            "progress": 5,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "output_url": "",
            "output_file": out_rel,
            "raw_file": f"output/{job_id}_raw.mp4" if mode in ("gemini_omni", "comfy_animate") else "",
            "transcript_file": f"audio/{job_id}/transcript.json" if mode in ("gemini_omni", "comfy_animate") else "",
            "wav_file": f"audio/{job_id}/raw.wav" if mode in ("gemini_omni", "comfy_animate") else "",
            "hook_top": (req.get("hook_top") or "").strip() or copy_defaults["hook_top"],
            "hook_sub": (req.get("hook_sub") or "").strip() or copy_defaults["hook_sub"],
            "cta_sub": (req.get("cta_sub") or "").strip() or copy_defaults["cta_sub"],
            "transcript_segments": [],
            "meta": meta_obj,
            "published_at": "",
            "logs": [f"[QUEUE] 제작 대기 중 ({mode} · {lang.upper()} · {speech_rate})"],
            "error": "",
        }
        with self._lock:
            self._jobs[job_id] = job
            self._save()

        self._executor.submit(self._execute_job, job_id, req)
        return job

    def _execute_job(self, job_id: str, req: dict[str, Any]) -> None:
        job_dir = STUDIO_DATA_DIR / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        out_rel = f"output/{job_id}.mp4"
        meta_path = OUTPUT_DIR / f"{job_id}.meta.json"

        try:
            mode = req.get("mode", "local")
            lang = "en" if str(req.get("lang", "ko")).lower() == "en" else "ko"
            speech_rate = (req.get("speech_rate") or "+20%").strip()
            default_pause = PAUSE_BY_RATE.get(speech_rate, 0.08)
            voices_map = DEFAULT_VOICES_BY_LANG[lang]
            copy_defaults = DEFAULT_COPY_BY_LANG[lang]
            if mode == "local":
                self._update_job(job_id, status="running", stage="rendering_local", progress=25)
                lines_in = req.get("dialogue_lines") or []
                lines_out = []
                for ln in lines_in:
                    sp = ln.get("speaker", "fan_male")
                    pause_val = float(ln["pause_after"]) if ln.get("pause_after") is not None else default_pause
                    lines_out.append(
                        {
                            "speaker": sp,
                            "expression": ln.get("expression", "smile"),
                            "voice": ln.get("voice") or voices_map.get(sp, voices_map["fan_female"]),
                            "text": ln.get("text", ""),
                            "pause_after": pause_val,
                        }
                    )
                fancam_name = (req.get("fancam") or "").strip()
                top_source = req.get("top_source", "news_card")
                script_obj: dict[str, Any] = {
                    "title": req.get("topic", "BIASMATE Short" if lang == "en" else "BIASMATE 쇼츠"),
                    "lang": lang,
                    "speech_rate": speech_rate,
                    "fancam": f"fancams/{fancam_name}" if (top_source == "fancam" and fancam_name) else "",
                    "fancam_fit": req.get("fancam_fit", "contain"),
                    "brand_text": "BIASMATE.COM",
                    "left_character": "fan_male",
                    "right_character": "fan_female",
                    "lines": lines_out,
                }
                if top_source == "news_card" and req.get("news_card"):
                    script_obj["news_card"] = req["news_card"]

                script_path = job_dir / "script.json"
                script_path.write_text(json.dumps(script_obj, ensure_ascii=False, indent=2), encoding="utf-8")

                lipsync_mode = req.get("lipsync", "motion")
                cmd = [
                    sys.executable,
                    "scripts/render_short.py",
                    "--script",
                    str(script_path),
                    "--lipsync",
                    lipsync_mode,
                    "--lang",
                    lang,
                    "--speech-rate",
                    speech_rate,
                    "--output",
                    out_rel,
                ]
                if top_source == "fancam" and fancam_name:
                    cmd.extend(["--fancam", f"fancams/{fancam_name}"])
                self._run_subprocess(job_id, cmd)

            elif mode == "comfy_animate":
                self._update_job(job_id, status="running", stage="generating_comfy", progress=20)
                lines_in = req.get("dialogue_lines") or []
                lines_out = []
                for ln in lines_in:
                    sp = ln.get("speaker", "fan_male")
                    pause_val = float(ln["pause_after"]) if ln.get("pause_after") is not None else default_pause
                    lines_out.append(
                        {
                            "speaker": sp,
                            "voice": ln.get("voice") or voices_map.get(sp, voices_map["fan_female"]),
                            "text": ln.get("text", ""),
                            "pause_after": pause_val,
                        }
                    )
                dlg_path = job_dir / "dialogue.json"
                dlg_path.write_text(json.dumps(lines_out, ensure_ascii=False, indent=2), encoding="utf-8")

                char_name = (req.get("comfy_character") or "idol_female_smile.png").strip()
                char_arg = char_name if "/" in char_name or "\\" in char_name else f"characters/{char_name}"
                drv_arg = (req.get("comfy_driving") or "characters/motions/fan_female_talk.mp4").strip()
                wan_len = str(int(req.get("comfy_length") or 77))
                raw_rel = f"output/{job_id}_raw.mp4"
                wav_rel = f"audio/{job_id}/raw.wav"
                tr_rel = f"audio/{job_id}/transcript.json"

                cmd = [
                    sys.executable,
                    "scripts/render_comfy_animate.py",
                    "--character",
                    char_arg,
                    "--driving-video",
                    drv_arg,
                    "--length",
                    wan_len,
                    "--lang",
                    lang,
                    "--speech-rate",
                    speech_rate,
                    "--hook-top",
                    (req.get("hook_top") or "").strip() or copy_defaults["hook_top"],
                    "--hook-sub",
                    (req.get("hook_sub") or "").strip() or copy_defaults["hook_sub"],
                    "--cta-sub",
                    (req.get("cta_sub") or "").strip() or copy_defaults["cta_sub"],
                    "--dialogue-json",
                    str(dlg_path),
                    "--raw-output",
                    raw_rel,
                    "--wav-output",
                    wav_rel,
                    "--transcript-output",
                    tr_rel,
                    "--output",
                    out_rel,
                    "--comfy-url",
                    COMFYUI_DEFAULT_URL,
                    "--auto-start",
                    "--auto-stop",
                ]
                comfy_prompt = (req.get("comfy_prompt") or "").strip()
                if comfy_prompt:
                    cmd.extend(["--prompt", comfy_prompt])
                self._run_subprocess(job_id, cmd)

                tr_path = PROJECT_ROOT / tr_rel
                segments = []
                if tr_path.exists():
                    segments = json.loads(tr_path.read_text(encoding="utf-8")).get("segments", [])
                self._update_job(job_id, progress=95, transcript_segments=segments)

            else:
                preset = req.get("preset", "standard")
                preset_cfg = {
                    "economy": ("720p", "10s"),
                    "standard": ("720p", "15s"),
                    "pro": ("1080p", "15s"),
                }.get(preset, ("720p", "15s"))
                res, dur = preset_cfg

                prompt_file = job_dir / "omni_prompt.txt"
                prompt_file.write_text(req.get("omni_prompt", "").strip(), encoding="utf-8")

                raw_rel = f"output/{job_id}_raw.mp4"
                wav_rel = f"audio/{job_id}/raw.wav"
                tr_rel = f"audio/{job_id}/transcript.json"
                ov_rel = f"audio/{job_id}/overlays"

                self._update_job(job_id, status="running", stage="generating_video", progress=20)
                self._run_subprocess(
                    job_id,
                    [
                        sys.executable,
                        "scripts/generate_sns_short.py",
                        "--prompt-file",
                        str(prompt_file),
                        "--duration",
                        dur,
                        "--resolution",
                        res,
                        "--output",
                        raw_rel,
                        "--force",
                    ],
                )

                self._update_job(job_id, stage="transcribing", progress=60)
                self._run_subprocess(
                    job_id,
                    [
                        sys.executable,
                        "scripts/transcribe_sns_audio.py",
                        "--video",
                        raw_rel,
                        "--wav",
                        wav_rel,
                        "--out",
                        tr_rel,
                        "--lang",
                        lang,
                    ],
                )

                tr_path = PROJECT_ROOT / tr_rel
                segments = []
                if tr_path.exists():
                    segments = json.loads(tr_path.read_text(encoding="utf-8")).get("segments", [])
                self._update_job(job_id, stage="overlaying", progress=80, transcript_segments=segments)

                self._run_subprocess(
                    job_id,
                    [
                        sys.executable,
                        "scripts/overlay_sns_short.py",
                        "--raw",
                        raw_rel,
                        "--transcript",
                        tr_rel,
                        "--wav",
                        wav_rel,
                        "--lang",
                        lang,
                        "--hook-top",
                        (req.get("hook_top") or "").strip() or copy_defaults["hook_top"],
                        "--hook-sub",
                        (req.get("hook_sub") or "").strip() or copy_defaults["hook_sub"],
                        "--cta-sub",
                        (req.get("cta_sub") or "").strip() or copy_defaults["cta_sub"],
                        "--work-dir",
                        ov_rel,
                        "--output",
                        out_rel,
                    ],
                )

            meta_obj = self._jobs[job_id]["meta"]
            meta_path.write_text(json.dumps(meta_obj, ensure_ascii=False, indent=2), encoding="utf-8")
            self._update_job(
                job_id,
                status="done",
                stage="completed",
                progress=100,
                output_url=f"/media/output/{job_id}.mp4",
            )
            self._append_log(job_id, f"[DONE] 제작 완료: {out_rel}")
        except Exception as exc:  # noqa: BLE001
            self._update_job(job_id, status="failed", stage="error", error=str(exc))
            self._append_log(job_id, f"[ERROR] {exc}")

    def reoverlay_job(
        self,
        job_id: str,
        hook_top: str,
        hook_sub: str,
        cta_sub: str,
        transcript_segments: list[dict] | None,
        meta_updates: dict[str, Any] | None,
        lang: str | None = None,
    ) -> dict[str, Any]:
        job = self.get_job(job_id)
        if not job:
            raise ValueError(f"Job not found: {job_id}")
        raw_rel = job.get("raw_file")
        if not raw_rel or not (PROJECT_ROOT / raw_rel).exists():
            raise ValueError("This video does not have an Omni raw file for re-overlaying.")

        effective_lang = "en" if str(lang or job.get("lang") or "ko").lower() == "en" else "ko"

        tr_rel = job.get("transcript_file") or f"audio/{job_id}/transcript.json"
        wav_rel = job.get("wav_file") or f"audio/{job_id}/raw.wav"
        tr_path = PROJECT_ROOT / tr_rel
        if transcript_segments is not None:
            tr_obj = {"audio_quality_ok": True, "notes": "Edited in Studio", "segments": transcript_segments}
            tr_path.parent.mkdir(parents=True, exist_ok=True)
            tr_path.write_text(json.dumps(tr_obj, ensure_ascii=False, indent=2), encoding="utf-8")

        out_rel = job.get("output_file") or f"output/{job_id}.mp4"
        ov_rel = f"audio/{job_id}/overlays"
        cmd = [
            sys.executable,
            "scripts/overlay_sns_short.py",
            "--raw",
            raw_rel,
            "--transcript",
            tr_rel,
            "--wav",
            wav_rel,
            "--lang",
            effective_lang,
            "--hook-top",
            hook_top,
            "--hook-sub",
            hook_sub,
            "--cta-sub",
            cta_sub,
            "--work-dir",
            ov_rel,
            "--output",
            out_rel,
        ]
        res = subprocess.run(cmd, cwd=str(PROJECT_ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace")
        if res.returncode != 0:
            raise RuntimeError(res.stderr or res.stdout or "Re-overlay failed")

        new_meta = dict(job.get("meta") or {})
        if meta_updates:
            new_meta.update(meta_updates)
        meta_path = OUTPUT_DIR / f"{job_id}.meta.json"
        meta_path.write_text(json.dumps(new_meta, ensure_ascii=False, indent=2), encoding="utf-8")

        self._update_job(
            job_id,
            lang=effective_lang,
            hook_top=hook_top,
            hook_sub=hook_sub,
            cta_sub=cta_sub,
            transcript_segments=transcript_segments if transcript_segments is not None else job.get("transcript_segments", []),
            meta=new_meta,
            output_url=f"/media/output/{Path(out_rel).name}?v={uuid.uuid4().hex[:6]}",
        )
        self._append_log(job_id, f"[RE-OVERLAY] 자막/배너 무료 재합성 완료 ({effective_lang.upper()})")
        return self.get_job(job_id)  # type: ignore[return-value]

    def publish_job(self, job_id: str, meta_updates: dict[str, Any] | None = None) -> dict[str, Any]:
        job = self.get_job(job_id)
        if not job:
            raise ValueError(f"Job not found: {job_id}")
        out_rel = job.get("output_file") or f"output/{job_id}.mp4"
        if not (PROJECT_ROOT / out_rel).exists():
            raise ValueError(f"Rendered MP4 missing: {out_rel}")

        new_meta = dict(job.get("meta") or {})
        if meta_updates:
            new_meta.update(meta_updates)
        new_meta["video"] = out_rel

        meta_path = OUTPUT_DIR / f"{job_id}.meta.json"
        meta_path.write_text(json.dumps(new_meta, ensure_ascii=False, indent=2), encoding="utf-8")

        cmd = [sys.executable, "scripts/publish_to_make.py", "--meta", str(meta_path)]
        res = subprocess.run(cmd, cwd=str(PROJECT_ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace")
        log_out = (res.stdout or "") + "\n" + (res.stderr or "")
        if res.returncode != 0:
            self._append_log(job_id, f"[PUBLISH ERROR] {log_out.strip()}")
            raise RuntimeError(log_out.strip())

        if meta_path.exists():
            try:
                disk_meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(disk_meta.get("buffer_posts"), list):
                    new_meta["buffer_posts"] = disk_meta["buffer_posts"]
            except Exception:  # noqa: BLE001
                pass

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        self._update_job(job_id, meta=new_meta, published_at=now_str)
        self._sync_known_channels()
        self._append_log(job_id, f"[PUBLISHED] Make + Buffer 6채널 발행 완료 ({now_str})")
        return {"ok": True, "published_at": now_str, "output": res.stdout.strip()}

    def _attach_history(self, summary: dict[str, Any], history: list[dict[str, Any]]) -> dict[str, Any]:
        today_str = datetime.now().strftime("%Y-%m-%d")
        today_rec = next((h for h in history if h.get("date") == today_str), None)
        return {
            **summary,
            "today_views": int((today_rec or {}).get("delta_views") or 0),
            "today_likes": int((today_rec or {}).get("delta_likes") or 0),
            "history": history[:14],
        }

    def get_analytics_history(self, days: int = 30) -> list[dict[str, Any]]:
        return get_daily_history(ANALYTICS_HISTORY_FILE, limit=days)

    def get_analytics_summary(self) -> dict[str, Any]:
        summary = build_summary(self.list_jobs())
        history = get_daily_history(ANALYTICS_HISTORY_FILE, limit=30)
        return self._attach_history(summary, history)

    def refresh_analytics(self, job_id: str | None = None, force: bool = False) -> dict[str, Any]:
        with self._lock:
            self._sync_known_channels()
            meta_jobs = [
                j
                for j in self._jobs.values()
                if any(((j.get("channels") or {}).get(svc) or {}).get("id") for svc in ("instagram", "facebook"))
            ]
            meta_jobs.sort(key=lambda j: (j.get("published_at") or j.get("created_at") or ""), reverse=True)
            recent_meta_ids = {j["id"] for j in meta_jobs[:META_AUTO_MAX_JOBS] if j.get("id")}
            meta_cache_min = compute_meta_cache_minutes(len(recent_meta_ids))

            if job_id:
                job = self._jobs.get(job_id)
                if not job:
                    raise ValueError(f"Job not found: {job_id}")
                targets = [job]
            else:
                targets = [
                    j
                    for j in self._jobs.values()
                    if j.get("channels") or (j.get("meta") or {}).get("buffer_posts") or j.get("published_at")
                ]

        for job in targets:
            allow_meta = True if job_id is not None else (job.get("id") in recent_meta_ids)
            an = refresh_job_analytics(
                job,
                PROJECT_ROOT,
                force=force,
                meta_cache_minutes=meta_cache_min,
                allow_meta_fetch=allow_meta,
            )
            with self._lock:
                cur = self._jobs.get(job["id"])
                if cur:
                    cur["channels"] = job.get("channels", {})
                    cur["analytics"] = an

        with self._lock:
            self._save()
            jobs_ordered = sorted(self._jobs.values(), key=lambda x: x.get("created_at", ""), reverse=True)
            summary = build_summary(jobs_ordered)
            history = record_daily_snapshot(ANALYTICS_HISTORY_FILE, summary, jobs_ordered)
        return {"summary": self._attach_history(summary, history), "jobs": jobs_ordered}

    def update_job_channels(self, job_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                raise ValueError(f"Job not found: {job_id}")
            chs = job.setdefault("channels", {})

            yt_raw = (patch.get("youtube_url") or "").strip()
            if yt_raw:
                vid = extract_youtube_id(yt_raw)
                if not vid:
                    raise ValueError("유효한 YouTube Shorts 링크 또는 11자리 영상 ID를 입력해 주세요.")
                chs["youtube"] = {
                    **chs.get("youtube", {}),
                    "id": vid,
                    "url": f"https://www.youtube.com/shorts/{vid}",
                    "status": "live",
                }

            ig_url = (patch.get("instagram_url") or "").strip()
            ig_views = patch.get("instagram_views")
            if ig_url or ig_views is not None:
                ig_entry = dict(chs.get("instagram") or {})
                if ig_url:
                    ig_entry["url"] = ig_url
                    ig_entry["status"] = ig_entry.get("status") or "published"
                if ig_views is not None:
                    ig_entry["views"] = max(0, int(ig_views))
                chs["instagram"] = ig_entry

            fb_url = (patch.get("facebook_url") or "").strip()
            fb_views = patch.get("facebook_views")
            if fb_url or fb_views is not None:
                fb_entry = dict(chs.get("facebook") or {})
                if fb_url:
                    fb_entry["url"] = fb_url
                    fb_entry["status"] = fb_entry.get("status") or "published"
                if fb_views is not None:
                    fb_entry["views"] = max(0, int(fb_views))
                chs["facebook"] = fb_entry

            tt_views = patch.get("tiktok_views")
            if tt_views is not None:
                tt_entry = dict(chs.get("tiktok") or {})
                tt_entry["views"] = max(0, int(tt_views))
                chs["tiktok"] = tt_entry

        an = refresh_job_analytics(job, PROJECT_ROOT, force=False, allow_meta_fetch=False)
        with self._lock:
            job["analytics"] = an
            self._save()
            jobs_ordered = sorted(self._jobs.values(), key=lambda x: x.get("created_at", ""), reverse=True)
            summary = build_summary(jobs_ordered)
            history = record_daily_snapshot(ANALYTICS_HISTORY_FILE, summary, jobs_ordered)
        return {"job": job, "summary": self._attach_history(summary, history)}
